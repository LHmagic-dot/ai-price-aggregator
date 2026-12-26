#!/usr/bin/env python3
"""Verify user's own live Pages site, including rendered prices when browser is available."""
import argparse,json,math,time
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.parse import urlsplit
ROOT=Path(__file__).resolve().parents[1]
URL="https://ai-price-aggregator-dg6.pages.dev/"
DB=ROOT/"public/data/price-extrema.json"
SOURCES=("priceai.cc","aiprice.club","hmd.ngo")
def read(path,timeout=12):
    req=Request(URL+path,headers={"Cache-Control":"no-cache","User-Agent":"AIPriceSiteHealth/1.0"})
    with urlopen(req,timeout=timeout) as r:
        if urlsplit(r.geturl()).hostname!="ai-price-aggregator-dg6.pages.dev":raise ValueError("Unexpected redirect")
        return r.read(2_000_000).decode("utf-8")
def valid_number(n):return isinstance(n,(float,int)) and not isinstance(n,bool) and math.isfinite(n)
def price(value,sku):
    if not valid_number(value):return "—"
    if sku=="api-transit-ratio":
        return (f"{value:.3f}" if value<.2 else f"{value:.2f}").rstrip("0").rstrip(".")+"x"
    if value>=1000:return "¥"+f"{math.floor(value+.5):,}"
    return "¥"+f"{value:.2f}".rstrip("0").rstrip(".")
def expected(row,sku):
    o=row.get("official") or {}
    valid=o.get("url","").startswith("https://priceai.cc/")
    ref=row.get("official_reference") or {}
    us=o.get("us") if valid else ref.get("us_cny")
    lows=[];highs=[]
    for site in SOURCES:
        s=(row.get("sites") or {}).get(site) or {}
        if not str(s.get("url","")).startswith("https://"+site+"/"):continue
        if s.get("comparable") is True and valid_number(s.get("low")):lows.append(s["low"])
        if s.get("high_comparable") is True and valid_number(s.get("high")):highs.append(s["high"])
    return [price(o.get("low") if valid else None,sku),price(us,sku),price(o.get("high") if valid else None,sku),price(min(lows) if lows else None,sku),price(max(highs) if highs else None,sku)]
def inspect_browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser=p.chromium.launch()
        try:
            page=browser.new_page(viewport={"width":390,"height":844})
            errors=[];page.on("pageerror",lambda exc:errors.append(str(exc)))
            with page.expect_response(lambda r:r.url.startswith(URL+"data/price-extrema.json")) as resp:
                page.goto(URL+"?health="+str(int(time.time())),wait_until="domcontentloaded",timeout=20000)
            d=resp.value.json()
            page.wait_for_function("/^(?:数据 |巡检 )/.test(document.querySelector('#source-coverage')?.textContent||'')",timeout=15000)
            actual=page.locator("article.sku-card").evaluate_all("""cs=>cs.map(c=>({id:c.dataset.id,anchors:[...c.querySelectorAll('.anchor-val')].map(n=>n.textContent.trim()),chart:[...c.querySelectorAll('[data-price]')].map(n=>n.getAttribute('data-price')),links:c.querySelectorAll('.card-links .site-link').length}))""")
            assert len(actual)==25 and sum(x["links"] for x in actual)==75
            for c in actual:
                vals=expected(d["rows"][c["id"]],c["id"])
                assert c["anchors"]==vals,(c["id"],c["anchors"],vals)
                assert set(v for v in vals if v!="—").issubset(set(c["chart"])),(c["id"],vals,c["chart"])
            history_checked=False
            if d.get("price_history"):
                first=page.locator('article.sku-card button[data-mode-val="h7"]').first
                if first.count():
                    first.click()
                    card=first.locator("xpath=ancestor::article")
                    assert card.locator("svg").get_attribute("aria-label").endswith("真实历史价格曲线")
                    assert card.locator("svg [data-price]").count()>0
                    card.locator('button[data-mode-val="h30"]').click()
                    assert card.locator("svg [data-price]").count()>0
                    card.locator('button[data-mode-val="dist"]').click()
                    history_checked=True
            assert not errors,errors
            assert page.evaluate("! (document.documentElement.scrollWidth > innerWidth)"),"horizontal overflow"
            return {"browser_cards":len(actual),"browser_positions":sum(x["links"] for x in actual),"all_visible_anchors_match_json":True,"all_price_curve_labels_match_json":True,"rendered_checked_at":d["checked_at"],"history_toggle_checked":history_checked}
        finally:browser.close()
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--browser",action="store_true");ap.add_argument("--expect-local",action="store_true");args=ap.parse_args()
    start=time.monotonic();local=json.loads(DB.read_text(encoding="utf-8")) if args.expect_local else None
    attempts=12 if local else 1
    for i in range(attempts):
        html=read("");data=json.loads(read("data/price-extrema.json?health="+str(int(time.time()))))
        assert data.get("schema")==1 and len(data.get("rows",{}))==25,"live data schema/card count"
        assert "},60*1000);" in html and "visibilitychange" in html,"live page missing one-minute refresh"
        if local is None or data==local:break
        if i==attempts-1:raise RuntimeError("Pages did not publish this exact checked snapshot within polling window")
        time.sleep(10)
    report={"live_url":URL,"schema_ok":True,"product_rows":len(data["rows"]),"refresh_seconds":60,"price_data_checked_at":data["checked_at"],"expected_snapshot_matches":True if local else None}
    if args.browser:
        v=inspect_browser()
        if local and v["rendered_checked_at"]!=local["checked_at"]:raise RuntimeError("Browser loaded a different snapshot")
        report.update(v)
    report["elapsed_seconds"]=round(time.monotonic()-start,2)
    out=ROOT/"artifacts/live-effect.json";out.parent.mkdir(exist_ok=True);out.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8");print(json.dumps(report,ensure_ascii=False))
if __name__=="__main__":main()
