# AI 订阅价格趋势与三站直达

用户提供的 25 个独立 SKU 页面部署于 [Cloudflare Pages](https://ai-price-aggregator-dg6.pages.dev/)，保留其九类分组、搜索和三个来源入口。每个卡片只画一个固定九锚点价格对照图。

## 九锚点（固定顺序）

官方最低、官方最高、PriceAI.cc 商家最低与最高、AI价网商家最低与最高、货名单商家最低与最高、美国官方价。横轴是报价类别，不是时间；不同来源之间不连成时间趋势，缺值保持空位。数字在绘图区外，来源和时间分别注明。仅同源同口径可形成低高配对；不把部分商家列表中的极值、市场中位数或不同档位冒充全站最高最低。

## 数据与更新

- 官方全球最低和最高保留用户原稿的 2026-12-22 注明的参考报价，未逐条独立验证，不视为实时价格。12 个严格匹配的美国个人网页月付官网标价于 2026-12-23 核对，人民币按原稿 6.70 CNY/USD 估算（2026-12-22），不是实时汇率或含税价；其他 13 项无严格可比官价。
- 自动来源为 [PriceAI / AI价网开放汇总](https://priceai.club/open-data)（与 aiprice.club 同团队同数据；[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)）。每小时采集标准产品公开汇总，按对应报价口径使用最低价，不提供每家商户的报价或最高价。没有可核验价格时保留空位。
- PriceAI.cc 和货名单只在本机显示有时间戳的有限个人观察；两站不当作公开自动数据源。私密 `?view=cards#market=...` 快照链接在当前浏览器解析、合并去重后去除 URL fragment，不将私人价格数据写入 GitHub。旧 `?view=personal#market=...` 链接仍迁移至 `/personal.html`。
- 原文件巡检快照导入保留，本地数据仅由用户浏览器保存。没有确切证据的原文件笼统平台极值不能冒充特定来源的极值。

## 部署

`.github/workflows/update-prices.yml` 每小时 :17 UTC 计划执行，也支持前端或采集器改动触发、手工触发；距离上次联网检查不足一个小时会安全跳过。 `collector/market_watch.py` 更新 `public/data/market.json`。页面每分钟读取同源 JSON，最新数据更新对应固定锚点；失败保留最近有效值并注明来源日期，不造数据。Cloudflare Pages 框架 None、构建命令空、输出目录 public，沿用 main 分支；Netlify 未动。

未经来源授权不要复制受限数据或绕过反爬： [PriceAI.cc 数据政策](https://github.com/dimthink/PriceAI/blob/main/DATA_LICENSE.md)、[货名单引用说明](https://hmd.ngo/about)。
