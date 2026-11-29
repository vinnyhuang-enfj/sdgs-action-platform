"""蔬食餐廳情報站［全台蔬食餐廳］：觀光署蔬食餐廳開放資料下載、解析與複合查詢。"""
import io
import os
import tempfile
import unittest
import zipfile
from unittest.mock import patch

os.environ["DATABASE_PATH"] = ":memory:"
for key in ("TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN", "VEG_DATABASE_URL", "VEG_AUTH_TOKEN"):
    os.environ.pop(key, None)

from fastapi.testclient import TestClient

from app import database, veg_taiwan as vt
from app.auth import create_access_token, hash_password
from app.main import app

# 取自實際的觀光署「蔬食餐廳」中文版 CSV（含原始資料中欄位錯位、縣名省略的列）
CSV = ("客戶名稱,素食種類,服務語言,電話,縣市別,地址,交通,營業時間,消費價格,網址,座標位置\r\n"
       "極樂寺滴水坊,全素、奶蛋素,中文,( +886-2-2423-1141-8#505),基隆市,基隆市信義區信二路270號,基隆火車站徒步15分,07:00~21:30，週一休,約 NT$100 元,www.fgsthouse.com.tw,\"25.130659,121.747298\"\r\n"
       "SU 蔬食料理,全素、奶蛋素,中文、英文,( +886-2-2894-6428 ),臺北市,臺北市北投區光明路228號,捷運新北投站徒步4分,11:00~21:00,約 NT$230 元,www.su-veges.com,\"25.135874,121.505804\"\r\n"
       "Herban Kitchen & Bar二本餐廳,蔬食、部分餐點可改全素,中文、英文,(  +886-2-8773-7033,臺北市,臺北市大安區忠孝東路四段101巷27號,捷運忠孝敦化站徒步3分,12:00~23:00,約 NT$280 元,tripmoment.com/Trip/18285,\"25.042963,121.548166\"\r\n"
       "陶米人文蔬食,中式/歐式料理,英文( 略),-7651,彰化市,彰化市南郭路一段176 巷32 號,,,,,\"24.074053,120.547098\"\r\n"
       "津旺素食,素食簡餐,英文菜單,-2837,澎湖馬,澎湖馬公市三民路46 號,,,,,\"23.567383,119.568132\"\r\n"
       "臨海芋蔬坊,中式料理,英、日文, +886-82-373-587、+886-937-392-902,金門縣,金門縣金城鎮民權路30 巷3 弄1 號,,,,,\"24.432864,118.313333\"\r\n")


def make_zip():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("manifest.csv", "name,schema,description\r\n")
        archive.writestr(zipfile.ZipInfo("\xa4\xa4\xa4\xe5\xaa\xa9.csv"), CSV.encode("utf-8"))  # Big5 檔名
        archive.writestr("english.csv", '"客戶名稱","客戶名稱1"\r\n"SU 蔬食料理","Su Vegetarian"\r\n')
    return buffer.getvalue()


class FakeResponse:
    def __init__(self, content, status=200):
        self.content, self.status_code, self.ok = content, status, status < 400


class FakeSession:
    def __init__(self, content=None, status=200):
        self.content, self.status = content if content is not None else make_zip(), status

    def get(self, url, timeout=None, headers=None):
        assert url == vt.DOWNLOAD_URL
        return FakeResponse(self.content, self.status)


class ParserTests(unittest.TestCase):
    def test_parse(self):
        records = {r["name"]: r for r in vt.parse_csv(vt.extract_chinese_csv(make_zip()))}
        self.assertEqual(len(records), 6)
        jile = records["極樂寺滴水坊"]
        self.assertEqual((jile["city"], jile["district"], jile["phone"], jile["category"]),
                         ("基隆市", "信義區", "02-2423-1141-8#505", "全素、奶蛋素"))
        self.assertEqual(jile["description"], "消費：約 NT$100 元｜營業時間：07:00~21:30，週一休｜交通：基隆火車站徒步15分｜服務語言：中文")
        self.assertEqual((jile["latitude"], jile["website"]), (25.130659, "https://www.fgsthouse.com.tw"))
        self.assertEqual((records["SU 蔬食料理"]["city"], records["SU 蔬食料理"]["district"]), ("台北市", "北投區"))
        taomi = records["陶米人文蔬食"]
        self.assertEqual((taomi["city"], taomi["district"], taomi["phone"]), ("彰化縣", "彰化市", ""))
        self.assertEqual((records["津旺素食"]["city"], records["津旺素食"]["district"]), ("澎湖縣", "馬公市"))
        self.assertEqual(records["臨海芋蔬坊"]["phone"], "082-373-587、0937-392-902")
        self.assertEqual(records["臨海芋蔬坊"]["address"], "金門縣金城鎮民權路30巷3弄1號")

    def test_options_with_turso_rows(self):
        class TursoRow(dict):  # 線上 Turso 的資料列：可用索引取值，但逐一取值時拿到的是欄位名稱
            def __init__(self, values):
                super().__init__(zip(("category", "city", "district"), values))
                self.values_ = values

            def __getitem__(self, key):
                return self.values_[key] if isinstance(key, int) else super().__getitem__(key)

        rows = [TursoRow(("全素", "台北市", "大安區")), TursoRow(("全素、奶蛋素", "台北市", "北投區")),
                TursoRow(("全素", "基隆市", "信義區"))]
        with patch.object(vt, "run", lambda conn, sql, params=(): type("C", (), {"fetchall": lambda self: rows})()):
            options = vt.options(None)
        self.assertEqual(options["categories"], ["全素", "全素、奶蛋素"])
        self.assertEqual(options["districts"], {"台北市": ["北投區", "大安區"], "基隆市": ["信義區"]})

    def test_bad_download_keeps_data(self):
        with self.assertRaises(vt.VegGuideError):
            vt.fetch_all(session=FakeSession(content=b"not a zip"))
        with self.assertRaises(vt.VegGuideError):
            vt.fetch_all(session=FakeSession(status=404))


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        database.DB_PATH = os.path.join(self.temp.name, "vt.db")
        database._DB_INITIALIZED = False
        database.init_db()
        with database.get_db() as conn:
            conn.execute("""INSERT INTO admin (id,name,email,phone,unit_code,unit_name,password_hash,role)
                VALUES (20,'管理員','a@x.invalid','0900','U','U',?,'admin')""", (hash_password("x"),))
            conn.execute("""INSERT INTO admin (id,name,email,phone,unit_code,unit_name,password_hash,role)
                VALUES (21,'檢視者','v@x.invalid','0901','U','U',?,'viewer')""", (hash_password("x"),))
        self.client = TestClient(app)
        self.seed = patch("app.main.ensure_users_seeded")
        self.seed.start()
        token = lambda i, n, e, r: {"Authorization": "Bearer " + create_access_token({"id": i, "name": n, "email": e, "role": r})}
        self.admin = token(20, "管理員", "a@x.invalid", "admin")
        self.viewer = token(21, "檢視者", "v@x.invalid", "viewer")

    def tearDown(self):
        self.seed.stop()
        self.temp.cleanup()

    def test_sync_and_query(self):
        self.assertEqual(self.client.get("/api/admin/veg-taiwan", headers=self.admin).json()["total"], 0)
        self.assertEqual(self.client.post("/api/admin/veg-taiwan/sync", headers=self.viewer).status_code, 403)
        with patch.object(vt.requests, "Session", lambda: FakeSession()):
            r = self.client.post("/api/admin/veg-taiwan/sync", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("共 6 間", r.json()["message"])
        q = lambda **kw: self.client.get("/api/admin/veg-taiwan", params=kw, headers=self.admin).json()
        data = q()
        self.assertEqual((data["total"], data["all_total"]), (6, 6))
        self.assertTrue(data["updated_at"])
        self.assertEqual(data["options"]["categories"],
                         ["全素、奶蛋素", "中式/歐式料理", "中式料理", "素食簡餐", "蔬食、部分餐點可改全素"])
        self.assertEqual(data["options"]["category_counts"]["全素、奶蛋素"], 2)
        self.assertEqual(data["options"]["districts"]["台北市"], ["北投區", "大安區"])
        self.assertEqual(q(category="全素、奶蛋素")["total"], 2)
        self.assertEqual(q(category="全素")["total"], 0)
        self.assertEqual([i["name"] for i in q(city="台北市", district="北投區")["items"]], ["SU 蔬食料理"])
        self.assertEqual(q(phone="0228946428")["total"], 1)
        self.assertEqual(q(address="台北市大安區")["total"], 1)
        self.assertEqual(q(description="捷運", name="Herban")["total"], 1)
        # 下載失敗時保留原本資料
        with patch.object(vt.requests, "Session", lambda: FakeSession(content=b"x")):
            self.assertEqual(self.client.post("/api/admin/veg-taiwan/sync", headers=self.admin).status_code, 502)
        self.assertEqual(q()["total"], 6)


if __name__ == "__main__":
    unittest.main()
