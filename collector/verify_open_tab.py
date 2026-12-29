#!/usr/bin/env python3
"""Isolated regression for the existing page polling. No external network or writes to price data."""
import argparse
import copy
import json
import os
from datetime import datetime,timedelta
from pathlib import Path
from playwright.sync_api import sync_playwright

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--public",type=Path,default=Path(__file__).resolve().parents[1]/"public")
    ap.add_argument("--data",type=Path)
    args=ap.parse_args()
    original=json.loads((args.data or args.public/"data/price-extrema.json").read_text(encoding="utf-8"))
    html=(args.public/"index.html").read_text(encoding="utf-8")
    original_time=datetime.fromisoformat(original["checked_at"])
    a=copy.deepcopy(original); b=copy.deepcopy(original); c=copy.deepcopy(original)
    sku="gpt-plus-recharge"; site="hmd.ngo"
    # Fixed synthetic observations replace all site values ONLY in the browser fixtures.
    for fixture,value,minutes in ((a,123.45,1),(b,124.56,2),(c,125.67,3)):
        fixture["checked_at"]=(original_time+timedelta(minutes=minutes)).isoformat()
        for other,v in fixture["rows"][sku]["sites"].items():
            v["comparable"] = other==site
            if other==site:v.update(low=value,warranty_scope="subscription_28d_plus")
            elif other=="aiprice.club":v.update(low=1,comparable=True,warranty_scope="unconfirmed",high=9999,high_comparable=True,high_warranty_scope="unconfirmed")
    # Simulate an old saved point coming back with the retraction ledger intact.
    # Only the in-memory fixture is changed; this must never be published as price data.
    rejected=next(x for x in original["history_retractions"] if x["sku"]=="gpt-plus-acct" and x["series"]=="merchant_low" and x["value"]==29.8)
    a["price_history"]["gpt-plus-acct"]={"merchant_low":[rejected]}
    stage={"value":a,"failure":False,"fetches":0,"documents":0}
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=os.environ.get("CHROMIUM_EXECUTABLE") or None)
        try:
            page=browser.new_page(viewport={"width":390,"height":844})
            errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
            def route(r):
                url=r.request.url
                if url=="https://fixture.invalid/" and r.request.resource_type=="document":
                    stage["documents"]+=1;r.fulfill(status=200,content_type="text/html",body=html)
                elif url=="https://fixture.invalid/data/price-extrema.json":
                    stage["fetches"]+=1
                    if stage["failure"]:r.fulfill(status=503,content_type="text/plain",body="test unavailable")
                    else:r.fulfill(status=200,content_type="application/json",body=json.dumps(stage["value"],ensure_ascii=False))
                else:r.abort()
            page.route("**/*",route)
            page.clock.install()
            page.goto("https://fixture.invalid/",wait_until="domcontentloaded")
            card=page.locator(f'article.sku-card[data-id="{sku}"]')
            def matched(value):
                return card.locator(".anchor-val").nth(3).inner_text()==value and card.locator("[data-price]").evaluate_all("(ns,v)=>ns.some(n=>n.getAttribute('data-price')===v)",value)
            def await_price(v):
                page.wait_for_function("v=>{const c=document.querySelector('article.sku-card[data-id=gpt-plus-recharge]');return c?.querySelectorAll('.anchor-val')[3]?.textContent.trim()===v && [...c.querySelectorAll('[data-price]')].some(n=>n.getAttribute('data-price')===v)}",arg=v,timeout=10000)
                assert matched(v)
            await_price("¥123.45")
            assert card.locator(".anchor-val").nth(4).inner_text()=="—"
            assert card.locator('[data-price="¥1"]').count()==0 and card.locator('[data-price="¥9,999"]').count()==0
            assert stage["documents"]==1
            excluded=page.locator('article.sku-card[data-id="gpt-plus-acct"]')
            for mode in ("h7","h30"):
                assert excluded.locator(f'button[data-mode-val="{mode}"]').count()==0
            assert excluded.locator('[data-price="¥29.8"]').count()==0
            if a.get("price_history",{}).get(sku):
                def verify_history(mode,days):
                    card.locator(f'button[data-mode-val="{mode}"]').click()
                    assert card.locator("svg").get_attribute("aria-label").endswith("真实历史价格曲线")
                    end=datetime.fromisoformat(a["checked_at"])
                    expected=sum(end-timedelta(days=days)<=datetime.fromisoformat(pt["at"])<=end for pts in a["price_history"][sku].values() for pt in pts)
                    assert card.locator("svg [data-price]").count()==expected
                    assert not page.evaluate("document.documentElement.scrollWidth > innerWidth")
                verify_history("h7",7);verify_history("h30",30)
                card.locator('button[data-mode-val="dist"]').click()
                assert matched("¥123.45")
            stage["value"]=b
            before=stage["fetches"];page.clock.fast_forward(61000)
            await_price("¥124.56")
            assert stage["fetches"]>before and stage["documents"]==1
            stage["failure"]=True;before=stage["fetches"];page.clock.fast_forward(61000)
            page.wait_for_function("document.querySelector('#source-coverage')?.textContent.includes('读取失败')")
            assert matched("¥124.56") and stage["fetches"]>before
            stage["failure"]=False;stage["value"]=c
            # Return-to-tab event is simulated; no real site or browser navigation occurs.
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
            page.wait_for_function("!document.querySelector('#source-coverage')?.textContent.includes('读取失败')")
            await_price("¥125.67")
            assert stage["documents"]==1 and not errors,errors
            print(json.dumps({"single_document":stage["documents"],"fixture_requests":stage["fetches"],"one_minute_refresh":True,"changed_anchor_and_curve":True,"last_good_preserved_on_503":True,"visibility_event_recovery":True,"production_writes":0},ensure_ascii=False))
        finally:browser.close()
if __name__=="__main__":main()
