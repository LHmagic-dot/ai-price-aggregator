import test from 'node:test';
import assert from 'node:assert/strict';
import worker, {tick} from './worker.mjs';
const now = Date.parse('2026-12-25T14:10:00Z');
const env = {GITHUB_ACTIONS_TOKEN:'fake-test-token'};
const run = (name, status, ago, event='schedule') => ({path:'.github/workflows/'+name,status,created_at:new Date(now-ago*60000).toISOString(),event});
function mock(runs, {readStatus=200,writeStatus=204}={}) {
  let calls=[];
  return {calls,request:async (url,opts)=>{
    calls.push({url,opts});
    return opts.method==='POST'?new Response(null,{status:writeStatus}): new Response(JSON.stringify({workflow_runs:runs}),{status:readStatus});
  }};
}
test('backfill overdue run with explicit publish',async()=>{
  let m=mock([run('price-tick.yml','completed',11)]);
  assert.deepEqual(await tick(env,now,m.request),{action:'dispatched'});
  assert.equal(m.calls.length,2);
  assert.equal(m.calls[1].url,'https://api.github.com/repos/LHmagic-dot/ai-price-aggregator/actions/workflows/price-tick.yml/dispatches');
  assert.deepEqual(JSON.parse(m.calls[1].opts.body),{ref:'main',inputs:{publish:true}});
});
test('recent scheduled/manual run suppresses duplicate',async()=>{
  for (const event of ['schedule','workflow_dispatch']) {
    let m=mock([run('price-tick.yml','completed',3,event)]);
    assert.equal((await tick(env,now,m.request)).reason,'recent price trigger');assert.equal(m.calls.length,1);
  }
});
test('any active shared audit prevents duplicate',async()=>{
  for(const name of ['price-tick.yml','playwright-audit.yml']) for(const status of ['queued','in_progress','waiting','pending','requested']) {
    let m=mock([run(name,status,20)]);
    assert.equal((await tick(env,now,m.request)).reason,'active audit');assert.equal(m.calls.length,1);
  }
});
test('API error is fail-closed and contains no token',async()=>{
  let m=mock([],{readStatus:403});
  await assert.rejects(tick(env,now,m.request),/GitHub API 403/); assert.equal(m.calls.length,1);
  m=mock([],{writeStatus:422});await assert.rejects(tick(env,now,m.request),/GitHub API 422/);
});
test('missing token fails before network; no HTTP trigger',async()=>{
  let m=mock([]);await assert.rejects(tick({},now,m.request),/Missing/);assert.equal(m.calls.length,0);
  assert.equal(worker.fetch().status,404);
});

test('next cron event is not skipped for a one-second dispatch timestamp skew',async()=>{
  let m=mock([run('price-tick.yml','completed',299/60)]);
  assert.equal((await tick(env,now,m.request)).action,'dispatched');
  assert.equal(m.calls.length,2);
  m=mock([run('price-tick.yml','completed',4)]);
  assert.equal((await tick(env,now,m.request)).reason,'recent price trigger');
});
