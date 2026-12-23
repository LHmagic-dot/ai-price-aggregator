# AI 订阅价格趋势与三站直达

用户提供的 25 个独立 SKU 可视化页面，部署在现有 [Cloudflare Pages](https://ai-price-aggregator-dg6.pages.dev/)。
采用原版分组、四锚点对比、来源入口与本地快照导入；在原有卡片曲线区域提供自动行情和个人三站观察切换，不添加独立行情板块；轴标、点价与参考线分区显示，避免数字遮挡线条。

## 数据与曲线

- 原页面中的报价是用户提供的 2026-12-22 基准快照，未逐条独立验证；四锚点图按报价数值排列，不表示时间趋势。不同交付方式、币种、周期或档位不能直接视为同一商品。风险色只作提醒，不代表商家或账号安全。
- 自动行情只采集 [PriceAI / AI价网开放汇总](https://priceai.club/open-data)（与 aiprice.club 同团队同数据；不提供逐商户标价或最高报价），[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)，归属原发布方。每小时执行一次，记录源更新时间、实际采样价格和独立的综合/直充/质保序列，不使用虚构历史。一点仅显示一点；未及时更新保留最后有效值并提示。
- 12 个严格匹配的标准订阅卡增加美国网页版官方月付价参考线；2026-12-23 核对官方厂商页面，美元按原附件 6.70 CNY/USD 估算折算（2026-12-22），不是实时汇率、含税价或成交价。不匹配的 13 项不绘制虚假官价。
- PriceAI.cc 与 hmd.ngo 提供原站链接；不定时抓取未经许可的逐店数据、商家联系方式或受限历史。新增授权数据源后可实现相同时间序列适配。
- 用户自行追加的巡检 JSON 保存在浏览器本地，支持导出，不提交 GitHub。旧个人三站曲线保留在 `/personal.html`；旧 `?view=personal#market=...` 链接仍可迁移到该页面，片段数据不会发送服务器。新 `?view=cards#market=...` 链接把有限个人观察合并到原卡片的「三站观察」页签；使用同一浏览器本地存储，其他两站日期标为个人快照，不宣称实时自动同步。不同来源/交付口径和更新时间独立；只把 AI价网授权直充公开汇总自动接入其系列。

## 自动更新与部署

- `.github/workflows/update-prices.yml`：每小时第 17 分钟（UTC）运行，页面或采集器推送后也会触发，可手动触发；距上次联网检查不足一小时则跳过，避免超频。
- `collector/market_watch.py`：纯 Python 标准库，拉取获开放许可的市场汇总，增量写 `public/data/market.json`。
- `public/index.html`：新默认首页；每分钟读取同源 JSON，按对应公开产品数据更新卡内动态时间曲线，不依赖本地电脑运行。
- `public/personal.html`：上一版个人三站价格历史页面（本地数据）。
- Cloudflare Pages：保持项目和域名、框架 None、构建命令为空、发布目录 `public`；GitHub main 更新自动部署。Netlify 无变动。

本地预览：`cd public && python3 -m http.server 8080`。
GitHub Actions 需保留 Contents: write 权限。价格更新频率受源站发布时间及 GitHub 排队影响，不是逐秒实时行情；失败或没有新源时间不应增加伪造的时间点。

未经来源授权，不要克隆受限数据、绕过反爬、访问验证或复制私密信息。PriceAI.cc 数据政策：[DATA_LICENSE](https://github.com/dimthink/PriceAI/blob/main/DATA_LICENSE.md)，货名单：[引用说明](https://hmd.ngo/about)。
