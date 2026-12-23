# AI 订阅与商户比价聚合器（开源起步包）

基于 **GitHub Actions（定时任务）+ Python 标准库采集/SQLite/JSON 管道 + 极简静态前端（Cloudflare Pages / GitHub Pages 免费托管）** 的零成本自动更新架构，避开 Netlify 免费额度的构建次数/点数限制。

> **合规与伦理声明**：本仓库仅提供通用比价聚合框架、官方基准定价适配器与商户自提 Feed 导入示例。**请勿**将其用于绕过 CAPTCHA、反爬校验或克隆受限站点（例如 `priceai.cc` 的非克隆许可数据与 UI）。接入任何第三方数据源前，请务必检查目标站点的 `robots.txt`、API 服务条款与速率限制。

## 目录结构

```text
ai-price-aggregator/
├── .github/workflows/
│   └── update-prices.yml     # 每小时自动运行采集并提交 JSON / SQLite 快照
├── collector/
│   ├── collect.py            # 模块化 Python 3.11+ 采集、归类、风险评分与构建脚本
│   └── sample_feed.csv       # 商户自提 CSV Feed 示例文件
├── data/
│   └── prices.db             # 自动生成的 SQLite 数据库（可直接迁移至 Cloudflare D1）
├── public/
│   ├── index.html            # 极简瑞士/编辑风动态前端（自动 fetch ./data/prices.json）
│   └── data/
│       └── prices.json       # 前端直接消费的紧凑 JSON 快照（含 7 日走势 sparkline）
├── schema.sql                # SQLite / Cloudflare D1 完整建表语句
└── README.md                 # 部署与扩展指南
```

## 快速部署步骤（5 分钟上线）

### 1. 创建 GitHub 仓库并上传代码
1. 在 GitHub 新建一个仓库（例如 `ai-price-aggregator`），公开或私有均可。
2. 将本目录所有文件推送到 `main` 分支：
   ```bash
   git init
   git add .
   git commit -m "init: AI 订阅与商户比价聚合器起步包"
   git branch -M main
   git remote add origin https://github.com/<你的用户名>/ai-price-aggregator.git
   git push -u origin main
   ```

### 2. 开启 GitHub Actions 自动更新
1. 进入仓库 **Settings → Actions → General → Workflow permissions**。
2. 选择 **Read and write permissions** 并保存（允许 Action 自动提交更新后的 `public/data/prices.json`）。
3. 进入 **Actions** 标签页，选择 **Update AI Price Snapshot**，点击 **Run workflow** 手动测试首次运行。
4. 此后脚本将按 `.github/workflows/update-prices.yml` 中的 Cron（默认每小时第 17 分钟）自动执行，仅在数据有变化时提交。

### 3. 连接 Cloudflare Pages（免费额度极宽松）
1. 登录 Cloudflare Dashboard → **Workers & Pages → Create → Pages → Connect to Git**。
2. 选择你的 `ai-price-aggregator` 仓库。
3. 构建配置填写：
   - **Framework preset**：`None`
   - **Build command**：留空
   - **Build output directory**：`public`
4. 点击 **Save and Deploy**。此后每次 GitHub Actions 更新并推送 `public/data/prices.json`，Cloudflare Pages 会自动完成秒级全球部署（也可改用 GitHub Pages，将发布目录设为 `public`）。

### 4. 本地预览与调试
```bash
# 1. 语法检查与手动运行（联网拉取汇率，或加 --offline 使用回退汇率）
python3 -m py_compile collector/collect.py
python3 collector/collect.py --offline

# 2. 启动本地静态服务预览前端（直接双击 file:// 会受浏览器 fetch CORS 限制）
cd public && python3 -m http.server 8080
# 浏览器打开 http://localhost:8080
```

## 接入真实合规数据源

初始快照与默认采集中的示例商家、价格走势、联系方式均是演示数据，不是经过验证的实时商家报价；前端不提供示例购买链接。接入真实来源前不能将演示数据作为购买依据。

- **自定义商户 Feed**：编辑 `collector/sample_feed.csv`（或新增 `.json` / `.csv` 文件并通过 `--feed` 参数传入），支持商户主动提报。
- **合规公共 JSON 接口**：在 GitHub 仓库 **Settings → Secrets and variables → Actions → Variables** 添加 `PUBLIC_JSON_ENDPOINT`，脚本将自动调用 `PublicJsonEndpointAdapter`（内置超时与礼貌限速）。
- **关闭演示种子数据**：接入真实数据源后，在 `update-prices.yml` 中给 `collect.py` 加上 `--no-seed` 参数即可。

## 进阶扩展：Cloudflare D1 + Workers API（可选）

当报价规模超过 5,000 条或需要实时搜索/商户自助提交表单时，可平滑升级到 Cloudflare D1：

```bash
# 1. 创建 D1 数据库
wrangler d1 create ai-prices-db

# 2. 导入本仓库的 schema.sql
wrangler d1 execute ai-prices-db --file=schema.sql

# 3. 通过 Worker 暴露 GET /api/offers?category=ChatGPT&q=Plus&sort=price_asc 接口
```

前端只需把 `fetch('./data/prices.json')` 切换为 `fetch('https://你的域名/api/offers')`，无需改动页面布局与交互。


## 真实数据监控（第二次迭代）

- 使用 [PriceAI（priceai.club）的开放汇总](https://priceai.club/open-data)，CC BY 4.0，每小时一次，来源与 aiprice.club 同团队同数据。只展示标准产品报价汇总及实际采样走势，不能推断特定商家风险或联系方式。
- priceai.cc 与 hmd.ngo 仅提供来源入口；未经授权不复制逐条报价、商家明细及举报信息。不使用原站反爬绕过。
- 默认关闭演示数据；有明确授权、可核验的安全商户资料后可维护 collector/verified_merchants.csv。风险等级只作参考，不是安全担保。
- 真实汇率折算的历史从独立 data/prices-live.db 起步，不使用旧示例历史。失败保留最近有效汇总并显式标记；不凭空生成历史。


## 当前线上版本：商家优先（2026-12-23）

`public/data/prices.json` 当前为带原始来源、经营联系方式、风险依据、计费单位、地区及核查时间的独立第三方商家目录。官网直订价格不再展示或由生产工作流采集；此前官方价历史、SQLite 与示例适配器仅保留作为仓库历史/开发参考。目录人工逐项核查，不得把发布、刷新或重新部署时间冒充商家价格观测时间。没有公开价的商家显示询价；同产品同币种及计费单位才作价格比较。

GitHub Actions 每小时采集的是获得开放授权的市场汇总（`public/data/market.json`），而不是逐店实时报价。目录中的第三方商家来自独立经营页面，不宣称与三站名录互相对应；三站完整逐店数据未取得再发布许可。未获许可的商家供货接口不会自动抓取。授权后可增加独立适配器、保留历史并区分采集失败。风险标签是证据等级和实际限制提示，不等于担保。


## 指定三站数据接入范围（2026-12-23）

本站按用户要求只聚焦 priceai.cc、aiprice.club、hmd.ngo。旧独立经销商快照保留在 Git 历史中，不在新页面混充三站商家。当前公开目录中的三站授权逐店记录为 0。页面提供已核实的产品及原始比价目录链接，不能等同于本站已收录全部店铺。

- [PriceAI.cc 数据政策](https://github.com/dimthink/PriceAI/blob/main/DATA_LICENSE.md)：逐店名单、报价、历史和整理结果须取得授权后才能批量转载。
- [AI价网同源开放数据](https://priceai.club/open-data)：汇总 CC BY 4.0；逐店明细需另行商务合作，官方公开商务联系 QQ 2370767489。
- [货名单引用说明](https://hmd.ngo/about)：限引用且注明原链，不允许整站复制或商业转售；风险报告仅供独立核查，不将无举报解释成低风险。

可以向数据发布方申请带许可的 CSV/JSON：地区/币种/计费周期、产品类目、稳定店铺 ID、商品名称与原始链接、店铺公开商务联系链接、实际报价/库存、观测时间、授权字段和引用要求、允许的请求周期。不得收集私人联系人、账户凭据、验证绕过、非法商品或未经许可的举报详情。无法获得授权则保留来源入口和合法汇总，不展示虚构逐店数据。


## 原站自主采集（2026-12-23）

两家从货名单的少量公开来源入口发现的原站提供公开 JSON：`x-nan.com/bigejia.json` 与 `nidacheng.com/api/v1/public/products`。原站 robots.txt 已核查允许这些路径，两者实际 HTTP 200，分别返回 33 条、第一页 20 条（后者自报全目录 1406 条；没有抓取全部）。`collector/direct_watch.py` 每次先验证 robots 规则，不绕过拦截、登录或重定向，只观察精确列入白名单的普通套餐标价。首批 12 条来自两家商家，不代表合法授权或实际成交；两站其他商品涉及账号凭据或认证等风险，联系方式具体账号与购买链接不展示。来源、风险证据、币种、观测时间、库存状态与真实历史留存。读取失败保留旧数据并标记 stale，不假造价格。三站完整名录仍不复制。每小时与市场汇总一起计划采样，允许离线模式跳过原站。


## 最新方向：市场价格曲线（2026-12-23 13:00 北京时间）

用户要求停止逐店爬虫及商家目录扩充。生产 workflow 不再执行 collector/direct_watch.py；代码和既有记录保留在 Git 历史中。网站展示获 CC BY 授权的 AI价网同源市场汇总，独立记录 topup 与 warranty 的价格历史、源时间、样本数；两类有货数可能重叠，不直接合并。PriceAI.cc 与货名单的有限参考价供私人观察分析，不发布其完整数据集。无真实历史时不绘制假曲线。


## 三站个人价格曲线

公开站点仍仅自动发布已授权的 AI价网同源汇总。PriceAI.cc 与货名单的有限价格观察只在个人浏览器显示：打开通过私聊提供的 `#market=...` 快照链接或导入 JSON，数据由浏览器本地解析、去重和保存在 localStorage，不向服务器发送价格记录；导入成功后移除 URL fragment。支持导出本机 JSON、按产品查看三站相同人民币纵轴的各自观测曲线，单一数据点只显示点。快照格式 `{"v":1,"p":[产品名],"r":[[站点索引,产品索引,源时间Unix秒,核查时间Unix秒,人民币价格]]}`；站点索引依次为 PriceAI.cc、AI价网同源公开汇总、货名单。三个口径不同，不能混作同一曲线。不要将受限数据批量转发或公开发布。
