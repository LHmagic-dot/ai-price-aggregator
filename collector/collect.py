#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI 订阅与商户比价聚合器 — 模块化数据采集与构建脚本 (Python 3.11+)
=================================================================
核心功能：
1. 实时汇率获取：通过 open.er-api.com 获取 USD/CNY 汇率（离线或超时自动回退）。
2. 可插拔适配器架构 (BaseAdapter)：
   - OfficialPricingAdapter：官方定价基准适配器（用于换算参考价与异常低价检测）
   - CustomFeedAdapter：导入商户自提/授权的 CSV 或 JSON 结构化 Feed
   - PublicJsonEndpointAdapter：合规公开 JSON 接口安全模板（含超时、礼貌限速、robots.txt 提示）
3. 9 大标准分类与子分组自动化归类器 (Categorizer)
4. 自动化风险评分引擎 (RiskScorer)：综合质保天数、异常折扣、域名年龄、举报标记、发货方式
5. 双输出产物：
   - data/prices.db        (SQLite 数据库，可直接迁移或同步至 Cloudflare D1)
   - public/data/prices.json (前端静态 JSON 快照，内置 7 日价格走势 sparkline 与统计信息)

合规声明：
- 本脚本严禁用于绕过 CAPTCHA / 反爬机制或克隆受限站点（如 priceai.cc 的非克隆许可数据/UI）。
- 接入第三方数据源前，请务必检查其 robots.txt、API 服务条款与速率限制。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

# ---------------------------------------------------------------------------
# 路径与日志配置
# ---------------------------------------------------------------------------
ROOT_DIR = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT_DIR / "schema.sql"
DEFAULT_DB_PATH = ROOT_DIR / "data" / "prices.db"
DEFAULT_JSON_PATH = ROOT_DIR / "public" / "data" / "prices.json"
DEFAULT_FEED_CSV = Path(__file__).resolve().parent / "sample_feed.csv"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("ai_price_collector")

# ---------------------------------------------------------------------------
# 9 大标准类目定义（严格对应前端标签顺序）
# ---------------------------------------------------------------------------
CATEGORIES: list[dict[str, Any]] = [
    {"slug": "chatgpt", "name": "ChatGPT", "description": "OpenAI Plus / Pro / Team 官方及代充、成品号", "sort_order": 1},
    {"slug": "claude", "name": "Claude", "description": "Anthropic Pro / Max 官方及代充、成品号", "sort_order": 2},
    {"slug": "gemini", "name": "Gemini", "description": "Google AI Pro / Ultra 订阅与家庭方案", "sort_order": 3},
    {"slug": "grok", "name": "Grok", "description": "xAI SuperGrok 及 X Premium+ 方案", "sort_order": 4},
    {"slug": "coding-creative", "name": "编程与创作", "description": "Cursor / GitHub Copilot / Midjourney / Sora 等", "sort_order": 5},
    {"slug": "email-id", "name": "邮箱与ID", "description": "合规海外邮箱、Apple ID 等基础账号资源", "sort_order": 6},
    {"slug": "sms-verify", "name": "接码验证", "description": "一次性短信验证服务参考（请遵守平台条款）", "sort_order": 7},
    {"slug": "carpool-mirror", "name": "拼车·日抛·镜像", "description": "共享车位、短期体验号与镜像站风险提示", "sort_order": 8},
    {"slug": "api-relay", "name": "API 与中转", "description": "官方 API 与按量计费中转服务报价", "sort_order": 9},
]

# 官方基准月费参考（USD），用于计算人民币参考价及异常折扣预警
OFFICIAL_BENCHMARKS_USD: dict[str, float] = {
    "chatgpt_plus": 20.0,
    "chatgpt_pro": 200.0,
    "claude_pro": 20.0,
    "claude_max_5x": 100.0,
    "gemini_ai_pro": 19.99,
    "gemini_ai_ultra": 249.99,
    "grok_supergrok": 30.0,
    "cursor_pro": 20.0,
    "copilot_pro": 10.0,
    "midjourney_basic": 10.0,
    "midjourney_standard": 30.0,
}

# 默认回退汇率（仅在网络不可用或 --offline 时使用）
FALLBACK_USD_CNY = 7.25
EXCHANGE_RATE_URL = "https://open.er-api.com/v6/latest/USD"


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------
@dataclass
class RawOffer:
    title: str
    price_cny: float
    source_platform: str
    product_url: str
    merchant_name: str = ""
    merchant_domain: str = ""
    domain_age_days: Optional[int] = None
    contact_channel: str = "website"
    contact_value: str = ""
    report_status: str = "clean"  # clean / watch / flagged
    platform_rating: Optional[float] = None
    category: Optional[str] = None
    sub_group: Optional[str] = None
    original_price: Optional[float] = None
    original_curr: str = "CNY"
    official_ref_cny: Optional[float] = None
    billing_cycle: str = "monthly"
    warranty_days: int = 0
    delivery_type: str = "自动发货"
    stock_status: str = "in_stock"
    source_url: str = ""
    risk_level: str = "medium"
    risk_reason: str = ""
    delta_7d_pct: Optional[float] = None
    sparkline: list[float] = field(default_factory=list)
    fetched_at: str = ""
    dedup_key: str = ""

    def compute_dedup_key(self) -> str:
        raw = f"{self.source_platform}|{self.category or ''}|{self.merchant_domain}|{self.title}".lower().strip()
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


# ---------------------------------------------------------------------------
# 汇率获取模块
# ---------------------------------------------------------------------------
def fetch_usd_cny_rate(offline: bool = False, timeout: int = 8) -> tuple[float, str]:
    """获取 USD -> CNY 实时汇率，失败时平滑降级为回退汇率。"""
    if offline:
        logger.info("离线模式：使用回退汇率 USD/CNY = %.4f", FALLBACK_USD_CNY)
        return FALLBACK_USD_CNY, "fallback"

    try:
        req = urllib.request.Request(
            EXCHANGE_RATE_URL,
            headers={"User-Agent": "AI-Price-Aggregator/1.0 (+https://example.com/compliance)"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            rate = float(payload["rates"]["CNY"])
            if 5.0 < rate < 12.0:
                logger.info("已获取实时汇率 USD/CNY = %.4f (open.er-api.com)", rate)
                return round(rate, 4), "open.er-api.com"
    except (urllib.error.URLError, KeyError, ValueError, TimeoutError) as exc:
        logger.warning("实时汇率拉取失败 (%s)，回退至 %.4f", exc, FALLBACK_USD_CNY)

    return FALLBACK_USD_CNY, "fallback"


# ---------------------------------------------------------------------------
# 自动化归类器 (9 类 + 子分组)
# ---------------------------------------------------------------------------
class Categorizer:
    CATEGORY_RULES: list[tuple[str, re.Pattern[str]]] = [
        ("API 与中转", re.compile(r"\b(api|token|中转|网关|gateway|relay|按量)\b", re.I)),
        ("拼车·日抛·镜像", re.compile(r"(拼车|共享|合租|车位|日抛|体验号|镜像|mirror|共享号)", re.I)),
        ("接码验证", re.compile(r"(接码|短信验证|sms|otp|临时号码|虚拟号)", re.I)),
        ("邮箱与ID", re.compile(r"(gmail|outlook|邮箱|apple\s*id|美区\s*id|google\s*账号|基础账号)", re.I)),
        ("编程与创作", re.compile(r"(cursor|copilot|midjourney|sora|windsurf|claude\s*code|编程|绘图|视频生成|suno)", re.I)),
        ("ChatGPT", re.compile(r"(chatgpt|openai|gpt-?4|gpt-?5|plus\s*会员|codex)", re.I)),
        ("Claude", re.compile(r"(claude|anthropic|sonnet|opus)", re.I)),
        ("Gemini", re.compile(r"(gemini|google\s*ai\s*(pro|ultra)|google\s*one\s*ai)", re.I)),
        ("Grok", re.compile(r"(grok|supergrok|x\s*premium|xai)", re.I)),
    ]

    SUBGROUP_RULES: list[tuple[str, re.Pattern[str]]] = [
        ("官方直订", re.compile(r"(官方直订|官方定价|官网订阅|official)", re.I)),
        ("Pro 高阶", re.compile(r"(chatgpt\s*pro|claude\s*max|ai\s*ultra|200\s*美元|249\.99|高阶|旗舰)", re.I)),
        ("团队与企业", re.compile(r"(team|enterprise|business|团队|企业)", re.I)),
        ("按量中转", re.compile(r"(按量|token|api|中转|额度包|网关)", re.I)),
        ("拼车/共享", re.compile(r"(拼车|共享|合租|车位|镜像|日抛)", re.I)),
        ("直充/代充", re.compile(r"(直充|代充|充值|升级|续费)", re.I)),
        ("成品号", re.compile(r"(成品号|独享号|独立号|账号)", re.I)),
        ("基础工具", re.compile(r"(邮箱|apple\s*id|接码|短信|验证)", re.I)),
    ]

    @classmethod
    def classify(cls, offer: RawOffer) -> tuple[str, str]:
        text = f"{offer.title} {offer.source_platform} {offer.delivery_type}"

        category = offer.category
        valid_names = {c["name"] for c in CATEGORIES}
        if not category or category not in valid_names:
            category = "编程与创作"
            for name, pattern in cls.CATEGORY_RULES:
                if pattern.search(text):
                    category = name
                    break

        sub_group = offer.sub_group
        if not sub_group:
            sub_group = "其他"
            for label, pattern in cls.SUBGROUP_RULES:
                if pattern.search(text):
                    sub_group = label
                    break

        return category, sub_group


# ---------------------------------------------------------------------------
# 官方基准价匹配与自动化风险评分引擎
# ---------------------------------------------------------------------------
def infer_official_ref_cny(offer: RawOffer, usd_cny: float) -> Optional[float]:
    if offer.official_ref_cny:
        return offer.official_ref_cny
    t = offer.title.lower()
    if "chatgpt" in t and "pro" in t:
        return round(OFFICIAL_BENCHMARKS_USD["chatgpt_pro"] * usd_cny, 2)
    if "chatgpt" in t and "plus" in t:
        return round(OFFICIAL_BENCHMARKS_USD["chatgpt_plus"] * usd_cny, 2)
    if "claude" in t and "max" in t:
        return round(OFFICIAL_BENCHMARKS_USD["claude_max_5x"] * usd_cny, 2)
    if "claude" in t and "pro" in t:
        return round(OFFICIAL_BENCHMARKS_USD["claude_pro"] * usd_cny, 2)
    if "gemini" in t or "google ai ultra" in t:
        if "ultra" in t:
            return round(OFFICIAL_BENCHMARKS_USD["gemini_ai_ultra"] * usd_cny, 2)
        return round(OFFICIAL_BENCHMARKS_USD["gemini_ai_pro"] * usd_cny, 2)
    if "grok" in t:
        return round(OFFICIAL_BENCHMARKS_USD["grok_supergrok"] * usd_cny, 2)
    if "cursor" in t:
        return round(OFFICIAL_BENCHMARKS_USD["cursor_pro"] * usd_cny, 2)
    if "copilot" in t:
        return round(OFFICIAL_BENCHMARKS_USD["copilot_pro"] * usd_cny, 2)
    if "midjourney" in t:
        if "standard" in t or "标准" in t:
            return round(OFFICIAL_BENCHMARKS_USD["midjourney_standard"] * usd_cny, 2)
        return round(OFFICIAL_BENCHMARKS_USD["midjourney_basic"] * usd_cny, 2)
    return None


class RiskScorer:
    """基于可解释规则生成风险等级 (low / medium / high) 与中文理由。"""

    @staticmethod
    def score(offer: RawOffer) -> tuple[str, str]:
        if offer.source_platform == "官方定价" or offer.delivery_type == "官方直订":
            return "low", "官方直订渠道，无第三方代充与封号风险"

        points = 0
        reasons: list[str] = []

        # 1. 举报/观察状态
        if offer.report_status == "flagged":
            points += 4
            reasons.append("存在未核销举报/风控标记")
        elif offer.report_status == "watch":
            points += 1
            reasons.append("处于观察名单")

        # 2. 质保时长
        if offer.warranty_days <= 0:
            points += 2
            reasons.append("无明确质保期")
        elif offer.warranty_days < 15:
            points += 1
            reasons.append(f"质保较短({offer.warranty_days}天)")
        elif offer.warranty_days >= 30:
            reasons.append(f"质保{offer.warranty_days}天")

        # 3. 域名年龄
        if offer.domain_age_days is not None:
            if offer.domain_age_days < 60:
                points += 2
                reasons.append(f"新注册域名({offer.domain_age_days}天)")
            elif offer.domain_age_days < 180:
                points += 1
                reasons.append(f"域名较新({offer.domain_age_days}天)")
            elif offer.domain_age_days >= 365:
                reasons.append(f"域名运营{offer.domain_age_days // 30}个月+")

        # 4. 异常低价检测（对比官方基准价）
        if offer.official_ref_cny and offer.official_ref_cny > 0:
            ratio = offer.price_cny / offer.official_ref_cny
            if ratio < 0.45:
                points += 3
                reasons.append(f"显著低于官方基准({int(ratio * 100)}%)，警惕黑卡/共享")
            elif ratio < 0.72:
                points += 1
                reasons.append(f"低于官方价({int(ratio * 100)}%)")

        # 5. 高风险品类与发货模式
        if offer.category in ("拼车·日抛·镜像", "接码验证"):
            points += 2
            reasons.append("共享/临时方案存在封号或隐私风险")
        elif offer.category == "API 与中转":
            points += 1
            reasons.append("第三方中转需注意 API Key 隐私与合规")
        elif offer.delivery_type == "人工代充":
            reasons.append("人工代充需核实是否索要账号密码")

        if points >= 3:
            level = "high"
        elif points >= 1:
            level = "medium"
        else:
            level = "low"

        return level, "；".join(reasons) if reasons else "信息正常，下单前建议核实售后条款"


# ---------------------------------------------------------------------------
# 适配器接口 (BaseAdapter) 及三大实现
# ---------------------------------------------------------------------------
class BaseAdapter(ABC):
    """所有数据源适配器的统一抽象基类。"""

    name: str = "BaseAdapter"

    @abstractmethod
    def fetch(self, usd_cny: float) -> list[RawOffer]:
        raise NotImplementedError


class OfficialPricingAdapter(BaseAdapter):
    """官方基准定价适配器（已核实 2026-12-22 常见月付档位基准）。"""

    name = "OfficialPricingAdapter"

    BENCHMARKS: list[dict[str, Any]] = [
        {
            "category": "ChatGPT", "sub_group": "官方直订",
            "title": "ChatGPT Plus 官方月付（$20/月基准）",
            "usd": 20.0, "merchant_name": "OpenAI 官方", "domain": "chatgpt.com",
            "url": "https://chatgpt.com/pricing", "rating": 5.0,
        },
        {
            "category": "ChatGPT", "sub_group": "Pro 高阶",
            "title": "ChatGPT Pro 官方月付（$200/月基准）",
            "usd": 200.0, "merchant_name": "OpenAI 官方", "domain": "chatgpt.com",
            "url": "https://chatgpt.com/pricing", "rating": 5.0,
        },
        {
            "category": "Claude", "sub_group": "官方直订",
            "title": "Claude Pro 官方月付（$20/月基准）",
            "usd": 20.0, "merchant_name": "Anthropic 官方", "domain": "claude.ai",
            "url": "https://www.anthropic.com/pricing", "rating": 5.0,
        },
        {
            "category": "Claude", "sub_group": "Pro 高阶",
            "title": "Claude Max 5x 官方月付（$100/月基准）",
            "usd": 100.0, "merchant_name": "Anthropic 官方", "domain": "claude.ai",
            "url": "https://www.anthropic.com/pricing", "rating": 5.0,
        },
        {
            "category": "Gemini", "sub_group": "官方直订",
            "title": "Google AI Pro 官方月付（$19.99/月基准）",
            "usd": 19.99, "merchant_name": "Google 官方", "domain": "one.google.com",
            "url": "https://one.google.com/about/ai-plans/", "rating": 5.0,
        },
        {
            "category": "Gemini", "sub_group": "Pro 高阶",
            "title": "Google AI Ultra 官方月付（$249.99/月基准）",
            "usd": 249.99, "merchant_name": "Google 官方", "domain": "one.google.com",
            "url": "https://one.google.com/about/ai-plans/", "rating": 5.0,
        },
        {
            "category": "Grok", "sub_group": "官方直订",
            "title": "SuperGrok 官方月付（$30/月基准）",
            "usd": 30.0, "merchant_name": "xAI 官方", "domain": "grok.com",
            "url": "https://grok.com", "rating": 5.0,
        },
        {
            "category": "编程与创作", "sub_group": "官方直订",
            "title": "Cursor Pro 官方月付（$20/月基准）",
            "usd": 20.0, "merchant_name": "Cursor 官方", "domain": "cursor.com",
            "url": "https://www.cursor.com/pricing", "rating": 5.0,
        },
        {
            "category": "编程与创作", "sub_group": "官方直订",
            "title": "GitHub Copilot Pro 官方月付（$10/月基准）",
            "usd": 10.0, "merchant_name": "GitHub 官方", "domain": "github.com",
            "url": "https://github.com/features/copilot/plans", "rating": 5.0,
        },
        {
            "category": "编程与创作", "sub_group": "官方直订",
            "title": "Midjourney Standard 官方月付（$30/月基准）",
            "usd": 30.0, "merchant_name": "Midjourney 官方", "domain": "midjourney.com",
            "url": "https://docs.midjourney.com/hc/en-us/articles/27870484040333", "rating": 5.0,
        },
    ]

    def fetch(self, usd_cny: float) -> list[RawOffer]:
        offers: list[RawOffer] = []
        for item in self.BENCHMARKS:
            cny = round(item["usd"] * usd_cny, 2)
            offers.append(
                RawOffer(
                    title=item["title"],
                    price_cny=cny,
                    original_price=item["usd"],
                    original_curr="USD",
                    official_ref_cny=cny,
                    source_platform="官方定价",
                    source_url=item["url"],
                    product_url=item["url"],
                    merchant_name=item["merchant_name"],
                    merchant_domain=item["domain"],
                    domain_age_days=3650,
                    contact_channel="website",
                    contact_value=item["domain"],
                    report_status="clean",
                    platform_rating=item["rating"],
                    category=item["category"],
                    sub_group=item["sub_group"],
                    warranty_days=30,
                    delivery_type="官方直订",
                    stock_status="in_stock",
                )
            )
        return offers


class CustomFeedAdapter(BaseAdapter):
    """商户自提/授权 CSV 或 JSON Feed 导入适配器。"""

    name = "CustomFeedAdapter"

    def __init__(self, feed_paths: Iterable[Path]):
        self.feed_paths = [Path(p) for p in feed_paths]

    def fetch(self, usd_cny: float) -> list[RawOffer]:
        results: list[RawOffer] = []
        for path in self.feed_paths:
            if not path.exists():
                logger.warning("未找到 Feed 文件，跳过: %s", path)
                continue
            if path.suffix.lower() == ".csv":
                results.extend(self._load_csv(path))
            elif path.suffix.lower() == ".json":
                results.extend(self._load_json(path))
            else:
                logger.warning("不支持的 Feed 格式 (%s)，仅支持 .csv / .json", path.suffix)
        return results

    def _load_csv(self, path: Path) -> list[RawOffer]:
        items: list[RawOffer] = []
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                try:
                    price = float(row.get("price_cny", 0))
                    if price <= 0:
                        continue
                    age_raw = (row.get("domain_age_days") or "").strip()
                    rating_raw = (row.get("platform_rating") or "").strip()
                    items.append(
                        RawOffer(
                            title=(row.get("title") or "").strip(),
                            price_cny=round(price, 2),
                            source_platform=(row.get("source_platform") or "商户自提Feed").strip(),
                            source_url=(row.get("source_url") or "").strip(),
                            product_url=(row.get("product_url") or "").strip(),
                            merchant_name=(row.get("merchant_name") or "未命名商户").strip(),
                            merchant_domain=(row.get("merchant_domain") or "unknown.example").strip().lower(),
                            domain_age_days=int(age_raw) if age_raw.isdigit() else None,
                            contact_channel=(row.get("contact_channel") or "website").strip(),
                            contact_value=(row.get("contact_value") or "").strip(),
                            report_status=(row.get("report_status") or "clean").strip(),
                            platform_rating=float(rating_raw) if rating_raw else None,
                            category=(row.get("category") or "").strip() or None,
                            sub_group=(row.get("sub_group") or "").strip() or None,
                            billing_cycle=(row.get("billing_cycle") or "monthly").strip(),
                            warranty_days=int(row.get("warranty_days") or 0),
                            delivery_type=(row.get("delivery_type") or "自动发货").strip(),
                            stock_status=(row.get("stock_status") or "in_stock").strip(),
                        )
                    )
                except (ValueError, TypeError) as exc:
                    logger.warning("跳过无效 CSV 行 (%s): %s", path.name, exc)
        logger.info("CustomFeedAdapter 从 %s 读取 %d 条报价", path.name, len(items))
        return items

    def _load_json(self, path: Path) -> list[RawOffer]:
        data = json.loads(path.read_text(encoding="utf-8"))
        rows = data if isinstance(data, list) else data.get("offers", [])
        items: list[RawOffer] = []
        for row in rows:
            price = float(row.get("price_cny", 0))
            if price <= 0:
                continue
            items.append(
                RawOffer(
                    title=str(row.get("title", "")).strip(),
                    price_cny=round(price, 2),
                    source_platform=str(row.get("source_platform", "商户自提Feed")),
                    source_url=str(row.get("source_url", "")),
                    product_url=str(row.get("product_url", "")),
                    merchant_name=str(row.get("merchant_name", "未命名商户")),
                    merchant_domain=str(row.get("merchant_domain", "unknown.example")).lower(),
                    domain_age_days=row.get("domain_age_days"),
                    contact_channel=str(row.get("contact_channel", "website")),
                    contact_value=str(row.get("contact_value", "")),
                    report_status=str(row.get("report_status", "clean")),
                    platform_rating=row.get("platform_rating"),
                    category=row.get("category"),
                    sub_group=row.get("sub_group"),
                    billing_cycle=str(row.get("billing_cycle", "monthly")),
                    warranty_days=int(row.get("warranty_days", 0)),
                    delivery_type=str(row.get("delivery_type", "自动发货")),
                    stock_status=str(row.get("stock_status", "in_stock")),
                )
            )
        logger.info("CustomFeedAdapter 从 %s 读取 %d 条报价", path.name, len(items))
        return items


class PublicJsonEndpointAdapter(BaseAdapter):
    """
    合规公共 JSON 接口适配器安全模板。
    使用前请确认：
    1. 目标域名允许抓取或提供了公开 API（已检查 robots.txt）
    2. 配置了合理限速 (rate_limit_sec >= 1.5s) 与超时 (timeout <= 10s)
    3. 严禁用于绕过 CAPTCHA、WAF 或登录校验
    """

    name = "PublicJsonEndpointAdapter"

    def __init__(self, endpoint_url: str = "", source_platform: str = "公共接口", rate_limit_sec: float = 2.0, timeout: int = 8):
        self.endpoint_url = endpoint_url.strip()
        self.source_platform = source_platform
        self.rate_limit_sec = max(rate_limit_sec, 1.0)
        self.timeout = timeout

    def fetch(self, usd_cny: float) -> list[RawOffer]:
        if not self.endpoint_url:
            return []
        time.sleep(self.rate_limit_sec)
        try:
            req = urllib.request.Request(
                self.endpoint_url,
                headers={"User-Agent": "AI-Price-Aggregator/1.0 (+polite-public-reader)"},
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, ValueError, TimeoutError) as exc:
            logger.warning("公共接口拉取失败 (%s): %s", self.endpoint_url, exc)
            return []

        items = payload if isinstance(payload, list) else payload.get("items", [])
        results: list[RawOffer] = []
        for row in items:
            try:
                price = float(row.get("price_cny", 0))
                if price <= 0:
                    continue
                results.append(
                    RawOffer(
                        title=str(row.get("title", "")).strip(),
                        price_cny=round(price, 2),
                        source_platform=self.source_platform,
                        source_url=self.endpoint_url,
                        product_url=str(row.get("url", self.endpoint_url)),
                        merchant_name=str(row.get("merchant_name", self.source_platform)),
                        merchant_domain=urllib.parse.urlparse(str(row.get("url", ""))).netloc or "public.example",
                        warranty_days=int(row.get("warranty_days", 0)),
                        delivery_type=str(row.get("delivery_type", "自动发货")),
                    )
                )
            except (ValueError, TypeError):
                continue
        return results


class SeededShowcaseAdapter(BaseAdapter):
    """
    2026-12-22 演示种子数据集：覆盖全部 9 大类目，便于仓库开箱即用。
    实际部署时可通过 --no-seed 关闭并替换为真实授权数据源。
    """

    name = "SeededShowcaseAdapter"

    def fetch(self, usd_cny: float) -> list[RawOffer]:
        return [
            RawOffer(
                title="Grok / X Premium+ 代充参考（月付）",
                price_cny=215.0, source_platform="示例公共源", product_url="https://example.com/offers/grok-plus",
                source_url="https://example.com/source", merchant_name="示例极光订阅", merchant_domain="polar-demo.example",
                domain_age_days=280, contact_channel="telegram", contact_value="@polar_demo",
                platform_rating=4.5, category="Grok", sub_group="直充/代充", warranty_days=30, delivery_type="人工代充",
            ),
            RawOffer(
                title="Cursor Pro 独立成品号（月付 · 含售后）",
                price_cny=132.0, source_platform="示例公共源", product_url="https://example.com/offers/cursor-pro",
                source_url="https://example.com/source", merchant_name="示例星火数科", merchant_domain="spark-demo.example",
                domain_age_days=420, contact_channel="telegram", contact_value="@spark_demo_support",
                platform_rating=4.8, category="编程与创作", sub_group="成品号", warranty_days=30, delivery_type="自动发货",
            ),
            RawOffer(
                title="海外 Gmail 邮箱（长期稳定 · 示例条目）",
                price_cny=12.0, source_platform="示例公共源", product_url="https://example.com/offers/gmail-clean",
                source_url="https://example.com/source", merchant_name="示例基础号库", merchant_domain="idbase-demo.example",
                domain_age_days=510, contact_channel="qq", contact_value="10086001",
                platform_rating=4.4, category="邮箱与ID", sub_group="基础工具", warranty_days=7, delivery_type="自动发货",
            ),
            RawOffer(
                title="美区 Apple ID 独享成品（下载应用专用）",
                price_cny=18.0, source_platform="示例公共源", product_url="https://example.com/offers/apple-id-us",
                source_url="https://example.com/source", merchant_name="示例基础号库", merchant_domain="idbase-demo.example",
                domain_age_days=510, contact_channel="qq", contact_value="10086001",
                platform_rating=4.4, category="邮箱与ID", sub_group="基础工具", warranty_days=15, delivery_type="自动发货",
            ),
            RawOffer(
                title="一次性短信接码参考（单次 · 请合规使用）",
                price_cny=8.5, source_platform="示例公共源", product_url="https://example.com/offers/sms-once",
                source_url="https://example.com/source", merchant_name="示例短验平台", merchant_domain="sms-demo.example",
                domain_age_days=45, contact_channel="website", contact_value="sms-demo.example",
                report_status="watch", platform_rating=3.6, category="接码验证", sub_group="基础工具",
                warranty_days=0, delivery_type="自动发货",
            ),
            RawOffer(
                title="ChatGPT Plus 5人拼车车位（月付 · 高风险提示）",
                price_cny=39.0, source_platform="示例公共源", product_url="https://example.com/offers/chatgpt-carpool",
                source_url="https://example.com/source", merchant_name="示例拼车小铺", merchant_domain="carpool-demo.example",
                domain_age_days=30, contact_channel="telegram", contact_value="@carpool_demo",
                report_status="flagged", platform_rating=3.2, category="拼车·日抛·镜像", sub_group="拼车/共享",
                official_ref_cny=round(20.0 * usd_cny, 2), warranty_days=3, delivery_type="自动发货",
            ),
            RawOffer(
                title="ChatGPT 日抛体验号（24 小时 · 不质保）",
                price_cny=14.0, source_platform="示例公共源", product_url="https://example.com/offers/chatgpt-day",
                source_url="https://example.com/source", merchant_name="示例拼车小铺", merchant_domain="carpool-demo.example",
                domain_age_days=30, contact_channel="telegram", contact_value="@carpool_demo",
                report_status="watch", platform_rating=3.2, category="拼车·日抛·镜像", sub_group="拼车/共享",
                warranty_days=0, delivery_type="自动发货",
            ),
            RawOffer(
                title="Claude Pro 镜像站月卡（非官方 · 仅作风险展示）",
                price_cny=48.0, source_platform="示例公共源", product_url="https://example.com/offers/claude-mirror",
                source_url="https://example.com/source", merchant_name="示例镜像集市", merchant_domain="mirror-demo.example",
                domain_age_days=52, contact_channel="wechat", contact_value="mirror_demo_wx",
                report_status="watch", platform_rating=3.7, category="拼车·日抛·镜像", sub_group="拼车/共享",
                official_ref_cny=round(20.0 * usd_cny, 2), warranty_days=7, delivery_type="自动发货",
            ),
        ]


# ---------------------------------------------------------------------------
# SQLite 存储与 JSON 导出
# ---------------------------------------------------------------------------
def init_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    conn.executescript(schema_sql)

    for cat in CATEGORIES:
        conn.execute(
            """
            INSERT INTO categories (slug, name, description, sort_order)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(slug) DO UPDATE SET
                name = excluded.name,
                description = excluded.description,
                sort_order = excluded.sort_order
            """,
            (cat["slug"], cat["name"], cat["description"], cat["sort_order"]),
        )
    conn.commit()
    return conn


def build_demo_sparkline(price: float, seed_key: str) -> tuple[list[float], float]:
    """为首次入库的条目生成平滑 7 日参考走势，后续运行将自动采用真实历史记录。"""
    h = int(hashlib.md5(seed_key.encode("utf-8")).hexdigest()[:6], 16)
    offsets = [((h >> i) % 7 - 3) * 0.008 for i in range(0, 12, 2)]
    series = [round(price * (1.0 + o), 2) for o in offsets] + [round(price, 2)]
    base = series[0]
    delta_pct = round(((series[-1] - base) / base) * 100.0, 2) if base > 0 else 0.0
    return series, delta_pct


def save_to_db(conn: sqlite3.Connection, offers: list[RawOffer], usd_cny: float, rate_source: str, fetched_at: str) -> dict[str, Any]:
    conn.execute(
        """
        INSERT OR REPLACE INTO exchange_rates (base_currency, quote_currency, rate, source, fetched_at)
        VALUES ('USD', 'CNY', ?, ?, ?)
        """,
        (usd_cny, rate_source, fetched_at),
    )

    cat_map = {
        row["name"]: row["id"]
        for row in conn.execute("SELECT id, name FROM categories").fetchall()
    }

    for offer in offers:
        # 1. Upsert 商户
        conn.execute(
            """
            INSERT INTO merchants (name, domain, domain_age_days, contact_channel, contact_value, report_status, platform_rating, verified, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(domain) DO UPDATE SET
                name = excluded.name,
                domain_age_days = COALESCE(excluded.domain_age_days, merchants.domain_age_days),
                contact_channel = excluded.contact_channel,
                contact_value = CASE WHEN excluded.contact_value != '' THEN excluded.contact_value ELSE merchants.contact_value END,
                report_status = excluded.report_status,
                platform_rating = COALESCE(excluded.platform_rating, merchants.platform_rating),
                updated_at = excluded.updated_at
            """,
            (
                offer.merchant_name,
                offer.merchant_domain,
                offer.domain_age_days,
                offer.contact_channel,
                offer.contact_value,
                offer.report_status,
                offer.platform_rating,
                1 if offer.source_platform == "官方定价" else 0,
                fetched_at,
            ),
        )
        m_row = conn.execute("SELECT id FROM merchants WHERE domain = ?", (offer.merchant_domain,)).fetchone()
        merchant_id = m_row["id"] if m_row else None
        category_id = cat_map.get(offer.category or "", next(iter(cat_map.values())))

        # 2. Upsert 报价
        conn.execute(
            """
            INSERT INTO offers (
                dedup_key, category_id, category, sub_group, merchant_id, merchant_name,
                title, price_cny, original_price, original_curr, official_ref_cny,
                billing_cycle, warranty_days, delivery_type, stock_status,
                product_url, source_platform, source_url, risk_level, risk_reason,
                delta_7d_pct, fetched_at, is_active
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            ON CONFLICT(dedup_key) DO UPDATE SET
                price_cny = excluded.price_cny,
                official_ref_cny = excluded.official_ref_cny,
                warranty_days = excluded.warranty_days,
                stock_status = excluded.stock_status,
                risk_level = excluded.risk_level,
                risk_reason = excluded.risk_reason,
                fetched_at = excluded.fetched_at,
                is_active = 1
            """,
            (
                offer.dedup_key, category_id, offer.category, offer.sub_group, merchant_id, offer.merchant_name,
                offer.title, offer.price_cny, offer.original_price, offer.original_curr, offer.official_ref_cny,
                offer.billing_cycle, offer.warranty_days, offer.delivery_type, offer.stock_status,
                offer.product_url, offer.source_platform, offer.source_url, offer.risk_level, offer.risk_reason,
                offer.delta_7d_pct, fetched_at,
            ),
        )
        o_row = conn.execute("SELECT id FROM offers WHERE dedup_key = ?", (offer.dedup_key,)).fetchone()
        offer_id = o_row["id"]

        # 3. 写入价格历史（若无足够历史点则补齐演示基线，便于开箱展示 sparkline）
        hist_rows = conn.execute(
            "SELECT price_cny FROM price_history WHERE offer_id = ? ORDER BY recorded_at DESC LIMIT 7",
            (offer_id,),
        ).fetchall()
        if not hist_rows:
            series, delta_pct = build_demo_sparkline(offer.price_cny, offer.dedup_key)
            base_dt = datetime.fromisoformat(fetched_at.replace("Z", "+00:00"))
            for idx, val in enumerate(series):
                ts = (base_dt - timedelta(days=len(series) - 1 - idx)).strftime("%Y-%m-%dT%H:%M:%SZ")
                conn.execute(
                    "INSERT INTO price_history (offer_id, dedup_key, price_cny, recorded_at) VALUES (?, ?, ?, ?)",
                    (offer_id, offer.dedup_key, val, ts),
                )
            offer.sparkline = series
            offer.delta_7d_pct = delta_pct
        else:
            conn.execute(
                "INSERT INTO price_history (offer_id, dedup_key, price_cny, recorded_at) VALUES (?, ?, ?, ?)",
                (offer_id, offer.dedup_key, offer.price_cny, fetched_at),
            )
            latest_hist = conn.execute(
                "SELECT price_cny FROM price_history WHERE offer_id = ? ORDER BY recorded_at DESC LIMIT 7",
                (offer_id,),
            ).fetchall()
            series = [r["price_cny"] for r in reversed(latest_hist)]
            offer.sparkline = series
            if len(series) >= 2 and series[0] > 0:
                offer.delta_7d_pct = round(((series[-1] - series[0]) / series[0]) * 100.0, 2)
            else:
                offer.delta_7d_pct = 0.0

        conn.execute("UPDATE offers SET delta_7d_pct = ? WHERE id = ?", (offer.delta_7d_pct, offer_id))

    conn.commit()

    platforms = sorted({o.source_platform for o in offers})
    risk_counts = {
        "low": sum(1 for o in offers if o.risk_level == "low"),
        "medium": sum(1 for o in offers if o.risk_level == "medium"),
        "high": sum(1 for o in offers if o.risk_level == "high"),
    }

    return {
        "schema_version": "1.0",
        "generated_at": fetched_at,
        "exchange_rate": {
            "base": "USD",
            "quote": "CNY",
            "rate": usd_cny,
            "source": rate_source,
        },
        "stats": {
            "total_offers": len(offers),
            "total_merchants": len({o.merchant_domain for o in offers}),
            "total_categories": len(CATEGORIES),
            "platforms": platforms,
            "risk_counts": risk_counts,
        },
        "categories": CATEGORIES,
        "offers": [asdict(o) for o in offers],
    }


def run_pipeline(
    db_path: Path,
    json_path: Path,
    feed_paths: list[Path],
    public_endpoint: str = "",
    offline: bool = False,
    include_seed: bool = True,
) -> dict[str, Any]:
    fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    usd_cny, rate_source = fetch_usd_cny_rate(offline=offline)

    adapters: list[BaseAdapter] = [
        OfficialPricingAdapter(),
        CustomFeedAdapter(feed_paths),
    ]
    if include_seed:
        adapters.append(SeededShowcaseAdapter())
    if public_endpoint:
        adapters.append(PublicJsonEndpointAdapter(endpoint_url=public_endpoint))

    raw_offers: list[RawOffer] = []
    for adapter in adapters:
        try:
            batch = adapter.fetch(usd_cny)
            logger.info("适配器 %s 返回 %d 条记录", adapter.name, len(batch))
            raw_offers.extend(batch)
        except Exception as exc:  # noqa: BLE001
            logger.error("适配器 %s 运行异常: %s", adapter.name, exc)

    # 归一化、去重、分类、风险评分
    deduped: dict[str, RawOffer] = {}
    for offer in raw_offers:
        if not offer.title or offer.price_cny <= 0:
            continue
        offer.category, offer.sub_group = Categorizer.classify(offer)
        offer.official_ref_cny = infer_official_ref_cny(offer, usd_cny)
        offer.risk_level, offer.risk_reason = RiskScorer.score(offer)
        offer.fetched_at = fetched_at
        offer.dedup_key = offer.compute_dedup_key()

        existing = deduped.get(offer.dedup_key)
        if existing is None or offer.price_cny < existing.price_cny:
            deduped[offer.dedup_key] = offer

    final_offers = sorted(deduped.values(), key=lambda x: (x.category or "", x.sub_group or "", x.price_cny))

    conn = init_db(db_path)
    try:
        snapshot = save_to_db(conn, final_offers, usd_cny, rate_source, fetched_at)
    finally:
        conn.close()

    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("已输出 SQLite 数据库: %s", db_path)
    logger.info("已输出前端 JSON 快照: %s (%d 条报价)", json_path, len(final_offers))
    return snapshot


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="AI 订阅与商户比价聚合器 — 数据采集脚本")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH, help="SQLite 输出路径")
    parser.add_argument("--json", type=Path, default=DEFAULT_JSON_PATH, help="前端 JSON 输出路径")
    parser.add_argument("--feed", type=Path, action="append", default=[], help="额外的 CSV/JSON Feed 文件路径（可多次指定）")
    parser.add_argument("--public-endpoint", type=str, default=os.getenv("PUBLIC_JSON_ENDPOINT", ""), help="合规公共 JSON 接口 URL")
    parser.add_argument("--offline", action="store_true", help="跳过外网汇率请求，使用回退汇率")
    parser.add_argument("--no-seed", action="store_true", help="不加载内置演示种子数据")
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    feeds = list(args.feed) if args.feed else [DEFAULT_FEED_CSV]
    run_pipeline(
        db_path=args.db,
        json_path=args.json,
        feed_paths=feeds,
        public_endpoint=args.public_endpoint,
        offline=args.offline,
        include_seed=not args.no_seed,
    )
