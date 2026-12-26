/**
 * Single source of truth for registered Gateway agents.
 * Matches backend registrations in app/agents/dispatcher.py:
 *   portfolio, ecommerce, analytics
 */

export const DEFAULT_AGENT_ID = 'portfolio';

export const AGENTS = {
  portfolio: {
    id: 'portfolio',
    name: 'Portfolio Agent',
    icon: '💼',
    role: 'Projects & CV',
    desc: 'Professional experience, architecture, projects, and tech stack',
    welcome: 'Welcome to Portfolio Agent',
    welcomeSubtitle:
      'I can answer questions regarding projects, technologies used, case studies, and engineering experience.',
    starters: [
      'What are the most notable projects and their architectures?',
      'What technology stack do you specialize in?',
      'How is this AI Gateway microservice structured?',
      'Explain your experience building scalable backends'
    ]
  },
  ecommerce: {
    id: 'ecommerce',
    name: 'E-commerce Agent',
    icon: '🛍️',
    role: 'Catalog & Support',
    desc: 'Product search, stock checks, comparisons, and store policies',
    welcome: 'Welcome to E-commerce Agent',
    welcomeSubtitle:
      'Specialized assistant for catalog discovery, product details, real-time stock/pricing, and store policies.',
    starters: [
      'Show me popular in-stock products in the catalog',
      'What are the shipping, coupon, and return policies?',
      'Compare two laptops or monitors under $1,000',
      'Check stock and customer review highlights for a product'
    ]
  },
  analytics: {
    id: 'analytics',
    name: 'Analytics Agent',
    icon: '📊',
    role: 'Metrics & KPIs',
    desc: 'Executive sales metrics, margins, funnels, and inventory health',
    welcome: 'Corporate Analytics & Metrics',
    welcomeSubtitle:
      'Staff-authorized analytics assistant for sales trends, margins, conversion funnels, and customer insights.',
    starters: [
      'Generate an executive summary of sales and revenue over the last 30 days',
      'Analyze the conversion funnel with drop-off rates',
      'Show profitability and margin breakdown by category',
      'Highlight low-stock inventory risks'
    ]
  }
};

export function normalizeAgentId(agentId) {
  if (typeof agentId !== 'string') return DEFAULT_AGENT_ID;
  const normalized = agentId.trim().toLowerCase();
  return Object.prototype.hasOwnProperty.call(AGENTS, normalized)
    ? normalized
    : DEFAULT_AGENT_ID;
}

export function getAgent(agentId) {
  return AGENTS[normalizeAgentId(agentId)];
}
