#!/usr/bin/env python3
"""Five-minute rotating audit; each tick considers exactly one product/source slot."""
import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from playwright_audit import (ROOT, DB, HOSTS, CN, UA, TIERS, NAMES, iso, valid, robots, examine, apply_low, apply_high, stats, source_hold, SOURCE_HOLDS)
STATE=ROOT/".price-tick-state.json"
OUT=ROOT/"artifacts/price-tick.json"

def read_state():
    try:return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError,ValueError):return {"sites":{}}

def write_state(s):
    STATE.write_text(json.dumps(s,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")

def choose(rows,now,tick_id=None):
    slots=[(sku,site) for sku in rows for site in HOSTS]
    if not slots:raise ValueError("No product slots")
    tick=int(now.timestamp())//300 if tick_id is None else tick_id
    return tick, tick%len(slots), len(slots), slots[tick%len(slots)]

def eligible(s,site,tick,now):
    if source_hold(site):return False,"operator_hold"
    st=s.get("sites",{}).get(site,{})
    if s.get("last_slot")==tick:return False,"already_checked_tick"
    if st.get("until",0)>now.timestamp():return False,"site_cooldown"
    if st.get("last",0)>now.timestamp()-600:return False,"source_minimum_interval"
    return True,"ready"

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
    at=datetime(2026,12,24,11,45,tzinfo=CN)
    rows={str(i):{} for i in range(25)}
    positions=[choose(rows,at+timedelta(minutes=5*i))[3] for i in range(75)]
    assert len(set(positions))==75
    assert all(sum(site==s for _,site in positions)==25 for s in HOSTS)
    assert not eligible({"sites":{"hmd.ngo":{"until":at.timestamp()+3600}}},"hmd.ngo",1,at)[0]
    assert not eligible({"last_slot":1},"aiprice.club",1,at)[0]
    previous=SOURCE_HOLDS.copy()
    try:
        SOURCE_HOLDS["hmd.ngo"]="test_hold"
        assert eligible({},"hmd.ngo",2,at)==(False,"operator_hold")
        assert broad_link(None,"hmd.ngo","https://hmd.ngo/p/api","api-coding-plan",at)["status"]=="operator_hold"
        assert eligible({},"aiprice.club",2,at)==(True,"ready")
        assert eligible({},"priceai.cc",2,at)==(True,"ready")
    finally:
        SOURCE_HOLDS.clear();SOURCE_HOLDS.update(previous)
    print("PASS 75 rotating positions, duplicate, cooldown, and operator-hold gates")

def main():
    ap=argparse.ArgumentParser();ap.add_argument("--plan",action="store_true");ap.add_argument("--tick-id",type=int);ap.add_argument("--apply",action="store_true");ap.add_argument("--self-test",action="store_true");args=ap.parse_args()
    if args.self_test:test();return 0
    now=datetime.now(CN);db=json.loads(DB.read_text(encoding="utf-8"));rows=db["rows"];s=read_state()
    tick,idx,count,(sku,site)=choose(rows,now,args.tick_id)
    node=(rows[sku].get("sites",{}).get(site) or {});url=node.get("url") or ""
    ok,why=eligible(s,site,tick,now)
    if not valid(url,site):ok=False;why="no_exact_source_link"
    if args.plan:
        print("needs_browser="+("true" if ok else "false"))
        print("tick_id="+str(tick))
        return 0
    entry={"tick":tick,"slot":idx+1,"slots":count,"sku":sku,"site":site,"checked_at":iso(now),"status":why,
           "interval_minutes":5,"changed":False}
    if why=="operator_hold":entry["hold_reason"]=source_hold(site)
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
        rec=s.setdefault("sites",{}).setdefault(site,{})
        rec["last"]=now.timestamp()
        if entry.get("http") in (403,429) or entry["status"] in ("robots_or_access_unavailable","challenge_or_error"):
            rec["until"]=(now+timedelta(hours=24)).timestamp()
            entry["cooldown_hours"]=24
    s["last_slot"]=tick;write_state(s)
    if entry["changed"]:
        db["checked_at"]=iso(now);stats(db);temp=DB.with_suffix(".tmp")
        temp.write_text(json.dumps(db,ensure_ascii=False,indent=2)+"\n",encoding="utf-8");temp.replace(DB)
    OUT.parent.mkdir(exist_ok=True);OUT.write_text(json.dumps(entry,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(entry,ensure_ascii=False));return 0
if __name__=="__main__":sys.exit(main())
