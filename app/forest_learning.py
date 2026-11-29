"""智慧工具箱「森林生態觀察儀」學員學習紀錄。

學員登入平台後，從智慧工具箱開啟森林生態觀察儀，[守護挑戰]、[植物圖鑑]、[SDGs配對] 的每一次作答／勾選／配對
都會寫進 sdgs-forest-observer 的 Turso 資料庫：
- forest_learning_events：逐筆學習歷程（哪一題答對答錯、找到哪一種植物、配對了哪一組 SDG）。
- forest_learning_progress：每位學員目前的進度（再次開啟時自動還原）。

連線設定（Vercel 環境變數，值來自 ipuregreen-demo.env）：
  FOREST_DATABASE_URL  ← sdgs-forest-observer_TURSO_AUTH_URL
  FOREST_AUTH_TOKEN    ← sdgs-forest-observer_TURSO_AUTH_TOKEN
本機未設定時改用平台本機資料庫，方便測試。
"""
import json
import os
from contextlib import contextmanager

from app.carbon_factors import now_taipei, run
from app.database import TursoConnection, get_db

MODULES = {"quiz": "守護挑戰", "plant": "植物圖鑑", "sdg": "SDGs配對"}
ACTIONS = {
    "quiz": {"pass", "wrong", "reset"},
    "plant": {"check", "uncheck", "demo_fill"},
    "sdg": {"match", "wrong", "reset"},
}

CREATE_SQL = (
    """CREATE TABLE IF NOT EXISTS forest_learning_progress (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        academic_year_id INTEGER NOT NULL DEFAULT 1,
        user_id INTEGER NOT NULL,
        account_type TEXT NOT NULL DEFAULT 'student',
        user_name TEXT,
        unit_name TEXT,
        quiz_passed TEXT DEFAULT '[]',
        quiz_count INTEGER DEFAULT 0,
        quiz_total INTEGER DEFAULT 0,
        plant_checked TEXT DEFAULT '[]',
        plant_count INTEGER DEFAULT 0,
        plant_total INTEGER DEFAULT 0,
        sdg_matched TEXT DEFAULT '[]',
        sdg_count INTEGER DEFAULT 0,
        sdg_total INTEGER DEFAULT 0,
        progress_pct INTEGER DEFAULT 0,
        first_at TEXT,
        updated_at TEXT,
        UNIQUE (academic_year_id, user_id, account_type)
    )""",
    """CREATE TABLE IF NOT EXISTS forest_learning_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        academic_year_id INTEGER NOT NULL DEFAULT 1,
        user_id INTEGER NOT NULL,
        account_type TEXT NOT NULL DEFAULT 'student',
        user_name TEXT,
        module TEXT NOT NULL,
        item_id TEXT,
        item_name TEXT,
        action TEXT NOT NULL,
        detail TEXT,
        created_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_forest_events_user ON forest_learning_events(academic_year_id, user_id, account_type)",
    """CREATE TABLE IF NOT EXISTS forest_worksheets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        academic_year_id INTEGER NOT NULL DEFAULT 1,
        user_id INTEGER NOT NULL,
        account_type TEXT NOT NULL DEFAULT 'student',
        user_name TEXT,
        student_name TEXT,
        observe_date TEXT NOT NULL,
        station_group TEXT,
        stations TEXT DEFAULT '[]',
        obs_seen TEXT,
        obs_related TEXT,
        obs_me TEXT,
        quiz_count INTEGER DEFAULT 0,
        quiz_total INTEGER DEFAULT 0,
        plant_count INTEGER DEFAULT 0,
        plant_total INTEGER DEFAULT 0,
        sdg_count INTEGER DEFAULT 0,
        sdg_total INTEGER DEFAULT 0,
        progress_pct INTEGER DEFAULT 0,
        certificate_count INTEGER DEFAULT 1,
        created_at TEXT,
        updated_at TEXT,
        UNIQUE (academic_year_id, user_id, account_type, observe_date)
    )""",
)
_READY = set()


def forest_db_configured():
    return bool(os.getenv("FOREST_DATABASE_URL", "").strip() and os.getenv("FOREST_AUTH_TOKEN", "").strip())


@contextmanager
def get_forest_db():
    """sdgs-forest-observer 的 Turso 資料庫；本機未設定時使用平台資料庫。"""
    if forest_db_configured():
        connection = TursoConnection(os.environ["FOREST_DATABASE_URL"], os.environ["FOREST_AUTH_TOKEN"])
        key = "turso:" + os.environ["FOREST_DATABASE_URL"]
        try:
            ensure_tables(connection, key)
            yield connection
        finally:
            connection.close()
        return
    if os.getenv("VERCEL"):
        raise RuntimeError("尚未設定森林生態觀察儀的 Turso 資料庫（FOREST_DATABASE_URL／FOREST_AUTH_TOKEN）")
    with get_db(unscoped=True) as connection:
        ensure_tables(connection, "local")
        yield connection


# 後來新增的欄位（實地觀察單要列出分會單位與三項學習內容）
ADDED_COLUMNS = (
    ("forest_worksheets", "unit_code", "TEXT"),
    ("forest_worksheets", "unit_name", "TEXT"),
    ("forest_worksheets", "obs_disappear_first", "TEXT"),
    ("forest_worksheets", "obs_disappear_reason", "TEXT"),
    ("forest_worksheets", "quiz_passed", "TEXT DEFAULT '[]'"),
    ("forest_worksheets", "plant_checked", "TEXT DEFAULT '[]'"),
    ("forest_worksheets", "sdg_matched", "TEXT DEFAULT '[]'"),
)
MIN_PROGRESS_PCT = 60


def column_names(conn, table):
    return {dict(row)["name"] for row in run(conn, f"PRAGMA table_info({table})").fetchall()}


def ensure_tables(conn, key):
    if key in _READY:
        return
    for sql in CREATE_SQL:
        run(conn, sql)
    existing = {}
    for table, column, kind in ADDED_COLUMNS:
        if table not in existing:
            existing[table] = column_names(conn, table)
        if column not in existing[table]:
            run(conn, f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
            existing[table].add(column)
    _READY.add(key)


def reset_cache():
    _READY.clear()


def clean_ids(values, limit=50):
    result = []
    for value in values or []:
        text = str(value).strip()[:40]
        if text and text not in result:
            result.append(text)
        if len(result) >= limit:
            break
    return result


def count(value, upper=1000):
    try:
        return max(0, min(int(value), upper))
    except (TypeError, ValueError):
        return 0


def progress_row(conn, year, user_id, account_type):
    row = run(conn, "SELECT * FROM forest_learning_progress WHERE academic_year_id = ? AND user_id = ? AND account_type = ?",
              (year, user_id, account_type)).fetchone()
    if not row:
        return None
    data = dict(row)
    for key in ("quiz_passed", "plant_checked", "sdg_matched"):
        try:
            data[key] = json.loads(data.get(key) or "[]")
        except ValueError:
            data[key] = []
    return data


def latest_worksheet(conn, year, user_id, account_type):
    row = run(conn, "SELECT * FROM forest_worksheets WHERE academic_year_id = ? AND user_id = ? AND account_type = ? "
                    "ORDER BY updated_at DESC, id DESC LIMIT 1", (year, user_id, account_type)).fetchone()
    if not row:
        return None
    data = dict(row)
    try:
        data["stations"] = json.loads(data.get("stations") or "[]")
    except ValueError:
        data["stations"] = []
    return data


def install_forest_learning(app, require_user, staff_roles, get_account_type):
    from typing import List, Optional

    from fastapi import Depends, HTTPException
    from pydantic import BaseModel, Field

    class EventIn(BaseModel):
        module: str
        item_id: Optional[str] = ""
        item_name: Optional[str] = ""
        action: str
        detail: Optional[str] = ""

    class SnapshotIn(BaseModel):
        quiz_passed: List[str] = Field(default_factory=list)
        quiz_total: int = 0
        plant_checked: List[str] = Field(default_factory=list)
        plant_total: int = 0
        sdg_matched: List[str] = Field(default_factory=list)
        sdg_total: int = 0

    class LearningIn(BaseModel):
        event: EventIn
        snapshot: SnapshotIn

    class StationIn(BaseModel):
        id: int
        name: str = ""
        sky: int = Field(default=0, ge=0, le=10)
        overhead: Optional[str] = ""
        underfoot: Optional[str] = ""

    class WorksheetIn(BaseModel):
        student_name: str
        observe_date: str
        station_group: Optional[str] = ""
        stations: List[StationIn] = Field(default_factory=list, max_length=20)
        obs_seen: Optional[str] = ""
        obs_related: Optional[str] = ""
        obs_me: Optional[str] = ""
        obs_disappear_first: Optional[str] = ""
        obs_disappear_reason: Optional[str] = ""
        snapshot: SnapshotIn = Field(default_factory=SnapshotIn)

    def student_only(user):
        if user.get("role") in staff_roles:
            raise HTTPException(403, "森林生態觀察儀的學習紀錄只記錄學員帳號")

    def year_of(user):
        return int(user.get("academic_year_id", 1) or 1)

    @app.get("/api/forest/progress")
    def forest_progress(user: dict = Depends(require_user)):
        student_only(user)
        try:
            with get_forest_db() as conn:
                year, account_type = year_of(user), get_account_type(user)
                return {"progress": progress_row(conn, year, user["user_id"], account_type),
                        "worksheet": latest_worksheet(conn, year, user["user_id"], account_type)}
        except RuntimeError as error:
            raise HTTPException(503, str(error))

    @app.post("/api/forest/learning")
    def forest_learning(data: LearningIn, user: dict = Depends(require_user)):
        student_only(user)
        event = data.event
        if event.module not in MODULES or event.action not in ACTIONS[event.module]:
            raise HTTPException(400, "學習紀錄格式不正確")
        snap = data.snapshot
        quiz, plants, sdgs = clean_ids(snap.quiz_passed), clean_ids(snap.plant_checked), clean_ids(snap.sdg_matched)
        totals = (count(snap.quiz_total, 50), count(snap.plant_total, 50), count(snap.sdg_total, 50))
        done = min(len(quiz), totals[0]) + min(len(plants), totals[1]) + min(len(sdgs), totals[2])
        pct = round(done * 100 / sum(totals)) if sum(totals) else 0
        now = now_taipei()
        year, account_type = year_of(user), get_account_type(user)
        try:
            with get_forest_db() as conn:
                run(conn, "INSERT INTO forest_learning_events (academic_year_id, user_id, account_type, user_name, module, "
                          "item_id, item_name, action, detail, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (year, user["user_id"], account_type, user.get("name", ""), event.module,
                     (event.item_id or "")[:40], (event.item_name or "")[:100], event.action, (event.detail or "")[:300], now))
                run(conn, """INSERT INTO forest_learning_progress (academic_year_id, user_id, account_type, user_name, unit_name,
                        quiz_passed, quiz_count, quiz_total, plant_checked, plant_count, plant_total,
                        sdg_matched, sdg_count, sdg_total, progress_pct, first_at, updated_at)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                        ON CONFLICT (academic_year_id, user_id, account_type) DO UPDATE SET
                        user_name = excluded.user_name, unit_name = excluded.unit_name,
                        quiz_passed = excluded.quiz_passed, quiz_count = excluded.quiz_count, quiz_total = excluded.quiz_total,
                        plant_checked = excluded.plant_checked, plant_count = excluded.plant_count, plant_total = excluded.plant_total,
                        sdg_matched = excluded.sdg_matched, sdg_count = excluded.sdg_count, sdg_total = excluded.sdg_total,
                        progress_pct = excluded.progress_pct, updated_at = excluded.updated_at""",
                    (year, user["user_id"], account_type, user.get("name", ""), user.get("unit_name", ""),
                     json.dumps(quiz, ensure_ascii=False), len(quiz), totals[0],
                     json.dumps(plants, ensure_ascii=False), len(plants), totals[1],
                     json.dumps(sdgs, ensure_ascii=False), len(sdgs), totals[2], pct, now, now))
        except RuntimeError as error:
            raise HTTPException(503, str(error))
        return {"success": True, "progress_pct": pct}

    @app.post("/api/forest/worksheet")
    def forest_worksheet(data: WorksheetIn, user: dict = Depends(require_user)):
        """按下［成果證書］時儲存實地觀察單；同一天再按一次會更新同一筆。"""
        student_only(user)
        from datetime import date as _date
        name = data.student_name.strip()[:50]
        try:
            observe_date = _date.fromisoformat(data.observe_date.strip()).isoformat()
        except ValueError:
            raise HTTPException(400, "觀察日期格式不正確")
        if not name:
            raise HTTPException(400, "請填寫學員姓名")
        missing = [label for label, value in (("三層次觀察筆記①", data.obs_seen), ("三層次觀察筆記②", data.obs_related),
                                              ("三層次觀察筆記③", data.obs_me), ("最先消失的生物", data.obs_disappear_first),
                                              ("消失的原因", data.obs_disappear_reason)) if not (value or "").strip()]
        if not data.stations or any(not (st.overhead or "").strip() or not (st.underfoot or "").strip() for st in data.stations):
            missing.insert(0, "各測站的頭頂與腳下觀察")
        if missing:
            raise HTTPException(400, "實地觀察單尚未填寫完整：" + "、".join(missing))
        stations = [{"id": st.id, "name": st.name[:30], "sky": st.sky, "cover_pct": (10 - st.sky) * 10,
                     "overhead": (st.overhead or "")[:100], "underfoot": (st.underfoot or "")[:100]} for st in data.stations]
        snap = data.snapshot
        quiz, plants, sdgs = clean_ids(snap.quiz_passed), clean_ids(snap.plant_checked), clean_ids(snap.sdg_matched)
        totals = (count(snap.quiz_total, 50), count(snap.plant_total, 50), count(snap.sdg_total, 50))
        done = min(len(quiz), totals[0]) + min(len(plants), totals[1]) + min(len(sdgs), totals[2])
        pct = round(done * 100 / sum(totals)) if sum(totals) else 0
        if pct < MIN_PROGRESS_PCT:
            raise HTTPException(400, f"探索進度需達 {MIN_PROGRESS_PCT}% 才能送出成果證書（目前 {pct}%）")
        now = now_taipei()
        year, account_type = year_of(user), get_account_type(user)
        try:
            with get_forest_db() as conn:
                run(conn, """INSERT INTO forest_worksheets (academic_year_id, user_id, account_type, user_name, student_name,
                        unit_code, unit_name, observe_date, station_group, stations, obs_seen, obs_related, obs_me,
                        obs_disappear_first, obs_disappear_reason, quiz_passed, plant_checked, sdg_matched,
                        quiz_count, quiz_total, plant_count, plant_total, sdg_count, sdg_total, progress_pct,
                        certificate_count, created_at, updated_at)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?)
                        ON CONFLICT (academic_year_id, user_id, account_type, observe_date) DO UPDATE SET
                        user_name = excluded.user_name, student_name = excluded.student_name,
                        unit_code = excluded.unit_code, unit_name = excluded.unit_name,
                        station_group = excluded.station_group, stations = excluded.stations,
                        obs_seen = excluded.obs_seen, obs_related = excluded.obs_related, obs_me = excluded.obs_me,
                        obs_disappear_first = excluded.obs_disappear_first, obs_disappear_reason = excluded.obs_disappear_reason,
                        quiz_passed = excluded.quiz_passed, plant_checked = excluded.plant_checked, sdg_matched = excluded.sdg_matched,
                        quiz_count = excluded.quiz_count, quiz_total = excluded.quiz_total,
                        plant_count = excluded.plant_count, plant_total = excluded.plant_total,
                        sdg_count = excluded.sdg_count, sdg_total = excluded.sdg_total, progress_pct = excluded.progress_pct,
                        certificate_count = forest_worksheets.certificate_count + 1, updated_at = excluded.updated_at""",
                    (year, user["user_id"], account_type, user.get("name", ""), name,
                     ((user.get("profile") or {}).get("unit_code") or user.get("unit_code") or "")[:30], (user.get("unit_name") or "")[:100], observe_date,
                     (data.station_group or "")[:30], json.dumps(stations, ensure_ascii=False),
                     (data.obs_seen or "")[:500], (data.obs_related or "")[:500], (data.obs_me or "")[:500],
                     (data.obs_disappear_first or "")[:200], (data.obs_disappear_reason or "")[:300],
                     json.dumps(quiz, ensure_ascii=False), json.dumps(plants, ensure_ascii=False), json.dumps(sdgs, ensure_ascii=False),
                     len(quiz), totals[0], len(plants), totals[1], len(sdgs), totals[2], pct, now, now))
        except RuntimeError as error:
            raise HTTPException(503, str(error))
        return {"success": True, "observe_date": observe_date, "message": "實地觀察單已儲存到學習紀錄"}
