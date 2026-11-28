"""碳足跡排放係數（CFP_P_02）批次下載：分頁、重試、欄位清理、整批寫入與權限。"""
import os
import tempfile
import unittest
from unittest.mock import patch

os.environ["DATABASE_PATH"] = ":memory:"
os.environ.pop("TURSO_DATABASE_URL", None)
os.environ.pop("TURSO_AUTH_TOKEN", None)

import requests
from fastapi.testclient import TestClient
from app import carbon_factors as cfp
from app import database
from app.auth import create_access_token, hash_password
from app.main import app


NAMES = ["係數", "黃豆", "電力", "牛奶"]


def fake_record(i, year=2025):
    return {"name": f"{NAMES[i % 4]}{i}", "coe": f"{i}.5", "unit": "公斤(kg)", "departmentname": "環境部",
            "announcementyear": str(year), "Scpoe3_ISO": "類別1", "scpoe3_GHG": "Category 1"}


class FakeResponse:
    def __init__(self, status, payload=None):
        self.status_code, self._payload = status, payload
        self.ok = 200 <= status < 300

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, total=1188, fail_first=0):
        self.total, self.fail_first, self.calls = total, fail_first, []

    def get(self, url, params=None, timeout=None, headers=None):
        self.calls.append(dict(params))
        if self.fail_first:
            self.fail_first -= 1
            return FakeResponse(503)
        start, limit = params["offset"], params["limit"]
        records = [fake_record(i) for i in range(start, min(start + limit, self.total))]
        records[0:1] = [{**records[0], "announcementyear": "2026"}] if start == 0 and records else records[0:1]
        return FakeResponse(200, {"records": records})


class CleaningTests(unittest.TestCase):
    def test_numbers_are_converted_safely(self):
        self.assertEqual(cfp.to_number("4.240E+00"), 4.24)
        self.assertEqual(cfp.to_number("1,234.5"), 1234.5)
        self.assertIsNone(cfp.to_number(""))
        self.assertIsNone(cfp.to_number("無資料"))
        self.assertEqual(cfp.to_number("約 3.2 公斤"), 3.2)
        self.assertEqual(cfp.to_year("2026"), 2026)
        self.assertIsNone(cfp.to_year("N/A"))

    def test_scope3_field_spelling_and_case_are_normalized(self):
        r = cfp.normalize_record({"Name": "黃豆", "COE": "4.24", "Scpoe3_iso": "類別1", "SCPOE3_GHG": "Cat 1",
                                  "announcementYear": "2026", "unit": "公斤"})
        self.assertEqual((r["name"], r["coe"], r["scope3_iso"], r["scope3_ghg"], r["announcement_year"]),
                         ("黃豆", 4.24, "類別1", "Cat 1", 2026))


class CategoryTests(unittest.TestCase):
    def test_most_specific_keyword_wins(self):
        cases = {"黃豆": "穀豆類及其加工品", "電力": "能資源", "電子元件": "電機＆電子", "自來水": "能資源",
                 "冷凍魚(水產品)": "水產品及其加工品", "醬油": "醬油及調味品", "柴油": "能資源",
                 "柴油貨車運輸": "運輸服務", "衛生紙": "紙", "印刷電路板PCB": "電機＆電子", "不知名品項": "其他"}
        for name, category in cases.items():
            self.assertEqual(cfp.classify({"name": name})[1], category, name)

    def test_category_field_from_api_takes_priority(self):
        self.assertEqual(cfp.classify({"name": "黃豆", "raw": {"classname": "飲品"}}), ("食品類", "飲品"))


class FetchTests(unittest.TestCase):
    def test_pagination_fetches_every_record(self):
        session = FakeSession(total=1188)
        records = cfp.fetch_all(key="k", session=session)
        self.assertEqual(len(records), 1188)
        self.assertEqual([c["offset"] for c in session.calls], [0, 1000])
        self.assertTrue(all(c["limit"] == 1000 and c["format"] == "json" for c in session.calls))

    def test_exact_multiple_of_limit_stops_on_empty_page(self):
        session = FakeSession(total=2000)
        self.assertEqual(len(cfp.fetch_all(key="k", session=session)), 2000)
        self.assertEqual([c["offset"] for c in session.calls], [0, 1000, 2000])

    @patch("app.carbon_factors.time.sleep")
    def test_retries_with_exponential_backoff_on_5xx(self, sleep):
        session = FakeSession(total=10, fail_first=2)
        self.assertEqual(len(cfp.fetch_all(key="k", session=session)), 10)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [1, 2])

    @patch("app.carbon_factors.time.sleep")
    def test_gives_up_after_three_retries(self, sleep):
        session = FakeSession(total=10, fail_first=10)
        with self.assertRaises(cfp.CarbonFactorError):
            cfp.fetch_all(key="k", session=session)
        self.assertEqual(len(session.calls), 4)

    def test_missing_api_key_is_reported_clearly(self):
        with patch.dict(os.environ, {"MOENV_API_KEY": ""}):
            with self.assertRaisesRegex(cfp.CarbonFactorError, "MOENV_API_KEY"):
                cfp.api_key()


class EndpointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        database.DB_PATH = os.path.join(self.temp.name, "cfp.db")
        database._DB_INITIALIZED = False
        database.init_db()
        with database.get_db() as conn:
            for account_id, role in ((20, "admin"), (30, "viewer")):
                conn.execute("""INSERT INTO admin (id,name,email,phone,unit_code,unit_name,password_hash,role)
                    VALUES (?,?,?,?,?,?,?,?)""", (account_id, role, f"{role}@x.invalid", "0900", "U", "U",
                                                  hash_password("x"), role))
        self.client = TestClient(app)
        self.seed = patch("app.main.ensure_users_seeded")
        self.seed.start()
        self.admin = {"Authorization": "Bearer " + create_access_token({"id": 20, "name": "admin", "email": "admin@x.invalid", "role": "admin"})}
        self.viewer = {"Authorization": "Bearer " + create_access_token({"id": 30, "name": "viewer", "email": "viewer@x.invalid", "role": "viewer"})}

    def tearDown(self):
        self.seed.stop()
        self.client.close()
        self.temp.cleanup()

    def sync(self, total=1188, headers=None):
        with patch.dict(os.environ, {"MOENV_API_KEY": "test-key"}), \
             patch("app.carbon_factors.requests.Session", lambda: FakeSession(total=total)):
            return self.client.post("/api/admin/carbon-factors/sync", headers=headers or self.admin)

    def test_sync_then_list_with_filters(self):
        empty = self.client.get("/api/admin/carbon-factors", headers=self.admin).json()
        self.assertEqual((empty["all_total"], empty["updated_at"]), (0, None))
        response = self.sync()
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual((body["total"], body["latest_year"]), (1188, 2026))
        self.assertRegex(body["updated_at"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
        data = self.client.get("/api/admin/carbon-factors?page_size=50", headers=self.admin).json()
        self.assertEqual((data["all_total"], data["total"], len(data["items"])), (1188, 1188, 50))
        self.assertEqual(data["updated_at"], body["updated_at"])
        groups = [g["name"] for g in data["options"]]
        self.assertEqual(groups, ["能源類", "材料類", "食品類", "服務類", "其他"])
        food = next(g for g in data["options"] if g["name"] == "食品類")
        self.assertIn("穀豆類及其加工品", [c["name"] for c in food["categories"]])
        self.assertEqual(food["count"], 594)  # 黃豆 297 + 牛奶 297
        beans = self.client.get("/api/admin/carbon-factors?group=食品類&category=穀豆類及其加工品",
                                headers=self.admin).json()
        self.assertEqual(beans["total"], 297)
        self.assertTrue(all(i["name"].startswith("黃豆") for i in beans["items"]))
        energy = self.client.get("/api/admin/carbon-factors?group=能源類", headers=self.admin).json()
        self.assertEqual(energy["total"], 297)
        found = self.client.get("/api/admin/carbon-factors?q=牛奶1187", headers=self.admin).json()
        self.assertEqual(found["total"], 1)
        self.assertEqual(found["items"][0]["coe"], 1187.5)
        self.assertEqual((found["items"][0]["group_name"], found["items"][0]["category_name"]),
                         ("食品類", "乳品及其加工品"))

    def test_resync_replaces_instead_of_duplicating(self):
        self.sync(total=1188)
        self.sync(total=900)
        data = self.client.get("/api/admin/carbon-factors", headers=self.admin).json()
        self.assertEqual(data["all_total"], 900)

    def test_failed_download_keeps_existing_data(self):
        self.sync(total=50)
        with patch.dict(os.environ, {"MOENV_API_KEY": "test-key"}), \
             patch("app.carbon_factors.requests.Session", lambda: FakeSession(total=10, fail_first=99)), \
             patch("app.carbon_factors.time.sleep"):
            response = self.client.post("/api/admin/carbon-factors/sync", headers=self.admin)
        self.assertEqual(response.status_code, 502)
        self.assertEqual(self.client.get("/api/admin/carbon-factors", headers=self.admin).json()["all_total"], 50)

    def test_viewer_can_view_but_not_download(self):
        self.sync(total=20)
        self.assertEqual(self.client.get("/api/admin/carbon-factors", headers=self.viewer).status_code, 200)
        response = self.sync(total=30, headers=self.viewer)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.get("/api/admin/carbon-factors", headers=self.admin).json()["all_total"], 20)


if __name__ == "__main__":
    unittest.main()
