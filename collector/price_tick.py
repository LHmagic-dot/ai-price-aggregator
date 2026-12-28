#!/usr/bin/env python3
"""Fair rotating audit; delayed triggers never discard unvisited product/source slots."""
import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from price_history import record_history
from playwright_audit import (ROOT, DB, HOSTS, CN, UA, TIERS, NAMES, iso, valid, robots, examine, apply_low, apply_high, stats, source_hold, SOURCE_HOLDS)
STATE=ROOT/".price-tick-state.json"
OUT=ROOT/"artifacts/price-tick.json"
LOOKAHEAD_SECONDS=60
SOURCE_MIN_INTERVAL=600
LINK_RECHECK_SECONDS=86400
REACHABLE_STATUSES={"broad_link_opened","link_verified_only","link_verified_no_summary","summary_observed"}

def read_state():
    try:return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError,ValueError):return {"sites":{}}

def write_state(s):
    STATE.write_text(json.dumps(s,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")

def eligible(s,site,tick,now):
    if source_hold(site):return False,"operator_hold"
    st=s.get("sites",{}).get(site,{})
    if s.get("last_slot",-1)>=tick:return False,"already_checked_tick"
    if st.get("until",0)>now.timestamp():return False,"site_cooldown"
    if st.get("last",0)>now.timestamp()-SOURCE_MIN_INTERVAL:return False,"source_minimum_interval"
    return True,"ready"

def slot_key(sku,site):
    return sku+"|"+site

def choose(rows,now,s,tick_id=None,slot_index=None):
    """Favor missing real prices by a bounded age bonus; old slots cannot starve.
    A delayed invocation consumes one position, never all the missed wall-clock slots.
    A plan can pin its position so the execute phase cannot switch after setup.
    """
    slots=[(sku,site) for sku in rows for site in HOSTS]
    if not slots:raise ValueError("No product slots")
    tick=int(now.timestamp())//300 if tick_id is None else tick_id
    candidates=[]
    for idx,(sku,site) in enumerate(slots):
        if slot_index is not None and idx!=slot_index:continue
        node=rows[sku].get("sites",{}).get(site) or {}
        if not valid(node.get("url") or "",site):continue
        if not eligible(s,site,tick,now)[0]:continue
        prior=s.get("last_attempt_by_slot",{}).get(slot_key(sku,site),{})
        url=node["url"]
        last=prior.get("at",0) if prior.get("url",url)==url else 0
        price_candidate=sku in TIERS and site!="priceai.cc"
        # Link-only checks cannot close a price gap. Rotate those at most daily.
        # A finite priority bonus (not a permanent fixed tier) avoids starving old slots.
        if not price_candidate:
            if last and now.timestamp()-last<LINK_RECHECK_SECONDS:continue
            # Reuse reachability only for the exact URL and site. It is not SKU
            # validation, and never suppresses a real price candidate.
            reached=s.get("last_reachable_by_url",{}).get(site+"|"+url,0)
            if reached and now.timestamp()-reached<LINK_RECHECK_SECONDS:continue
        product_low=any(v.get("comparable") is True and isinstance(v.get("low"),(int,float))
                        for v in rows[sku].get("sites",{}).values() if isinstance(v,dict))
        low=node.get("comparable") is True and isinstance(node.get("low"),(int,float))
        high=node.get("high_comparable") is True and isinstance(node.get("high"),(int,float))
        if not price_candidate:
            priority=4
        elif not product_low:
            priority=0
        elif not low:
            priority=1
        elif not high:
            priority=2
        else:
            priority=3
        # Never spend repeated near-term retries on a missing field that just failed;
        # the source pages themselves often update only hourly.
        if price_candidate and last and now.timestamp()-last<1800:continue
        penalty=(0,1800,3600,7200,10800)[priority]
        candidates.append((last+penalty,priority,idx,sku,site))
    if not candidates:return tick,-1,len(slots),None
    _,_,idx,sku,site=min(candidates)
    return tick,idx,len(slots),(sku,site)


def choose_plan(rows,now,s,tick_id=None,slot_index=None):
    """A near-due slot can use setup time instead of wasting a five-minute window.
    Planning ahead makes no request, and execution rechecks the actual clock.
    """
    current=choose(rows,now,s,tick_id,slot_index)
    if current[3]:return current,0
    tick=current[0]
    future=choose(rows,now+timedelta(seconds=LOOKAHEAD_SECONDS),s,tick,slot_index)
    if not future[3]:return current,0
    return future,LOOKAHEAD_SECONDS

def record_attempt(s,sku,site,now,status,url=None):
    rec={"at":now.timestamp(),"status":status}
    if url:rec["url"]=url
    s.setdefault("last_attempt_by_slot",{})[slot_key(sku,site)]=rec
    s.setdefault("sites",{}).setdefault(site,{})["last"]=now.timestamp()
    if url and valid(url,site) and status in REACHABLE_STATUSES:
        s.setdefault("last_reachable_by_url",{})[site+"|"+url]=now.timestamp()

def broad_link(browser,site,url,sku,now):
    """Inspect the destination title only, not risky/mixed-category offers."""
    out={"site":site,"sku":sku,"url":url,"checked_at":iso(now)}
    if source_hold(site):return dict(out,status="operator_hold",hold_reason=source_hold(site))
    ctx=browser.new_context(user_agent=UA,locale="zh-CN",service_workers="block")
    try:
        if not robots(ctx,url,site):return dict(out,status="robots_or_access_unavailable")
        page=ctx.new_page();page.set_default_timeout(10000)
        def guard(route):
            req=route.request
            if req.resource_type=="document" and (req.url!=url or not valid(req.url,site)):return route.abort()
            if req.resource_type in ("image","media","font"):return route.abort()
            return route.continue_()
        page.route("**/*",guard);resp=page.goto(url,wait_until="domcontentloaded",timeout=18000)
        if not resp or resp.status!=200 or page.url!=url:return dict(out,status="http_or_redirect",http=resp.status if resp else None)
        title=page.title()
        if re.search(r"captcha|just a moment|人机验证|访问受限|安全验证|稍候|页面不存在|404 not found",title,re.I):return dict(out,status="challenge_or_error")
        return dict(out,status="broad_link_opened",scope="Classification link only; no proof of a comparable product or price")
    except Exception as e:return dict(out,status="request_or_render_failed",error_type=type(e).__name__)
    finally:ctx.close()

def test():
    # Simulate scheduled invocations even if CI itself is a push.
    event_name=os.environ.pop("GITHUB_EVENT_NAME",None)
    at=datetime(2026,12,24,11,45,tzinfo=CN)
    rows={str(i):{"sites":{site:{"url":"https://"+site+"/p/"+str(i)} for site in HOSTS}} for i in range(25)}
    for i in range(5):rows[str(i)]["sites"][HOSTS[i%3]]["url"]=""
    state={"sites":{}}
    positions=[]
    # Inject 75-window skipped runs: wall-clock modulo would always pick one slot.
    for i in range(70):
        now=at+timedelta(minutes=375*i)
        tick,idx,count,pick=choose(rows,now,state)
        assert count==75 and pick is not None
        assert choose(rows,now,state,tick,idx)[3]==pick
        positions.append(pick)
        record_attempt(state,*pick,now,"link_opened")
        state["last_slot"]=tick
        assert choose(rows,now,state)[3] is None
        state=json.loads(json.dumps(state))
    assert len(set(positions))==70
    assert not eligible({"sites":{"hmd.ngo":{"until":at.timestamp()+3600}}},"hmd.ngo",1,at)[0]
    assert not eligible({"sites":{"aiprice.club":{"last":at.timestamp()-599}}},"aiprice.club",2,at)[0]
    assert not eligible({"last_slot":3},"aiprice.club",2,at)[0]
    assert eligible({"sites":{"aiprice.club":{"last":at.timestamp()-600}}},"aiprice.club",2,at)[0]
    previous=SOURCE_HOLDS.copy()
    try:
        SOURCE_HOLDS["hmd.ngo"]="test_hold"
        assert eligible({},"hmd.ngo",2,at)==(False,"operator_hold")
        assert broad_link(None,"hmd.ngo","https://hmd.ngo/p/api","api-coding-plan",at)["status"]=="operator_hold"
        assert eligible({},"aiprice.club",2,at)==(True,"ready")
        assert eligible({},"priceai.cc",2,at)==(True,"ready")
        only={"0":{"sites":{"hmd.ngo":{"url":"https://hmd.ngo/p/0"}}}}
        assert choose(only,at,{})[3] is None
        SOURCE_HOLDS.pop("hmd.ngo")
        # Runtime push deliberately blocks HMD, so use a non-held synthetic site
        # for the persistence and no-source tests above.
        if not source_hold("hmd.ngo"):
            assert choose(only,at,{})[3]==("0","hmd.ngo")
    finally:SOURCE_HOLDS.clear();SOURCE_HOLDS.update(previous)
    # Only real comparable gaps get the priority bonus; older verified positions still run.
    a,b="gpt-plus-recharge","github-copilot-pro"
    gaprows={a:{"sites":{"aiprice.club":{"url":"https://aiprice.club/p/a","low":100,"comparable":True,"high":200,"high_comparable":True}}},
             b:{"sites":{"aiprice.club":{"url":"https://aiprice.club/p/b","low":None}}}}
    st={"last_attempt_by_slot":{slot_key(a,"aiprice.club"):{"at":at.timestamp()-5000},
                               slot_key(b,"aiprice.club"):{"at":at.timestamp()-2000}}}
    assert choose(gaprows,at,st)[3]==(b,"aiprice.club")
    st["last_attempt_by_slot"][slot_key(a,"aiprice.club")]["at"]=at.timestamp()-20000
    assert choose(gaprows,at,st)[3]==(a,"aiprice.club")
    # Exact URL reuse saves broad-link visits without inventing sibling prices.
    site="aiprice.club";shared="https://aiprice.club/p/shared";other="https://aiprice.club/p/other"
    linkrows={"broad-1":{"sites":{site:{"url":shared}}},"broad-2":{"sites":{site:{"url":shared}}},
              "broad-3":{"sites":{site:{"url":other}}}}
    st={"sites":{}}
    record_attempt(st,"broad-1",site,at-timedelta(seconds=601),"broad_link_opened",shared)
    assert choose(linkrows,at,st)[3]==("broad-3",site)
    assert choose({"broad-2":linkrows["broad-2"]},at,st)[3] is None
    assert choose({b:{"sites":{site:{"url":shared}}}},at,st)[3]==(b,site)
    assert choose({"broad-2":linkrows["broad-2"]},at+timedelta(days=1),st)[3]==("broad-2",site)
    bad={"sites":{}}
    record_attempt(bad,"broad-1",site,at-timedelta(seconds=601),"http_or_redirect",shared)
    assert choose({"broad-2":linkrows["broad-2"]},at,bad)[3]==("broad-2",site)
    assert choose({"broad-1":{"sites":{site:{"url":other}}}},at,st)[3]==("broad-1",site)
    assert choose({"broad-2":linkrows["broad-2"]},at,json.loads(json.dumps(st)))[3] is None
    # Historic state without URL provenance cannot certify another slot.
    legacy={"last_attempt_by_slot":{slot_key("broad-1",site):{"at":at.timestamp()-601,"status":"broad_link_opened"}}}
    assert choose({"broad-2":linkrows["broad-2"]},at,legacy)[3]==("broad-2",site)
    # A page request at :36 of the last eligible window is not ready at :01,
    # but can be planned; the actual request still waits to reach 600s.
    only={b:gaprows[b]}
    st={"sites":{"aiprice.club":{"last":at.timestamp()-565}}}
    assert choose(only,at,st)[3] is None
    plan,wait=choose_plan(only,at,st)
    assert wait==60 and plan[3]==(b,"aiprice.club")
    assert choose(only,at+timedelta(seconds=34),st,plan[0],plan[1])[3] is None
    assert choose(only,at+timedelta(seconds=35),st,plan[0],plan[1])[3]==plan[3]
    st["sites"]["aiprice.club"]["until"]=at.timestamp()+24*3600
    assert choose_plan(only,at,st)[0][3] is None
    # Reproduce bounded setup jitter: two permitted sources, 36 five-minute windows.
    # This is a deterministic scheduler simulation, not a guarantee of live coverage.
    simulated={k:{"sites":{site:{"url":"https://"+site+"/p/"+k} for site in ("aiprice.club","hmd.ngo")}}
               for k in TIERS}
    def run(lookahead):
        st={"sites":{}};seen=set();attempts=0;all_seen=None
        for i in range(36):
            plan_at=at+timedelta(seconds=300*i+1)
            res=choose_plan(simulated,plan_at,st)[0] if lookahead else choose(simulated,plan_at,st)
            tick,idx,_,pick=res
            if pick:
                real=plan_at+timedelta(seconds=18+(i*7)%17)
                while lookahead and not choose(simulated,real,st,tick,idx)[3] and real<plan_at+timedelta(seconds=90):
                    real+=timedelta(seconds=1)
                if choose(simulated,real,st,tick,idx)[3]:
                    assert eligible(st,pick[1],tick,real)[0]
                    record_attempt(st,*pick,real,"summary_observed")
                    attempts+=1;seen.add(pick)
                    if len(seen)==2*len(simulated) and all_seen is None:all_seen=i+1
            st["last_slot"]=tick
        return attempts,all_seen
    if not source_hold("hmd.ngo"):
        assert run(False)==(24,35) and run(True)==(36,24), (run(False),run(True))
    if event_name is not None:os.environ["GITHUB_EVENT_NAME"]=event_name
    print("PASS fair gap-priority, 70 linked positions, near-due plan without early access, pinned plan, duplicate, exact-URL reachability dedupe, state reload, cooldown and operator holds")

def main():
    ap=argparse.ArgumentParser();ap.add_argument("--plan",action="store_true");ap.add_argument("--tick-id",type=int);ap.add_argument("--slot-index",type=int);ap.add_argument("--apply",action="store_true");ap.add_argument("--self-test",action="store_true");args=ap.parse_args()
    if args.self_test:test();return 0
    now=datetime.now(CN);db=json.loads(DB.read_text(encoding="utf-8"));rows=db["rows"];s=read_state()
    tick,idx,count,pick=choose(rows,now,s,args.tick_id,args.slot_index)
    sku,site=pick if pick else (None,None)
    node=(rows[sku].get("sites",{}).get(site) or {}) if pick else {};url=node.get("url") or ""
    ok=pick is not None;why="ready" if ok else "no_eligible_position"
    if args.plan:
        (tick,idx,count,pick),wait=choose_plan(rows,now,s,args.tick_id,args.slot_index)
        print("needs_browser="+("true" if pick else "false"))
        print("tick_id="+str(tick))
        print("slot_index="+str(idx))
        return 0
    if not ok and args.slot_index is not None and args.slot_index>=0:
        (future,wait)=choose_plan(rows,now,s,tick,args.slot_index)
        if future[3] and wait:
            # Sleep only until this pinned slot actually becomes eligible. No early access,
            # no source switch after setup, no extra retry on a challenge.
            start=time.monotonic()
            while not ok and time.monotonic()-start<LOOKAHEAD_SECONDS:
                time.sleep(min(2,max(0,LOOKAHEAD_SECONDS-(time.monotonic()-start))))
                now=datetime.now(CN)
                tick,idx,count,pick=choose(rows,now,s,tick,args.slot_index)
                ok=pick is not None
            sku,site=pick if pick else (None,None)
            node=(rows[sku].get("sites",{}).get(site) or {}) if pick else {}
            url=node.get("url") or ""
            why="ready" if ok else "no_eligible_position"
    entry={"tick":tick,"slot":idx+1 if pick else None,"slots":count,"sku":sku,"site":site,"checked_at":iso(now),"status":why,
           "interval_minutes":5,"changed":False}
    if ok:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_EXECUTABLE") or None)
            try:
                if sku in TIERS:
                    obs,ev=examine(browser,site,url,sku,now,True);entry.update(obs)
                    if args.apply:
                        lo=bool(ev and apply_low(node,*ev,now,site,sku));hi=bool(apply_high(node,obs,now,site))
                        entry["changed"]=lo or hi
                else:
                    entry.update(broad_link(browser,site,url,sku,now))
            finally:browser.close()
        record_attempt(s,sku,site,now,entry["status"],url)
        rec=s["sites"][site]
        if entry.get("http") in (403,429) or entry["status"] in ("robots_or_access_unavailable","challenge_or_error"):
            rec["until"]=(now+timedelta(hours=24)).timestamp()
            entry["cooldown_hours"]=24
    s["last_slot"]=max(tick,s.get("last_slot",-1));write_state(s)
    if entry["changed"]:
        db["checked_at"]=iso(now);stats(db);record_history(db);temp=DB.with_suffix(".tmp")
        temp.write_text(json.dumps(db,ensure_ascii=False,indent=2)+"\n",encoding="utf-8");temp.replace(DB)
    OUT.parent.mkdir(exist_ok=True);OUT.write_text(json.dumps(entry,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(entry,ensure_ascii=False));return 0
if __name__=="__main__":sys.exit(main())
