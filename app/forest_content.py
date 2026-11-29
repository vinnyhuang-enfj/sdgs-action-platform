"""智慧工具箱「森林生態觀察儀」題型維護與實地觀察單檢視（後台）。

題型資料存在 sdgs-forest-observer 的 Turso 資料庫（與學習紀錄同一個資料庫）：
- forest_quizzes ：[守護挑戰] 題目（題幹、2～5 個選項、唯一正確答案與解析）
- forest_plants  ：[植物圖鑑] 植物卡（名稱、學名、生態角色、分類、說明、照片）
- forest_sdg_pairs：[SDGs配對] 配對組（SDG 名稱與對應的森林行動說明）
第一次使用時自動帶入森林生態觀察儀原本的題目；之後以後台維護的內容為準。

前台森林生態觀察儀由平台外框（/tools/forest）讀取 GET /api/forest/content，再交給觀察儀使用。
"""
import json
import os
import re
import secrets

from app.carbon_factors import now_taipei, run
from app.forest_learning import get_forest_db

DEFAULTS_PATH = os.path.join(os.path.dirname(__file__), "forest_defaults.json")
PLANT_CATEGORIES = {"pioneer": "早期/中期原生", "mature": "成熟林與溪邊", "invasive": "外來入侵種"}
SDG_COLORS = ("bg-emerald-600", "bg-teal-700", "bg-sky-600", "bg-rose-600", "bg-indigo-700",
              "bg-amber-600", "bg-lime-700", "bg-cyan-700")
KINDS = {
    "quiz": {"table": "forest_quizzes", "prefix": "q", "label": "守護挑戰題目"},
    "plant": {"table": "forest_plants", "prefix": "p", "label": "植物"},
    "sdg": {"table": "forest_sdg_pairs", "prefix": "sdg-", "label": "SDGs 配對組"},
}
# 編號：同一學年度依第一次送出的先後，從 1 開始編
SEQ_SQL = ("(SELECT COUNT(*) FROM forest_worksheets AS w2 WHERE w2.academic_year_id = forest_worksheets.academic_year_id "
           "AND w2.id <= forest_worksheets.id)")
MAX_IMAGE_CHARS = 400_000  # 前端已縮成約 360px 的 JPEG，通常 20～60 KB

CREATE_SQL = (
    """CREATE TABLE IF NOT EXISTS forest_quizzes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT NOT NULL UNIQUE,
        short_title TEXT NOT NULL,
        question TEXT NOT NULL,
        options TEXT NOT NULL DEFAULT '[]',
        sort_order INTEGER NOT NULL DEFAULT 0,
        enabled INTEGER NOT NULL DEFAULT 1,
        updated_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS forest_plants (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        sci TEXT,
        role TEXT,
        category TEXT NOT NULL DEFAULT 'pioneer',
        description TEXT,
        img TEXT,
        sort_order INTEGER NOT NULL DEFAULT 0,
        enabled INTEGER NOT NULL DEFAULT 1,
        updated_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS forest_sdg_pairs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT NOT NULL UNIQUE,
        label TEXT NOT NULL,
        color TEXT,
        target_desc TEXT NOT NULL,
        sort_order INTEGER NOT NULL DEFAULT 0,
        enabled INTEGER NOT NULL DEFAULT 1,
        updated_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS forest_content_meta (
        key TEXT PRIMARY KEY,
        value TEXT
    )""",
)
_READY = set()


def load_defaults():
    with open(DEFAULTS_PATH, encoding="utf-8") as handle:
        return json.load(handle)


def ensure_content(conn, key="default"):
    """建立題型資料表；第一次使用時帶入森林生態觀察儀原本的題目（之後刪光也不會再自動帶入）。"""
    if key in _READY:
        return
    for sql in CREATE_SQL:
        run(conn, sql)
    seeded = run(conn, "SELECT value FROM forest_content_meta WHERE key = 'seeded'").fetchone()
    if not seeded:
        defaults, now = load_defaults(), now_taipei()
        for order, quiz in enumerate(defaults["quizzes"], 1):
            run(conn, "INSERT OR IGNORE INTO forest_quizzes (code, short_title, question, options, sort_order, enabled, updated_at) "
                      "VALUES (?,?,?,?,?,1,?)",
                (quiz["code"], quiz["short_title"], quiz["question"], json.dumps(quiz["options"], ensure_ascii=False), order, now))
        for order, plant in enumerate(defaults["plants"], 1):
            run(conn, "INSERT OR IGNORE INTO forest_plants (code, name, sci, role, category, description, img, sort_order, enabled, updated_at) "
                      "VALUES (?,?,?,?,?,?,'',?,1,?)",
                (plant["code"], plant["name"], plant["sci"], plant["role"], plant["category"], plant["description"], order, now))
        for order, pair in enumerate(defaults["sdgs"], 1):
            run(conn, "INSERT OR IGNORE INTO forest_sdg_pairs (code, label, color, target_desc, sort_order, enabled, updated_at) "
                      "VALUES (?,?,?,?,?,1,?)",
                (pair["code"], pair["label"], pair["color"], pair["target_desc"], order, now))
        run(conn, "INSERT OR REPLACE INTO forest_content_meta (key, value) VALUES ('seeded', ?)", (now,))
    _READY.add(key)


def reset_cache():
    _READY.clear()


def text(value, limit):
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def quiz_row(row):
    data = dict(row)
    try:
        data["options"] = json.loads(data.get("options") or "[]")
    except ValueError:
        data["options"] = []
    data["enabled"] = bool(data.get("enabled"))
    return data


def plant_row(row, include_image=True):
    data = dict(row)
    data["enabled"] = bool(data.get("enabled"))
    data["has_custom_image"] = bool(data.get("img"))
    data["builtin_image"] = f"/static/images/forest-plants/{data['code']}.jpg" if re.fullmatch(r"p\d{2}", data["code"]) else ""
    if not include_image:
        data.pop("img", None)
    return data


def sdg_row(row):
    data = dict(row)
    data["enabled"] = bool(data.get("enabled"))
    return data


def list_content(conn, enabled_only=False):
    where = " WHERE enabled = 1" if enabled_only else ""
    quizzes = [quiz_row(r) for r in run(conn, f"SELECT * FROM forest_quizzes{where} ORDER BY sort_order, id").fetchall()]
    plants = [plant_row(r) for r in run(conn, f"SELECT * FROM forest_plants{where} ORDER BY sort_order, id").fetchall()]
    sdgs = [sdg_row(r) for r in run(conn, f"SELECT * FROM forest_sdg_pairs{where} ORDER BY sort_order, id").fetchall()]
    return quizzes, plants, sdgs


def public_content(conn):
    """給前台森林生態觀察儀使用的格式（欄位名稱與觀察儀程式一致）。"""
    quizzes, plants, sdgs = list_content(conn, enabled_only=True)
    return {
        "quizzes": [{"id": q["code"], "shortTitle": q["short_title"], "q": q["question"],
                     "options": [{"text": o.get("text", ""), "correct": bool(o.get("correct")), "exp": o.get("exp", "")}
                                 for o in q["options"]]} for q in quizzes],
        "plants": [{"id": p["code"], "name": p["name"], "sci": p.get("sci") or "", "role": p.get("role") or "",
                    "category": p["category"], "desc": p.get("description") or "", "img": p.get("img") or ""} for p in plants],
        "sdgs": [{"id": s["code"], "code": s["label"], "color": s.get("color") or "bg-emerald-600",
                  "targetDesc": s["target_desc"]} for s in sdgs],
    }


def next_code(conn, kind):
    meta = KINDS[kind]
    while True:
        code = meta["prefix"] + secrets.token_hex(3)
        if not run(conn, f"SELECT 1 FROM {meta['table']} WHERE code = ?", (code,)).fetchone():
            return code


def next_order(conn, table):
    row = run(conn, f"SELECT MAX(sort_order) AS m FROM {table}").fetchone()
    return int((dict(row).get("m") if row else 0) or 0) + 1


def validate_quiz(data):
    short_title, question = text(data.get("short_title"), 20), text(data.get("question"), 300)
    if not short_title:
        raise ValueError("請填寫關卡名稱")
    if not question:
        raise ValueError("請填寫題目")
    options = []
    for option in data.get("options") or []:
        option_text = text(option.get("text"), 200)
        if not option_text:
            continue
        options.append({"text": option_text, "correct": bool(option.get("correct")), "exp": text(option.get("exp"), 300)})
    if not 2 <= len(options) <= 5:
        raise ValueError("每一題需要 2～5 個選項")
    if sum(1 for o in options if o["correct"]) != 1:
        raise ValueError("每一題需要剛好 1 個正確答案")
    if any(not o["exp"] for o in options):
        raise ValueError("請為每個選項填寫解析說明（作答後顯示）")
    return short_title, question, options


def validate_plant(data):
    name, category = text(data.get("name"), 30), str(data.get("category") or "")
    if not name:
        raise ValueError("請填寫植物名稱")
    if category not in PLANT_CATEGORIES:
        raise ValueError("請選擇植物分類")
    role, desc = text(data.get("role"), 30), text(data.get("description"), 300)
    if not role:
        raise ValueError("請填寫生態角色")
    if not desc:
        raise ValueError("請填寫植物說明")
    img = data.get("img")
    if img not in (None, "", "keep"):
        if not re.fullmatch(r"data:image/(jpeg|png|webp);base64,[A-Za-z0-9+/=]+", img or ""):
            raise ValueError("植物照片格式不正確")
        if len(img) > MAX_IMAGE_CHARS:
            raise ValueError("植物照片太大，請換一張較小的照片")
    return name, text(data.get("sci"), 60), role, category, desc, img


def validate_sdg(data):
    label, target = text(data.get("label"), 40), text(data.get("target_desc"), 200)
    if not label:
        raise ValueError("請填寫 SDG 名稱，例如：SDG 15｜陸域生命")
    if not target:
        raise ValueError("請填寫對應的森林行動說明")
    color = data.get("color") if data.get("color") in SDG_COLORS else SDG_COLORS[0]
    return label, color, target


def sort_value(data, fallback):
    try:
        return int(data.get("sort_order"))
    except (TypeError, ValueError):
        return fallback


def decode_list(value):
    try:
        result = json.loads(value or "[]")
        return result if isinstance(result, list) else []
    except ValueError:
        return []


def install_forest_content(app, require_admin, staff_roles):
    from typing import Any, Dict

    from fastapi import Body, Depends, HTTPException, Query

    def can_edit(user):
        if user.get("role") not in ("admin", "teacher"):
            raise HTTPException(403, "檢視帳號只能查看，不能修改題型")

    def guard(handler):
        try:
            return handler()
        except RuntimeError as error:
            raise HTTPException(503, str(error))
        except ValueError as error:
            raise HTTPException(400, str(error))

    @app.get("/api/forest/content")
    def forest_content():
        """前台：目前啟用的題型（不需登入，未登入的訪客也能玩）。"""
        def handler():
            with get_forest_db() as conn:
                ensure_content(conn, conn_key(conn))
                return public_content(conn)
        return guard(handler)

    def conn_key(conn):
        return "turso" if conn.__class__.__name__ == "TursoConnection" else "local"

    @app.get("/api/admin/forest/content")
    def admin_forest_content(user: dict = Depends(require_admin)):
        def handler():
            with get_forest_db() as conn:
                ensure_content(conn, conn_key(conn))
                quizzes, plants, sdgs = list_content(conn)
                return {"quizzes": quizzes, "plants": plants, "sdgs": sdgs,
                        "categories": PLANT_CATEGORIES, "colors": list(SDG_COLORS)}
        return guard(handler)

    @app.post("/api/admin/forest/{kind}")
    def admin_forest_create(kind: str, data: Dict[str, Any] = Body(...), user: dict = Depends(require_admin)):
        return save_item(kind, None, data, user)

    @app.put("/api/admin/forest/{kind}/{item_id}")
    def admin_forest_update(kind: str, item_id: int, data: Dict[str, Any] = Body(...), user: dict = Depends(require_admin)):
        return save_item(kind, item_id, data, user)

    def save_item(kind, item_id, data, user):
        if kind not in KINDS:
            raise HTTPException(404, "找不到這種題型")
        can_edit(user)
        meta = KINDS[kind]

        def handler():
            now = now_taipei()
            with get_forest_db() as conn:
                ensure_content(conn, conn_key(conn))
                table = meta["table"]
                if item_id is not None and not run(conn, f"SELECT 1 FROM {table} WHERE id = ?", (item_id,)).fetchone():
                    raise LookupError
                order = sort_value(data, next_order(conn, table) if item_id is None else 0)
                enabled = 0 if data.get("enabled") is False else 1
                if kind == "quiz":
                    short_title, question, options = validate_quiz(data)
                    values = (short_title, question, json.dumps(options, ensure_ascii=False))
                    if item_id is None:
                        run(conn, "INSERT INTO forest_quizzes (code, short_title, question, options, sort_order, enabled, updated_at) "
                                  "VALUES (?,?,?,?,?,?,?)", (next_code(conn, kind), *values, order, enabled, now))
                    else:
                        run(conn, "UPDATE forest_quizzes SET short_title=?, question=?, options=?, sort_order=?, enabled=?, updated_at=? "
                                  "WHERE id=?", (*values, order, enabled, now, item_id))
                elif kind == "plant":
                    name, sci, role, category, desc, img = validate_plant(data)
                    if item_id is None:
                        run(conn, "INSERT INTO forest_plants (code, name, sci, role, category, description, img, sort_order, enabled, updated_at) "
                                  "VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (next_code(conn, kind), name, sci, role, category, desc, "" if img in (None, "keep") else img,
                             order, enabled, now))
                    else:
                        image_sql, image_args = ("", ()) if img in (None, "keep") else (", img=?", (img,))
                        run(conn, f"UPDATE forest_plants SET name=?, sci=?, role=?, category=?, description=?, sort_order=?, "
                                  f"enabled=?, updated_at=?{image_sql} WHERE id=?",
                            (name, sci, role, category, desc, order, enabled, now, *image_args, item_id))
                else:
                    label, color, target = validate_sdg(data)
                    if item_id is None:
                        run(conn, "INSERT INTO forest_sdg_pairs (code, label, color, target_desc, sort_order, enabled, updated_at) "
                                  "VALUES (?,?,?,?,?,?,?)", (next_code(conn, kind), label, color, target, order, enabled, now))
                    else:
                        run(conn, "UPDATE forest_sdg_pairs SET label=?, color=?, target_desc=?, sort_order=?, enabled=?, updated_at=? "
                                  "WHERE id=?", (label, color, target, order, enabled, now, item_id))
                ensure_one_enabled(conn, kind)
            return {"success": True, "message": f"{meta['label']}已{'新增' if item_id is None else '更新'}"}
        try:
            return guard(handler)
        except LookupError:
            raise HTTPException(404, f"找不到這筆{meta['label']}")

    def ensure_one_enabled(conn, kind):
        table = KINDS[kind]["table"]
        if not run(conn, f"SELECT 1 FROM {table} WHERE enabled = 1").fetchone():
            raise ValueError(f"至少要保留 1 筆啟用中的{KINDS[kind]['label']}，前台才能進行")

    @app.delete("/api/admin/forest/{kind}/{item_id}")
    def admin_forest_delete(kind: str, item_id: int, user: dict = Depends(require_admin)):
        if kind not in KINDS:
            raise HTTPException(404, "找不到這種題型")
        can_edit(user)
        meta = KINDS[kind]

        def handler():
            with get_forest_db() as conn:
                ensure_content(conn, conn_key(conn))
                row = run(conn, f"SELECT enabled FROM {meta['table']} WHERE id = ?", (item_id,)).fetchone()
                if not row:
                    raise LookupError
                others = run(conn, f"SELECT COUNT(*) AS c FROM {meta['table']} WHERE enabled = 1 AND id <> ?", (item_id,)).fetchone()
                if not int(dict(others)["c"] or 0):
                    raise ValueError(f"至少要保留 1 筆啟用中的{meta['label']}，前台才能進行")
                run(conn, f"DELETE FROM {meta['table']} WHERE id = ?", (item_id,))
            return {"success": True, "message": f"{meta['label']}已刪除"}
        try:
            return guard(handler)
        except LookupError:
            raise HTTPException(404, f"找不到這筆{meta['label']}")

    # ---------------------------------------------------------------- 實地觀察單（已送出成果證書）
    @app.get("/api/admin/forest/worksheets")
    def admin_forest_worksheets(q: str = "", page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                                user: dict = Depends(require_admin)):
        year = int(user.get("academic_year_id", 1) or 1)

        def handler():
            with get_forest_db() as conn:
                where, args = ["academic_year_id = ?"], [year]
                keyword = q.strip()
                if keyword:
                    where.append("(student_name LIKE ? OR user_name LIKE ? OR unit_name LIKE ? OR unit_code LIKE ?)")
                    args += [f"%{keyword}%"] * 4
                clause = " WHERE " + " AND ".join(where)
                total = int(dict(run(conn, f"SELECT COUNT(*) AS c FROM forest_worksheets{clause}", args).fetchone())["c"] or 0)
                rows = run(conn, f"SELECT id, {SEQ_SQL} AS seq, user_id, account_type, student_name, user_name, unit_code, unit_name, observe_date, "
                                 f"quiz_count, quiz_total, plant_count, plant_total, sdg_count, sdg_total, progress_pct, "
                                 f"certificate_count, created_at, updated_at FROM forest_worksheets{clause} "
                                 f"ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?",
                           args + [page_size, (page - 1) * page_size]).fetchall()
                items = [dict(r) for r in rows]
                fill_units(conn, year, items)
                return {"items": items, "total": total, "page": page, "page_size": page_size}
        return guard(handler)

    def fill_units(conn, year, items):
        """舊紀錄沒有存分會單位時，改用學習進度裡的單位。"""
        for item in items:
            if item.get("unit_name"):
                continue
            row = run(conn, "SELECT unit_name FROM forest_learning_progress WHERE academic_year_id=? AND user_id=? AND account_type=?",
                      (year, item["user_id"], item["account_type"])).fetchone()
            item["unit_name"] = (dict(row).get("unit_name") if row else "") or ""

    @app.get("/api/admin/forest/worksheets/{worksheet_id}")
    def admin_forest_worksheet(worksheet_id: int, user: dict = Depends(require_admin)):
        year = int(user.get("academic_year_id", 1) or 1)

        def handler():
            with get_forest_db() as conn:
                ensure_content(conn, conn_key(conn))
                row = run(conn, f"SELECT *, {SEQ_SQL} AS seq FROM forest_worksheets WHERE id = ? AND academic_year_id = ?",
                          (worksheet_id, year)).fetchone()
                if not row:
                    raise LookupError
                ws = dict(row)
                ws["stations"] = decode_list(ws.get("stations"))
                fill_units(conn, year, [ws])
                passed = {key: decode_list(ws.get(key)) for key in ("quiz_passed", "plant_checked", "sdg_matched")}
                if not any(passed.values()):  # 舊紀錄：改用目前學習進度
                    progress = run(conn, "SELECT quiz_passed, plant_checked, sdg_matched FROM forest_learning_progress "
                                         "WHERE academic_year_id=? AND user_id=? AND account_type=?",
                                   (year, ws["user_id"], ws["account_type"])).fetchone()
                    if progress:
                        passed = {key: decode_list(dict(progress).get(key)) for key in passed}
                events = [dict(r) for r in run(conn, "SELECT module, item_id, item_name, action, detail, created_at "
                                                     "FROM forest_learning_events WHERE academic_year_id=? AND user_id=? AND account_type=? "
                                                     "ORDER BY id DESC LIMIT 300",
                                               (year, ws["user_id"], ws["account_type"])).fetchall()]
                quizzes, plants, sdgs = list_content(conn)
                for plant in plants:
                    plant.pop("img", None)
                return {"worksheet": ws, "passed": passed, "events": events,
                        "content": {"quizzes": quizzes, "plants": plants, "sdgs": sdgs}, "categories": PLANT_CATEGORIES}
        try:
            return guard(handler)
        except LookupError:
            raise HTTPException(404, "找不到這份實地觀察單")
