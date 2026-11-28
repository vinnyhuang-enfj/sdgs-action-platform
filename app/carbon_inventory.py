"""前台「碳足跡盤查表」與後台「碳足跡盤查表(評分)」。

- 活動階段（carbon_stages）：後台可新增／修改／刪除，已被盤查表引用的階段不可刪除。
- 盤查表（carbon_inventories）＋ 活動內容明細（carbon_inventory_items）：學員填寫、儲存草稿、正式提交；
  後台查詢與評分。
- 明細保存係數當下的名稱、數值與宣告單位：後台重新「批次下載」係數時，舊盤查表的計算結果不會跑掉。
"""
import json
import math
from datetime import date

from app.carbon_factors import CATEGORY_TREE, ensure_tables as ensure_factor_tables, now_taipei, run

DEFAULT_STAGES = ("前期策劃", "準備階段", "人員移動", "活動當天", "結束處理", "其他物資")
STATUSES = {"draft": "草稿", "submitted": "待評分", "graded": "已評分"}
REQUIRED_MESSAGE = "編號[{code}]該列標示 * 為必填，請填寫完整。"

CREATE_SQL = (
    """CREATE TABLE IF NOT EXISTS carbon_stages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        sort_order INTEGER NOT NULL DEFAULT 0,
        created_at TEXT,
        updated_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS carbon_inventories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        academic_year_id INTEGER NOT NULL DEFAULT 1,
        user_id INTEGER NOT NULL,
        account_type TEXT NOT NULL DEFAULT 'student',
        user_name TEXT,
        unit_name TEXT,
        start_date TEXT,
        end_date TEXT,
        activity_name TEXT,
        total_emission REAL DEFAULT 0,
        item_count INTEGER DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'draft',
        score INTEGER,
        teacher_comment TEXT,
        graded_by_name TEXT,
        graded_at TEXT,
        submitted_at TEXT,
        created_at TEXT,
        updated_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS carbon_inventory_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        inventory_id INTEGER NOT NULL,
        stage_id INTEGER NOT NULL,
        stage_name TEXT,
        seq INTEGER NOT NULL DEFAULT 1,
        work_item TEXT,
        group_name TEXT,
        category_name TEXT,
        factor_id INTEGER,
        factor_name TEXT,
        coe REAL,
        coe_text TEXT,
        unit TEXT,
        quantity REAL,
        note TEXT,
        emission REAL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_carbon_items_inventory ON carbon_inventory_items(inventory_id)",
    "CREATE INDEX IF NOT EXISTS idx_carbon_items_stage ON carbon_inventory_items(stage_id)",
    "CREATE INDEX IF NOT EXISTS idx_carbon_inventories_owner ON carbon_inventories(academic_year_id, user_id, account_type)",
)

_READY = set()  # 每個資料庫只建表一次（Turso 每個 SQL 都是一次 HTTP 請求）


def ensure_tables(conn, key="default"):
    if key in _READY:
        return
    ensure_factor_tables(conn)
    for sql in CREATE_SQL:
        run(conn, sql)
    if not run(conn, "SELECT COUNT(*) FROM carbon_stages").fetchone()[0]:
        now = now_taipei()
        for order, name in enumerate(DEFAULT_STAGES, start=1):
            run(conn, "INSERT INTO carbon_stages (name, sort_order, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (name, order, now, now))
    _READY.add(key)


def reset_cache():
    _READY.clear()


# ----------------------------------------------------------------- 活動階段
def list_stages(conn, with_usage=False):
    rows = [dict(r) for r in run(conn, "SELECT id, name, sort_order, updated_at FROM carbon_stages "
                                       "ORDER BY sort_order, id").fetchall()]
    usage = {}
    if with_usage:
        usage = {r[0]: r[1] for r in run(conn, "SELECT stage_id, COUNT(*) FROM carbon_inventory_items "
                                               "GROUP BY stage_id").fetchall()}
    for index, row in enumerate(rows, start=1):
        row["no"] = index
        row["label"] = f"{index}. {row['name']}"
        if with_usage:
            row["used_count"] = usage.get(row["id"], 0)
            row["deletable"] = row["used_count"] == 0
    return rows


def clean_stage_name(name):
    name = " ".join(str(name or "").split())
    if not name:
        raise ValueError("請輸入活動階段名稱")
    if len(name) > 30:
        raise ValueError("活動階段名稱請勿超過 30 個字")
    return name


# ----------------------------------------------------------------- 數值
def to_float(value):
    if value is None or value == "":
        return None
    try:
        number = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def text(value, limit=500):
    return str(value or "").strip()[:limit]


def parse_date(value):
    try:
        return date.fromisoformat(str(value or "").strip())
    except ValueError:
        return None


# ----------------------------------------------------------------- 驗證
def normalize_items(items, stages):
    """依活動階段順序整理明細並補上編號；未知的活動階段直接拒絕。"""
    stage_map = {s["id"]: s for s in stages}
    grouped = {s["id"]: [] for s in stages}
    for raw in items or []:
        stage_id = int(raw.get("stage_id") or 0)
        if stage_id not in stage_map:
            raise ValueError("活動階段已變更，請重新整理頁面後再試一次")
        coe = to_float(raw.get("coe"))
        quantity = to_float(raw.get("quantity"))
        grouped[stage_id].append({
            "stage_id": stage_id,
            "stage_name": stage_map[stage_id]["name"],
            "work_item": text(raw.get("work_item"), 200),
            "group_name": text(raw.get("group_name"), 30),
            "category_name": text(raw.get("category_name"), 30),
            "factor_id": int(raw["factor_id"]) if str(raw.get("factor_id") or "").isdigit() else None,
            "factor_name": text(raw.get("factor_name"), 200),
            "coe": coe,
            "coe_text": text(raw.get("coe_text"), 40),
            "unit": text(raw.get("unit"), 60),
            "quantity": quantity,
            "note": text(raw.get("note"), 500),
            "emission": round(coe * quantity, 6) if coe is not None and quantity is not None else None,
        })
    result = []
    for stage in stages:
        for seq, item in enumerate(grouped[stage["id"]], start=1):
            item["seq"] = seq
            item["code"] = f"{stage['no']}-{seq}"
            result.append(item)
    return result


def missing_required(item):
    filled = all((item["work_item"], item["group_name"], item["category_name"], item["factor_name"],
                  item["unit"], item["coe"] is not None))
    return not filled or item["quantity"] is None or item["quantity"] <= 0


def validate_submission(data, items):
    if not text(data.get("unit_name")):
        raise ValueError("請填寫所屬分會／分團／童軍團")
    start, end = parse_date(data.get("start_date")), parse_date(data.get("end_date"))
    if not start or not end:
        raise ValueError("請填寫活動日期區間的開始日期與結束日期")
    if end < start:
        raise ValueError("活動結束日期不可早於開始日期")
    if not text(data.get("activity_name")):
        raise ValueError("請填寫活動名稱")
    if not items:
        raise ValueError("活動內容至少需要填寫一列")
    for item in items:
        if missing_required(item):
            raise ValueError(REQUIRED_MESSAGE.format(code=item["code"]))


# ----------------------------------------------------------------- 讀取
def load_inventory(conn, inventory_id):
    row = run(conn, "SELECT * FROM carbon_inventories WHERE id = ?", (inventory_id,)).fetchone()
    if not row:
        return None
    inventory = dict(row)
    stages = list_stages(conn)
    numbers = {s["id"]: s["no"] for s in stages}
    names = {s["id"]: s["name"] for s in stages}
    items = [dict(r) for r in run(conn, "SELECT * FROM carbon_inventory_items WHERE inventory_id = ? "
                                       "ORDER BY id", (inventory_id,)).fetchall()]
    order = {s["id"]: i for i, s in enumerate(stages)}
    items.sort(key=lambda r: (order.get(r["stage_id"], 999), r["seq"], r["id"]))
    for item in items:
        item["stage_name"] = names.get(item["stage_id"], item.get("stage_name") or "")
        item["code"] = f"{numbers.get(item['stage_id'], '?')}-{item['seq']}"
    inventory["items"] = items
    inventory["status_label"] = STATUSES.get(inventory["status"], inventory["status"])
    inventory["stages"] = stages
    return inventory


def summary_row(row):
    data = dict(row)
    data["status_label"] = STATUSES.get(data["status"], data["status"])
    return data


# ----------------------------------------------------------------- FastAPI
def install_carbon_inventory(app, require_user, require_admin, get_db, staff_roles, get_account_type):
    from typing import List, Optional

    from fastapi import Depends, HTTPException
    from pydantic import BaseModel, Field

    class ItemIn(BaseModel):
        stage_id: int
        work_item: Optional[str] = ""
        group_name: Optional[str] = ""
        category_name: Optional[str] = ""
        factor_id: Optional[int] = None
        factor_name: Optional[str] = ""
        coe: Optional[float] = None
        coe_text: Optional[str] = ""
        unit: Optional[str] = ""
        quantity: Optional[float] = None
        note: Optional[str] = ""

    class InventoryIn(BaseModel):
        unit_name: Optional[str] = ""
        start_date: Optional[str] = ""
        end_date: Optional[str] = ""
        activity_name: Optional[str] = ""
        status: str = "draft"
        items: List[ItemIn] = Field(default_factory=list)

    class StageIn(BaseModel):
        name: str
        sort_order: Optional[int] = None

    class GradeIn(BaseModel):
        score: int = Field(ge=0, le=100)
        comment: Optional[str] = ""

    def db():
        conn_cm = get_db(unscoped=True)
        return conn_cm

    def year_of(user):
        return int(user.get("academic_year_id", 1) or 1)

    def is_staff(user):
        return user.get("role") in staff_roles

    def owns(user, inventory):
        return (inventory["user_id"] == user["user_id"] and inventory["account_type"] == get_account_type(user)
                and inventory["academic_year_id"] == year_of(user))

    # ---------------- 前台：選單與係數
    @app.get("/api/carbon-inventory/options")
    def carbon_inventory_options(user: dict = Depends(require_user)):
        with db() as conn:
            ensure_tables(conn)
            counts = {(r[0], r[1]): r[2] for r in run(conn, "SELECT group_name, category_name, COUNT(*) "
                                                            "FROM carbon_factors GROUP BY group_name, category_name").fetchall()}
            stages = list_stages(conn)
        tree = [{"name": group, "categories": [c for c in categories if counts.get((group, c))]}
                for group, categories in CATEGORY_TREE.items()]
        tree = [g for g in tree if g["categories"]]
        return {"groups": tree, "stages": stages, "factor_total": sum(counts.values())}

    @app.get("/api/carbon-inventory/factors")
    def carbon_inventory_factors(group: str, category: str, user: dict = Depends(require_user)):
        with db() as conn:
            ensure_tables(conn)
            rows = run(conn, "SELECT id, name, coe, coe_text, unit, announcement_year FROM carbon_factors "
                             "WHERE group_name = ? AND category_name = ? ORDER BY name, announcement_year DESC, id",
                       (group.strip(), category.strip())).fetchall()
        return {"items": [dict(r) for r in rows]}

    # ---------------- 前台：學員自己的盤查表
    @app.get("/api/carbon-inventories")
    def my_inventories(user: dict = Depends(require_user)):
        with db() as conn:
            ensure_tables(conn)
            rows = run(conn, "SELECT id, activity_name, start_date, end_date, status, score, total_emission, "
                             "item_count, updated_at FROM carbon_inventories WHERE academic_year_id = ? AND "
                             "user_id = ? AND account_type = ? ORDER BY updated_at DESC, id DESC",
                       (year_of(user), user["user_id"], get_account_type(user))).fetchall()
        return {"items": [summary_row(r) for r in rows]}

    @app.get("/api/carbon-inventories/{inventory_id}")
    def get_inventory(inventory_id: int, user: dict = Depends(require_user)):
        with db() as conn:
            ensure_tables(conn)
            inventory = load_inventory(conn, inventory_id)
        if not inventory:
            raise HTTPException(404, "找不到這份碳足跡盤查表")
        if not is_staff(user) and not owns(user, inventory):
            raise HTTPException(403, "無權查看他人的碳足跡盤查表")
        return inventory

    def save(user, data, inventory_id=None):
        if data.status not in ("draft", "submitted"):
            raise HTTPException(400, "盤查表狀態不正確")
        with db() as conn:
            ensure_tables(conn)
            stages = list_stages(conn)
            try:
                items = normalize_items([i.model_dump() for i in data.items], stages)
                if data.status == "submitted":
                    validate_submission(data.model_dump(), items)
            except ValueError as error:
                raise HTTPException(400, str(error))
            if data.start_date and data.end_date and parse_date(data.start_date) and parse_date(data.end_date) \
                    and parse_date(data.end_date) < parse_date(data.start_date):
                raise HTTPException(400, "活動結束日期不可早於開始日期")
            now = now_taipei()
            total = round(sum(i["emission"] or 0 for i in items), 6)
            fields = (text(data.unit_name, 100) or user.get("unit_name") or "", text(data.start_date, 10),
                      text(data.end_date, 10), text(data.activity_name, 200), total, len(items), data.status)
            if inventory_id is None:
                cursor = run(conn, "INSERT INTO carbon_inventories (academic_year_id, user_id, account_type, user_name, "
                                   "unit_name, start_date, end_date, activity_name, total_emission, item_count, status, "
                                   "submitted_at, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                             (year_of(user), user["user_id"], get_account_type(user), user.get("name", ""), *fields,
                              now if data.status == "submitted" else None, now, now))
                inventory_id = cursor.lastrowid
                if not inventory_id:
                    inventory_id = run(conn, "SELECT MAX(id) FROM carbon_inventories WHERE user_id = ? AND "
                                             "account_type = ?", (user["user_id"], get_account_type(user))).fetchone()[0]
            else:
                row = run(conn, "SELECT * FROM carbon_inventories WHERE id = ?", (inventory_id,)).fetchone()
                if not row:
                    raise HTTPException(404, "找不到這份碳足跡盤查表")
                if not owns(user, dict(row)):
                    raise HTTPException(403, "無權修改他人的碳足跡盤查表")
                if row["status"] == "graded":
                    raise HTTPException(400, "這份盤查表已完成評分，無法再修改")
                if row["status"] == "submitted" and data.status == "draft":
                    raise HTTPException(400, "已正式提交的盤查表不能改回草稿，請直接正式提交更新內容")
                run(conn, "UPDATE carbon_inventories SET unit_name=?, start_date=?, end_date=?, activity_name=?, "
                          "total_emission=?, item_count=?, status=?, submitted_at=COALESCE(submitted_at, ?), "
                          "updated_at=? WHERE id=?",
                    (*fields, now if data.status == "submitted" else None, now, inventory_id))
                run(conn, "DELETE FROM carbon_inventory_items WHERE inventory_id = ?", (inventory_id,))
            for item in items:
                run(conn, "INSERT INTO carbon_inventory_items (inventory_id, stage_id, stage_name, seq, work_item, "
                          "group_name, category_name, factor_id, factor_name, coe, coe_text, unit, quantity, note, "
                          "emission) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (inventory_id, item["stage_id"], item["stage_name"], item["seq"], item["work_item"],
                     item["group_name"], item["category_name"], item["factor_id"], item["factor_name"], item["coe"],
                     item["coe_text"], item["unit"], item["quantity"], item["note"], item["emission"]))
        message = "盤查表已正式提交！" if data.status == "submitted" else "草稿已儲存！"
        return {"success": True, "id": inventory_id, "status": data.status, "total_emission": total,
                "message": message}

    def require_student(user):
        if is_staff(user):
            raise HTTPException(403, "碳足跡盤查表由學員填寫，請以學員帳號登入")

    @app.post("/api/carbon-inventories")
    def create_inventory(data: InventoryIn, user: dict = Depends(require_user)):
        require_student(user)
        return save(user, data)

    @app.put("/api/carbon-inventories/{inventory_id}")
    def update_inventory(inventory_id: int, data: InventoryIn, user: dict = Depends(require_user)):
        require_student(user)
        return save(user, data, inventory_id)

    @app.delete("/api/carbon-inventories/{inventory_id}")
    def delete_inventory(inventory_id: int, user: dict = Depends(require_user)):
        require_student(user)
        with db() as conn:
            ensure_tables(conn)
            row = run(conn, "SELECT * FROM carbon_inventories WHERE id = ?", (inventory_id,)).fetchone()
            if not row:
                raise HTTPException(404, "找不到這份碳足跡盤查表")
            if not owns(user, dict(row)):
                raise HTTPException(403, "無權刪除他人的碳足跡盤查表")
            if row["status"] != "draft":
                raise HTTPException(400, "只能刪除草稿；已提交的盤查表請聯絡管理員")
            run(conn, "DELETE FROM carbon_inventory_items WHERE inventory_id = ?", (inventory_id,))
            run(conn, "DELETE FROM carbon_inventories WHERE id = ?", (inventory_id,))
        return {"success": True, "message": "草稿已刪除"}

    # ---------------- 後台：活動階段
    @app.get("/api/admin/carbon-stages")
    def admin_stages(user: dict = Depends(require_admin)):
        with db() as conn:
            ensure_tables(conn)
            return {"items": list_stages(conn, with_usage=True)}

    @app.post("/api/admin/carbon-stages")
    def admin_create_stage(data: StageIn, user: dict = Depends(require_admin)):
        try:
            name = clean_stage_name(data.name)
        except ValueError as error:
            raise HTTPException(400, str(error))
        with db() as conn:
            ensure_tables(conn)
            if run(conn, "SELECT 1 FROM carbon_stages WHERE name = ?", (name,)).fetchone():
                raise HTTPException(400, f"活動階段「{name}」已存在")
            order = data.sort_order
            if order is None:
                order = (run(conn, "SELECT MAX(sort_order) FROM carbon_stages").fetchone()[0] or 0) + 1
            now = now_taipei()
            run(conn, "INSERT INTO carbon_stages (name, sort_order, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (name, int(order), now, now))
        return {"success": True, "message": f"已新增活動階段「{name}」"}

    @app.put("/api/admin/carbon-stages/{stage_id}")
    def admin_update_stage(stage_id: int, data: StageIn, user: dict = Depends(require_admin)):
        try:
            name = clean_stage_name(data.name)
        except ValueError as error:
            raise HTTPException(400, str(error))
        with db() as conn:
            ensure_tables(conn)
            row = run(conn, "SELECT id, sort_order FROM carbon_stages WHERE id = ?", (stage_id,)).fetchone()
            if not row:
                raise HTTPException(404, "找不到這個活動階段")
            if run(conn, "SELECT 1 FROM carbon_stages WHERE name = ? AND id <> ?", (name, stage_id)).fetchone():
                raise HTTPException(400, f"活動階段「{name}」已存在")
            order = row[1] if data.sort_order is None else int(data.sort_order)
            run(conn, "UPDATE carbon_stages SET name = ?, sort_order = ?, updated_at = ? WHERE id = ?",
                (name, order, now_taipei(), stage_id))
        return {"success": True, "message": f"已更新活動階段「{name}」"}

    @app.delete("/api/admin/carbon-stages/{stage_id}")
    def admin_delete_stage(stage_id: int, user: dict = Depends(require_admin)):
        with db() as conn:
            ensure_tables(conn)
            row = run(conn, "SELECT name FROM carbon_stages WHERE id = ?", (stage_id,)).fetchone()
            if not row:
                raise HTTPException(404, "找不到這個活動階段")
            used = run(conn, "SELECT COUNT(*) FROM carbon_inventory_items WHERE stage_id = ?", (stage_id,)).fetchone()[0]
            if used:
                raise HTTPException(400, f"活動階段「{row[0]}」已被 {used} 筆盤查表活動內容引用，不可刪除")
            if run(conn, "SELECT COUNT(*) FROM carbon_stages").fetchone()[0] <= 1:
                raise HTTPException(400, "至少需要保留一個活動階段")
            run(conn, "DELETE FROM carbon_stages WHERE id = ?", (stage_id,))
        return {"success": True, "message": f"已刪除活動階段「{row[0]}」"}

    # ---------------- 後台：盤查表評分
    @app.get("/api/admin/carbon-inventories")
    def admin_inventories(status: str = "", q: str = "", page: int = 1, page_size: int = 20,
                          user: dict = Depends(require_admin)):
        page, page_size = max(1, page), min(max(1, page_size), 100)
        where, params = ["academic_year_id = ?"], [year_of(user)]
        if status in STATUSES:
            where.append("status = ?")
            params.append(status)
        else:
            where.append("status <> 'draft'")
        if q.strip():
            like = f"%{q.strip()}%"
            where.append("(user_name LIKE ? OR unit_name LIKE ? OR activity_name LIKE ?)")
            params += [like, like, like]
        clause = " AND ".join(where)
        with db() as conn:
            ensure_tables(conn)
            total = run(conn, f"SELECT COUNT(*) FROM carbon_inventories WHERE {clause}", params).fetchone()[0]
            rows = run(conn, f"SELECT id, user_id, account_type, user_name, unit_name, activity_name, start_date, "
                             f"end_date, total_emission, item_count, status, score, submitted_at, updated_at "
                             f"FROM carbon_inventories WHERE {clause} ORDER BY "
                             f"CASE status WHEN 'submitted' THEN 0 WHEN 'graded' THEN 1 ELSE 2 END, updated_at DESC, id DESC "
                             f"LIMIT ? OFFSET ?", [*params, page_size, (page - 1) * page_size]).fetchall()
            counts = {r[0]: r[1] for r in run(conn, "SELECT status, COUNT(*) FROM carbon_inventories WHERE "
                                                    "academic_year_id = ? GROUP BY status", (year_of(user),)).fetchall()}
        return {"items": [summary_row(r) for r in rows], "total": total, "page": page, "page_size": page_size,
                "pages": max(1, math.ceil(total / page_size)), "counts": counts}

    @app.put("/api/admin/carbon-inventories/{inventory_id}/grade")
    def admin_grade_inventory(inventory_id: int, data: GradeIn, user: dict = Depends(require_admin)):
        with db() as conn:
            ensure_tables(conn)
            row = run(conn, "SELECT status, user_name FROM carbon_inventories WHERE id = ?", (inventory_id,)).fetchone()
            if not row:
                raise HTTPException(404, "找不到這份碳足跡盤查表")
            if row[0] == "draft":
                raise HTTPException(400, "草稿尚未正式提交，無法評分")
            run(conn, "UPDATE carbon_inventories SET score = ?, teacher_comment = ?, graded_by_name = ?, graded_at = ?, "
                      "status = 'graded' WHERE id = ?",
                (data.score, text(data.comment, 2000), user.get("name", ""), now_taipei(), inventory_id))
        return {"success": True, "message": f"評分完成！已記錄成績 {data.score} 分。"}
