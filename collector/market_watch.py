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
    ("编程与创作", r"^(cursor|copilot|github-copilot|midjourney|windsurf|suno|canva|sora|replit)(?:[-_](pro|plus|basic|standard|premium|ultra|team|business))?$"),
]
def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
def ts(value):
    if not isinstance(value, str):
        raise ValueError("missing timestamp")
    dt=datetime.fromisoformat(value.replace("Z","+00:00"))
    if dt.tzinfo is None: raise ValueError("timestamp not timezone-aware")
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
def normalize(feed, old):
    if not isinstance(feed,dict) or feed.get("currency")!="CNY" or "CC BY 4.0" not in str(feed.get("license","")):
        raise ValueError("unexpected source schema or license")
    at=ts(feed.get("updatedAt"))
    if old.get("source_updated_at") and at < old["source_updated_at"]:
        raise ValueError("source snapshot is older than stored snapshot")
    prior={r["id"]:r for r in old.get("rows",[]) if isinstance(r,dict) and "id" in r}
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
        observed=ts(r.get("updatedAt") or at)
        hist=prior.get(pid,{}).get("history",[])
        if not hist or hist[-1].get("at")!=observed:
            hist=[*hist,{"at":observed,"low_cny":round(p,2)}][-168:]
        page = r.get("page")
        expected_page = "https://priceai.club/subscriptions/" + pid
        row = {"id":pid,"category":cat,"name":str(r.get("name") or pid)[:100],"low_cny":round(p,2),"shop_count":n,"source_updated_at":observed,"history":hist,"risk":"渠道未核验","contact":"汇总接口不公开商家明细"}
        if page == expected_page:
            row["source_page"] = page
        # Separately track comparable upstream methods; these groups may overlap,
        # and neither is a guarantee of merchant authorization or actual purchase price.
        methods = {}
        delivery = r.get("byDelivery") or {}
        previous = prior.get(pid,{}).get("methods",{})
        if isinstance(delivery,dict):
            for key in ("topup","warranty"):
                value = delivery.get(key)
                if not isinstance(value,dict): continue
                price=value.get("lowest")
                shops=value.get("shops")
                if not isinstance(price,(int,float)) or isinstance(price,bool) or not math.isfinite(price) or price<=0:
                    continue
                if not isinstance(shops,int) or isinstance(shops,bool) or shops<1:
                    continue
                past=previous.get(key,{}).get("history",[])
                if not past or past[-1].get("at")!=observed:
                    past=[*past,{"at":observed,"low_cny":round(price,2)}][-168:]
                methods[key]={"low_cny":round(price,2),"shops":shops,"source_updated_at":observed,"history":past}
        row["methods"]=methods
        rows.append(row)
    if not rows:
        raise ValueError("no eligible standard products in feed")
    rows.sort(key=lambda r:(CATEGORIES.index(r["category"]),r["name"],r["low_cny"]))
    return {"schema":1,"source":SOURCE,"attribution":ATTRIBUTION,"license_url":LICENSE,"status":"ok","checked_at":now(),"source_updated_at":at,"rows":rows}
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
