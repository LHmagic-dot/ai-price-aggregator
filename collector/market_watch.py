"""Hourly public *aggregate*, not a merchant-detail or contact feed.
Source: PriceAI (priceai.club), CC BY 4.0; same collection as aiprice.club.
No automated access to priceai.cc or hmd.ngo; no contact harvesting.
"""
import argparse
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

SOURCE = "https://priceai.club/open-data/plans.json"
LICENSE = "https://priceai.club/open-data"
ATTRIBUTION = "PriceAI（priceai.club），CC BY 4.0；与 AI价网（aiprice.club）同源"
CATEGORIES = ["ChatGPT", "Claude", "Gemini", "Grok", "编程与创作", "邮箱与ID", "接码验证", "拼车·日抛·镜像", "API 与中转"]
# Only named product tiers; not listings for accounts, shared slots, SMS,
# identity, verification credentials, or reverse-engineered relays.
RULES = [
    ("ChatGPT", r"^(gpt|chatgpt)[-_](plus|pro|team|business|go)(?:[-_](?:\d+x|100|200|500))?$"),
    ("Claude", r"^claude[-_](pro|max|team)(?:[-_]?(?:5x|20x))?$"),
    ("Gemini", r"^(gemini|google-ai)[-_](pro|ultra|plus|advanced)(?:[-_](?:5x|20x))?$"),
    ("Grok", r"^(grok|supergrok|x-premium)(?:[-_](pro|plus|premium|heavy|super|ultra))?$"),
    ("编程与创作", r"^(cursor|copilot|github-copilot|midjourney|windsurf|suno|canva|sora|replit|deepseek|minimax|muse|notion|perplexity|runway|seedance)(?:[-_](pro|plus|basic|standard|premium|ultra|team|business))?$"),
]
DELIVERY_METHODS = ("topup", "warranty", "cdk", "seat", "account", "invite")

def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
def ts(value):
    if not isinstance(value, str):
        raise ValueError("missing timestamp")
    dt=datetime.fromisoformat(value.replace("Z","+00:00"))
    if dt.tzinfo is None: raise ValueError("timestamp not timezone-aware")
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
def append_source_point(history, observed, price):
    # Use the source timestamp, never the local poll time. An upstream correction
    # at the same instant replaces the point rather than inventing a new one.
    points = {p["at"]: p["low_cny"] for p in history if isinstance(p, dict) and "at" in p and "low_cny" in p}
    points[observed] = round(price, 2)
    return [{"at": t, "low_cny": points[t]} for t in sorted(points)[-336:]]

def normalize(feed, old):
    if not isinstance(feed,dict) or feed.get("currency")!="CNY" or "CC BY 4.0" not in str(feed.get("license","")):
        raise ValueError("unexpected source schema or license")
    at=ts(feed.get("updatedAt"))
    if old.get("source_updated_at") and at < old["source_updated_at"]:
        raise ValueError("source snapshot is older than stored snapshot")
    # Keep only missing observations in a separate archive. It never supplies a
    # live quote when a product, delivery method, timestamp or stock is absent.
    # It restores the real historical series on reappearance, without new points
    # for the outage or any interpolation.
    archive = {}
    for pid, archived in old.get("history_archive", {}).items():
        if isinstance(archived, dict):
            archive[pid] = {"history": list(archived.get("history", [])),
                            "methods": {k: list(v) for k, v in archived.get("methods", {}).items() if k in DELIVERY_METHODS and isinstance(v, list)}}
    for row in old.get("rows", []):
        if not isinstance(row, dict) or not isinstance(row.get("id"), str): continue
        histstore = archive.setdefault(row["id"], {"history": [], "methods": {}})
        if row.get("history"): histstore["history"] = list(row["history"])
        for key, obs in row.get("methods", {}).items():
            if key in DELIVERY_METHODS and isinstance(obs, dict) and obs.get("history"):
                histstore["methods"][key] = list(obs["history"])
    rows=[]
    for r in feed.get("plans",[]):
        if not isinstance(r,dict): continue
        pid=str(r.get("id","")).lower()
        cat=next((c for c,pattern in RULES if re.fullmatch(pattern,pid)),None)
        if not cat: continue
        n=r.get("inStockShops")
        p=r.get("lowest")
        if not isinstance(n,int) or isinstance(n,bool) or n<1 or not isinstance(p,(int,float)) or isinstance(p,bool) or not math.isfinite(p) or p<=0:
            continue
        histstore = archive.get(pid, {"history": [], "methods": {}})
        # A newer overall feed does not prove a plan was measured again.
        # Never substitute a batch timestamp or local polling time.
        try: observed=ts(r.get("updatedAt"))
        except (ValueError,TypeError): continue
        prev_hist=histstore["history"]
        if prev_hist and observed < max(o["at"] for o in prev_hist):
            continue
        hist=append_source_point(prev_hist, observed, p)
        page = r.get("page")
        expected_page = "https://priceai.club/subscriptions/" + pid
        row = {"id":pid,"category":cat,"name":str(r.get("name") or pid)[:100],"low_cny":round(p,2),"shop_count":n,"source_updated_at":observed,"history":hist,"risk":"渠道未核验"}
        offers = r.get("inStockOffers")
        if isinstance(offers,int) and not isinstance(offers,bool) and offers>=0:
            row["in_stock_offer_count"] = offers
        if page == expected_page:
            row["source_page"] = page
        # Separately track comparable upstream methods; these groups may overlap,
        # and neither is a guarantee of merchant authorization or actual purchase price.
        methods = {}
        delivery = r.get("byDelivery") or {}
        previous = histstore["methods"]
        if isinstance(delivery,dict):
            for key in DELIVERY_METHODS:
                value = delivery.get(key)
                if not isinstance(value,dict): continue
                price=value.get("lowest")
                shops=value.get("shops")
                if not isinstance(price,(int,float)) or isinstance(price,bool) or not math.isfinite(price) or price<=0:
                    continue
                if not isinstance(shops,int) or isinstance(shops,bool) or shops<1:
                    continue
                past=previous.get(key,[])
                if past and observed < max(o["at"] for o in past): continue
                past=append_source_point(past, observed, price)
                methods[key]={"low_cny":round(price,2),"shops":shops,"source_updated_at":observed,"history":past}
        row["methods"]=methods
        rows.append(row)
        if pid in archive:
            still_missing={k:v for k,v in previous.items() if k not in methods and v}
            if still_missing: archive[pid]={"history":[], "methods":still_missing}
            else: archive.pop(pid)
    if not rows:
        raise ValueError("no eligible standard products in feed")
    rows.sort(key=lambda r:(CATEGORIES.index(r["category"]),r["name"],r["low_cny"]))
    # Count retained unique product/method/source-time keys, including inactive
    # groups in the archive. No overall-plan histories, offer-count multipliers,
    # polling timestamps, or duplicate keys contribute to this target.
    retained = {(r["id"], k, p["at"]) for r in rows for k, m in r["methods"].items() for p in m["history"]}
    retained.update((pid, k, p["at"]) for pid, h in archive.items() for k, points in h["methods"].items() for p in points)
    coverage = {"group_observation_target": 2001, "upstream_plan_count": len(feed.get("plans", [])), "normalized_plan_count": len(rows),
                "current_delivery_group_count": sum(len(r["methods"]) for r in rows),
                "retained_group_observations": len(retained)}
    for src, dst in (("shops","upstream_shop_count"),("offers","upstream_offer_count")):
        n = feed.get(src)
        if isinstance(n,int) and not isinstance(n,bool) and n>=0: coverage[dst] = n
    return {"schema":1,"source":SOURCE,"attribution":ATTRIBUTION,"license_url":LICENSE,"status":"ok","checked_at":now(),"source_updated_at":at,"rows":rows,"history_archive":archive,"coverage":coverage}
def refresh(output, offline=False, fixture=None):
    try: old=json.loads(output.read_text())
    except (OSError,ValueError): old={}
    try:
        if fixture is not None:
            feed=json.loads(fixture.read_text())
        elif offline:
            raise RuntimeError("offline mode; fetch skipped")
        else:
            req=Request(SOURCE,headers={"User-Agent":"AI-Price-Aggregator/1.0 (licensed public summary; hourly)","Accept":"application/json"})
            with urlopen(req,timeout=15) as resp:
                body=resp.read(2_000_001)
            if len(body)>2_000_000: raise ValueError("response too large")
            feed=json.loads(body)
        data=normalize(feed,old)
    except Exception as err:
        data={**old,"schema":1,"source":SOURCE,"attribution":ATTRIBUTION,"license_url":LICENSE,"status":"stale" if old.get("rows") else "unavailable","checked_at":now(),"rows":old.get("rows",[]),"message":f"暂未取得有效授权汇总（{type(err).__name__}）；保留最后一次成功数据。"}
        print("Market snapshot not refreshed:",type(err).__name__,str(err)[:180])
    output.parent.mkdir(parents=True,exist_ok=True)
    tmp=output.with_suffix(".tmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    tmp.replace(output)
    print("market status:",data["status"], "rows:",len(data["rows"]), "source_updated_at:",data.get("source_updated_at"))
    return data

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--json",type=Path,default=Path("public/data/market.json"))
    parser.add_argument("--offline",action="store_true")
    parser.add_argument("--fixture",type=Path)
    args=parser.parse_args()
    refresh(args.json,args.offline,args.fixture)
