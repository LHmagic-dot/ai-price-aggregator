const ROOT = 'https://api.github.com/repos/LHmagic-dot/ai-price-aggregator/actions';
const PERIOD_MS = 5 * 60 * 1000;
// Compare UTC five-minute windows rather than elapsed time: a delayed native
// schedule from a previous window must not suppress the next watchdog event.
const windowOf = t => Math.floor(t / PERIOD_MS);
const PRICE = 'price-tick.yml';
const DAILY = 'playwright-audit.yml';

function relevant(run, name) {
  return run.path?.split('@')[0] === '.github/workflows/' + name;
}

export async function tick(env, now = Date.now(), request = fetch) {
  if (!env.GITHUB_ACTIONS_TOKEN) throw new Error('Missing GitHub Actions secret');
  const headers = {
    Accept: 'application/vnd.github+json',
    Authorization: 'Bearer ' + env.GITHUB_ACTIONS_TOKEN,
    'X-GitHub-Api-Version': '2022-11-28',
    'User-Agent': 'ai-price-cron-watchdog',
  };
  async function call(path, options = {}) {
    const response = await request(ROOT + path, { ...options, headers: {...headers, ...options.headers} });
    if (!response.ok) throw new Error('GitHub API ' + response.status + ' for ' + path.split('?')[0]);
    return response;
  }
  const result = await (await call('/runs?branch=main&per_page=30')).json();
  if (!Array.isArray(result.workflow_runs)) throw new Error('GitHub runs response malformed');
  const runs = result.workflow_runs;
  if (runs.some(r => (relevant(r, PRICE) || relevant(r, DAILY)) && r.status !== 'completed'))
    return { action: 'skip', reason: 'active audit' };
  const recent = runs.filter(r => relevant(r, PRICE) && ['schedule', 'workflow_dispatch'].includes(r.event));
  const timestamps = recent.map(r => Date.parse(r.created_at));
  if (timestamps.some(t => !Number.isFinite(t))) throw new Error('GitHub run timestamp malformed');
  if (timestamps.some(t => windowOf(t) >= windowOf(now)))
    return { action: 'skip', reason: 'recent price trigger' };
  await call('/workflows/' + PRICE + '/dispatches', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ref: 'main', inputs: { publish: true } })
  });
  return { action: 'dispatched' };
}

export default {
  async scheduled(_event, env, ctx) {
    ctx.waitUntil(tick(env).then(result => console.log(JSON.stringify(result))));
  },
  fetch() { return new Response('Not found', {status:404}); }
};
