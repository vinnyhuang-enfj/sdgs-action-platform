"""系統檢視員 (viewer)：後台所有資料可檢視，但不能新增、修改、刪除或編輯。"""
import os
import tempfile
import unittest
from unittest.mock import patch

os.environ["DATABASE_PATH"] = ":memory:"
os.environ.pop("TURSO_DATABASE_URL", None)
os.environ.pop("TURSO_AUTH_TOKEN", None)

from fastapi.testclient import TestClient
from app import database
from app.auth import create_access_token, hash_password, get_account_type
from app.main import app


class ViewerRoleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        database.DB_PATH = os.path.join(self.temp.name, "viewer.db")
        database._DB_INITIALIZED = False
        database.init_db()
        with database.get_db() as conn:
            cursor = conn.cursor()
            for account_id, name, email, role in ((20, "Admin", "admin", "admin"),
                                                  (30, "Viewer", "library@mail.fgu.edu.tw", "viewer")):
                cursor.execute("""INSERT INTO admin (id,name,email,phone,unit_code,unit_name,password_hash,role)
                    VALUES (?,?,?,?,?,?,?,?)""", (account_id, name, email, "039871000", "FGU", "佛光大學", hash_password("039871000"), role))
            cursor.execute("""INSERT INTO worksheets
                (user_id,user_name,unit_name,center_action,radial_data,tradeoff_data,chat_text,self_checks,commitment,account_type)
                VALUES (1,'Student','Test','Test','[]','[]','','[]','{}','student')""")
        self.client = TestClient(app)
        self.seed_patch = patch("app.main.ensure_users_seeded")
        self.seed_patch.start()
        self.admin = self.headers(20, "Admin", "admin", "admin")
        self.viewer = self.headers(30, "Viewer", "library@mail.fgu.edu.tw", "viewer")

    def tearDown(self):
        self.seed_patch.stop()
        self.client.close()
        self.temp.cleanup()

    @staticmethod
    def headers(account_id, name, email, role):
        return {"Authorization": "Bearer " + create_access_token({"id": account_id, "name": name, "email": email, "role": role})}

    def test_viewer_is_staff_account(self):
        self.assertEqual(get_account_type({"role": "viewer"}), "staff")

    def test_viewer_can_log_in_and_read_admin_pages(self):
        response = self.client.post("/api/auth/login", json={"account": "library@mail.fgu.edu.tw",
                                                             "password": "039871000", "account_type": "staff"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["user"]["role"], "viewer")
        for path in ("/api/admin/staff", "/api/admin/stats", "/api/admin/categories", "/api/admin/topics",
                     "/api/worksheets", "/api/auth/me"):
            response = self.client.get(path, headers=self.viewer)
            self.assertEqual(response.status_code, 200, path + " " + response.text)
        emails = [item["email"] for item in self.client.get("/api/admin/staff", headers=self.viewer).json()["items"]]
        self.assertIn("library@mail.fgu.edu.tw", emails)

    def test_viewer_cannot_write_anything(self):
        staff = {"name": "X", "email": "x@example.invalid", "phone": "0900", "unit_code": "T", "unit_name": "T", "role": "admin"}
        attempts = [
            ("post", "/api/admin/staff", staff), ("put", "/api/admin/staff/20", staff),
            ("delete", "/api/admin/staff/20", None), ("post", "/api/admin/staff/batch-delete", {"ids": [20]}),
            ("post", "/api/admin/students", None), ("post", "/api/admin/topics", {"name": "t"}),
            ("put", "/api/admin/worksheets/1/grade", {"score": 90}), ("delete", "/api/worksheets/1", None),
            ("put", "/api/admin/game/settings", {}), ("post", "/api/nsp/admin/courses", {}),
            ("post", "/api/admin/academic-years", {}), ("delete", "/api/matching-admin/records/1", None),
            ("post", "/attendance-admin/api/admin/courses", {}),
        ]
        for method, path, body in attempts:
            response = getattr(self.client, method)(path, headers=self.viewer, **({"json": body} if body is not None else {}))
            self.assertEqual(response.status_code, 403, f"{method.upper()} {path}: {response.text}")
            self.assertEqual(response.json().get("code"), "VIEWER_READ_ONLY")
        with database.get_db() as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM worksheets").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT count(*) FROM admin").fetchone()[0], 2)

    def test_viewer_cannot_export_or_download(self):
        for path in ("/api/admin/staff/export-xlsx", "/api/admin/students/export-xlsx", "/api/admin/staff/export-csv",
                     "/api/admin/categories/export.xlsx", "/api/admin/categories/sample.xlsx",
                     "/api/worksheets/1/export-docx", "/api/matching-admin/export/csv",
                     "/attendance-admin/api/admin/courses/1/attendance/export"):
            response = self.client.get(path, headers=self.viewer)
            self.assertEqual(response.status_code, 403, path + " " + response.text)
            self.assertEqual(response.json().get("code"), "VIEWER_READ_ONLY")
        response = self.client.get("/api/admin/staff/export-xlsx?token=" + self.viewer["Authorization"][7:])
        self.assertEqual(response.status_code, 403, response.text)

    def test_admin_can_still_export(self):
        response = self.client.get("/api/admin/staff/export-xlsx", headers=self.admin)
        self.assertEqual(response.status_code, 200, response.text)

    def test_viewer_sees_masked_student_data(self):
        student = {"name": "王小明", "email": "vinny.huang@gmail.com", "phone": "0912-345-678",
                   "unit_code": "U1", "unit_name": "岡山第一分會", "role": "student"}
        response = self.client.post("/api/admin/students", headers=self.admin, json=student)
        self.assertEqual(response.status_code, 200, response.text)
        raw = self.client.get("/api/admin/students", headers=self.admin).json()["items"]
        row = next(item for item in raw if item["email"] == "vinny.huang@gmail.com")
        self.assertEqual(row["name"], "王小明")
        masked = self.client.get("/api/admin/students", headers=self.viewer).json()["items"]
        row = next(item for item in masked if item["id"] == row["id"])
        self.assertEqual((row["name"], row["email"], row["phone"]), ("王*明", "vin***@gmail.com", "0912***678"))
        self.assertEqual(row["unit_name"], "岡山第一分會")
        # 搜尋仍以原始資料比對
        found = self.client.get("/api/admin/students?search=王小明", headers=self.viewer).json()
        self.assertEqual(found["total"], 1)
        worksheets = self.client.get("/api/worksheets", headers=self.viewer).text
        self.assertNotIn("Student", worksheets.replace("St***", ""))
        # 管理員名單與自己的帳號資訊不遮罩
        staff = self.client.get("/api/admin/staff", headers=self.viewer).json()["items"]
        self.assertIn("library@mail.fgu.edu.tw", [item["email"] for item in staff])
        me = self.client.get("/api/auth/me", headers=self.viewer).json()
        self.assertIn("library@mail.fgu.edu.tw", str(me))

    def test_viewer_only_sees_viewer_accounts(self):
        data = self.client.get("/api/admin/staff", headers=self.viewer).json()
        self.assertEqual({item["role"] for item in data["items"]}, {"viewer"})
        self.assertEqual(data["total"], 1)
        found = self.client.get("/api/admin/staff?search=admin", headers=self.viewer).json()
        self.assertNotIn("admin", [item["role"] for item in found["items"]])
        everyone = self.client.get("/api/admin/staff", headers=self.admin).json()
        self.assertEqual({item["role"] for item in everyone["items"]}, {"admin", "viewer"})

    def test_admin_audit_names_are_masked_but_category_names_are_not(self):
        from app.pii_mask import mask_data
        row = mask_data({"name": "永續教育", "created_by": "wongveezher@gmail.com", "created_by_name": "王瑋澤",
                         "updated_by_name": "Vinny Huang", "created_at": "2026/11/25"})
        self.assertEqual(row["name"], "永續教育")
        self.assertEqual(row["created_by_name"], "王*澤")
        self.assertEqual(row["updated_by_name"], "Vi*** Hu***")
        self.assertEqual(row["created_by"], "won***@gmail.com")

    def test_viewer_can_still_log_out(self):
        response = self.client.post("/api/auth/logout", headers=self.viewer)
        self.assertNotEqual(response.status_code, 403, response.text)

    def test_admin_can_create_viewer_account_and_still_write(self):
        payload = {"name": "圖書館", "email": "lib2@example.invalid", "phone": "039871000",
                   "unit_code": "FGU", "unit_name": "佛光大學", "role": "viewer"}
        response = self.client.post("/api/admin/staff", headers=self.admin, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        with database.get_db() as conn:
            self.assertEqual(conn.execute("SELECT role FROM admin WHERE email='lib2@example.invalid'").fetchone()[0], "viewer")


if __name__ == "__main__":
    unittest.main()
