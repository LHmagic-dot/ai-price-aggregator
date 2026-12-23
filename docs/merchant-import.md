# 三站授权商家报价批量导入

`collector/import_merchant_quotes.mjs` 仅处理已经取得授权的 JSON/CSV 报价导出，不访问网站、不绕过频控、不自动取得授权。

CSV 标题：
```
source,sku,merchant,scope,cny,currency,stock,source_at,url
```

来源限定 priceai.cc、aiprice.club、hmd.ngo；每条应包含明确来源商品页、在售状态、CNY标价、原站时间及交付范围。源时间不能用本地导入时间替代。按来源、SKU、商家与交付范围去重，新源时间替换该报价旧值，按产品轮转取样，最多每站667。其他字段（包括联系方式）不写入页面数据。任何未知/不合规条目拒绝整个导入；保留原数据。

在取得相应来源的明确使用授权后，调用：
```sh
node collector/import_merchant_quotes.mjs authorized-export.csv public/data/merchant-observations.json --authorized=priceai.cc --authorized=aiprice.club --authorized=hmd.ngo
```

参数仅是操作员对已经获得授权的确认，不代表程序申请或获得了授权。公开汇总、人工有限引用、独立商家报价三类不混计。没有明细时不生成样本。当前15条为原有实地页面观察；2,100条测试数据仅验证代码，不写入项目价格数据。
