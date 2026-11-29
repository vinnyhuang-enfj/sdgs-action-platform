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

from app import database, forest_content, forest_learning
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
        forest_content.reset_cache()
        with database.get_db() as conn:
            conn.execute("""INSERT INTO admin (id,name,email,phone,unit_code,unit_name,password_hash,role)
                VALUES (20,'管理員','a@x.invalid','0900','U','U',?,'admin')""", (hash_password("x"),))
            conn.execute("""INSERT INTO student (id,name,email,phone,unit_code,unit_name,password_hash,role)
                VALUES (41,'沈先生','s@x.invalid','0911','-','佛光大學',?,'student')""", (hash_password("x"),))
            conn.execute("""INSERT INTO admin (id,name,email,phone,unit_code,unit_name,password_hash,role)
                VALUES (21,'檢視者','v@x.invalid','0901','U','U',?,'viewer')""", (hash_password("x"),))
        ensure_registry()
        enroll(1, 41, {"name": "沈先生", "unit_name": "佛光大學"})
        self.client = TestClient(app)
        self.seed = patch("app.main.ensure_users_seeded")
        self.seed.start()
        token = lambda i, n, e, r: {"Authorization": "Bearer " + create_access_token({"id": i, "name": n, "email": e, "role": r})}
        self.student = token(41, "沈先生", "s@x.invalid", "student")
        self.admin = token(20, "管理員", "a@x.invalid", "admin")
        self.viewer = token(21, "檢視者", "v@x.invalid", "viewer")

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
                "obs_disappear_first": "冷清草與蝸牛", "obs_disappear_reason": "失去遮蔭後地表乾旱",
                "snapshot": {"quiz_passed": ["q1", "q2", "q3"], "quiz_total": 3,
                             "plant_checked": ["p01", "p02", "p03", "p04", "p05", "p06"], "plant_total": 12,
                             "sdg_matched": ["sdg15", "sdg13", "sdg6"], "sdg_total": 5}}
        r = self.client.post("/api/forest/worksheet", headers=self.student, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        body["obs_me"] = "參與公民科學"
        self.client.post("/api/forest/worksheet", headers=self.student, json=body)
        with database.get_db() as conn:
            rows = conn.execute("SELECT student_name, observe_date, obs_me, quiz_count, plant_count, certificate_count, stations "
                                "FROM forest_worksheets").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(tuple(rows[0])[:6], ("沈先生", "2026-11-30", "參與公民科學", 3, 6, 2))
        self.assertEqual(json.loads(rows[0][6])[0]["cover_pct"], 10)
        latest = self.client.get("/api/forest/progress", headers=self.student).json()["worksheet"]
        self.assertEqual(latest["obs_me"], "參與公民科學")
        bad = dict(body, observe_date="2026/11/30")
        self.assertEqual(self.client.post("/api/forest/worksheet", headers=self.student, json=bad).status_code, 400)
        self.assertEqual(self.client.post("/api/forest/worksheet", headers=self.admin, json=body).status_code, 403)

    def test_certificate_requires_all_fields_and_60_percent(self):
        body = {"student_name": "沈先生", "observe_date": "2026-11-30",
                "stations": [{"id": 0, "name": "0 入口草坪", "sky": 9, "overhead": "開闊天空", "underfoot": "草皮"}],
                "obs_seen": "a", "obs_related": "b", "obs_me": "c", "obs_disappear_first": "d", "obs_disappear_reason": "e",
                "snapshot": {"quiz_passed": ["q1"], "quiz_total": 3, "plant_checked": ["p01"], "plant_total": 12,
                             "sdg_matched": [], "sdg_total": 5}}
        r = self.client.post("/api/forest/worksheet", headers=self.student, json=body)
        self.assertEqual(r.status_code, 400)
        self.assertIn("60%", r.json()["detail"])
        body["snapshot"].update(quiz_passed=["q1", "q2", "q3"], plant_checked=[f"p{i:02d}" for i in range(1, 13)])
        for field in ("obs_me", "obs_disappear_reason"):
            r = self.client.post("/api/forest/worksheet", headers=self.student, json=dict(body, **{field: " "}))
            self.assertEqual(r.status_code, 400, field)
        stations = [dict(body["stations"][0], underfoot="")]
        self.assertEqual(self.client.post("/api/forest/worksheet", headers=self.student,
                                          json=dict(body, stations=stations)).status_code, 400)
        self.assertEqual(self.client.post("/api/forest/worksheet", headers=self.student, json=body).status_code, 200)

    def test_content_seeded_and_maintained_by_admin(self):
        content = self.client.get("/api/forest/content").json()
        self.assertEqual([len(content[k]) for k in ("quizzes", "plants", "sdgs")], [3, 12, 5])
        self.assertEqual(content["quizzes"][0]["id"], "q1")
        self.assertEqual(sum(o["correct"] for o in content["quizzes"][0]["options"]), 1)
        quiz = {"short_title": "4. 水循環", "question": "森林如何調節水？", "options": [
            {"text": "A. 涵養水源", "correct": True, "exp": "對"}, {"text": "B. 沒影響", "correct": False, "exp": "錯"}]}
        self.assertEqual(self.client.post("/api/admin/forest/quiz", headers=self.viewer, json=quiz).status_code, 403)
        self.assertEqual(self.client.post("/api/admin/forest/quiz", headers=self.student, json=quiz).status_code, 403)
        two = dict(quiz, options=[dict(o, correct=True) for o in quiz["options"]])
        self.assertEqual(self.client.post("/api/admin/forest/quiz", headers=self.admin, json=two).status_code, 400)
        r = self.client.post("/api/admin/forest/quiz", headers=self.admin, json=quiz)
        self.assertEqual(r.status_code, 200, r.text)
        admin = self.client.get("/api/admin/forest/content", headers=self.viewer).json()
        new = admin["quizzes"][-1]
        self.assertEqual((new["short_title"], new["sort_order"]), ("4. 水循環", 4))
        r = self.client.put(f"/api/admin/forest/quiz/{new['id']}", headers=self.admin, json=dict(quiz, enabled=False))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(self.client.get("/api/forest/content").json()["quizzes"]), 3)
        plant = {"name": "臺灣杉", "sci": "Taiwania", "role": "原生針葉", "category": "mature", "description": "高大喬木",
                 "img": "data:image/jpeg;base64,AAAA"}
        self.assertEqual(self.client.post("/api/admin/forest/plant", headers=self.admin, json=plant).status_code, 200)
        self.assertEqual(self.client.post("/api/admin/forest/plant", headers=self.admin,
                                          json=dict(plant, img="javascript:alert(1)")).status_code, 400)
        plants = self.client.get("/api/forest/content").json()["plants"]
        self.assertEqual((plants[-1]["name"], plants[-1]["img"]), ("臺灣杉", "data:image/jpeg;base64,AAAA"))
        self.assertEqual(plants[0]["img"], "")
        sdg = self.client.get("/api/admin/forest/content", headers=self.admin).json()["sdgs"]
        for row in sdg[1:]:
            self.assertEqual(self.client.delete(f"/api/admin/forest/sdg/{row['id']}", headers=self.admin).status_code, 200)
        last = self.client.delete(f"/api/admin/forest/sdg/{sdg[0]['id']}", headers=self.admin)
        self.assertEqual(last.status_code, 400)
        self.assertIn("至少要保留", last.json()["detail"])

    def test_admin_lists_certificate_worksheets(self):
        body = {"student_name": "沈先生", "observe_date": "2026-11-30", "station_group": "第一組 (0→4)",
                "stations": [{"id": 0, "name": "0 入口草坪", "sky": 9, "overhead": "開闊天空", "underfoot": "草皮"}],
                "obs_seen": "a", "obs_related": "b", "obs_me": "c", "obs_disappear_first": "d", "obs_disappear_reason": "e",
                "snapshot": {"quiz_passed": ["q1", "q2", "q3"], "quiz_total": 3,
                             "plant_checked": [f"p{i:02d}" for i in range(1, 13)], "plant_total": 12,
                             "sdg_matched": ["sdg15"], "sdg_total": 5}}
        self.post({"module": "quiz", "item_id": "q2", "item_name": "2. 落葉網", "action": "wrong", "detail": "A. 因為成蟲"},
                  body["snapshot"])
        self.assertEqual(self.client.post("/api/forest/worksheet", headers=self.student, json=body).status_code, 200)
        self.assertEqual(self.client.get("/api/admin/forest/worksheets", headers=self.student).status_code, 403)
        listing = self.client.get("/api/admin/forest/worksheets", headers=self.admin).json()
        self.assertEqual(listing["total"], 1)
        row = listing["items"][0]
        self.assertEqual((row["student_name"], row["unit_name"], row["plant_count"], row["progress_pct"]), ("沈先生", "佛光大學", 12, 80))
        self.assertEqual(row["seq"], 1)
        self.assertEqual(self.client.get("/api/admin/forest/worksheets?q=不存在", headers=self.admin).json()["total"], 0)
        detail = self.client.get(f"/api/admin/forest/worksheets/{row['id']}", headers=self.viewer).json()
        self.assertEqual(detail["passed"]["quiz_passed"], ["q1", "q2", "q3"])
        self.assertEqual(detail["worksheet"]["seq"], 1)
        self.assertEqual(detail["worksheet"]["obs_disappear_reason"], "e")
        self.assertEqual(detail["events"][0]["action"], "wrong")
        self.assertEqual(len(detail["content"]["plants"]), 12)

    def test_rejects_bad_input_and_staff(self):
        snap = {"quiz_total": 3, "plant_total": 12, "sdg_total": 5}
        self.assertEqual(self.post({"module": "quiz", "action": "delete"}, snap).status_code, 400)
        self.assertEqual(self.post({"module": "x", "action": "pass"}, snap).status_code, 400)
        self.assertEqual(self.post({"module": "quiz", "action": "pass"}, snap, self.admin).status_code, 403)
        self.assertEqual(self.client.post("/api/forest/learning", json={"event": {}, "snapshot": {}}).status_code, 401)


if __name__ == "__main__":
    unittest.main()
