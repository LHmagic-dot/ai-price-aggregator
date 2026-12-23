import json
import tempfile
import unittest
from pathlib import Path
import market_watch as m

def at(hour): return f"2026-12-23T{hour:02d}:00:00Z"
def feed(hour, p=22, observed=None, row_hour=None, methods=True):
    row = dict(id="gpt-plus",name="ChatGPT Plus",lowest=p,inStockShops=3,updatedAt=at(row_hour if row_hour is not None else hour))
    if methods: row["byDelivery"]={"topup":{"lowest":p+1,"shops":2},"warranty":{"lowest":p+2,"shops":1}}
    if observed=="missing": row.pop("updatedAt")
    return {"currency":"CNY","license":"CC BY 4.0","updatedAt":at(hour),"plans":[row]}
def add_other(f):
    f["plans"].append({"id":"gpt-go","lowest":10,"inStockShops":3,"updatedAt":f["updatedAt"]})
    return f
class TestHistory(unittest.TestCase):
    def test_initial_exact(self):
        r=m.normalize(feed(10),{})["rows"][0]
        self.assertEqual(r["history"],[{"at":at(10),"low_cny":22}]);self.assertEqual(r["methods"]["warranty"]["history"][0]["low_cny"],24);self.assertEqual(r["methods"]["topup"]["low_cny"],23)
    def test_multiple_delivery_methods_not_combined(self):
        f=feed(10);f["plans"][0]["byDelivery"].update({"cdk":{"lowest":20,"shops":4},"seat":{"lowest":12,"shops":2},"account":{"lowest":16,"shops":1},"invite":{"lowest":3,"shops":1}})
        a=m.normalize(f,{})
        self.assertEqual(set(a["rows"][0]["methods"]),set(m.DELIVERY_METHODS))
        self.assertEqual(a["coverage"]["current_delivery_group_count"],6)
        self.assertEqual(a["coverage"]["retained_group_observations"],6)
        self.assertEqual(a["rows"][0]["low_cny"],22)
        b=m.normalize(f,a)
        self.assertEqual(b["coverage"]["retained_group_observations"],6)
    def test_archive_counted_once_and_expanded_catalog(self):
        f=feed(10); f["plans"].append({"id":"runway","name":"Runway","lowest":55,"inStockShops":4,"updatedAt":at(10),"byDelivery":{"cdk":{"lowest":55,"shops":4}}})
        a=m.normalize(f,{})
        self.assertEqual(a["coverage"]["retained_group_observations"],3)
        self.assertEqual(a["coverage"]["group_observation_target"],2001)
        b=m.normalize(feed(11,methods=False),a)
        self.assertEqual(b["coverage"]["current_delivery_group_count"],0)
        self.assertEqual(b["coverage"]["retained_group_observations"],3)
        c=m.normalize(feed(12),b)
        self.assertEqual(c["coverage"]["retained_group_observations"],5)
        self.assertEqual(m.normalize(feed(12),c)["coverage"]["retained_group_observations"],5)
    def test_distinct_or_equal(self):
        old=m.normalize(feed(10),{}); a=m.normalize(feed(11,20),old); b=m.normalize(feed(11,20),a); self.assertEqual(a["rows"],b["rows"])
        self.assertEqual([x["low_cny"] for x in b["rows"][0]["history"]],[22,20])
    def test_source_correction(self):
        a=m.normalize(feed(10),{}); b=m.normalize(feed(10,19),a); r=b["rows"][0]; self.assertEqual(r["history"],[{"at":at(10),"low_cny":19}]);self.assertEqual(r["methods"]["warranty"]["history"],[{"at":at(10),"low_cny":21}])
    def test_no_plan_regression(self):
        a=m.normalize(feed(10),{});b=m.normalize(add_other(feed(11,11,row_hour=9)),a);self.assertEqual([r["id"] for r in b["rows"]],["gpt-go"]);self.assertEqual(b["history_archive"]["gpt-plus"]["history"],a["rows"][0]["history"])
    def test_no_poll_as_source(self):
        a=m.normalize(feed(10),{});b=m.normalize(add_other(feed(11,99,observed="missing")),a);self.assertEqual([r["id"] for r in b["rows"]],["gpt-go"]);self.assertEqual(b["history_archive"]["gpt-plus"]["history"],a["rows"][0]["history"])
    def test_missing_method_and_no_false_quote(self):
        a=m.normalize(feed(10),{}); b=m.normalize(feed(11,18,methods=False),a)
        self.assertEqual(b["rows"][0]["methods"],{}); self.assertEqual(b["history_archive"]["gpt-plus"]["methods"]["topup"],a["rows"][0]["methods"]["topup"]["history"])
        c=m.normalize(feed(12,19),b); self.assertEqual(c["history_archive"],{})
        self.assertEqual([p["at"] for p in c["rows"][0]["methods"]["warranty"]["history"]],[at(10),at(12)])
    def test_missing_plan_restored(self):
        a=m.normalize(add_other(feed(10)),{});f=add_other(feed(11)); f["plans"]=f["plans"][1:]; b=m.normalize(f,a)
        self.assertEqual([r["id"] for r in b["rows"]],["gpt-go"])
        self.assertEqual(b["history_archive"]["gpt-plus"]["history"],[{"at":at(10),"low_cny":22}])
        c=m.normalize(add_other(feed(12,20)),b); r=next(r for r in c["rows"] if r["id"]=="gpt-plus")
        self.assertEqual(c["history_archive"],{});self.assertEqual(r["history"],[{"at":at(10),"low_cny":22},{"at":at(12),"low_cny":20}]);self.assertEqual(len(r["methods"]["topup"]["history"]),2)
    def test_regressed_batch_rejected(self):
        with self.assertRaises(ValueError):m.normalize(feed(9),m.normalize(feed(10),{}))
    def test_failure_retains_last_good(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); src=root/"fixture.json";src.write_text(json.dumps(feed(10)));dest=root/"market.json"
            a=m.refresh(dest,fixture=src);b=m.refresh(dest,offline=True);self.assertEqual(b["status"],"stale");self.assertEqual(b["rows"],a["rows"]);self.assertEqual(b["source_updated_at"],at(10))
if __name__=="__main__":unittest.main()
