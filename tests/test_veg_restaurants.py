"""蔬食餐廳情報站：綠・蔬食評鑑指南爬蟲解析、批次下載與複合查詢。"""
import os
import tempfile
import unittest
from unittest.mock import patch

os.environ["DATABASE_PATH"] = ":memory:"
for key in ("TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN"):
    os.environ.pop(key, None)

from fastapi.testclient import TestClient

from app import database, veg_restaurants as vr
from app.auth import create_access_token, hash_password
from app.main import app


def post_page(title, content):
    return (f"<html><body><h1 style='margin-bottom:0'>{title}</h1><p>分類：</p>"
            f'<div class="colibri-post-content h-global-transition-all">{content}'
            "<div id='jp-relatedposts' class='jp-relatedposts'><h3>相關</h3></div>"
            '<nav class="navigation post-navigation" aria-label="文章導覽"><h2 class="screen-reader-text">文章導覽</h2></nav>'
            "</div></body></html>")


# 取自實際網頁（圖片已移除）
FOLDIE = post_page("foldie 蔬食餐酒館", """
<h2 class="has-colibri-color-5-color">期望未來能聽到消費者不只想吃台菜、川菜、粵菜，「而是把蔬食作為一種菜系選擇。」</h2>
<div class="wp-block-columns"><div class="wp-block-column"><blockquote><p><span>希望營造一個沒有壓力，又能享受精緻蔬食的環境</span></p></blockquote></div>
<div class="wp-block-column"><p style="text-align: center;">&nbsp;<img src="x.jpg"><br><span style="font-size: 14pt;">+886 2 8773-6020<br>台北市大安區忠孝東路四段205巷7弄11號<br></span></p></div></div>""")
CHAO = post_page("Chao・炒炒蔬食熱炒", """
<h2 class="has-black-color">創作多元亞洲菜系美食，能體現到不吃肉也可以吃到的澎派熱炒美味，深受葷食者的喜愛。</h2>
<div class="wp-block-columns"><div class="wp-block-column"><p style="font-size: 14pt;"><span class="WdYUQQ">熱炒-代表著台灣特色<br>可以把心聚在一起</span></p></div>
<div class="wp-block-column"><p style="text-align: center;"><img src="x.jpg"></p>
<p style="text-align: center; font-size: 14pt;">+886 2 2775-3005<br><span class="WdYUQQ">台北市大安區大安路<br>一段52巷21號</span></p></div></div>""")
ANJALI = post_page("Anjali Café &#038; Yoga 植物飲食瑜伽聚落", """
<div class="wp-block-columns"><div class="wp-block-column"><p style="font-size: 14pt;">店名「anjali」源自梵文，為雙手合十之意，也意味著陰陽能量在我們中脈聚合的平衡與和諧。</p></div>
<div class="wp-block-column"><p style="text-align: center;"><img src="x.jpg"><br /><span><span class="WdYUQQ"><span>+886 3 658-7786</span><br /><span>新竹縣竹北市自強五路126號</span></span></span></p></div></div>""")
VERDURE = post_page("斐得蔬食Verdure", """
<h2>打破傳統蔬食及素食觀念，以五辛、蛋奶、純素為主，店家自製醬料、手作食材，將中西式食材元素來入菜。</h2>
<div class="wp-block-columns"><div class="wp-block-column"><p>店內提供多樣的創意義式料料理、燉飯、薄餅及手沖咖啡、飲品等！</p><p>分店資訊：</p>
<ol><li>台北松山店     :台北市松山區民權東路三段160巷1-2號 ， 訂位專線：02-25475989</li></ol></div>
<div class="wp-block-column"><p style="text-align: center;"><img src="x.jpg"><br><span><span class="WdYUQQ"><span>+886 4 2375-1239&nbsp;<br>台中市西區美村路一段488號<br></span></span></span></p></div></div>""")


def card(post_id, classes, title):
    return (f'<div   class="h-column h-column-container d-flex h-col-lg-4 post-{post_id} post type-post status-publish {classes} masonry-item">'
            f'<a href="https://ipuregreen.org/veg/?p={post_id}" title="{title}"><img></a></div>')


TAG_CLOUD = ('<a href="https://ipuregreen.org/veg/?tag=tpe" class="tag-cloud-link">台北</a>'
             '<a href="https://ipuregreen.org/veg/?tag=hsh" class="tag-cloud-link">新竹</a>'
             '<a href="https://ipuregreen.org/veg/?tag=txg" class="tag-cloud-link">台中</a>')
LISTINGS = {
    1940: card(4268, "category-3star tag-3star2025 tag-tpe", "foldie 蔬食餐酒館") + TAG_CLOUD,
    1956: card(4356, "category-2star tag-2star2023 tag-2star2025 tag-txg", "斐得蔬食Verdure")
          + card(9999, "category-2star tag-2star2021 tag-tpe", "只在 2021 年獲評") + TAG_CLOUD,
    1972: card(600, "category-1star tag-1star2021 tag-1star2023 tag-1star2025 tag-tpe", "Chao")
          + card(4316, "category-1star tag-1star2025 tag-hsh", "Anjali") + TAG_CLOUD,
}
POSTS = {4268: FOLDIE, 4356: VERDURE, 600: CHAO, 4316: ANJALI}


class FakeResponse:
    def __init__(self, text, status=200):
        self.text, self.status_code, self.ok, self.encoding = text, status, status < 400, "utf-8"


class FakeSession:
    def __init__(self, broken=None):
        self.urls, self.broken = [], broken

    def get(self, url, timeout=None, headers=None):
        self.urls.append(url)
        if self.broken and self.broken in url:
            return FakeResponse("", 404)
        key = int(url.rsplit("=", 1)[1])
        if "page_id=" in url:
            return FakeResponse(LISTINGS[key])
        return FakeResponse(POSTS[key])


class ParserTests(unittest.TestCase):
    def test_post_fields(self):
        foldie = vr.parse_post(FOLDIE)
        self.assertEqual(foldie["phone"], "02-8773-6020")
        self.assertEqual(foldie["address"], "台北市大安區忠孝東路四段205巷7弄11號")
        self.assertTrue(foldie["description"].startswith("期望未來能聽到消費者"))
        chao = vr.parse_post(CHAO)
        self.assertEqual(chao["address"], "台北市大安區大安路一段52巷21號")  # 換行拆成兩行的地址
        anjali = vr.parse_post(ANJALI)
        self.assertEqual(anjali["name"], "Anjali Café & Yoga 植物飲食瑜伽聚落")
        self.assertEqual((anjali["phone"], anjali["address"]), ("03-658-7786", "新竹縣竹北市自強五路126號"))
        self.assertTrue(anjali["description"].startswith("店名「anjali」"))  # 沒有標語時用第一段
        verdure = vr.parse_post(VERDURE)
        self.assertEqual((verdure["phone"], verdure["address"]), ("04-2375-1239", "台中市西區美村路一段488號"))

    def test_helpers(self):
        self.assertEqual(vr.split_address("新竹縣竹北市自強五路126號"), ("新竹縣", "竹北市"))
        self.assertEqual(vr.split_address("臺中市大忠南街91號1樓"), ("台中市", ""))
        self.assertEqual(vr.normalize_phone("+886 928 328-693"), "0928-328-693")
        self.assertEqual(vr.normalize_phone("+886-2-27610269"), "02-27610269")
        self.assertEqual(vr.classify("foldie 蔬食餐酒館", ""), "餐酒館")
        self.assertEqual(vr.classify("養心茶樓-台北中山", ""), "港式飲茶")
        self.assertEqual(vr.classify("曙光居", "家庭風味"), "綜合蔬食")
        cards, tags = vr.parse_listing(LISTINGS[1956])
        self.assertEqual([c["post_id"] for c in cards], [4356])  # 2021 年的餐廳不列入
        self.assertEqual((cards[0]["star"], cards[0]["city_tag"], tags["tpe"]), (2, "台中", "台北"))

    def test_fetch_all(self):
        records = vr.fetch_all(session=FakeSession())
        self.assertEqual([(r["star"], r["name"]) for r in records][0], (3, "foldie 蔬食餐酒館"))
        self.assertEqual(len(records), 4)
        anjali = next(r for r in records if r["post_id"] == 4316)
        self.assertEqual((anjali["city"], anjali["district"], anjali["evaluation_year"], anjali["category"]),
                         ("新竹縣", "竹北市", 2025, "咖啡輕食"))
        with self.assertRaises(vr.VegGuideError):
            vr.fetch_all(session=FakeSession(broken="p=600"))


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        database.DB_PATH = os.path.join(self.temp.name, "veg.db")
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
        empty = self.client.get("/api/admin/veg-restaurants", headers=self.admin).json()
        self.assertEqual((empty["total"], empty["updated_at"]), (0, None))
        with patch.object(vr.requests, "Session", lambda: FakeSession()):
            r = self.client.post("/api/admin/veg-restaurants/sync", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("共 4 間", r.json()["message"])
        data = self.client.get("/api/admin/veg-restaurants", headers=self.admin).json()
        self.assertEqual((data["total"], data["all_total"]), (4, 4))
        self.assertTrue(data["updated_at"])
        self.assertEqual(data["options"]["cities"], ["台中市", "台北市", "新竹縣"])
        counts = data["options"]["category_counts"]
        self.assertEqual(sum(counts.values()), 4)
        self.assertEqual(data["options"]["categories"], sorted(counts, key=lambda c: (-counts[c], c)))
        self.assertEqual(data["options"]["districts"]["台北市"], ["大安區"])
        q = lambda **kw: self.client.get("/api/admin/veg-restaurants", params=kw, headers=self.admin).json()
        self.assertEqual([i["name"] for i in q(star=1, city="台北市")["items"]], ["Chao・炒炒蔬食熱炒"])
        self.assertEqual(q(phone="0287736020")["total"], 1)
        self.assertEqual(q(address="忠孝東路", description="蔬食", evaluation_year=2025)["total"], 1)
        self.assertEqual(q(name="斐得", district="西區", category="義式／西式料理")["total"], 1)
        self.assertEqual(q(name="不存在")["total"], 0)
        # 下載失敗時保留原本資料；檢視帳號不能批次下載
        with patch.object(vr.requests, "Session", lambda: FakeSession(broken="page_id=1956")):
            self.assertEqual(self.client.post("/api/admin/veg-restaurants/sync", headers=self.admin).status_code, 502)
        self.assertEqual(q()["total"], 4)
        self.assertEqual(self.client.post("/api/admin/veg-restaurants/sync", headers=self.viewer).status_code, 403)


class DatabaseTests(unittest.TestCase):
    def test_uses_vegetarian_restaurant_turso_database(self):
        class FakeConn:
            def __init__(self, url, token):
                self.url, self.token, self.closed, self.sql = url, token, False, []

            def cursor(self):
                conn = self

                class Cursor:
                    def execute(self, sql, params=()):
                        conn.sql.append(sql)
                        return self
                return Cursor()

            def close(self):
                self.closed = True

        env = {"VEG_DATABASE_URL": "libsql://veg.example", "VEG_AUTH_TOKEN": "t"}
        with patch.dict(os.environ, env), patch.object(vr, "TursoConnection", FakeConn):
            with vr.get_veg_db() as conn:
                self.assertEqual((conn.url, conn.token), ("libsql://veg.example", "t"))
                self.assertTrue(any("veg_restaurants" in sql for sql in conn.sql))
        self.assertTrue(conn.closed)
        with patch.dict(os.environ, {"VERCEL": "1"}), self.assertRaises(vr.VegGuideError):
            with vr.get_veg_db():
                pass


if __name__ == "__main__":
    unittest.main()
