#!/usr/bin/env python3
"""Fair rotating audit; delayed triggers never discard unvisited product/source slots."""
import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from price_history import record_history
from playwright_audit import (ROOT, DB, HOSTS, CN, UA, TIERS, NAMES, iso, valid, robots, examine, apply_low, apply_high, stats, source_hold, SOURCE_HOLDS)
STATE=ROOT/".price-tick-state.json"
OUT=ROOT/"artifacts/price-tick.json"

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
    if st.get("last",0)>now.timestamp()-600:return False,"source_minimum_interval"
    return True,"ready"

def slot_key(sku,site):
    return sku+"|"+site

def choose(rows,now,s,tick_id=None,slot_index=None):
    """Select the oldest eligible linked position, preferring core prices on ties.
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
        last=prior.get("at",0)
        price_candidate=sku in TIERS and site!="priceai.cc"
        # Link-only checks cannot prove prices; inspect them at most once daily.
        # Price-bearing slots remain oldest-first, with never-verified fields ahead on ties.
        if not price_candidate and last and now.timestamp()-last<86400:continue
        missing=not(node.get("comparable") is True and node.get("high_comparable") is True)
        priority=0 if price_candidate and missing else 1 if price_candidate else 2
        candidates.append((last,priority,idx,sku,site))
    if not candidates:return tick,-1,len(slots),None
    _,_,idx,sku,site=min(candidates)
    return tick,idx,len(slots),(sku,site)

def record_attempt(s,sku,site,now,status):
    s.setdefault("last_attempt_by_slot",{})[slot_key(sku,site)]={"at":now.timestamp(),"status":status}
    s.setdefault("sites",{}).setdefault(site,{})["last"]=now.timestamp()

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
    if event_name is not None:os.environ["GITHUB_EVENT_NAME"]=event_name
    print("PASS oldest-first coverage, 70 linked positions under simulated trigger gaps, pinned plan, duplicate, state reload, cooldown and operator holds")

def main():
    ap=argparse.ArgumentParser();ap.add_argument("--plan",action="store_true");ap.add_argument("--tick-id",type=int);ap.add_argument("--slot-index",type=int);ap.add_argument("--apply",action="store_true");ap.add_argument("--self-test",action="store_true");args=ap.parse_args()
    if args.self_test:test();return 0
    now=datetime.now(CN);db=json.loads(DB.read_text(encoding="utf-8"));rows=db["rows"];s=read_state()
    tick,idx,count,pick=choose(rows,now,s,args.tick_id,args.slot_index)
    sku,site=pick if pick else (None,None)
    node=(rows[sku].get("sites",{}).get(site) or {}) if pick else {};url=node.get("url") or ""
    ok=pick is not None;why="ready" if ok else "no_eligible_position"
    if args.plan:
        print("needs_browser="+("true" if ok else "false"))
        print("tick_id="+str(tick))
        print("slot_index="+str(idx))
        return 0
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
                        lo=bool(ev and apply_low(node,*ev,now,site));hi=bool(apply_high(node,obs,now,site))
                        entry["changed"]=lo or hi
                else:
                    entry.update(broad_link(browser,site,url,sku,now))
            finally:browser.close()
        record_attempt(s,sku,site,now,entry["status"])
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
