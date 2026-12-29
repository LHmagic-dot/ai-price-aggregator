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
        if s.get("comparable") is True and s.get("warranty_scope")=="subscription_28d_plus" and valid_number(s.get("low")):lows.append(s["low"])
        if s.get("high_comparable") is True and s.get("high_warranty_scope")=="subscription_28d_plus" and valid_number(s.get("high")):highs.append(s["high"])
    return [price(o.get("low") if valid else None,sku),price(us,sku),price(o.get("high") if valid else None,sku),price(min(lows) if lows else None,sku),price(max(highs) if highs else None,sku)]
class SnapshotPending(RuntimeError):
    """Pages has not propagated the exact expected data to the browser yet."""

def inspect_browser(local=None):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser=p.chromium.launch()
        try:
            page=browser.new_page(viewport={"width":390,"height":844})
            errors=[];page.on("pageerror",lambda exc:errors.append(str(exc)))
            with page.expect_response(lambda r:r.url.startswith(URL+"data/price-extrema.json")) as resp:
                page.goto(URL+"?health="+str(int(time.time())),wait_until="domcontentloaded",timeout=20000)
            d=resp.value.json()
            if local is not None and d != local:
                raise SnapshotPending(f"Browser snapshot {d.get('checked_at')} != expected {local.get('checked_at')}")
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
def verify_snapshot(local, browser, *, attempts=None, pause=time.sleep, read_page=read, inspect=inspect_browser):
    attempts = attempts if attempts is not None else (12 if local is not None else 1)
    for i in range(attempts):
        html=read_page("")
        data=json.loads(read_page("data/price-extrema.json?health="+str(time.time_ns())))
        assert data.get("schema")==1 and len(data.get("rows",{}))==25,"live data schema/card count"
        assert "},60*1000);" in html and "visibilitychange" in html,"live page missing one-minute refresh"
        try:
            if local is not None and data != local:
                raise SnapshotPending(f"HTTP snapshot {data.get('checked_at')} != expected {local.get('checked_at')}")
            report={"live_url":URL,"schema_ok":True,"product_rows":len(data["rows"]),"refresh_seconds":60,"price_data_checked_at":data["checked_at"],"expected_snapshot_matches":True if local is not None else None}
            if browser:
                report.update(inspect(local))
            return report
        except SnapshotPending as exc:
            if i==attempts-1:
                raise RuntimeError(f"Pages did not publish the exact snapshot to HTTP and browser within polling window: {exc}") from exc
            print(f"Waiting for Pages propagation ({i+1}/{attempts}): {exc}",flush=True)
            pause(10)

def self_test():
    rows={str(i):{} for i in range(25)}
    current={"schema":1,"rows":rows,"checked_at":"new"}
    stale={**current,"checked_at":"old"}
    calls=[]
    def fake_read(path):
        return "},60*1000); visibilitychange" if not path else json.dumps(current)
    def delayed_browser(local):
        assert local==current
        calls.append(1)
        if len(calls)==1: raise SnapshotPending("browser edge still old")
        return {"rendered_checked_at":"new","browser_cards":25,"all_price_curve_labels_match_json":True}
    report=verify_snapshot(current,True,attempts=3,pause=lambda _:None,read_page=fake_read,inspect=delayed_browser)
    assert len(calls)==2 and report["rendered_checked_at"]=="new"
    def always_old(local): raise SnapshotPending("unchanged edge")
    try: verify_snapshot(current,True,attempts=2,pause=lambda _:None,read_page=fake_read,inspect=always_old)
    except RuntimeError as exc: assert "within polling window" in str(exc)
    else: raise AssertionError("stale browser accepted")
    def broken_curve(local): raise AssertionError("curve mismatch")
    try: verify_snapshot(current,True,attempts=2,pause=lambda _:None,read_page=fake_read,inspect=broken_curve)
    except AssertionError as exc: assert str(exc)=="curve mismatch"
    else: raise AssertionError("broken curve accepted")
    hits=[]
    def delayed_http(path):
        if not path: return "},60*1000); visibilitychange"
        hits.append(1)
        return json.dumps(stale if len(hits)==1 else current)
    report=verify_snapshot(current,False,attempts=3,pause=lambda _:None,read_page=delayed_http)
    assert len(hits)==2 and report["price_data_checked_at"]=="new"
    print("PASS: stale browser retry, persistent mismatch rejection, broken curve rejection, HTTP propagation retry")

def main():
    ap=argparse.ArgumentParser();ap.add_argument("--browser",action="store_true");ap.add_argument("--expect-local",action="store_true");ap.add_argument("--self-test",action="store_true");args=ap.parse_args()
    if args.self_test:
        self_test();return
    start=time.monotonic();local=json.loads(DB.read_text(encoding="utf-8")) if args.expect_local else None
    report=verify_snapshot(local,args.browser)
    report["elapsed_seconds"]=round(time.monotonic()-start,2)
    out=ROOT/"artifacts/live-effect.json";out.parent.mkdir(exist_ok=True);out.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8");print(json.dumps(report,ensure_ascii=False))
if __name__=="__main__":main()
