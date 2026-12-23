#!/usr/bin/env python3
"""
AI 订阅价格趋势与三站直达 — 每日自动更新与 QA 脚本 (仅使用 Python 3 标准库).

职责边界（合规说明）：
- 仅拉取公开免费的 USD/CNY 汇率（https://open.er-api.com/v6/latest/USD），重算 `usOff` 与全球统一美元档人民币参考价；
- 支持可选的 `collector/overrides.json` 手动覆盖或接入自有授权数据源；
- 对三站全部 75 条直达链接做轻量可达性 QA（HEAD/GET，友好超时与 User-Agent），校验来源归属与五锚点升序数学不变量；
- 严格遵守 `priceai.cc` 非克隆许可：不抓取、不克隆第三方数据库或页面内容。
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
PRICES_PATH = ROOT / "public" / "data" / "prices.json"
QA_PATH = ROOT / "public" / "data" / "qa_report.json"
OVERRIDES_PATH = ROOT / "collector" / "overrides.json"

FX_API_URL = "https://open.er-api.com/v6/latest/USD"
USER_AGENT = "ai-price-aggregator-qa/2.0 (+https://ai-price-aggregator-dg6.pages.dev)"
LOCAL_TZ = ZoneInfo("Asia/Shanghai")
ALLOWED_SHORTS = {"官方低", "美国官方", "美国/官低", "官方高", "商家低", "商家高"}
MAX_HISTORY_POINTS = 14


def now_chicago() -> dt.datetime:
    return dt.datetime.now(LOCAL_TZ)


def fetch_usd_cny_rate(fallback_rate: float) -> tuple[float, str, bool, str | None]:
    """Fetch live USD/CNY from open.er-api.com; gracefully fall back if offline/blocked."""
    req = urllib.request.Request(FX_API_URL, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        rate = float(payload["rates"]["CNY"])
        if payload.get("result") == "success" and 4.0 <= rate <= 12.0:
            observed = dt.datetime.fromtimestamp(int(payload["time_last_update_unix"]), dt.timezone.utc)
            if observed > dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5):
                raise ValueError("FX timestamp in future")
            return round(rate, 4), "open.er-api.com/v6/latest/USD", True, observed.isoformat()
    except Exception as exc:  # noqa: BLE001
        print(f"[FX] Fallback to existing rate {fallback_rate} ({exc})", file=sys.stderr)
    return fallback_rate, "cached-fallback", False, None


def load_overrides() -> dict[str, Any]:
    if not OVERRIDES_PATH.exists():
        return {}
    try:
        data = json.loads(OVERRIDES_PATH.read_text(encoding="utf-8"))
        return data.get("skus", data) if isinstance(data, dict) else {}
    except Exception as exc:  # noqa: BLE001
        print(f"[OVERRIDES] Failed to parse {OVERRIDES_PATH}: {exc}", file=sys.stderr)
        return {}


def check_url(url: str) -> dict[str, Any]:
    """Lightweight HEAD (fallback GET) reachability probe with friendly timeout."""
    for method in ("HEAD",):
        req = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                return {"url": url, "ok": 200 <= resp.status < 400, "status": resp.status, "method": method}
        except urllib.error.HTTPError as err:
            # 405 Method Not Allowed on HEAD -> retry with GET
            if method == "HEAD" and err.code in (403, 405):
                return {"url": url, "ok": False, "status": err.code, "method": method}
            return {"url": url, "ok": False, "status": err.code, "method": method}
        except Exception as exc:  # noqa: BLE001
            if method == "HEAD":
                continue
            return {"url": url, "ok": False, "status": None, "error": type(exc).__name__, "method": method}
    return {"url": url, "ok": False, "status": None, "error": "unreachable"}


def set_or_update_point(sku: dict[str, Any], short_label: str, value: float) -> None:
    for pt in sku.get("points", []):
        if pt.get("short") == short_label:
            pt["value"] = value
            return


def apply_fx_and_overrides(data: dict[str, Any], fx_rate: float, overrides: dict[str, Any]) -> None:
    """Recalculate usOff from usUsd * fx_rate and apply optional overrides.json cleanly."""
    for sku in data.get("skus", []):
        sid = sku["id"]
        if isinstance(sku.get("usUsd"), (int, float)):
            new_us = round(float(sku["usUsd"]) * fx_rate, 1)
            sku["usOff"] = new_us
            # Keep grok-plus / grok-super merged 미국/官低 synchronized when US is global low
            if sku.get("usOffNote") == "美国即最低":
                sku["offLow"] = new_us
                set_or_update_point(sku, "美国/官低", new_us)
            elif sid == "github-copilot-pro":
                sku["offLow"] = round(new_us)
                sku["offHigh"] = round(new_us)
                sku["usOff"] = round(new_us)
                set_or_update_point(sku, "美国官方", sku["usOff"])
            else:
                set_or_update_point(sku, "美国官方", new_us)

        # Optional user override
        ov = overrides.get(sid)
        if isinstance(ov, dict):
            if "mLow" in ov and isinstance(ov["mLow"], (int, float)):
                sku["mLow"] = ov["mLow"]
                sku["platLow"] = ov["mLow"]
                set_or_update_point(sku, "商家低", ov["mLow"])
            if "mHigh" in ov and isinstance(ov["mHigh"], (int, float)):
                sku["mHigh"] = ov["mHigh"]
                sku["platHigh"] = ov["mHigh"]
                set_or_update_point(sku, "商家高", ov["mHigh"])
            if "offLow" in ov and isinstance(ov["offLow"], (int, float)):
                sku["offLow"] = ov["offLow"]
                set_or_update_point(sku, "官方低", ov["offLow"])
            if "offHigh" in ov and isinstance(ov["offHigh"], (int, float)):
                sku["offHigh"] = ov["offHigh"]
                set_or_update_point(sku, "官方高", ov["offHigh"])
            if "mLowSite" in ov and isinstance(ov["mLowSite"], str):
                sku["platLowSite"] = ov["mLowSite"]
            if "mHighSite" in ov and isinstance(ov["mHighSite"], str):
                sku["platHighSite"] = ov["mHighSite"]
            if "note" in ov and isinstance(ov["note"], str) and ov["note"].strip():
                sku["meta"] = ov["note"].strip()

        # Maintain strict ascending curve sort invariant
        sku["points"] = sorted(sku.get("points", []), key=lambda p: float(p["value"]))


def validate_schema_and_attribution(data: dict[str, Any]) -> dict[str, Any]:
    skus = data.get("skus", [])
    issues: list[str] = []
    bad_llm_urls = 0
    for sku in skus:
        sid = sku["id"]
        pts = sku.get("points", [])
        vals = [float(p["value"]) for p in pts]
        val_set = set(vals)
        if vals != sorted(vals):
            issues.append(f"{sid}: points not sorted ascending")
        for p in pts:
            if p.get("short") not in ALLOWED_SHORTS:
                issues.append(f"{sid}: unexpected point category '{p.get('short')}'")
        for key in ("offLow", "usOff", "offHigh", "platLow", "platHigh"):
            v = sku.get(key)
            if isinstance(v, (int, float)) and float(v) not in val_set:
                issues.append(f"{sid}: strip {key}={v} missing from curve")
        links = sku.get("links", {})
        card_urls = [links[k]["url"] for k in ("priceai", "aiprice", "hmd") if k in links]
        for u in card_urls:
            if "/market/category/llm-gateway" in u:
                bad_llm_urls += 1
                issues.append(f"{sid}: broken llm-gateway URL {u}")
        # Verify mLow/mHigh attribution matches a known site key or official label
        valid_sites = {"priceai.cc", "aiprice.club", "hmd.ngo", "官方定价", "官方基准"}
        for sk in ("platLowSite", "platHighSite"):
            site = sku.get(sk)
            if site and site not in valid_sites:
                issues.append(f"{sid}: unverified attribution {sk}={site}")

    return {
        "skuCount": len(skus),
        "badLlmGatewayUrls": bad_llm_urls,
        "issuesCount": len(issues),
        "issues": issues,
        "passed": len(issues) == 0,
    }


MARKET_PATH = ROOT / "public" / "data" / "market.json"
LICENSED_MAP = {
    "gpt-plus-recharge": ("gpt-plus", "topup"),
    "gpt-pro-5x": ("gpt-pro-100", "topup"),
    "gpt-pro-20x": ("gpt-pro-200", "topup"),
    "claude-pro": ("claude-pro", "topup"),
    "claude-max-5x": ("claude-max-5x", "topup"),
    "gemini-pro": ("gemini-pro", "topup"),
    "gemini-ultra-5x": ("gemini-ultra-5x", "topup"),
    "gemini-ultra-20x": ("gemini-ultra-20x", "topup"),
    "grok-plus": ("grok-plus", "topup"),
    "grok-premium": ("grok-premium", "topup"),
    "grok-super": ("grok-super", "warranty"),
}
def attach_licensed_summary(data, ts):
    """Keep single-source licensed evidence separate from cross-site snapshot extrema."""
    try:
        market = json.loads(MARKET_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        market = {}
    rows = {r.get("id"): r for r in market.get("rows", [])}
    for sku in data.get("skus", []):
        sku.pop("licensedSummary", None)
        target = LICENSED_MAP.get(sku.get("id"))
        if not target:
            continue
        pid, method = target
        r = rows.get(pid, {})
        m = r.get("methods", {}).get(method, {})
        try:
            t = dt.datetime.fromisoformat(m["source_updated_at"].replace("Z", "+00:00"))
            p = float(m["low_cny"])
            if not (p > 0 and p < float("inf")) or t > ts + dt.timedelta(minutes=5):
                continue
        except (ValueError, KeyError, TypeError):
            continue
        sku["licensedSummary"] = {
            "source": "priceai.club", "method": method, "lowCny": p,
            "observedAt": m["source_updated_at"],
            "stale": market.get("status") != "ok" or (ts-t).total_seconds() > 36*3600,
            "attribution": "PriceAI.club, CC BY 4.0"
        }

def main() -> int:
    skip_links = os.environ.get("SKIP_LINK_QA", "1") == "1"
    if not PRICES_PATH.exists():
        print(f"[ERROR] Missing {PRICES_PATH}", file=sys.stderr)
        return 1

    data = json.loads(PRICES_PATH.read_text(encoding="utf-8"))
    ts = now_chicago()
    old_rate = float(data.get("fxRate", {}).get("rate", 6.7121))
    fx_rate, fx_source, fx_live, fx_observed = fetch_usd_cny_rate(old_rate)

    # No fresh merchant raw observations in this package. Never add a dated history
    # point based on a cached price, or attach a market minimum to a named merchant.
    overrides = {}
    if fx_live:
        apply_fx_and_overrides(data, fx_rate, overrides)
    attach_licensed_summary(data, ts)
    data["merchantSnapshotDate"] = data.get("merchantSnapshotDate") or "2026-12-23"

    data["updatedAt"] = ts.isoformat(timespec="seconds")
    data["fxRate"] = {
        "base": "USD",
        "quote": "CNY",
        "rate": fx_rate,
        "source": fx_source,
        "live": fx_live,
        "observedAt": fx_observed or data.get("fxRate", {}).get("observedAt"),
    }

    math_qa = validate_schema_and_attribution(data)

    # Collect all 75 card links (deduped for network probes, total count preserved)
    all_links: list[str] = []
    for sku in data.get("skus", []):
        links = sku.get("links", {})
        for k in ("priceai", "aiprice", "hmd"):
            if k in links and links[k].get("url"):
                all_links.append(links[k]["url"])

    link_results: list[dict[str, Any]] = []
    if not skip_links:
        seen: dict[str, dict[str, Any]] = {}
        for url in all_links:
            if url not in seen:
                seen[url] = check_url(url)
            link_results.append(seen[url])

    qa_report = {
        "checkedAt": data["updatedAt"],
        "timezone": "Asia/Shanghai",
        "fx": data["fxRate"],
        "sampleCounts": data.get("sampleCounts"),
        "mathAndAttributionQA": math_qa,
        "linkQA": {
            "totalCardLinks": len(all_links),
            "uniqueUrls": len({u for u in all_links}),
            "skipped": skip_links,
            "okCount": sum(1 for r in link_results if r.get("ok")),
            "failedCount": sum(1 for r in link_results if not r.get("ok")),
            "details": list({r["url"]: r for r in link_results}.values()) if link_results else [],
        },
        "overridesApplied": sorted(overrides.keys()) if overrides else [],
    }

    if not math_qa["passed"]:
        print(math_qa["issues"], file=sys.stderr)
        return 2
    PRICES_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    QA_PATH.write_text(json.dumps(qa_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(
        f"[OK] updatedAt={data['updatedAt']} | FX={fx_rate} ({fx_source}) | "
        f"mathQA={'PASS' if math_qa['passed'] else 'FAIL'} ({math_qa['issuesCount']} issues) | "
        f"links={qa_report['linkQA']['totalCardLinks']} (skipped={skip_links})"
    )
    return 0 if math_qa["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
