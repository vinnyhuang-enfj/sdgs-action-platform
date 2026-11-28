"""碳足跡盤查表：活動階段維護、連動選單、必填檢核、草稿／提交與後台評分。"""
import os
import tempfile
import unittest
from unittest.mock import patch

os.environ["DATABASE_PATH"] = ":memory:"
os.environ.pop("TURSO_DATABASE_URL", None)
os.environ.pop("TURSO_AUTH_TOKEN", None)

from fastapi.testclient import TestClient

from app import carbon_inventory as ci
from app import database
from app.academic_years import enroll, ensure_registry
from app.auth import create_access_token, hash_password
from app.main import app


class CarbonInventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        database.DB_PATH = os.path.join(self.temp.name, "ci.db")
        database._DB_INITIALIZED = False
        database.init_db()
        ci.reset_cache()
        with database.get_db() as conn:
            ci.ensure_tables(conn)
            for account_id, role in ((20, "admin"), (30, "viewer")):
                conn.execute("""INSERT INTO admin (id,name,email,phone,unit_code,unit_name,password_hash,role)
                    VALUES (?,?,?,?,?,?,?,?)""", (account_id, role, f"{role}@x.invalid", "0900", "U", "U",
                                                  hash_password("x"), role))
            conn.execute("""INSERT INTO student (id,name,email,phone,unit_code,unit_name,password_hash,role)
                VALUES (41,'沈先生','s@x.invalid','0911','-','佛光大學-圖書暨資訊處',?,'student')""", (hash_password("x"),))
            conn.execute("""INSERT INTO carbon_factors (name, coe, coe_text, unit, group_name, category_name)
                VALUES ('電力碳足跡(2021)', 0.606, '6.060E-01', '度(kwh)', '能源類', '能資源')""")
            conn.execute("""INSERT INTO carbon_factors (name, coe, coe_text, unit, group_name, category_name)
                VALUES ('紅茶', 2.5, '2.500E+00', '公斤(kg)', '食品類', '飲品')""")
        ensure_registry()
        enroll(1, 41, {"name": "沈先生", "unit_name": "佛光大學-圖書暨資訊處"})
        self.client = TestClient(app)
        self.seed = patch("app.main.ensure_users_seeded")
        self.seed.start()
        token = lambda i, n, e, r: {"Authorization": "Bearer " + create_access_token({"id": i, "name": n, "email": e, "role": r})}
        self.admin = token(20, "admin", "admin@x.invalid", "admin")
        self.viewer = token(30, "viewer", "viewer@x.invalid", "viewer")
        self.student = token(41, "沈先生", "s@x.invalid", "student")

    def tearDown(self):
        self.seed.stop()
        self.temp.cleanup()

    def stages(self):
        return self.client.get("/api/carbon-inventory/options", headers=self.student).json()["stages"]

    def item(self, stage_id, **extra):
        return {"stage_id": stage_id, "work_item": "線上籌備會", "group_name": "能源類", "category_name": "能資源",
                "factor_id": 1, "factor_name": "電力碳足跡(2021)", "coe": 0.606, "coe_text": "6.060E-01",
                "unit": "度(kwh)", "quantity": 4, "note": "", **extra}

    def payload(self, items, status="submitted"):
        return {"unit_name": "佛光大學-圖書暨資訊處", "start_date": "2026-11-01", "end_date": "2026-11-02",
                "activity_name": "淨灘", "status": status, "items": items}

    def test_default_stages_and_cascade(self):
        options = self.client.get("/api/carbon-inventory/options", headers=self.student).json()
        self.assertEqual([s["label"] for s in options["stages"]],
                         ["1. 前期策劃", "2. 準備階段", "3. 人員移動", "4. 活動當天", "5. 結束處理", "6. 其他物資"])
        self.assertEqual([g["name"] for g in options["groups"]], ["能源類", "食品類"])
        factors = self.client.get("/api/carbon-inventory/factors", params={"group": "能源類", "category": "能資源"},
                                  headers=self.student).json()["items"]
        self.assertEqual(factors[0]["coe"], 0.606)
        self.assertEqual(factors[0]["unit"], "度(kwh)")

    def test_required_fields_message_uses_row_number(self):
        stages = self.stages()
        blank = {"stage_id": stages[1]["id"], "note": "只有備註"}
        response = self.client.post("/api/carbon-inventories", headers=self.student,
                                    json=self.payload([self.item(stages[0]["id"]), blank]))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["detail"], "編號[2-1]該列標示 * 為必填，請填寫完整。")
        no_quantity = self.item(stages[0]["id"], quantity=None)
        response = self.client.post("/api/carbon-inventories", headers=self.student, json=self.payload([no_quantity]))
        self.assertEqual(response.json()["detail"], "編號[1-1]該列標示 * 為必填，請填寫完整。")
        # 草稿可暫存未完成的列
        draft = self.client.post("/api/carbon-inventories", headers=self.student, json=self.payload([blank], "draft"))
        self.assertEqual(draft.status_code, 200, draft.text)

    def test_submit_grade_and_stage_delete_protection(self):
        stages = self.stages()
        response = self.client.post("/api/carbon-inventories", headers=self.student,
                                    json=self.payload([self.item(stages[0]["id"]), self.item(stages[0]["id"], quantity=2)]))
        self.assertEqual(response.status_code, 200, response.text)
        inventory_id = response.json()["id"]
        self.assertAlmostEqual(response.json()["total_emission"], 3.636)
        detail = self.client.get(f"/api/carbon-inventories/{inventory_id}", headers=self.student).json()
        self.assertEqual([i["code"] for i in detail["items"]], ["1-1", "1-2"])

        listing = self.client.get("/api/admin/carbon-inventories", headers=self.admin).json()
        self.assertEqual(listing["total"], 1)
        masked = self.client.get("/api/admin/carbon-inventories", headers=self.viewer).json()
        self.assertNotEqual(masked["items"][0]["user_name"], "沈先生")
        self.assertEqual(self.client.put(f"/api/admin/carbon-inventories/{inventory_id}/grade", headers=self.viewer,
                                         json={"score": 90}).status_code, 403)
        graded = self.client.put(f"/api/admin/carbon-inventories/{inventory_id}/grade", headers=self.admin,
                                 json={"score": 92, "comment": "很好"})
        self.assertEqual(graded.status_code, 200, graded.text)
        again = self.client.put(f"/api/carbon-inventories/{inventory_id}", headers=self.student,
                                json=self.payload([self.item(stages[0]["id"])]))
        self.assertEqual(again.status_code, 400)

        used = self.client.delete(f"/api/admin/carbon-stages/{stages[0]['id']}", headers=self.admin)
        self.assertEqual(used.status_code, 400)
        self.assertIn("不可刪除", used.json()["detail"])
        free = self.client.delete(f"/api/admin/carbon-stages/{stages[5]['id']}", headers=self.admin)
        self.assertEqual(free.status_code, 200, free.text)
        listed = self.client.get("/api/admin/carbon-stages", headers=self.admin).json()["items"]
        self.assertEqual(len(listed), 5)
        self.assertFalse(listed[0]["deletable"])

    def test_stage_crud_and_viewer_read_only(self):
        created = self.client.post("/api/admin/carbon-stages", headers=self.admin, json={"name": "交通接駁"})
        self.assertEqual(created.status_code, 200, created.text)
        items = self.client.get("/api/admin/carbon-stages", headers=self.admin).json()["items"]
        self.assertEqual(items[-1]["label"], "7. 交通接駁")
        renamed = self.client.put(f"/api/admin/carbon-stages/{items[-1]['id']}", headers=self.admin,
                                  json={"name": "接駁交通", "sort_order": 0})
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(self.client.get("/api/admin/carbon-stages", headers=self.admin).json()["items"][0]["name"], "接駁交通")
        self.assertEqual(self.client.post("/api/admin/carbon-stages", headers=self.admin, json={"name": "準備階段"}).status_code, 400)
        self.assertEqual(self.client.post("/api/admin/carbon-stages", headers=self.viewer, json={"name": "X"}).status_code, 403)
        self.assertEqual(self.client.get("/api/admin/carbon-stages", headers=self.viewer).status_code, 200)

    def test_staff_cannot_fill_and_students_cannot_read_others(self):
        stages = self.stages()
        self.assertEqual(self.client.post("/api/carbon-inventories", headers=self.admin,
                                          json=self.payload([self.item(stages[0]["id"])])).status_code, 403)
        self.assertEqual(self.client.get("/api/admin/carbon-inventories", headers=self.student).status_code, 403)


if __name__ == "__main__":
    unittest.main()
