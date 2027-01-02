"""Redis memory management service for agent sessions and conversational context."""
import contextvars
from datetime import datetime, timezone
import hashlib
import json
import logging
import secrets
from typing import Any, Optional

from cachetools import TTLCache

try:
    import redis.asyncio as aioredis
    REDIS_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only in redis-less environments
    aioredis = None  # type: ignore[assignment]
    REDIS_AVAILABLE = False

from app.core.config import settings

logger = logging.getLogger("ai_gateway.memory")

# Upper bound on distinct sessions the in-memory fallback store holds at once. A
# sustained Redis outage in a long-running 24/7 process must not be able to grow this
# store without limit just because many distinct session_ids came through -- this is a
# safety net for a total outage, not a hot-path tuning knob, so it is deliberately
# generous (each entry is a small dict: a short message list plus one hash string).
FALLBACK_STORE_MAX_SESSIONS = 1000

# Request-scoped verified user_id channel (server-side only, never read from the
# client payload). Set by the chat router after validating `user_token` against
# Django so `BaseAgent` reads/writes memory under an account-isolated key without
# changing the client-visible `session_id`.
_session_user_id_var: contextvars.ContextVar[Optional[int]] = contextvars.ContextVar(
    "session_user_id",
    default=None,
)


def set_session_user_id(user_id: Optional[int]) -> None:
    """Publishes the verified user_id for the current request scope."""
    _session_user_id_var.set(user_id)


def get_session_user_id() -> Optional[int]:
    """Reads the verified user_id for the current request scope (None if anonymous)."""
    return _session_user_id_var.get()


def scope_session_id(session_id: str, user_id: Optional[int] = None) -> str:
    """Namespaces a client session_id by verified Django `user_id` to isolate accounts.

    - Authenticated callers (`user_id` is an int): `u:<user_id>:<session_id>`.
    - Anonymous callers (`user_id` is None): returns `session_id` unchanged unless it
      starts with a reserved namespace prefix (`u:` / `anon:`), in which case it is
      prefixed with `anon:` so an anonymous caller can never spoof or collide with an
      authenticated account's storage key.
    """
    if user_id is not None:
        return f"u:{int(user_id)}:{session_id}"
    if session_id.startswith(("u:", "anon:")):
        return f"anon:{session_id}"
    return session_id


class InMemoryFallbackStore:
    """In-memory session history store used as fallback when Redis is unavailable.

    Bounded two ways: a per-session message cap (`max_items_per_session`, unchanged
    from before) AND a store-wide TTL + size bound (`max_sessions`,
    `session_ttl_seconds`, via `cachetools.TTLCache`) across DISTINCT sessions, so a
    sustained Redis outage in a long-running 24/7 process cannot grow this store
    without limit.

    A session's message history and its ownership record (the session-history-IDOR-fix
    credential set by `ensure_owner` -- see `RedisMemoryService.ensure_session_owner`)
    are deliberately stored in the SAME cache entry, keyed by `session_id`, so they
    expire and get evicted TOGETHER: an owner record outliving its history, or the
    reverse, would leave ownership enforcement on GET/DELETE /chat/history/{session_id}
    in an inconsistent state.
    """

    def __init__(
        self,
        max_items_per_session: int = 50,
        max_sessions: int = FALLBACK_STORE_MAX_SESSIONS,
        session_ttl_seconds: Optional[float] = None,
    ) -> None:
        ttl = float(session_ttl_seconds) if session_ttl_seconds is not None else float(settings.SESSION_TTL_SECONDS)
        # Each entry: {"messages": list[dict], "owner": Optional[str]}. Bundling both
        # under one key is what guarantees they evict/expire as a single unit.
        self._sessions: "TTLCache[str, dict[str, Any]]" = TTLCache(maxsize=max_sessions, ttl=ttl)
        self._max_items = max_items_per_session

    def _get_or_create_session(self, session_id: str) -> dict[str, Any]:
        """Returns the bundled record for `session_id`, creating (and TTL-stamping) it
        if this is the first time it is seen -- or if it had already expired/evicted."""
        record = self._sessions.get(session_id)
        if record is None:
            record = {"messages": [], "owner": None}
            self._sessions[session_id] = record
        return record

    def get_history(self, session_id: str, limit: int = 10) -> list[dict[str, Any]]:
        """Retrieves the most recent messages for a session."""
        record = self._sessions.get(session_id)
        history = record["messages"] if record is not None else []
        return history[-limit:] if limit > 0 else history

    def add_message(self, session_id: str, message: dict[str, Any]) -> None:
        """Appends a message to the in-memory session history.

        Re-assigns the cache entry after mutating it so its TTL slides forward on every
        write, mirroring the real Redis path's `expire()`-on-every-`add_message` policy
        (see `RedisMemoryService.add_message`): an actively-used session should not
        expire out from under an ongoing conversation just because it started long ago.
        """
        record = self._get_or_create_session(session_id)
        record["messages"].append(message)
        if len(record["messages"]) > self._max_items:
            record["messages"] = record["messages"][-self._max_items:]
        self._sessions[session_id] = record

    def clear(self, session_id: str) -> None:
        """Clears memory (history AND ownership record) for a specific session."""
        self._sessions.pop(session_id, None)

    def ensure_owner(self, session_id: str, token_hash: str) -> bool:
        """Sets `session_id`'s owner hash only if it has none yet ("first write wins").

        Safe without an explicit lock: this is plain synchronous code with no `await`
        between the membership check and the write, and asyncio is single-threaded
        cooperative concurrency, so no other coroutine can interleave here.

        Returns:
            True if this call created the record (session_id was ownerless before),
            False if a record already existed (this call changed nothing).
        """
        record = self._get_or_create_session(session_id)
        if record["owner"] is not None:
            return False
        record["owner"] = token_hash
        self._sessions[session_id] = record  # slide the TTL, same reasoning as add_message
        return True

    def verify_owner(self, session_id: str, token_hash: str) -> bool:
        """True only if `token_hash` matches the stored hash for `session_id`."""
        record = self._sessions.get(session_id)
        stored = record["owner"] if record is not None else None
        return stored is not None and secrets.compare_digest(stored, token_hash)


class RedisMemoryService:
    """Service for storing and retrieving agent conversation history and session states.

    Uses Redis lists with JSON serialization and automatic key expiration (TTL).
    Features automatic in-memory fallback for local development or connection failures.
    """

    def __init__(
        self,
        redis_url: Optional[str] = None,
        fallback_max_sessions: Optional[int] = None,
    ) -> None:
        self.redis_url = redis_url or settings.REDIS_URL
        self.default_ttl = settings.SESSION_TTL_SECONDS
        self._redis_client: Optional[Any] = None
        # `fallback_max_sessions` is a constructor override purely for tests that need
        # to prove eviction happens without processing `FALLBACK_STORE_MAX_SESSIONS`
        # real sessions; production code always takes the module default.
        self._fallback_store = InMemoryFallbackStore(
            max_sessions=fallback_max_sessions if fallback_max_sessions is not None else FALLBACK_STORE_MAX_SESSIONS,
        )

    @property
    def is_connected(self) -> bool:
        """Returns True if a Redis client is attached."""
        return self._redis_client is not None

    async def init_pool(self) -> None:
        """Initializes the Redis connection pool and verifies connectivity."""
        if not REDIS_AVAILABLE:
            self._redis_client = None
            logger.warning(
                "The 'redis' package is not installed. Session memory will use the "
                "in-memory fallback store (single-process, non-persistent)."
            )
            return

        try:
            self._redis_client = aioredis.from_url(
                self.redis_url,
                encoding="utf-8",
                decode_responses=True,
                socket_timeout=2.0,
                socket_connect_timeout=2.0,
            )
            await self._redis_client.ping()
            logger.info("Connected to Redis session memory at %s", self.redis_url)
        except Exception as exc:
            self._redis_client = None
            logger.warning(
                "Could not connect to Redis at %s (%s). Falling back to in-memory store.",
                self.redis_url,
                exc,
            )

    async def close(self) -> None:
        """Closes the active Redis connection pool gracefully."""
        if self._redis_client is not None:
            try:
                if hasattr(self._redis_client, "aclose"):
                    await self._redis_client.aclose()
                logger.info("Redis memory connection closed.")
            except Exception as exc:
                logger.error("Error closing Redis connection: %s", exc)
            finally:
                self._redis_client = None

    def _get_key(self, session_id: str) -> str:
        """Generates namespaced Redis key for session history."""
        return f"gateway:session:{session_id}:messages"

    def _get_owner_key(self, session_id: str) -> str:
        """Generates namespaced Redis key for a session's ownership credential."""
        return f"gateway:session:{session_id}:owner"

    @staticmethod
    def _hash_owner_token(raw_token: str) -> str:
        """Hashes a raw ownership token for storage (never persist it in plaintext)."""
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    async def get_history(self, session_id: str, limit: int = 10) -> list[dict[str, Any]]:
        """Retrieves conversational history for the specified session.

        Args:
            session_id: Unique session identifier.
            limit: Maximum number of recent messages to return.

        Returns:
            List of message dictionaries with 'role', 'content', and 'timestamp'.
        """
        if self._redis_client is None:
            return self._fallback_store.get_history(session_id, limit=limit)

        key = self._get_key(session_id)
        try:
            raw_messages = await self._redis_client.lrange(key, -limit, -1)
            messages: list[dict[str, Any]] = []
            for item in raw_messages:
                try:
                    if isinstance(item, str):
                        messages.append(json.loads(item))
                    elif isinstance(item, dict):
                        messages.append(item)
                except (json.JSONDecodeError, TypeError):
                    messages.append({"role": "user", "content": str(item), "timestamp": ""})
            return messages
        except Exception as exc:
            logger.warning("Redis lrange failed for key %s: %s. Using fallback store.", key, exc)
            return self._fallback_store.get_history(session_id, limit=limit)

    async def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        agent_id: Optional[str] = None,
        ttl: Optional[int] = None,
    ) -> None:
        """Appends a new turn message to the session's conversation history.

        Args:
            session_id: Session identifier.
            role: Message role ('user', 'model', or 'system').
            content: Text content of the message.
            agent_id: Identifier of the agent that produced/received this turn, used to
                namespace history so one agent never replays another agent's turns as
                its own when a `session_id` is reused across agents. `None` (the
                default) marks legacy messages saved before this field existed.
            ttl: Key expiration time in seconds (defaults to settings.SESSION_TTL_SECONDS).
        """
        item = {
            "role": role,
            "content": content,
            "agent_id": agent_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

        if self._redis_client is None:
            # Genuinely degraded (no Redis client at all): the fallback store IS the
            # session history.
            self._fallback_store.add_message(session_id, item)
            return

        key = self._get_key(session_id)
        key_ttl = ttl or self.default_ttl

        try:
            if hasattr(self._redis_client, "pipeline"):
                pipe = self._redis_client.pipeline()
                pipe.rpush(key, json.dumps(item, ensure_ascii=False))
                pipe.expire(key, key_ttl)
                await pipe.execute()
            else:
                await self._redis_client.rpush(key, json.dumps(item, ensure_ascii=False))
                if hasattr(self._redis_client, "expire"):
                    await self._redis_client.expire(key, key_ttl)
        except Exception as exc:
            logger.warning("Failed to persist message to Redis key %s: %s", key, exc)
            # Genuinely degraded (Redis is configured but the write just failed): mirror
            # into the fallback store so this message is not lost outright. This is the
            # ONLY other path that writes here -- a healthy Redis write above must NOT
            # also mirror, or the fallback store would grow unbounded across every
            # session in a normal, fully-healthy long-running process.
            self._fallback_store.add_message(session_id, item)

    async def ensure_session_owner(self, session_id: str) -> Optional[str]:
        """Mints and persists an ownership credential the FIRST time `session_id` is
        used (IDOR fix for GET/DELETE /chat/history/{session_id}).

        Idempotent by design: only the call that actually creates the record gets a
        token back. A returning caller (session_id already owned) gets `None`, which
        callers use as the signal "nothing new to set as a cookie" -- the browser
        already holds the one issued on first use.

        The credential is stored as a SHA-256 hash, never in plaintext, with the same
        TTL as the session's own history (`SESSION_TTL_SECONDS`), and the raw token is
        generated with `secrets.token_urlsafe` (unguessable; this is the entire IDOR
        fix, so it must not be predictable).

        Atomicity: the Redis path uses `SET ... NX` (set-if-absent), so two concurrent
        first-use requests for a brand-new session_id cannot both "win" and hand out
        two different valid tokens -- exactly one caller gets the real credential.

        Args:
            session_id: Unique session identifier.

        Returns:
            The raw token to set as the ownership cookie, or `None` if the session
            already had an owner (no new cookie needs to be issued).
        """
        raw_token = secrets.token_urlsafe(32)
        token_hash = self._hash_owner_token(raw_token)

        if self._redis_client is None:
            created = self._fallback_store.ensure_owner(session_id, token_hash)
            return raw_token if created else None

        key = self._get_owner_key(session_id)
        try:
            created = bool(await self._redis_client.set(key, token_hash, nx=True, ex=self.default_ttl))
        except Exception as exc:
            logger.warning("Failed to set owner record in Redis for %s: %s. Using fallback store.", key, exc)
            created = self._fallback_store.ensure_owner(session_id, token_hash)
            return raw_token if created else None

        if created:
            # Mirror into the fallback store too (same "always keep fallback in sync"
            # reasoning as `add_message` above), so a LATER Redis outage that forces
            # `verify_session_owner` onto the fallback store does not treat an
            # already-owned session as ownerless. Only done on `created` -- if Redis
            # says the record already existed, we must NOT overwrite the fallback
            # store's (possibly different, originally-issued) hash with this call's
            # freshly generated one.
            self._fallback_store.ensure_owner(session_id, token_hash)
            return raw_token
        return None

    async def verify_session_owner(self, session_id: str, raw_token: Optional[str]) -> bool:
        """True only if `raw_token` hashes to the stored owner credential for
        `session_id`. False (never an exception) for a missing/empty token, an
        unowned session, or a mismatched one -- callers turn any `False` into the
        same 404, so a missing cookie, a wrong cookie, and a session_id that was
        never used are all indistinguishable to the caller.

        Args:
            session_id: Unique session identifier.
            raw_token: The plaintext ownership cookie value presented by the caller,
                or `None`/empty when no cookie was sent at all.
        """
        if not raw_token:
            return False
        candidate_hash = self._hash_owner_token(raw_token)

        if self._redis_client is None:
            return self._fallback_store.verify_owner(session_id, candidate_hash)

        key = self._get_owner_key(session_id)
        try:
            stored_hash = await self._redis_client.get(key)
            return stored_hash is not None and secrets.compare_digest(stored_hash, candidate_hash)
        except Exception as exc:
            logger.warning("Failed to read owner record from Redis for %s: %s. Using fallback store.", key, exc)
            return self._fallback_store.verify_owner(session_id, candidate_hash)

    async def clear_history(self, session_id: str) -> None:
        """Deletes conversational history AND the ownership record for the session.

        Args:
            session_id: Unique session identifier.
        """
        self._fallback_store.clear(session_id)  # clears both history and owner record

        if self._redis_client is None:
            return

        key = self._get_key(session_id)
        owner_key = self._get_owner_key(session_id)
        try:
            await self._redis_client.delete(key, owner_key)
        except Exception as exc:
            logger.warning("Failed to delete Redis key(s) %s / %s: %s", key, owner_key, exc)

    async def health_check(self) -> bool:
        """Verifies operational status of the Redis connection."""
        if self._redis_client is None:
            return False
        try:
            pong = await self._redis_client.ping()
            return bool(pong)
        except Exception:
            return False


# Global singleton instance
_memory_service: Optional[RedisMemoryService] = None


def get_memory_service() -> RedisMemoryService:
    """Returns the singleton instance of RedisMemoryService."""
    global _memory_service
    if _memory_service is None:
        _memory_service = RedisMemoryService()
    return _memory_service
