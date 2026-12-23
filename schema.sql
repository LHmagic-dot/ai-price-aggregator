-- ============================================================================
-- AI 订阅与商户比价聚合器 — SQLite / Cloudflare D1 数据库 Schema
-- ============================================================================
-- 适用环境：本地 SQLite 3.35+、GitHub Actions 构建产物 (data/prices.db)、
--          以及 Cloudflare D1 (wrangler d1 execute <DB_NAME> --file=schema.sql)
-- 说明：仅用于合规公开数据、官方基准价与商户主动提交/授权的 Feed 数据。
-- ============================================================================

PRAGMA foreign_keys = ON;

-- 1. 分类表（固定 9 大核心类目）
CREATE TABLE IF NOT EXISTS categories (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    slug        TEXT NOT NULL UNIQUE,          -- e.g. 'chatgpt', 'claude', 'gemini'
    name        TEXT NOT NULL UNIQUE,          -- 中文展示名，如 'ChatGPT', '编程与创作'
    description TEXT DEFAULT '',
    sort_order  INTEGER NOT NULL DEFAULT 0,
    is_active   INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 2. 商户表（域名、建站时长、联系方式、风险标记与平台评分）
CREATE TABLE IF NOT EXISTS merchants (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,                 -- 商户名称
    domain          TEXT NOT NULL UNIQUE,          -- 主域名，如 'example-shop.com'
    domain_age_days INTEGER,                       -- 域名注册天数（NULL 表示未知）
    contact_channel TEXT DEFAULT 'website',        -- telegram / wechat / qq / email / website
    contact_value   TEXT DEFAULT '',               -- 联系方式（前端支持一键复制）
    report_status   TEXT NOT NULL DEFAULT 'clean', -- clean / watch / flagged
    platform_rating REAL,                          -- 0.0 ~ 5.0 评分
    verified        INTEGER NOT NULL DEFAULT 0,    -- 0=未验证, 1=已核实合规来源
    notes           TEXT DEFAULT '',
    updated_at      TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 3. 汇率表（基准 USD -> CNY，供官方定价换算与异常折扣判定）
CREATE TABLE IF NOT EXISTS exchange_rates (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    base_currency TEXT NOT NULL,                   -- e.g. 'USD'
    quote_currency TEXT NOT NULL,                  -- e.g. 'CNY'
    rate          REAL NOT NULL,                   -- e.g. 7.25
    source        TEXT NOT NULL DEFAULT 'manual',  -- e.g. 'open.er-api.com' / 'fallback'
    fetched_at    TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(base_currency, quote_currency, fetched_at)
);

-- 4. 报价/商品表（核心聚合数据）
CREATE TABLE IF NOT EXISTS offers (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    dedup_key       TEXT NOT NULL UNIQUE,          -- 唯一去重键（平台+分类+标题+商户域名哈希）
    category_id     INTEGER NOT NULL,
    category        TEXT NOT NULL,                 -- 冗余分类名，便于前端/D1 单表极速查询
    sub_group       TEXT NOT NULL DEFAULT '其他',  -- 子分组：直充/代充、成品号、Pro 高阶等
    merchant_id     INTEGER,
    merchant_name   TEXT NOT NULL DEFAULT '',
    title           TEXT NOT NULL,                 -- 商品/套餐标题
    price_cny       REAL NOT NULL,                 -- 折合人民币价格
    original_price  REAL,                          -- 原始币种价格（选填）
    original_curr   TEXT DEFAULT 'CNY',            -- 原始币种
    official_ref_cny REAL,                         -- 同规格官方基准参考价（CNY）
    billing_cycle   TEXT DEFAULT 'monthly',        -- monthly / yearly / once / per_token
    warranty_days   INTEGER NOT NULL DEFAULT 0,    -- 质保天数
    delivery_type   TEXT NOT NULL DEFAULT '自动发货', -- 自动发货 / 人工代充 / 官方直订 / API 密钥
    stock_status    TEXT NOT NULL DEFAULT 'in_stock', -- in_stock / low_stock / out_of_stock
    product_url     TEXT NOT NULL,                 -- 直达商品/官方页面链接
    source_platform TEXT NOT NULL,                 -- 数据来源平台，如 '官方定价', '自建Feed', '公共接口'
    source_url      TEXT DEFAULT '',               -- 来源页或 Feed 链接
    risk_level      TEXT NOT NULL DEFAULT 'medium' -- low / medium / high
                    CHECK (risk_level IN ('low', 'medium', 'high')),
    risk_reason     TEXT DEFAULT '',               -- 人类可读的风险评分说明
    delta_7d_pct    REAL,                          -- 较 7 日前涨跌幅 (%)，正涨负跌
    fetched_at      TEXT NOT NULL DEFAULT (datetime('now')),
    is_active       INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE RESTRICT,
    FOREIGN KEY (merchant_id) REFERENCES merchants(id) ON DELETE SET NULL
);

-- 5. 价格历史表（用于 7 日 Sparkline 迷你走势图与涨跌幅计算）
CREATE TABLE IF NOT EXISTS price_history (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    offer_id    INTEGER NOT NULL,
    dedup_key   TEXT NOT NULL,
    price_cny   REAL NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (offer_id) REFERENCES offers(id) ON DELETE CASCADE
);

-- 索引优化（支持 D1 / SQLite 毫秒级筛选与排序）
CREATE INDEX IF NOT EXISTS idx_offers_cat_group ON offers(category, sub_group, price_cny);
CREATE INDEX IF NOT EXISTS idx_offers_platform ON offers(source_platform);
CREATE INDEX IF NOT EXISTS idx_offers_risk ON offers(risk_level);
CREATE INDEX IF NOT EXISTS idx_offers_fetched ON offers(fetched_at DESC);
CREATE INDEX IF NOT EXISTS idx_history_offer_time ON price_history(offer_id, recorded_at DESC);
CREATE INDEX IF NOT EXISTS idx_history_dedup_time ON price_history(dedup_key, recorded_at DESC);
CREATE INDEX IF NOT EXISTS idx_rates_pair_time ON exchange_rates(base_currency, quote_currency, fetched_at DESC);
