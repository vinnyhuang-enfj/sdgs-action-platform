"""森林生態觀察儀：學員學習紀錄寫入與進度還原。"""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

os.environ["DATABASE_PATH"] = ":memory:"
for key in ("TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN", "FOREST_DATABASE_URL", "FOREST_AUTH_TOKEN"):
    os.environ.pop(key, None)

from fastapi.testclient import TestClient

from app import database, forest_learning
from app.academic_years import enroll, ensure_registry
from app.auth import create_access_token, hash_password
from app.main import app


class ForestLearningTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        database.DB_PATH = os.path.join(self.temp.name, "forest.db")
        database._DB_INITIALIZED = False
        database.init_db()
        forest_learning.reset_cache()
        with database.get_db() as conn:
            conn.execute("""INSERT INTO admin (id,name,email,phone,unit_code,unit_name,password_hash,role)
                VALUES (20,'管理員','a@x.invalid','0900','U','U',?,'admin')""", (hash_password("x"),))
            conn.execute("""INSERT INTO student (id,name,email,phone,unit_code,unit_name,password_hash,role)
                VALUES (41,'沈先生','s@x.invalid','0911','-','佛光大學',?,'student')""", (hash_password("x"),))
        ensure_registry()
        enroll(1, 41, {"name": "沈先生", "unit_name": "佛光大學"})
        self.client = TestClient(app)
        self.seed = patch("app.main.ensure_users_seeded")
        self.seed.start()
        token = lambda i, n, e, r: {"Authorization": "Bearer " + create_access_token({"id": i, "name": n, "email": e, "role": r})}
        self.student = token(41, "沈先生", "s@x.invalid", "student")
        self.admin = token(20, "管理員", "a@x.invalid", "admin")

    def tearDown(self):
        self.seed.stop()
        self.temp.cleanup()

    def post(self, event, snapshot, headers=None):
        return self.client.post("/api/forest/learning", headers=headers or self.student,
                                json={"event": event, "snapshot": snapshot})

    def test_records_events_and_restores_progress(self):
        self.assertIsNone(self.client.get("/api/forest/progress", headers=self.student).json()["progress"])
        snap = {"quiz_passed": ["0"], "quiz_total": 3, "plant_checked": ["p01", "p02"], "plant_total": 12,
                "sdg_matched": ["sdg15"], "sdg_total": 5}
        r = self.post({"module": "quiz", "item_id": "0", "item_name": "1. 外來種", "action": "pass"}, snap)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["progress_pct"], 20)
        self.post({"module": "plant", "item_id": "p02", "item_name": "白匏子", "action": "check"}, snap)
        progress = self.client.get("/api/forest/progress", headers=self.student).json()["progress"]
        self.assertEqual(progress["plant_checked"], ["p01", "p02"])
        self.assertEqual(progress["quiz_passed"], ["0"])
        self.assertEqual(progress["sdg_count"], 1)
        with database.get_db() as conn:
            rows = conn.execute("SELECT module, action, item_name, user_name FROM forest_learning_events ORDER BY id").fetchall()
        self.assertEqual([tuple(r) for r in rows], [("quiz", "pass", "1. 外來種", "沈先生"), ("plant", "check", "白匏子", "沈先生")])

    def test_worksheet_saved_on_certificate_and_updated_same_day(self):
        body = {"student_name": "沈先生", "observe_date": "2026-11-30", "station_group": "第一組 (0→4)",
                "stations": [{"id": 0, "name": "0 入口草坪", "sky": 9, "overhead": "開闊天空", "underfoot": "草皮"}],
                "obs_seen": "山蘇附生", "obs_related": "落葉滋養蝸牛", "obs_me": "減少光害",
                "snapshot": {"quiz_passed": ["0", "1", "2"], "quiz_total": 3, "plant_checked": ["p01"], "plant_total": 12,
                             "sdg_matched": [], "sdg_total": 5}}
        r = self.client.post("/api/forest/worksheet", headers=self.student, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        body["obs_me"] = "參與公民科學"
        self.client.post("/api/forest/worksheet", headers=self.student, json=body)
        with database.get_db() as conn:
            rows = conn.execute("SELECT student_name, observe_date, obs_me, quiz_count, plant_count, certificate_count, stations "
                                "FROM forest_worksheets").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(tuple(rows[0])[:6], ("沈先生", "2026-11-30", "參與公民科學", 3, 1, 2))
        self.assertEqual(json.loads(rows[0][6])[0]["cover_pct"], 10)
        latest = self.client.get("/api/forest/progress", headers=self.student).json()["worksheet"]
        self.assertEqual(latest["obs_me"], "參與公民科學")
        bad = dict(body, observe_date="2026/11/30")
        self.assertEqual(self.client.post("/api/forest/worksheet", headers=self.student, json=bad).status_code, 400)
        self.assertEqual(self.client.post("/api/forest/worksheet", headers=self.admin, json=body).status_code, 403)

    def test_rejects_bad_input_and_staff(self):
        snap = {"quiz_total": 3, "plant_total": 12, "sdg_total": 5}
        self.assertEqual(self.post({"module": "quiz", "action": "delete"}, snap).status_code, 400)
        self.assertEqual(self.post({"module": "x", "action": "pass"}, snap).status_code, 400)
        self.assertEqual(self.post({"module": "quiz", "action": "pass"}, snap, self.admin).status_code, 403)
        self.assertEqual(self.client.post("/api/forest/learning", json={"event": {}, "snapshot": {}}).status_code, 401)


if __name__ == "__main__":
    unittest.main()
