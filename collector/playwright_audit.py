#!/usr/bin/env python3
"""Bounded, attributed public-page observations; no direct data APIs."""
import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from price_history import record_history
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

CN = timezone(timedelta(hours=8))
UA = "AIPriceAggregatorAudit/1.0 (+https://github.com/LHmagic-dot/ai-price-aggregator)"
ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "public/data/price-extrema.json"
OUT = ROOT / "artifacts/playwright-audit.json"
HOSTS = ("priceai.cc", "aiprice.club", "hmd.ngo")
# Shared operator holds: both workers skip held sources before any network request.
# HMD public page access was rechecked successfully on 2026-12-25 at 15:45 Beijing.
# Avoid burst requests on code pushes; scheduled HMD audit rotates one page per day,
# in addition to bounded rotating checks. Stop on any renewed access challenge.
SOURCE_HOLDS = {}

def source_hold(site):
    if site in SOURCE_HOLDS:
        return SOURCE_HOLDS[site]
    if site == "hmd.ngo" and os.environ.get("GITHUB_EVENT_NAME") == "push":
        return "hmd_skipped_on_code_push"
    return None

def daily_limit(site, requested):
    return min(requested, 1) if site == "hmd.ngo" else requested

NAMES = dict(zip(HOSTS, ("PriceAI", "AI价网", "货名单")))
TIERS = {
    "gpt-plus-recharge": r"(?:chat\s*)?gpt\s*plus",
    "gpt-pro-5x": r"(?:chat\s*)?gpt\s*pro\s*(?:5\s*[x×]|100\s*(?:刀|美元|\$)?)",
    "gpt-pro-20x": r"(?:chat\s*)?gpt\s*pro\s*(?:20\s*[x×]|200\s*(?:刀|美元|\$)?)",
    "claude-pro": r"claude\s*pro",
    "claude-max-5x": r"claude\s*max\s*5\s*[x×]",
    "gemini-pro": r"(?:gemini|google\s*ai)\s*pro",
    "gemini-ultra-5x": r"(?:gemini|google\s*ai)\s*ultra\s*5\s*[x×]",
    "gemini-ultra-20x": r"(?:gemini|google\s*ai)\s*ultra\s*20\s*[x×]",
    "grok-plus": r"grok\s*plus",
    "grok-premium": r"grok\s*premium",
    "grok-super": r"(?:grok\s*super|super\s*grok)",
    "github-copilot-pro": r"(?:github\s*)?copilot\s*pro",
}
MONEY = r"[¥￥]\s*(\d{1,6}(?:,\d{3})*(?:\.\d{1,2})?)(?![\d.,])"
FULLSTAMP = re.compile(r"(20\d{2})[年/-](\d{1,2})[月/-](\d{1,2})日?\s+(\d{1,2}):(\d{2})\s*(?:[（(]?北京时间|UTC\+0?8|\+08:00)")
HMDSTAMP = re.compile(r"(\d{1,2})月(\d{1,2})日\s*(\d{1,2}):(\d{2})\s*读取")
MONTH = re.compile(r"月卡|月付|月度订阅|月订阅|每月|/\s*月|一个月|1\s*个?月|单月|30\s*天(?:订阅|月卡|会员)")
WARRANTY_DURATION = re.compile(r"(?:质保|保修|售后|保障)\s*[:：]?\s*(?:全程|一个月|\d+\s*个?月|\d+\s*天)")
STRICT_WARRANTY_SKUS = set(TIERS)
ULTRA_WARRANTY_FLOOR_SKUS = {"gemini-ultra-5x", "gemini-ultra-20x"}
FULL_WARRANTY = re.compile(r"(?:订阅质保|会员质保|订阅保障|质保|保订阅)\s*[:：]?\s*(?:全程|一个月|1\s*个?月|(?:28|29|30|31)\s*天)|(?:全程|(?:28|29|30|31)\s*天|一个月|1\s*个?月)\s*(?:订阅质保|会员质保|订阅保障|质保)")
WARRANTY_EXCLUSIONS = re.compile(r"保到账|仅到账|只保|无质保|无售后|不保|缺失|未注明|未知|不详")
WARRANTY_SCOPE = "subscription_28d_plus"
ROW_AGE = re.compile(r"(\d+)\s*(秒|分钟|小时|天)前")
REJECT = re.compile(r"首月|优惠券|限时优惠|优惠价|\d+%\s*优惠|半价|试用|学生|教育|拼车|共享|车位|成品号|镜像|团队|企业|年卡|年付|季付|日抛|首登|保到账|仅保|不保|新人|首充|返现|补差|多档|缺货|售罄|\d\s*起|起价|约合|估算|\d\s*[-~～至]\s*\d|(?:[2-9]|\d{2,})\s*个?月",re.I)

def iso(dt): return dt.isoformat(timespec="seconds")
def number(s): return float(s.replace(",",""))
def valid(url, site):
    try:
        p=urlsplit(url)
        return p.scheme=="https" and p.hostname==site and not(p.port or p.username or p.password or p.query or p.fragment)
    except (TypeError,ValueError): return False

def scoped(sku,text):
    pat=TIERS[sku]
    if not re.search(pat+r"(?![a-z0-9])",text,re.I): return False
    if sku=="grok-super" and re.search(r"heavy|ultra",text,re.I): return False
    if sku=="gpt-pro-5x" and re.search(r"20\s*[x×]|200\s*(?:刀|美元|USD)|\$\s*200",text,re.I): return False
    if sku=="gpt-pro-20x" and re.search(r"(?<![0-9])5\s*[x×]|100\s*(?:刀|美元|USD)|\$\s*100",text,re.I): return False
    if sku=="gemini-pro" and re.search(r"(?<![0-9])2\s*TB|ultra",text,re.I): return False
    if sku=="gemini-ultra-5x" and re.search(r"20\s*[x×]",text,re.I): return False
    if sku=="gemini-ultra-20x" and re.search(r"(?<![0-9])5\s*[x×]",text,re.I): return False
    if sku=="github-copilot-pro" and re.search(r"pro\s*\+|pro\s*plus|business|enterprise|standalone|max|100\s*(?:刀|美元)|39\s*(?:刀|美元)",text,re.I): return False
    return True

def timestamp(text, at, site):
    m=FULLSTAMP.search(text)
    try:
        if m:
            t=datetime(*map(int,m.groups()),tzinfo=CN)
        elif site=="hmd.ngo" and (m:=HMDSTAMP.search(text)):
            t=datetime(at.year,*map(int,m.groups()),tzinfo=CN)
            if t>at+timedelta(minutes=2) and at.month==1 and t.month==12:
                t=t.replace(year=at.year-1)
        else: return None
        return t if timedelta(0)<=at-t<=timedelta(hours=24) else None
    except ValueError: return None

def summary(lines,site,at):
    text="\n".join(lines)
    t=timestamp(text,at,site)
    result={}
    patterns={
        "category_low":r"有货(?:的)?最低(?:价)?\s*"+MONEY,
        "topup_low":r"代充最低(?:价)?\s*"+MONEY,
        "warranty_28d_floor":r"(?:质保\s*[≥>=]\s*28\s*天[^\n，。；]{0,12}最低(?:价)?|质保\s*28\s*天以上(?:的)?最低(?:价)?)\s*"+MONEY,
        "explicit_high":r"(?:最高价|最高挂牌价)\s*"+MONEY
    }
    for k,pat in patterns.items():
        vals={number(x) for x in re.findall(pat,text)}
        if len(vals)==1 and min(vals)>0: result[k]=next(iter(vals))
    return result,t

def monthly(text):
    return bool(MONTH.search(WARRANTY_DURATION.sub("",text)))

def fresh_row(text,required=False):
    ages=[int(n)*{"秒":1,"分钟":60,"小时":3600,"天":86400}[unit] for n,unit in ROW_AGE.findall(text)]
    if ages:return max(ages)<86400
    return not required or bool(re.search(r"刚刚|片刻前",text))

def strict_prices(rows,sku,require_row_time=False):
    # Qualifying observations only; retain no merchant names or raw rows.
    amounts=[]
    for row in rows:
        t=" ".join(row.split())
        if len(t)>900 or REJECT.search(t) or not scoped(sku,t) or not monthly(t) or not fresh_row(t,require_row_time): continue
        # All comparable monthly prices must demonstrate full subscription warranty.
        # Require a separately stated monthly term and affirmative >=28-day/full-month warranty.
        if sku in STRICT_WARRANTY_SKUS and (WARRANTY_EXCLUSIONS.search(t) or not FULL_WARRANTY.search(t) or not monthly(FULL_WARRANTY.sub("",t))): continue
        if not re.search(r"有货|在售",t) or not re.search(r"代充|直充|充值",t): continue
        vals={number(x) for x in re.findall(MONEY,t)}
        if len(vals)==1 and next(iter(vals))>0: amounts.append(next(iter(vals)))
    return amounts

def strict_row(rows,sku,price):
    return price in strict_prices(rows,sku)

def published_counts(lines,site):
    # These are counts published by a source, not observations independently collected here.
    text="\n".join(lines); found={}
    patterns={"published_quote_count":r"([\d,]+)\s*条报价","published_in_stock_shop_count":r"([\d,]+)\s*家在售"}
    for name,pattern in patterns.items():
        vals={int(n.replace(",","")) for n in re.findall(pattern,text)}
        if len(vals)==1:found[name]=next(iter(vals))
    return found

def verified_stamp(raw,at):
    try:
        stamp=raw if isinstance(raw,datetime) else datetime.fromisoformat(raw.replace("Z","+00:00"))
        if stamp.tzinfo is None or not timedelta(0)<=at-stamp<=timedelta(hours=24): return None
        return stamp
    except (AttributeError,TypeError,ValueError):
        return None

def previous_stamp(raw):
    try:
        stamp=datetime.fromisoformat(raw.replace("Z","+00:00"))
        return stamp if stamp.tzinfo is not None else None
    except (AttributeError,TypeError,ValueError):
        return None

def apply_low(node,price,stamp,at,site,sku=None):
    stamp=verified_stamp(stamp,at)
    if not stamp or not isinstance(price,(int,float)) or isinstance(price,bool) or price<=0:return False
    if isinstance(node.get("high"),(int,float)) and node.get("high_comparable") is not False and price>node["high"]:return False
    old=previous_stamp(node.get("source_at"))
    if old and (stamp<old or (stamp==old and node.get("comparable") is True)):return False
    node.update(low=price,comparable=True,source_at=iso(stamp),checked_at=iso(at),
                source_time_kind="分类网页更新时间，非商户逐笔读取" if site=="aiprice.club" else "源页挂牌读取时刻",
                scope=f"{NAMES[site]}公开分类低价与可见同价在售普通月付代充条目一致；非真实成交价/全站最高")
    if sku in STRICT_WARRANTY_SKUS:
        node["warranty_scope"]=WARRANTY_SCOPE
        node["scope"]+="；已见明确同档月付及不少于28天或全月订阅质保"
        node.pop("low_comparison_exclusion",None)
    return True

def apply_high(node,entry,at,site):
    value=entry.get("verified_explicit_high")
    stamp=verified_stamp(entry.get("source_at"),at)
    if not stamp or not isinstance(value,(int,float)) or isinstance(value,bool) or value<=0:return False
    old=previous_stamp(node.get("high_source_at"))
    if old and (stamp<old or (stamp==old and node.get("high_comparable") is True)): return False
    if node.get("comparable") is True and isinstance(node.get("low"),(int,float)) and value<node["low"]:return False
    node.update(high=value,high_comparable=True,high_source_at=iso(stamp),high_checked_at=iso(at),high_note=f"{NAMES[site]}公开同档有货月付代充最高价摘要，与可见同价行相符；非成交价")
    if entry.get("sku") in STRICT_WARRANTY_SKUS:
        node["high_warranty_scope"]=WARRANTY_SCOPE
        node["high_note"]+="；已见明确同档月付和不少于28天或全月订阅质保"
        node.pop("high_comparison_exclusion",None)
    return True

def robots(ctx,url,site):
    if source_hold(site): return False
    try:
        r=ctx.request.get("https://"+site+"/robots.txt",timeout=8000,max_redirects=0)
        if r.status in (404,410): time.sleep(2); return True
        if r.status!=200: return False
        body=r.text()
        if len(body)>500000 or "<html" in body.lower(): return False
        rp=RobotFileParser();rp.parse(body.splitlines())
        agent=UA.split("/")[0]
        if not rp.can_fetch(agent,url): return False
        delay=rp.crawl_delay(agent) or rp.crawl_delay("*") or 0
        rate=rp.request_rate(agent) or rp.request_rate("*")
        if rate and rate.requests: delay=max(delay,rate.seconds/rate.requests)
        if delay>20: return False
        time.sleep(max(2,delay)); return True
    except Exception: return False

# Filter only the already rendered public page. No pagination, source API, or hidden data.
# At most 30 ordinary rows and 8 exact-summary-price rows are returned per observation.
CANDIDATE_ROWS_JS = r"""(ts,opts)=>{const out=[];const visible=e=>!!e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden';
for(const t of ts){const hdr=[...(t.querySelector('thead tr')||t.querySelector('tr'))?.querySelectorAll('th')||[]].map(x=>x.innerText.trim());const pi=hdr.findIndex(x=>/商品名|原始商品|^商品$|^产品$/.test(x)),pr=hdr.findIndex(x=>/价格|报价/.test(x)),si=hdr.findIndex(x=>/状态|库存/.test(x)),ti=hdr.findIndex(x=>/更新时间|报价时间|读取时间/.test(x)),wi=hdr.findIndex(x=>/质保|保修|售后|保障/.test(x));
for(const tr of t.querySelectorAll('tr')){
if(!visible(tr))continue;const cells=[...tr.querySelectorAll('td')];if(!cells.length)continue;
if(pi>=0&&pr>=0&&cells.length===hdr.length){
const price=(cells[pr]?.innerText||'').trim();
if(opts.targets.length){const m=price.match(/^[¥￥]\s*(\d{1,6}(?:,\d{3})*(?:\.\d{1,2})?)$/);if(!m||!opts.targets.includes(Number(m[1].replace(/,/g,''))))continue;}
out.push([cells[pi]?.innerText,price,si>=0?cells[si]?.innerText:'',ti>=0?cells[ti]?.innerText:'',wi>=0?'质保 '+(cells[wi]?.innerText||''):''].join(' '));
}else if(!opts.targets.length){out.push(tr.innerText||'');}
if(out.length>=opts.limit)return out;
}}
return out;}"""

def candidate_rows(page,targets=()):
    return page.locator("table").evaluate_all(CANDIDATE_ROWS_JS,
        {"targets":list(targets),"limit":8 if targets else 30})

def descending_sample(page,sku):
    # Use an existing, visible high-to-low sort if present. Its first-page sample is not a true global maximum.
    try:
        selects=page.locator("select").evaluate_all("""es=>es.map((e,i)=>({i,visible:!!e.getClientRects().length,options:[...e.options].map(o=>({label:o.textContent.trim(),value:o.value}))}))""")
        for select in selects:
            if not select["visible"]:continue
            for option in select["options"]:
                if re.search(r"价格从高到低|价格降序|高价优先|价格由高到低",option["label"]):
                    el=page.locator("select").nth(select["i"])
                    el.select_option(value=option["value"])
                    if el.input_value()!=option["value"]:return []
                    page.locator("table tr").first.wait_for(state="visible",timeout=6000)
                    return strict_prices(candidate_rows(page),sku)
    except Exception:pass
    return []

def examine(browser,site,url,sku,at,noncommercial):
    out={"site":site,"attribution":NAMES[site],"sku":sku,"url":url,"checked_at":iso(at),"status":"unverified"}
    if source_hold(site): return dict(out,status="operator_hold",hold_reason=source_hold(site)),None
    if not valid(url,site): return dict(out,status="missing_or_invalid_link"),None
    ctx=browser.new_context(user_agent=UA,locale="zh-CN",service_workers="block")
    try:
        if not robots(ctx,url,site): return dict(out,status="robots_or_access_unavailable"),None
        ctx.set_default_timeout(10000);p=ctx.new_page()
        def guard(route):
            r=route.request
            if r.resource_type=="document" and (r.url!=url or not valid(r.url,site)): return route.abort()
            if r.resource_type in ("image","media","font"): return route.abort()
            return route.continue_()
        p.route("**/*",guard)
        resp=p.goto(url,wait_until="domcontentloaded",timeout=18000)
        if not resp or resp.status!=200 or p.url!=url: return dict(out,status="http_or_redirect",http=resp.status if resp else None),None
        h=p.locator("h1").first
        title=p.title()+(" "+h.inner_text(timeout=3000) if h.count() else "")
        if re.search(r"captcha|just a moment|人机验证|访问受限|安全验证|稍候|页面不存在|404 not found",title,re.I): return dict(out,status="challenge_or_error"),None
        if not scoped(sku,title) and not (sku=="github-copilot-pro" and site=="aiprice.club" and re.search(r"copilot",title,re.I)): return dict(out,status="sku_unconfirmed"),None
        if site=="priceai.cc" or (site=="hmd.ngo" and not noncommercial): return dict(out,status="link_verified_only"),None
        try:p.get_by_text(re.compile(r"最低|地板价|最高价")).first.wait_for(state="visible",timeout=7000)
        except Exception:return dict(out,status="link_verified_no_summary"),None
        # Only compact visible summary elements, excluding tables. No storing raw page rows or contacts.
        lines=p.locator("main p,main li,main dt,main dd,main div,main h2,main h3,article p,[class*=summary]").evaluate_all("""es=>es.filter(e=>e.getClientRects().length&&!e.closest('table')).map(e=>(e.innerText||'').trim()).filter(s=>s.length<=360&&/最低|地板价|最高价|北京时间|读取/.test(s)).slice(0,70)""")
        results,stamp=summary(lines,site,at)
        out.update(status="summary_observed" if results else "link_verified_no_summary",summary=results,source_at=iso(stamp) if stamp else None)
        floor=results.get("topup_low") if site=="aiprice.club" else results.get("category_low")
        if sku in ULTRA_WARRANTY_FLOOR_SKUS and site=="aiprice.club":floor=results.get("warranty_28d_floor")
        out["source_published_counts"]=published_counts(lines,site)
        # A bounded initial-page sample; no paging through, merchant IDs, or raw row retention.
        rows=candidate_rows(p)
        # If the same exact summary price is lower down the visible table, do not
        # miss it merely because the first 30 rows are sponsored or grouped.
        # Target at most the published floor/high on the current rendered page.
        targets=tuple(sorted({v for v in (floor,results.get("explicit_high")) if stamp and isinstance(v,(int,float)) and v>0}))
        exact=candidate_rows(p,targets) if targets else []
        combined=rows+list(dict.fromkeys(x for x in exact if x not in rows))
        amounts=strict_prices(combined,sku,require_row_time=(site=="aiprice.club"))
        out["visible_rows_reviewed"]=len(combined)
        out["exact_summary_rows_reviewed"]=len(exact)
        out["matching_monthly_observations"]=len(amounts)
        if sku in STRICT_WARRANTY_SKUS:out["required_warranty_scope"]=WARRANTY_SCOPE
        if amounts:
            out["observed_sample_low"]=min(amounts)
            out["observed_sample_high"]=max(amounts)
            out["observed_sample_scope"]="Only the bounded visible qualifying rows; not the source-wide extrema or unique merchants"
        descending=[]
        if site=="hmd.ngo":
            descending=descending_sample(p,sku)
            if descending:out["descending_visible_sample_high"]=max(descending);out["descending_sample_observations"]=len(descending)
        # A higher visible sample is not a true maximum. Accept only an explicit comparable published extreme.
        hi=results.get("explicit_high")
        if hi is not None and stamp and hi in amounts+descending and any(scoped(sku,line) and monthly(line) and re.search(r"有货|在售",line) and re.search(r"代充|直充|充值",line) and re.search(r"最高(?:挂牌)?价",line) and not REJECT.search(line) for line in lines):
            out["verified_explicit_high"]=hi
        if floor is not None and stamp and floor in amounts:
            out["verified_low"]=floor
            return out,(floor,stamp)
        return out,None
    except Exception as exc:return dict(out,status="request_or_render_failed",error_type=type(exc).__name__),None
    finally:ctx.close()

def comparable_value(v, field):
    flag="comparable" if field=="low" else "high_comparable"
    warranty="warranty_scope" if field=="low" else "high_warranty_scope"
    return v.get(flag) is True and v.get(warranty)==WARRANTY_SCOPE and isinstance(v.get(field),(int,float)) and not isinstance(v.get(field),bool) and v[field]>0

def coverage_paths(db):
    paths={}
    totals={"price_parser":0,"navigation_only":0,"missing_mapping":0}
    products=set()
    for sku,row in db["rows"].items():
        paths[sku]={}
        for site in HOSTS:
            v=row.get("sites",{}).get(site) or {}
            if not valid(v.get("url") or "",site):
                mode,reason="missing_mapping","无可验证的直接来源映射"
            elif site=="priceai.cc":
                mode,reason="navigation_only","仅有限入口核验；不建立未授权商家价格源"
            elif sku not in TIERS:
                mode,reason="navigation_only","分类缺同一产品规格及期限；仅核入口"
            else:
                mode,reason="price_parser","可按同档公开月付报价核查；实际低高仍需证据"
                products.add(sku)
            totals[mode]+=1
            paths[sku][site]={"mode":mode,"reason":reason,
                "low_verified":comparable_value(v,"low"),
                "high_verified":comparable_value(v,"high")}
    return {"positions":sum(totals.values()),**totals,"price_parser_products":len(products),"by_product":paths}

def stats(db):
    rows=list(db["rows"].values());db["audit"]={**db.get("audit",{}),
        "audited_products":len(rows),
        "verification_paths":coverage_paths(db),
        "valid_merchant_low_products":sum(any(comparable_value(v,"low") for v in r["sites"].values()) for r in rows),
        "merchant_high_observed_products":sum(any(comparable_value(v,"high") for v in r["sites"].values()) for r in rows),
        "official_low_high_us_products":sum(all(isinstance((r.get("official") or {}).get(k),(int,float)) for k in ("low","high","us")) for r in rows),
        "all_three_sources_complete":sum(len(r["sites"])==3 and all(comparable_value(v,"low") and comparable_value(v,"high") for v in r["sites"].values()) for r in rows),
        "official_us_reference_products":sum(isinstance((r.get("official_reference") or {}).get("us_cny"),(int,float)) for r in rows),
        "by_source":{site:{"linked":sum(bool((r.get("sites",{}).get(site) or {}).get("url")) for r in rows),
                           "comparable_low":sum(comparable_value(v,"low") for r in rows for v in [r.get("sites",{}).get(site) or {}]),
                           "comparable_high":sum(comparable_value(v,"high") for r in rows for v in [r.get("sites",{}).get(site) or {}])} for site in HOSTS}
    }

def self_test():
    at=datetime(2026,12,24,11,tzinfo=CN)
    results,t=summary(["截至 2026年12月24日 10:40（北京时间）","按交付方式：成品号最低 ¥30，代充最低 ¥580，质保 28 天以上的最低 ¥600。"],"aiprice.club",at)
    assert results["topup_low"]==580 and results["warranty_28d_floor"]==600 and t.hour==10
    assert strict_row(["有货 ChatGPT Pro 100刀 直充月卡 订阅质保30天 ¥580"],"gpt-pro-5x",580)
    for sku, title in (("gpt-plus-recharge","ChatGPT Plus"),("grok-plus","Grok Plus"),("claude-pro","Claude Pro"),("gpt-pro-20x","ChatGPT Pro 200刀")):
        assert not strict_row([f"有货 {title} 直充月卡 ¥104"],sku,104)
        assert not strict_row([f"有货 {title} 直充月卡 质保7天 ¥104"],sku,104)
        assert strict_row([f"有货 {title} 直充月卡 订阅质保30天 ¥104"],sku,104)
        assert not strict_row([f"有货 {title} 直充月卡 订阅质保30天 33%优惠 ¥104"],sku,104)
    assert not comparable_value({"low":48,"comparable":True},"low")
    assert comparable_value({"low":50,"comparable":True,"warranty_scope":WARRANTY_SCOPE},"low")
    for row in ("有货 ChatGPT Pro 200刀 直充月卡 ¥580","有货 ChatGPT Pro 100刀 首月 直充月卡 ¥580","缺货 ChatGPT Pro 100刀 直充月卡 ¥580","有货 ChatGPT Pro 100刀 代充 年付 ¥580","有货 ChatGPT Pro 100刀 代充月卡 ¥580起","有货 ChatGPT Pro 100刀 代充月卡 ¥580 仅保到账"):
        assert not strict_row([row],"gpt-pro-5x",580),row
    res,stamp=summary(["有货的最低价 ¥998 12月24日 09:15 读取"],"hmd.ngo",at);assert res["category_low"]==998 and stamp.hour==9
    assert not valid("https://hmd.ngo.example/p/x","hmd.ngo") and valid("https://hmd.ngo/p/x","hmd.ngo")
    n={"low":500,"high":None,"source_at":"2026-12-24T09:00:00+08:00","comparable":False}
    assert apply_low(n,580,t,at,"aiprice.club") and n["low"]==580 and n["comparable"]
    assert not apply_low(n,580,t,at,"aiprice.club")
    later=t+timedelta(minutes=5)
    assert apply_low(n,580,later,at,"aiprice.club") and n["source_at"]==iso(later)
    assert not apply_low(n,590,t,at,"aiprice.club")
    first={"low":None,"high":None}
    assert apply_low(first,99,t,at,"aiprice.club") and first["low"]==99
    assert not apply_low(first,100,at+timedelta(minutes=1),at,"aiprice.club")
    assert not apply_low(first,100,at-timedelta(days=2),at,"aiprice.club")
    assert not strict_row(["有货 GitHub Copilot Pro 直充月卡 ¥75"],"github-copilot-pro",75)
    assert strict_row(["有货 GitHub Copilot Pro 直充月卡 质保30天 ¥75"],"github-copilot-pro",75)
    assert not strict_row(["有货 GitHub Copilot Pro+ 直充月卡 ¥75"],"github-copilot-pro",75)
    assert not strict_row(["有货 GitHub Copilot Pro 代充 ¥75"],"github-copilot-pro",75)
    assert not strict_row(["有货 GitHub Copilot Pro 代充 质保一个月 ¥75"],"github-copilot-pro",75)
    assert strict_row(["有货 GitHub Copilot Pro 代充 月度订阅 质保30天 ¥75"],"github-copilot-pro",75)
    assert not strict_row(["有货 ChatGPT Pro 100刀 / 200刀 代充月卡 ¥580"],"gpt-pro-5x",580)
    assert not strict_row(["有货 Gemini Pro 2TB 代充月卡 ¥80"],"gemini-pro",80)
    assert strict_row(["有货 Gemini Pro 5TB 代充月卡 质保30天 ¥145"],"gemini-pro",145)
    assert strict_prices(["有货 GitHub Copilot Pro 代充 月度订阅 质保30天 ¥75 5分钟前"],"github-copilot-pro",True)==[75]
    assert strict_prices(["有货 GitHub Copilot Pro 代充 月度订阅 ¥75 1天前"],"github-copilot-pro",True)==[]
    assert strict_prices(["有货 GitHub Copilot Pro 代充 月度订阅 ¥75"],"github-copilot-pro",True)==[]
    assert not strict_row(["有货 Gemini Ultra 5x 代充月卡 ¥500"],"gemini-ultra-5x",500)
    assert not strict_row(["有货 Gemini Ultra 5x 代充月卡 ¥480 仅保到账"],"gemini-ultra-5x",480)
    assert not strict_row(["有货 Gemini Ultra 5x 代充 质保30天 ¥500"],"gemini-ultra-5x",500)
    assert not strict_row(["有货 Gemini Ultra 20x 代充月卡 质保7天 ¥1049"],"gemini-ultra-20x",1049)
    assert strict_row(["有货 Gemini Ultra 5x 代充月卡 订阅质保30天 ¥630"],"gemini-ultra-5x",630)
    assert strict_row(["有货 Gemini Ultra 20x 代充月卡 全程质保 ¥1300"],"gemini-ultra-20x",1300)
    assert not strict_row(["有货 Gemini Ultra 5x 代充月卡 全程质保 仅保到账 ¥500"],"gemini-ultra-5x",500)
    w={"low":None,"high":None}
    assert apply_low(w,630,t,at,"aiprice.club","gemini-ultra-5x") and w["warranty_scope"]==WARRANTY_SCOPE
    paths=coverage_paths({"rows":{"gemini-ultra-5x":{"sites":{"priceai.cc":{"url":"https://priceai.cc/p/x"},"aiprice.club":{"url":"https://aiprice.club/p/x"}}}}})
    assert paths["positions"]==3 and paths["price_parser"]==1 and paths["navigation_only"]==1 and paths["missing_mapping"]==1
    first_high={"high":None}
    assert apply_high(first_high,{"verified_explicit_high":100,"source_at":iso(t)},at,"hmd.ngo")
    assert apply_high(first_high,{"verified_explicit_high":100,"source_at":iso(later)},at,"hmd.ngo")
    assert not apply_high(first_high,{"verified_explicit_high":100,"source_at":iso(t)},at,"hmd.ngo")

    assert not apply_low({"low":500,"high":900,"source_at":"2026-12-24T09:00:00+08:00"},950,t,at,"aiprice.club")
    assert not apply_high({"high":None},{"descending_visible_sample_high":999,"source_at":iso(t)},at,"hmd.ngo")
    assert apply_high({"high":None},{"verified_explicit_high":999,"source_at":iso(t)},at,"hmd.ngo")
    assert strict_prices(["有货 ChatGPT Pro 100刀 直充月卡 质保30天 ¥580","缺货 ChatGPT Pro 100刀 直充月卡 质保30天 ¥500"],"gpt-pro-5x")==[580]
    assert published_counts(["1315 条报价"],"aiprice.club")=={"published_quote_count":1315}
    assert daily_limit("hmd.ngo",11)==1 and daily_limit("aiprice.club",11)==11 and daily_limit("priceai.cc",11)==11
    previous_event=os.environ.get("GITHUB_EVENT_NAME")
    try:
        os.environ["GITHUB_EVENT_NAME"]="push"
        assert source_hold("hmd.ngo")=="hmd_skipped_on_code_push"
        os.environ["GITHUB_EVENT_NAME"]="schedule"
        if "hmd.ngo" not in SOURCE_HOLDS: assert source_hold("hmd.ngo") is None
    finally:
        if previous_event is None:os.environ.pop("GITHUB_EVENT_NAME",None)
        else:os.environ["GITHUB_EVENT_NAME"]=previous_event
    previous=SOURCE_HOLDS.copy()
    try:
        SOURCE_HOLDS["hmd.ngo"]="test_hold"
        # None context/browser would immediately fail if a network entry point were reached.
        assert not robots(None,"https://hmd.ngo/p/chatgpt-plus","hmd.ngo")
        held,ev=examine(None,"hmd.ngo","https://hmd.ngo/p/chatgpt-plus","gpt-plus-recharge",at,True)
        assert held["status"]=="operator_hold" and held["hold_reason"]=="test_hold" and ev is None
    finally:
        SOURCE_HOLDS.clear();SOURCE_HOLDS.update(previous)
    print("PASS: price, sample-count, and pre-request operator-hold fixtures")


def browser_fixture_test():
    """Real Chromium on isolated HTML; never opens a public source."""
    from playwright.sync_api import sync_playwright
    header="<table><thead><tr><th>状态</th><th>渠道</th><th>原始商品名</th><th>价格</th><th>更新时间</th></tr></thead><tbody>"
    def row(name,price,age="5分钟前",style=""):
        return f'<tr style="{style}"><td>有货</td><td>test shop</td><td>{name}</td><td>{price}</td><td>{age}</td></tr>'
    body="".join(row("其他档位","¥999") for _ in range(35))
    body+=row("GitHub Copilot Pro 代充月卡 质保30天","¥75")+row("GitHub Copilot Pro 代充月卡 质保30天","¥75","1天前")
    body+=row("GitHub Copilot Pro 代充月卡 质保30天","¥75起")+row("GitHub Copilot Pro 代充月卡 质保30天","¥75",style="display:none")
    body+=row("GitHub Copilot Pro 代充 质保一个月","¥75")
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_EXECUTABLE") or None)
        try:
            page=browser.new_page()
            page.set_content(header+body+"</tbody></table>")
            initial=candidate_rows(page)
            exact=candidate_rows(page,(75,))
            assert len(initial)==30 and strict_prices(initial,"github-copilot-pro",True)==[]
            assert len(exact)==3,exact
            assert strict_prices(exact,"github-copilot-pro",True)==[75],exact
            assert not any("test shop" in text for text in exact)
            page.set_content('<table><thead><tr><th>状态</th><th>商品名</th><th>价格</th><th>更新时间</th><th>质保</th></tr></thead><tbody><tr><td>有货</td><td>Gemini Ultra 5x 代充月卡</td><td>¥500</td><td>5分钟前</td><td>仅保到账</td></tr><tr><td>有货</td><td>Gemini Ultra 5x 代充月卡</td><td>¥630</td><td>5分钟前</td><td>订阅质保30天</td></tr></tbody></table>')
            assert strict_prices(candidate_rows(page),"gemini-ultra-5x",True)==[630]
        finally:browser.close()
    print("PASS real rendered fixture: qualifying row beyond first 30; hidden, grouped, old and warranty-only rows rejected")

def main():
    ap=argparse.ArgumentParser();ap.add_argument("--apply",action="store_true");ap.add_argument("--noncommercial",action="store_true");ap.add_argument("--self-test",action="store_true");ap.add_argument("--fixture-test",action="store_true");ap.add_argument("--per-site",type=int,choices=range(1,12),default=11);args=ap.parse_args()
    if args.self_test:self_test();return 0
    if args.fixture_test:browser_fixture_test();return 0
    from playwright.sync_api import sync_playwright
    db=json.loads(DB.read_text(encoding="utf-8"));rows=db["rows"];at=datetime.now(CN)
    report={"checked_at":iso(at),"selection":"ordinary exact subscription categories (where available); PriceAI link only; no source API or merchant catalog","mode":"apply" if args.apply else "dry_run","sources":[],"coverage":{}}
    changed=[]
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_EXECUTABLE") or None)
        try:
            for i,site in enumerate(HOSTS):
                if source_hold(site):
                    report["coverage"][site]={"all_slots":len(rows),"attempted":0,"link_reachable":0,"price_low_verified":0,"price_high_verified":0,"not_verified":len(rows),"status":"operator_hold","hold_reason":source_hold(site)}
                    continue
                ids=[k for k in TIERS if k in rows and valid((rows[k].get("sites",{}).get(site) or {}).get("url") or "",site)]
                if not ids:continue
                n=daily_limit(site,args.per_site)
                start=(at.date().toordinal()*n+i)%len(ids);seq=ids[start:]+ids[:start];seen=set();outcomes=[]
                if site=="aiprice.club" and "github-copilot-pro" in seq and not rows["github-copilot-pro"]["sites"][site].get("comparable"):
                    seq.remove("github-copilot-pro");seq.insert(0,"github-copilot-pro")
                for k in seq:
                    node=rows[k]["sites"][site];url=node["url"]
                    if url in seen:continue
                    seen.add(url);entry,ev=examine(browser,site,url,k,at,args.noncommercial);outcomes.append(entry["status"]);report["sources"].append(entry)
                    low_changed=bool(args.apply and ev and apply_low(node,*ev,at,site,k))
                    high_changed=bool(args.apply and apply_high(node,entry,at,site))
                    if low_changed or high_changed:changed.append([k,site])
                    if len(seen)>=n or entry.get("http") in (403,429) or entry["status"] in ("robots_or_access_unavailable","challenge_or_error","request_or_render_failed"):break
                reachable=sum(x in ("summary_observed","link_verified_only","link_verified_no_summary") for x in outcomes)
                matching=[x for x in report["sources"] if x["site"]==site]
                report["coverage"][site]={"all_slots":len(rows),"attempted":len(outcomes),"link_reachable":reachable,"price_low_verified":sum("verified_low" in x for x in matching),"price_high_verified":sum("verified_explicit_high" in x for x in matching),"not_verified":len(rows)-sum("verified_low" in x or "verified_explicit_high" in x for x in matching)}
        finally:browser.close()
    report["changed"]=changed;report["sample_totals"]={site:{"visible_rows_reviewed":sum(x.get("visible_rows_reviewed",0) for x in report["sources"] if x["site"]==site),"matching_monthly_observations":sum(x.get("matching_monthly_observations",0) for x in report["sources"] if x["site"]==site)} for site in HOSTS};OUT.parent.mkdir(parents=True,exist_ok=True);OUT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    if changed:
        db["checked_at"]=iso(at);stats(db);record_history(db);p=DB.with_suffix(".tmp");p.write_text(json.dumps(db,ensure_ascii=False,indent=2)+"\n",encoding="utf-8");p.replace(DB)
    print(json.dumps({"coverage":report["coverage"],"sample_totals":report["sample_totals"]},ensure_ascii=False))
    return 0 if any(e["status"] in ("summary_observed","link_verified_only","link_verified_no_summary") for e in report["sources"]) else 2

if __name__=="__main__":sys.exit(main())
