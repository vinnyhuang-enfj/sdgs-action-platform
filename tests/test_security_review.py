import os
import tempfile
import unittest
from unittest.mock import patch

os.environ["DATABASE_PATH"] = ":memory:"
os.environ.pop("TURSO_DATABASE_URL", None)
os.environ.pop("TURSO_AUTH_TOKEN", None)

from fastapi.testclient import TestClient
from app import database
from app import main as main_module
from app.auth import create_access_token, hash_password
from app.main import app


class SecurityReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        database.DB_PATH = os.path.join(self.temp.name, "accounts.db")
        database._DB_INITIALIZED = False
        database.init_db()
        pw = hash_password("test-password")
        with database.get_db() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM system_settings WHERE key = 'staff_accounts_separated_v1'")
            for account_id, name, role in ((1, "Student", "student"), (20, "Admin", "admin"), (21, "Teacher", "teacher")):
                cursor.execute("INSERT INTO student (id,name,email,phone,password_hash,role) VALUES (?,?,?,?,?,?)",
                    (account_id, name, "admin" if role == "admin" else name + "@example.invalid", "000", pw, role))
        database._DB_INITIALIZED = False
        database.init_db()
        self.client = TestClient(app)
        self.seed_patch = patch("app.main.ensure_users_seeded"); self.seed_patch.start()
        main_module._LOGIN_FAILURES.clear()

    def tearDown(self):
        self.seed_patch.stop(); self.client.close(); self.temp.cleanup()

    def headers(self, account_id, name, role):
        table = "admin" if role in ("admin", "teacher") else "student"
        with database.get_db() as conn:
            row = conn.execute(f"SELECT email FROM {table} WHERE id = ?", (account_id,)).fetchone()
        return {"Authorization": "Bearer " + create_access_token({"id": account_id, "name": name, "email": row["email"] if row else name + "@example.invalid", "role": role})}

    def test_teacher_cannot_manage_staff_accounts(self):
        payload = {"name": "Evil", "email": "evil@example.invalid", "phone": "x", "unit_code": "T", "unit_name": "T", "role": "admin"}
        r = self.client.post("/api/admin/staff", headers=self.headers(21, "Teacher", "teacher"), json=payload)
        self.assertEqual(r.status_code, 403, r.text)
        r = self.client.post("/api/admin/staff", headers=self.headers(20, "Admin", "admin"), json=payload)
        self.assertEqual(r.status_code, 200, r.text)

    def test_leaderboard_rejects_forged_scores_and_titles(self):
        h = {"Authorization": "Bearer " + create_access_token({"id": 1, "name": "Student", "email": "Student@example.invalid", "role": "student"})}
        with patch("app.main.require_user", lambda: None):
            pass
        base = {"score": 1000, "max_combo": 3, "earth_health": 100, "risks_solved": 5, "title_earned": "🌱 綠野見習巡邏員", "game_type": "earth_defense"}
        r = self.client.post("/api/game/submit-score", headers=h, json={**base, "score": 999999999})
        self.assertIn(r.status_code, (400, 403), r.text)
        r = self.client.post("/api/game/submit-score", headers=h, json={**base, "title_earned": "<img src=x onerror=alert(1)>"})
        self.assertIn(r.status_code, (400, 403, 422), r.text)

    def test_login_is_throttled_after_repeated_failures(self):
        codes = [self.client.post("/api/auth/login", json={"account": "Teacher@example.invalid", "password": "wrong", "account_type": "staff"}).status_code for _ in range(10)]
        self.assertEqual(codes[-1], 429, codes)


if __name__ == "__main__":
    unittest.main()
