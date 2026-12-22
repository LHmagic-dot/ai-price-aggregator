#!/usr/bin/env python3
"""Refresh public price snapshots used as an auditable fallback.

The page also fetches the latest available source data in the browser.
This script validates the four official-subscription price feeds and the
USD/CNY reference rate, then writes a compact status snapshot. It never
writes a partial snapshot: all sources must pass validation first.
"""

from __future__ import annotations

import json
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "public" / "data" / "status.json"

SOURCES = {
    "chatgpt": "https://puley.com/prices/data/apps/chatgpt.json",
    "claude": "https://puley.com/prices/data/apps/claude.json",
    "gemini": "https://puley.com/prices/data/apps/gemini.json",
    "grok": "https://puley.com/prices/data/apps/grok.json",
}
FX_URL = "https://open.er-api.com/v6/latest/USD"


def fetch_json(url: str) -> dict:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "ai-price-aggregator/1.0 (+https://github.com/LHmagic-dot/ai-price-aggregator)"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        if response.status != 200:
            raise RuntimeError(f"{url} returned HTTP {response.status}")
        return json.load(response)


def main() -> int:
    providers = {}
    for name, url in SOURCES.items():
        data = fetch_json(url)
        plans = data.get("plans")
        if not isinstance(plans, list) or not plans:
            raise RuntimeError(f"{name}: missing non-empty plans list")
        row_count = 0
        for plan in plans:
            rows = plan.get("rows") if isinstance(plan, dict) else None
            if not isinstance(rows, list):
                raise RuntimeError(f"{name}: plan without rows")
            row_count += len(rows)
        providers[name] = {
            "source": url,
            "collected": data.get("collected"),
            "fx_date": data.get("fx_date"),
            "stores_read": data.get("stores_read"),
            "plans": len(plans),
            "rows": row_count,
        }

    fx = fetch_json(FX_URL)
    rates = fx.get("rates") if isinstance(fx, dict) else None
    cny = rates.get("CNY") if isinstance(rates, dict) else None
    if not isinstance(cny, (int, float)) or cny <= 0:
        raise RuntimeError("FX source did not return a positive USD/CNY rate")

    snapshot = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "providers": providers,
        "fx": {
            "source": FX_URL,
            "base": "USD",
            "cny": cny,
            "time_last_update_utc": fx.get("time_last_update_utc"),
        },
        "scope": "Official personal subscription prices only; no resale, recharge, shared-account, or SMS-code prices.",
    }

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUTPUT.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(OUTPUT)
    print(f"Wrote {OUTPUT}")
    for name, item in providers.items():
        print(f"{name}: collected={item['collected']} plans={item['plans']} rows={item['rows']}")
    print(f"USD/CNY={cny}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"update failed: {exc}", file=sys.stderr)
        raise SystemExit(1)
