"""碳足跡排放係數（環境部環境資料開放平臺 CFP_P_02）批次下載與查詢。

資料來源：https://data.moenv.gov.tw/dataset/detail/CFP_P_02
API     ：https://data.moenv.gov.tw/api/v2/CFP_P_02?api_key=...&limit=1000&offset=0&format=json

- API 金鑰從環境變數 MOENV_API_KEY 讀取（.env / Vercel 環境變數），不寫死在程式碼中。
- 以 offset 迴圈分頁抓取，直到回傳筆數小於 limit 或為空陣列。
- 每次請求逾時 30 秒，網路瞬斷或 5xx 錯誤最多重試 3 次（指數退避 1、2、4 秒）。
- 範疇三欄位官方拼成 Scpoe3_iso / Scpoe3_ghg 且大小寫不一，清理時統一成 scope3_iso / scope3_ghg。
- coe（係數值）與 announcementyear（公告年份）安全轉成數值，空值或非數字不會報錯。
- 下載完成後整批取代資料表（同一筆交易），失敗時保留舊資料。
"""
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone

import requests

API_URL = "https://data.moenv.gov.tw/api/v2/CFP_P_02"
DATASET_URL = "https://data.moenv.gov.tw/dataset/detail/CFP_P_02"
PAGE_LIMIT = 1000
TIMEOUT = 30
MAX_RETRIES = 3
TAIPEI = timezone(timedelta(hours=8))

# 原始欄位（不分大小寫、含官方拼字錯誤）→ 標準欄位
FIELD_ALIASES = {
    "name": "name",
    "coe": "coe",
    "unit": "unit",
    "departmentname": "department_name",
    "announcementyear": "announcement_year",
    "scpoe3_iso": "scope3_iso",
    "scope3_iso": "scope3_iso",
    "scpoe3_ghg": "scope3_ghg",
    "scope3_ghg": "scope3_ghg",
}
COLUMNS = ("name", "coe", "coe_text", "unit", "department_name", "announcement_year", "scope3_iso", "scope3_ghg")

CREATE_SQL = (
    """CREATE TABLE IF NOT EXISTS carbon_factors (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        coe REAL,
        coe_text TEXT,
        unit TEXT,
        department_name TEXT,
        announcement_year INTEGER,
        scope3_iso TEXT,
        scope3_ghg TEXT,
        raw_json TEXT
    )""",
    "CREATE TABLE IF NOT EXISTS carbon_factor_meta (key TEXT PRIMARY KEY, value TEXT)",
)


class CarbonFactorError(RuntimeError):
    pass


# ----------------------------------------------------------------- 清理
def to_number(value):
    """安全轉成數值：空值、非數字字串回傳 None，不會報錯。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        match = re.search(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", text)
        return float(match.group()) if match else None


def to_year(value):
    number = to_number(value)
    return int(number) if number is not None and 1900 <= number <= 2200 else None


def normalize_record(raw):
    """統一欄位名稱（大小寫、Scpoe 拼字）並清理資料型態；保留原始資料於 raw。"""
    record = {}
    for key, value in raw.items():
        standard = FIELD_ALIASES.get(str(key).strip().lower())
        if standard and standard not in record:
            record[standard] = value.strip() if isinstance(value, str) else value
    coe_text = record.get("coe")
    return {
        "name": (record.get("name") or "").strip() if isinstance(record.get("name"), str) else str(record.get("name") or ""),
        "coe": to_number(coe_text),
        "coe_text": "" if coe_text is None else str(coe_text),
        "unit": record.get("unit") or "",
        "department_name": record.get("department_name") or "",
        "announcement_year": to_year(record.get("announcement_year")),
        "scope3_iso": record.get("scope3_iso") or "",
        "scope3_ghg": record.get("scope3_ghg") or "",
        "raw": raw,
    }


# ----------------------------------------------------------------- 抓取
def api_key():
    key = os.environ.get("MOENV_API_KEY", "").strip()
    if not key:
        raise CarbonFactorError("尚未設定環境部 API 金鑰（MOENV_API_KEY），請先到環境部環境資料開放平臺申請並設定。")
    return key


def fetch_page(session, key, offset, limit=PAGE_LIMIT):
    params = {"api_key": key, "limit": limit, "offset": offset, "format": "json"}
    last_error = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            response = session.get(API_URL, params=params, timeout=TIMEOUT,
                                   headers={"User-Agent": "SIA-carbon-factor-sync/1.0"})
            if response.status_code >= 500:
                last_error = f"環境部 API 暫時無法回應（HTTP {response.status_code}）"
            elif response.status_code in (401, 403):
                raise CarbonFactorError("環境部 API 金鑰無效或沒有權限，請確認 MOENV_API_KEY。")
            elif not response.ok:
                raise CarbonFactorError(f"環境部 API 回應錯誤（HTTP {response.status_code}）")
            else:
                data = response.json()
                records = data.get("records", data) if isinstance(data, dict) else data
                if not isinstance(records, list):
                    raise CarbonFactorError("環境部 API 回傳格式無法辨識")
                return records
        except (requests.Timeout, requests.ConnectionError) as error:
            last_error = f"連線環境部 API 失敗：{type(error).__name__}"
        except ValueError:
            last_error = "環境部 API 回傳的不是有效的 JSON"
        if attempt < MAX_RETRIES:
            time.sleep(2 ** attempt)  # 指數退避：1、2、4 秒
    raise CarbonFactorError(last_error or "環境部 API 無法使用")


def fetch_all(key=None, limit=PAGE_LIMIT, session=None):
    key = key or api_key()
    session = session or requests.Session()
    rows, offset = [], 0
    while True:
        page = fetch_page(session, key, offset, limit)
        rows.extend(page)
        if len(page) < limit:
            break
        offset += limit
        if offset > 200000:
            raise CarbonFactorError("資料筆數異常，已停止抓取")
    return [normalize_record(r) for r in rows if isinstance(r, dict)]


def now_taipei():
    return datetime.now(TAIPEI).strftime("%Y-%m-%d %H:%M:%S")


def summary(records, fetched_at):
    years = [r["announcement_year"] for r in records if r["announcement_year"]]
    return {"updated_at": fetched_at, "total": len(records), "latest_year": max(years) if years else None}


# ----------------------------------------------------------------- 資料庫
# 平台同時支援本機 SQLite 與 Turso（HTTP）連線；一律透過 cursor 存取，並以欄位順序讀值。
def run(conn, sql, params=()):
    return conn.cursor().execute(sql, params)


def ensure_tables(conn):
    for sql in CREATE_SQL:
        run(conn, sql)


def replace_all(conn, records, meta):
    """整批取代：同一筆交易內刪除舊資料並寫入新資料，失敗時保留舊資料。"""
    insert = ("INSERT INTO carbon_factors (name, coe, coe_text, unit, department_name, announcement_year, "
              "scope3_iso, scope3_ghg, raw_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)")
    statements = ["DELETE FROM carbon_factors"]
    for r in records:
        statements.append((insert, (r["name"], r["coe"], r["coe_text"], r["unit"], r["department_name"],
                                    r["announcement_year"], r["scope3_iso"], r["scope3_ghg"],
                                    json.dumps(r["raw"], ensure_ascii=False))))
    for key, value in meta.items():
        statements.append(("INSERT OR REPLACE INTO carbon_factor_meta (key, value) VALUES (?, ?)",
                           (key, "" if value is None else str(value))))
    cursor = conn.cursor()
    if hasattr(cursor, "execute_transaction"):  # Turso：單一 HTTP 交易
        cursor.execute_transaction(statements)
        return
    try:  # SQLite：同一個交易，失敗時回復
        for item in statements:
            sql, params = (item, ()) if isinstance(item, str) else item
            cursor.execute(sql, params)
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def read_meta(conn):
    return {row[0]: row[1] for row in run(conn, "SELECT key, value FROM carbon_factor_meta").fetchall()}


ITEM_FIELDS = ("id", "name", "coe", "coe_text", "unit", "department_name", "announcement_year",
               "scope3_iso", "scope3_ghg")


def query(conn, scope3_iso="", scope3_ghg="", keyword="", page=1, page_size=50):
    where, params = [], []
    if scope3_iso:
        where.append("scope3_iso = ?")
        params.append(scope3_iso)
    if scope3_ghg:
        where.append("scope3_ghg = ?")
        params.append(scope3_ghg)
    if keyword:
        where.append("(name LIKE ? OR unit LIKE ? OR department_name LIKE ?)")
        params.extend([f"%{keyword}%"] * 3)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    total = run(conn, f"SELECT COUNT(*) FROM carbon_factors{clause}", tuple(params)).fetchone()[0]
    page = max(1, int(page))
    page_size = min(200, max(1, int(page_size)))
    rows = run(conn,
        f"SELECT {', '.join(ITEM_FIELDS)} FROM carbon_factors{clause} "
        f"ORDER BY announcement_year DESC, name ASC, id ASC LIMIT ? OFFSET ?",
        tuple(params) + (page_size, (page - 1) * page_size)).fetchall()
    items = [{field: row[i] for i, field in enumerate(ITEM_FIELDS)} for row in rows]
    return {"total": total, "page": page, "page_size": page_size, "items": items}


def options(conn):
    def distinct(column):
        return [r[0] for r in run(conn, f"SELECT DISTINCT {column} FROM carbon_factors "
                                        f"WHERE {column} <> '' ORDER BY {column}").fetchall()]
    return {"scope3_iso": distinct("scope3_iso"), "scope3_ghg": distinct("scope3_ghg")}


# ----------------------------------------------------------------- FastAPI
def install_carbon_factors(app, require_admin, get_db):
    from fastapi import Depends, HTTPException
    from starlette.concurrency import run_in_threadpool

    def sync_now(user):
        fetched_at = now_taipei()
        records = fetch_all()
        if not records:
            raise CarbonFactorError("環境部 API 沒有回傳任何資料，已保留原本的係數資料。")
        meta = summary(records, fetched_at)
        meta.update({"updated_by": user.get("name", ""), "source": API_URL})
        with get_db(unscoped=True) as conn:
            ensure_tables(conn)
            replace_all(conn, records, meta)
        return meta

    @app.post("/api/admin/carbon-factors/sync")
    async def carbon_factor_sync(user: dict = Depends(require_admin)):
        try:
            meta = await run_in_threadpool(sync_now, user)
        except CarbonFactorError as error:
            raise HTTPException(502, str(error))
        return {"message": f"批次下載完成，共 {meta['total']} 筆碳足跡排放係數。", **meta}

    @app.get("/api/admin/carbon-factors")
    def carbon_factor_list(scope3_iso: str = "", scope3_ghg: str = "", q: str = "", page: int = 1,
                           page_size: int = 50, user: dict = Depends(require_admin)):
        with get_db(unscoped=True) as conn:
            ensure_tables(conn)
            meta = read_meta(conn)
            result = query(conn, scope3_iso.strip(), scope3_ghg.strip(), q.strip(), page, page_size)
            result["options"] = options(conn)
            all_total = run(conn, "SELECT COUNT(*) FROM carbon_factors").fetchone()[0]
        result.update({"updated_at": meta.get("updated_at"), "all_total": all_total,
                       "latest_year": meta.get("latest_year") or None, "source": DATASET_URL,
                       "api_key_configured": bool(os.environ.get("MOENV_API_KEY", "").strip())})
        return result
