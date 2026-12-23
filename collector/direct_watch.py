"""Observe selected public, robots-allowed original merchant price feeds.

No index cloning, authentication, purchases, contact harvesting, or credential
products. A source listing is not proof of merchant authorization or safety.
"""
import argparse
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, build_opener, HTTPRedirectHandler

UA = "HaoPriceMonitor/1.0"
SOURCES = {
    "xnan": {
        "merchant": "画外工作室",
        "endpoint": "https://x-nan.com/bigejia.json",
        "proof": "https://hmd.ngo/shop/k24040a4b23",
        "contact": "微信渠道（未独立验证，暂不展示号码）",
        "risk": "high",
        "riskReason": "原站其他服务涉及账号会话凭据与身份验证；不能据此判定本报价有问题，但商家授权与收款来源未核验。不建议交付任何凭据。",
        "items": {
            "grok-1": ("Grok","Grok Plus","Grok Plus"),
            "grok-2": ("Grok","Grok Premium","Grok Premium"),
            "grok-3": ("Grok","Grok Super","Grok Super"),
            "grok-4": ("Grok","Grok Ultra","Grok Ultra"),
            "suno-1": ("编程与创作","Suno Pro","Suno AI 音乐 Pro"),
            "suno-2": ("编程与创作","Suno Premier","Suno AI 音乐 Premier"),
            "midjourney": ("编程与创作","Midjourney","Midjourney"),
        },
    },
    "nidacheng": {
        "merchant": "nidacheng",
        "endpoint": "https://nidacheng.com/api/v1/public/products",
        "proof": "https://hmd.ngo/shop/k58f9aa4ba9",
        "contact": "Telegram 渠道（未核实具体商务账号）",
        "risk":"high",
        "riskReason":"原站目录另有附账号凭据的商品；仅观察已筛选的美区订阅标价。商家授权、退款与交付未独立核验，不提供购买入口。",
        "items":{
            "30":("ChatGPT","ChatGPT Go","Codex Go"),
            "34":("ChatGPT","ChatGPT Plus","ChatGPT Plus"),
            "37":("ChatGPT","ChatGPT Pro 100","Codex Pro5x"),
            "41":("ChatGPT","ChatGPT Pro 200","Codex Pro10x"),
            "27":("ChatGPT","ChatGPT Pro 500","Codex Pro25x"),
        },
    },
}
DENY=re.compile(r"成品号|账密|验证码|接码|身份验证|代过|kyc|sessionkey|access.token|cookie|共享|车位|拼车|邀请码|试用号",re.I)
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def timestamp():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

def read_bytes(url,limit,accept):
    parsed=urlparse(url)
    if parsed.scheme!="https" or parsed.hostname not in {"x-nan.com","nidacheng.com"} or parsed.username or parsed.password:
        raise ValueError("not an approved direct host")
    req=Request(url,headers={"User-Agent":UA,"Accept":accept})
    with build_opener(NoRedirect()).open(req,timeout=12) as res:
        if res.status!=200: raise ValueError("unexpected HTTP status")
        body=res.read(limit+1)
        if len(body)>limit: raise ValueError("response too large")
        return body

def robots_allows(text, target, ua=UA):
    """Match RFC 9309-style path rules, including * and terminal $. Fail closed on malformed content."""
    groups=[]
    agents=[]; rules=[]
    for line in text.splitlines():
        line=line.split("#",1)[0].strip()
        if ":" not in line: continue
        key,val=(part.strip() for part in line.split(":",1))
        key=key.lower()
        if key=="user-agent":
            if rules:
                groups.append((agents,rules)); agents=[]; rules=[]
            agents.append(val.lower())
        elif key in ("allow","disallow") and agents:
            rules.append((key,val))
    if agents: groups.append((agents,rules))
    if not groups: return False
    name=ua.split("/",1)[0].lower()
    selected=[rules for agents,rules in groups if name in agents]
    if not selected: selected=[rules for agents,rules in groups if "*" in agents]
    if not selected: return True
    path=urlparse(target).path or "/"
    if urlparse(target).query: path+="?"+urlparse(target).query
    matches=[]
    for rules in selected:
        for key, val in rules:
            if not val: continue
            end=val.endswith("$")
            pat=val[:-1] if end else val
            rx="^"+re.escape(pat).replace(r"\*", ".*")+("$" if end else "")
            if re.match(rx,path): matches.append((len(pat.replace("*","")),key=="allow"))
    return max(matches,default=(0,True))[1]

def check_robots(url):
    p=urlparse(url)
    robots=f"https://{p.hostname}/robots.txt"
    # Unknown/failed permissions stop the collection, no alternate routes.
    try:
        txt=read_bytes(robots,65536,"text/plain").decode("utf-8")
    except HTTPError as err:
        if err.code==404: return
        raise
    if "<html" in txt.lower() or not robots_allows(txt,url):
        raise PermissionError("robots unavailable or disallows this endpoint")

def read_feed(source, fixture_dir=None):
    spec=SOURCES[source]
    if fixture_dir:
        return json.loads((fixture_dir/(source+".json")).read_text(encoding="utf-8"))
    check_robots(spec["endpoint"])
    return json.loads(read_bytes(spec["endpoint"],1_000_000,"application/json"))

def title_of(item):
    title=item.get("title")
    if isinstance(title,dict): return str(title.get("zh-CN") or "")
    return str(title or "")

def normalize(source, payload, prior, checked):
    spec=SOURCES[source]
    if source=="xnan":
        if payload.get("format")!="bigejia.v1" or payload.get("currency")!="CNY": raise ValueError("unexpected merchant feed")
        items=payload.get("items"); total=len(items) if isinstance(items,list) else 0
    else:
        if payload.get("status_code") not in (0,200): raise ValueError("unexpected public catalog status")
        items=payload.get("data"); total=payload.get("pagination",{}).get("total")
    if not isinstance(items,list) or not items: raise ValueError("empty merchant feed")
    result=[]
    for item in items:
        if not isinstance(item,dict): continue
        iid=str(item.get("id",""))
        if iid not in spec["items"]: continue
        category, product, required=spec["items"][iid]
        title=title_of(item)
        if required not in title or DENY.search(title): continue
        if source=="nidacheng" and not any(s in title for s in ("美国","美國")): continue
        # Keep only numeric listed prices, not raw content/order forms or seller-provided links.
        raw=item.get("price") if source=="xnan" else item.get("price_amount")
        try: price=float(raw)
        except (TypeError,ValueError): continue
        if not math.isfinite(price) or price<=0: continue
        stock=item.get("status") if source=="xnan" else item.get("stock_status")
        if stock not in ("in_stock","low_stock","out_of_stock"): stock="unknown"
        oid=source+":"+iid
        history=prior.get(oid,{}).get("history",[])
        if not history or history[-1].get("at")!=checked:
            history=[*history,{"at":checked,"price":round(price,2)}][-168:]
        result.append({"id":oid,"merchant":spec["merchant"],"category":category,"product":product,
            "price":round(price,2),"currency":"CNY","unit":"商家标价/所示套餐（非核实成交价）",
            "region":"美区标称" if source=="nidacheng" else "商家自述，地区待核实",
            "terms":"未验证付款、质保、订阅时长及最终交付；不代表正式授权。",
            "source":spec["endpoint"],"proof":spec["proof"],"contact":spec["contact"],"contactUrl":"",
            "risk":spec["risk"],"riskReason":spec["riskReason"],"observed_at":checked,
            "mode":"direct","status":"ok","stock":stock,"history":history,"source_id":source,
            "purchase_link":None})
    if not result: raise ValueError("no eligible approved product IDs")
    return result,{"status":"ok","checked_at":checked,"raw_page_rows":len(items),"catalog_reported_total":total,
        "tracked":len(result),"source":spec["endpoint"],"discovery":spec["proof"]}

def refresh(path,fixture_dir=None):
    old=json.loads(path.read_text(encoding="utf-8"))
    all_prior={o["id"]:o for o in old.get("offers",[]) if o.get("source_id") in SOURCES}
    offers=[]; reports={}
    checked=timestamp() if fixture_dir is None else datetime.fromtimestamp(max((fixture_dir/(name+".json")).stat().st_mtime for name in SOURCES if (fixture_dir/(name+".json")).exists()),timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for source in SOURCES:
        try:
            items,report=normalize(source,read_feed(source,fixture_dir),all_prior,checked)
            seen={o["id"] for o in items}
            # A missing ID is not proof of a store removing a product.
            items += [{**o,"status":"stale"} for k,o in all_prior.items() if o["source_id"]==source and k not in seen]
            offers+=items; reports[source]=report
        except Exception as e:
            offers += [{**o,"status":"stale"} for o in all_prior.values() if o["source_id"]==source]
            reports[source]={"status":"stale","checked_at":checked,"error":type(e).__name__,"tracked":0}
    old.update({"schema_version":"merchants-1","generated_at":checked,"offers":offers,"direct_reports":reports,
      "source_note":"货名单有限来源导航发现的两个商家原站公开接口；非复制三站列表。仅跟踪筛选后的普通套餐价格，不提供高风险商家购买/联系安排。"})
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(old,ensure_ascii=False,indent=2)+"\n",encoding="utf-8"); tmp.replace(path)
    return old

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--json",type=Path,default=Path("public/data/prices.json"))
    p.add_argument("--fixture-dir",type=Path)
    args=p.parse_args()
    out=refresh(args.json,args.fixture_dir)
    print("Direct merchant source statuses",json.dumps(out["direct_reports"],ensure_ascii=False))
