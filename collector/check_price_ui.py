"""Render actual static site in isolated browser and verify all 75 source positions."""
import json
import os
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[1]
SITES=("priceai.cc","aiprice.club","hmd.ngo")
def main():
    srv=ThreadingHTTPServer(("127.0.0.1",0),partial(SimpleHTTPRequestHandler,directory=str(ROOT/"public")))
    threading.Thread(target=srv.serve_forever,daemon=True).start()
    origin=f"http://127.0.0.1:{srv.server_port}"
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_EXECUTABLE") or None)
            try:
                page=browser.new_page(viewport={"width":390,"height":844})
                page.route("**/*",lambda r:r.continue_() if r.request.url.startswith(origin+"/") else r.abort())
                errors=[];page.on("pageerror",lambda exc:errors.append(str(exc)))
                with page.expect_response(lambda r:r.url==origin+"/data/price-extrema.json") as resp:
                    page.goto(origin,wait_until="domcontentloaded")
                assert resp.value.ok,"price JSON request failed"
                page.wait_for_function("/^(?:数据 |巡检 )/.test(document.querySelector('#source-coverage')?.textContent||'')",timeout=15000)
                cards=page.locator("article.sku-card").evaluate_all("""cs=>cs.map(c=>({id:c.dataset.id,name:c.querySelector('h3.sku-name')?.textContent,chart:!!c.querySelector('.chart-frame'),svg:!!c.querySelector('.chart-frame svg'),links:[...c.querySelectorAll('.card-links .site-link')].map(l=>({tag:l.tagName,label:l.textContent.trim(),url:l.getAttribute('href'),missing:l.classList.contains('is-unavailable'),broad:l.classList.contains('is-broad')}))}))""")
                assert len(cards)==25 and len({c["id"] for c in cards})==25
                counts={s:{"linked":0,"unavailable":0,"broad":0} for s in SITES}
                for c in cards:
                    assert c["id"] and c["name"] and c["chart"] and len(c["links"])==3,c["id"]
                    for site,link in zip(SITES,c["links"]):
                        assert link["label"].startswith(site),(c["id"],site)
                        if link["tag"]=="A":
                            u=urlsplit(link["url"] or "")
                            assert (u.scheme,u.netloc)==("https",site) and not link["missing"],(c["id"],site)
                            counts[site]["linked"]+=1;counts[site]["broad"]+=int(link["broad"])
                        else:
                            assert link["tag"]=="SPAN" and link["missing"] and not link["url"],(c["id"],site)
                            counts[site]["unavailable"]+=1
                assert sum(c["linked"]+c["unavailable"] for c in counts.values())==75
                assert not errors,errors
                assert not page.evaluate("document.documentElement.scrollWidth > innerWidth"),"mobile horizontal overflow"
                report={"sku_cards":len(cards),"chart_frames":sum(c["chart"] for c in cards),"rendered_svg":sum(c["svg"] for c in cards),"positions":3*len(cards),"source_slots":counts,"scope":"local UI structure and URL host; not external price or SKU verification"}
                out=ROOT/"artifacts/ui-audit.json";out.parent.mkdir(exist_ok=True);out.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
                print(json.dumps(report,ensure_ascii=False))
            finally:browser.close()
    finally:srv.shutdown();srv.server_close()
if __name__=="__main__":main()
