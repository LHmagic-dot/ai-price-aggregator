import json
import tempfile
import unittest
from pathlib import Path
from direct_watch import normalize,refresh,robots_allows

def xfeed(title="Suno AI 音乐 Pro · 正常订阅",price=95):
    return {"format":"bigejia.v1","currency":"CNY","items":[
        {"id":"suno-1","title":title,"price":price,"status":"in_stock"},
        {"id":"private-account","title":"账户","price":1,"status":"in_stock"}]}
def nfeed():
    return {"status_code":0,"pagination":{"total":1406},"data":[
        {"id":34,"title":{"zh-CN":"【美国】ChatGPT Plus"},"price_amount":"160.00","stock_status":"in_stock"},
        {"id":3,"title":{"zh-CN":"Codex Go"},"price_amount":"40","stock_status":"in_stock"}]}
class DirectTests(unittest.TestCase):
    def test_robots_exact(self):
        rules="User-agent: *\nDisallow: /api/\nAllow: /api/v1/public/products$\nAllow: /api/v1/public/products?\nAllow: /api/v1/public/products/"
        self.assertTrue(robots_allows(rules,"https://nidacheng.com/api/v1/public/products"))
        self.assertFalse(robots_allows(rules,"https://nidacheng.com/api/v1/private"))
        self.assertTrue(robots_allows(rules,"https://nidacheng.com/api/v1/public/products?page=1"))
    def test_select_and_history(self):
        rows,report=normalize("xnan",xfeed(),{},"2026-12-23T00:00:00Z")
        self.assertEqual(len(rows),1)
        self.assertEqual(report["raw_page_rows"],2)
        self.assertEqual(rows[0]["price"],95)
        self.assertEqual(rows[0]["contactUrl"],"")
        self.assertIsNone(rows[0]["purchase_link"])
        second,_=normalize("xnan",xfeed(price=100),{rows[0]["id"]:rows[0]},"2026-12-23T01:00:00Z")
        self.assertEqual([r["price"] for r in second[0]["history"]],[95,100])
    def test_reject_credential_title(self):
        with self.assertRaises(ValueError): normalize("xnan",xfeed("Suno AI 音乐 Pro 成品号"),{},"x")
    def test_regional_filter(self):
        rows,report=normalize("nidacheng",nfeed(),{},"x")
        self.assertEqual([o["id"] for o in rows],["nidacheng:34"])
        self.assertEqual(report["catalog_reported_total"],1406)
    def test_failure_retains_last_good(self):
        with tempfile.TemporaryDirectory() as path:
            p=Path(path); target=p/"prices.json"; target.write_text('{"offers":[],"categories":[]}')
            (p/"xnan.json").write_text(json.dumps(xfeed()))
            (p/"nidacheng.json").write_text(json.dumps(nfeed()))
            old=refresh(target,p)
            (p/"xnan.json").write_text('{}')
            fresh=refresh(target,p)
            self.assertEqual(fresh["direct_reports"]["xnan"]["status"],"stale")
            row=next(o for o in fresh["offers"] if o["source_id"]=="xnan")
            self.assertEqual(row["observed_at"],old["offers"][0]["observed_at"])
            self.assertEqual(row["status"],"stale")
if __name__=="__main__":unittest.main()
