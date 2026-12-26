/**
 * Deterministic esbuild bundler for Chatbot-Engine-Gateway frontend artifacts.
 *
 * Outputs:
 *   - frontend/src/widget/index.js -> frontend/chat-widget.js (IIFE, self-contained)
 *   - frontend/src/app/index.js    -> frontend/app.js (IIFE, self-contained)
 *
 * Pass `--check` to verify that checked-in bundles match source files exactly.
 */
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const isCheck = process.argv.includes('--check');

const TARGETS = [
  {
    name: 'chat-widget.js',
    entryPoint: path.join(__dirname, 'src/widget/index.js'),
    outfile: path.join(__dirname, 'chat-widget.js'),
    banner: '// Generated from frontend/src/widget/index.js via `npm --prefix frontend run build`. Do not edit directly.'
  },
  {
    name: 'app.js',
    entryPoint: path.join(__dirname, 'src/app/index.js'),
    outfile: path.join(__dirname, 'app.js'),
    banner: '// Generated from frontend/src/app/index.js via `npm --prefix frontend run build`. Do not edit directly.'
  }
];

let outOfSync = false;

for (const target of TARGETS) {
  const result = await build({
    entryPoints: [target.entryPoint],
    bundle: true,
    format: 'iife',
    platform: 'browser',
    target: ['es2020'],
    minify: false,
    legalComments: 'none',
    write: false,
    banner: { js: target.banner },
    logLevel: 'silent'
  });

  const output = result.outputFiles?.[0]?.text;
  if (typeof output !== 'string') {
    throw new Error(`esbuild produced no output for ${target.name}`);
  }

  if (isCheck) {
    let existing = '';
    try {
      existing = await fs.readFile(target.outfile, 'utf8');
    } catch {
      existing = '';
    }
    if (existing !== output) {
      console.error(`Out of sync: frontend/${target.name} (run \`npm --prefix frontend run build\`)`);
      outOfSync = true;
    } else {
      console.log(`OK: frontend/${target.name} (${Buffer.byteLength(output, 'utf8')} bytes)`);
    }
  } else {
    await fs.writeFile(target.outfile, output, 'utf8');
    console.log(`Built: frontend/${target.name} (${Buffer.byteLength(output, 'utf8')} bytes)`);
  }
}

if (outOfSync) {
  process.exit(1);
}
