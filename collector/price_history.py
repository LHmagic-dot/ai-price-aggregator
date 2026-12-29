"""Derive historical observations only from timestamped, verified published records."""
from datetime import datetime,timedelta,timezone
import math
CN=timezone(timedelta(hours=8))
SITES=("priceai.cc","aiprice.club","hmd.ngo")
FIELDS=("official_low","official_us","official_high","merchant_low","merchant_high")

def time(raw):
    if not isinstance(raw,str):return None
    try:
        dt=datetime.fromisoformat(raw.replace("Z","+00:00"))
        if dt.tzinfo is None:
            if len(raw)!=10:return None
            dt=dt.replace(tzinfo=CN)
        return dt
    except ValueError:return None

def number(v):return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and v>0

def point(v,at,source,url,scope,price_at=None,fx_date=None):
    stamp=time(at)
    if not number(v) or not stamp or not isinstance(url,str) or not url.startswith("https://"):return None
    return {"at":stamp.isoformat(timespec="seconds"),"value":v,"source":source,"url":url,
            "scope":scope or "", "price_at":price_at,"fx_date":fx_date}

def anchors(row,valid_high_sources=None,sku=None):
    result={};o=row.get("official") or {};ref=row.get("official_reference") or {}
    # The currency conversion date is not the date on which the original price was collected.
    for field in ("low","us","high"):
        fx=o.get(field+"_fx_date") or o.get("fx_date")
        p=point(o.get(field),fx,o.get(field+"_region","美国"),o.get("url"),o.get("scope"),o.get("price_date"),fx)
        if p:result["official_"+field]=p
    if "official_us" not in result:
        p=point(ref.get("us_cny"),ref.get("fx_date"),"美国官方",ref.get("url"),ref.get("scope"),ref.get("checked_at"),ref.get("fx_date"))
        if p:result["official_us"]=p
    for field,flag,stamp in (("low","comparable","source_at"),("high","high_comparable","high_source_at")):
        pts=[]
        for site in SITES:
            v=row.get("sites",{}).get(site) or {}
            if v.get(flag) is not True:continue
            if sku in {"gpt-plus-recharge","gpt-pro-5x","gpt-pro-20x","claude-pro","claude-max-5x","gemini-pro","gemini-ultra-5x","gemini-ultra-20x","grok-plus","grok-premium","grok-super","github-copilot-pro"} and v.get("warranty_scope" if field=="low" else "high_warranty_scope")!="subscription_28d_plus":continue
            if field=="high" and valid_high_sources is not None and site not in valid_high_sources:continue
            p=point(v.get(field),v.get(stamp),site,v.get("url"),v.get("high_note" if field=="high" else "scope") or v.get("scope"),v.get(stamp))
            if p:pts.append(p)
        if pts:
            result["merchant_"+field]=(min if field=="low" else max)(pts,key=lambda x:x["value"])
    return result

def retracted(db,sku,key,p):
    """A retraction identifies one observation, never every past quote from a source."""
    return any(x.get("sku")==sku and x.get("series")==key
               and all(x.get(v)==p.get(v) for v in ("at","source","value"))
               for x in db.get("history_retractions",[]) if isinstance(x,dict))

def record_history(db,snapshot=None,filter_retracted=False):
    """Retain only evidence times; no forward-fill or fabricated daily samples."""
    data=snapshot or db;cut=time(db.get("checked_at")) or datetime.now(CN)
    cutoff=cut-timedelta(days=30);hist=db.setdefault("price_history",{})
    for sku,row in data.get("rows",{}).items():
        if sku not in db.get("rows",{}):continue
        valid_high_sources=None
        if filter_retracted:
            valid_high_sources={site for site,v in db["rows"][sku].get("sites",{}).items() if v.get("high_comparable") is True}
        for key,p in anchors(row,valid_high_sources,sku).items():
            # Retraction: HMD Premium 301 was relayed, not an independent HMD observation.
            if sku=="grok-premium" and key=="merchant_high" and p["source"]=="hmd.ngo" and p["value"]==301:continue
            if retracted(db,sku,key,p):continue
            at=time(p["at"])
            if not cutoff<=at<=cut:continue
            bucket=hist.setdefault(sku,{}).setdefault(key,[])
            bucket[:]=[x for x in bucket if (x.get("at"),x.get("source"))!=(p["at"],p["source"])]
            bucket.append(p)
    for sku,series in list(hist.items()):
        for key,points in list(series.items()):
            valid=sorted([p for p in points if time(p.get("at")) and cutoff<=time(p["at"])<=cut and not retracted(db,sku,key,p)],key=lambda p:p["at"])
            # Bound payload: retain the actual minimum and maximum observation per Beijing day.
            # On flat days retain the latest observation, not a synthetic closing price.
            days={}
            for p in valid:days.setdefault(time(p["at"]).astimezone(CN).date(),[]).append(p)
            kept=[]
            for day,ps in days.items():
                lo=min(ps,key=lambda p:p["value"]);hi=max(ps,key=lambda p:p["value"])
                kept.extend([ps[-1]] if lo["value"]==hi["value"] else sorted([lo,hi],key=lambda p:p["at"]))
            if kept:series[key]=sorted(kept,key=lambda p:p["at"])[-62:]
            else:series.pop(key,None)
        if not series:hist.pop(sku,None)
    return db

def self_test():
    row={"sites":{"hmd.ngo":{"low":100,"comparable":True,"source_at":"2026-12-25T10:00:00+08:00","url":"https://hmd.ngo/p/plus","high_sample":200}}}
    db={"checked_at":"2026-12-26T12:00:00+08:00","rows":{"sku":row}}
    record_history(db);record_history(db)
    assert len(db["price_history"]["sku"]["merchant_low"])==1 and "merchant_high" not in db["price_history"]["sku"]
    row["sites"]["hmd.ngo"].update(low=101,source_at="2026-12-26T10:00:00+08:00")
    record_history(db)
    assert [p["value"] for p in db["price_history"]["sku"]["merchant_low"]]==[100,101]
    # Existing cached points and old seed snapshots must both honor exact retractions.
    import copy
    old=copy.deepcopy(db)
    p=copy.deepcopy(db["price_history"]["sku"]["merchant_low"][0])
    db["history_retractions"]=[dict(p,sku="sku",series="merchant_low",reason="not comparable")]
    old["rows"]["sku"]["sites"]["hmd.ngo"].update(low=p["value"],source_at=p["at"],comparable=True)
    row["sites"]["hmd.ngo"]["comparable"]=False
    record_history(db,snapshot=old)
    assert [p["value"] for p in db["price_history"]["sku"]["merchant_low"]]==[101]
    # A newer source failure does not erase the legitimate older observation.
    record_history(db)
    assert [p["value"] for p in db["price_history"]["sku"]["merchant_low"]]==[101]
    ultra={"sites":{"aiprice.club":{"low":500,"comparable":True,"source_at":"2026-12-25T10:00:00+08:00","url":"https://aiprice.club/p/ultra"}}}
    assert "merchant_low" not in anchors(ultra,sku="gemini-ultra-5x")
    assert "merchant_low" not in anchors(ultra,sku="grok-plus")
    assert "merchant_low" not in anchors(ultra,sku="gpt-plus-recharge")
    ultra["sites"]["aiprice.club"]["warranty_scope"]="subscription_28d_plus"
    assert anchors(ultra,sku="gemini-ultra-5x")["merchant_low"]["value"]==500
    print("PASS: timestamped history, deduplication, exact retractions, valid older evidence preserved")

if __name__=="__main__":self_test()
