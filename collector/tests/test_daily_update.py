import copy,datetime as dt,json,unittest
from pathlib import Path
from unittest.mock import patch
import update_prices as u

class DailyTests(unittest.TestCase):
    def test_fx_changes_only_official(self):
        x=json.loads(u.PRICES_PATH.read_text())
        before=[(s["platLow"],s["platHigh"],copy.deepcopy(s["history"])) for s in x["skus"]]
        u.apply_fx_and_overrides(x,6.9,{})
        self.assertEqual(before,[(s["platLow"],s["platHigh"],s["history"]) for s in x["skus"]])
        self.assertTrue(u.validate_schema_and_attribution(x)["passed"])
        self.assertEqual(x["skus"][0]["usOff"],138.0)
    def test_actual_license_timestamp(self):
        x=json.loads(u.PRICES_PATH.read_text())
        before=copy.deepcopy(x["skus"][0]["points"])
        with patch.object(u,"MARKET_PATH") as f:
            f.read_text.return_value=json.dumps({"status":"ok","rows":[{"id":"gpt-plus","methods":{"topup":{"low_cny":24,"source_updated_at":"2026-12-23T06:00:00Z"}}}]})
            u.attach_licensed_summary(x,dt.datetime(2026,12,23,12,tzinfo=dt.timezone.utc))
        self.assertEqual(x["skus"][0]["licensedSummary"]["observedAt"],"2026-12-23T06:00:00Z")
        self.assertEqual(x["skus"][0]["licensedSummary"]["lowCny"],24)
        self.assertEqual(before,x["skus"][0]["points"])
        self.assertNotIn("licensedSummary",x["skus"][1])
if __name__=="__main__": unittest.main()
