"""蔬食餐廳情報站 →［全台蔬食餐廳］：交通部觀光署「蔬食餐廳」開放資料（批次下載與複合查詢）。

資料來源：政府資料開放平臺 https://data.gov.tw/dataset/94139（交通部觀光署，政府資料開放授權條款第 1 版）
下載檔：https://media.taiwan.net.tw/od/05_IAD/蔬食餐廳.zip（內含中、日、英、韓文 CSV，使用中文版）
欄位：客戶名稱、素食種類、服務語言、電話、縣市別、地址、交通、營業時間、消費價格、網址、座標位置
畫面欄位：店名、類別（素食種類）、縣市、地區、地址、電話、簡介（消費價格、營業時間、交通、服務語言、網址整理成一段）。
資料存在 sdgs-vegetarian-restaurant 的 Turso 資料庫（與［綠．蔬食評鑑餐廳］相同）。
"""
import csv
import io
import re
import time
import zipfile

import requests

from app.carbon_factors import now_taipei, run
from app.veg_restaurants import CITY_RE, VegGuideError, get_veg_db, split_address

DATASET_URL = "https://data.gov.tw/dataset/94139"
DOWNLOAD_URL = "https://media.taiwan.net.tw/od/05_IAD/%E8%94%AC%E9%A3%9F%E9%A4%90%E5%BB%B3.zip"
HEADER = ("客戶名稱", "素食種類")
TIMEOUT = 30
MAX_RETRIES = 2

CREATE_SQL = (
    """CREATE TABLE IF NOT EXISTS veg_taiwan_restaurants (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        category TEXT,
        city TEXT,
        district TEXT,
        address TEXT,
        phone TEXT,
        description TEXT,
        business_hours TEXT,
        price TEXT,
        traffic TEXT,
        languages TEXT,
        website TEXT,
        latitude REAL,
        longitude REAL
    )""",
    """CREATE TABLE IF NOT EXISTS veg_taiwan_meta (
        key TEXT PRIMARY KEY,
        value TEXT
    )""",
)
FIELDS = ("id", "name", "category", "city", "district", "address", "phone", "description", "website")
TEXT_FILTERS = ("name", "address", "phone", "description")
# 少數地址省略了縣名（例如「彰化市南郭路…」「澎湖馬公市…」），依縣轄市補上所屬縣
COUNTY_SEATS = {"彰化市": "彰化縣", "員林市": "彰化縣", "竹北市": "新竹縣", "苗栗市": "苗栗縣", "頭份市": "苗栗縣",
                "南投市": "南投縣", "斗六市": "雲林縣", "太保市": "嘉義縣", "朴子市": "嘉義縣", "屏東市": "屏東縣",
                "宜蘭市": "宜蘭縣", "花蓮市": "花蓮縣", "台東市": "台東縣", "馬公市": "澎湖縣"}


def clean(value):
    return re.sub(r"\s+", " ", str(value or "").replace("　", " ")).strip()


def normalize_phones(text):
    """( +886-2-2423-1141-8#505) → 02-2423-1141-8#505；多支電話以「、」分隔。"""
    phones = []
    for part in re.split(r"[、,，/]|\s{2,}", clean(text).strip("() ")):
        part = part.strip("() ")
        if len(re.sub(r"\D", "", part)) < 6:
            continue
        part = re.sub(r"\s+", "", part)
        if part.startswith("+886"):
            part = "0" + part[4:].lstrip("-")
        phones.append(part)
    return "、".join(phones)


def city_of(address, listed):
    full = (address or "").replace("臺", "台")
    if full.startswith("澎湖") and not full.startswith("澎湖縣"):
        full = "澎湖縣" + full[2:]
    for seat, county in COUNTY_SEATS.items():
        if full.startswith(seat):
            full = county + full
            break
    city, district = split_address(full)
    if not city:
        listed = clean(listed).replace("臺", "台")
        match = CITY_RE.search(listed)
        city = (match.group(1) + match.group(2)).replace("臺", "台") if match else ""
    return city, district


def describe(row):
    parts = []
    for label, key in (("消費", "消費價格"), ("營業時間", "營業時間"), ("交通", "交通"), ("服務語言", "服務語言")):
        value = clean(row.get(key))
        if value:
            parts.append(f"{label}：{value}")
    return "｜".join(parts)


def parse_csv(text):
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    records = []
    for row in reader:
        name = clean(row.get("客戶名稱"))
        if not name:
            continue
        address = re.sub(r"\s+", "", clean(row.get("地址")))
        city, district = city_of(address, row.get("縣市別"))
        lat = lon = None
        coords = re.findall(r"-?\d+\.\d+", row.get("座標位置") or "")
        if len(coords) == 2:
            lat, lon = float(coords[0]), float(coords[1])
        website = clean(row.get("網址"))
        if website and not website.startswith("http"):
            website = "https://" + website
        records.append({
            "name": name, "category": clean(row.get("素食種類")), "city": city, "district": district,
            "address": address, "phone": normalize_phones(row.get("電話")), "description": describe(row),
            "business_hours": clean(row.get("營業時間")), "price": clean(row.get("消費價格")),
            "traffic": clean(row.get("交通")), "languages": clean(row.get("服務語言")), "website": website,
            "latitude": lat, "longitude": lon})
    return records


def extract_chinese_csv(content):
    """壓縮檔內的檔名是 Big5 編碼，改用欄位標題找出中文版 CSV。"""
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile:
        raise VegGuideError("觀光署蔬食餐廳資料不是有效的壓縮檔，已保留原本的清單。")
    for info in archive.infolist():
        raw = archive.read(info)
        for encoding in ("utf-8-sig", "big5"):
            try:
                text = raw.decode(encoding)
            except UnicodeDecodeError:
                continue
            if text.lstrip("﻿").startswith(",".join(HEADER)):
                return text
    raise VegGuideError("觀光署蔬食餐廳資料找不到中文版清單，可能是格式已變更，已保留原本的清單。")


def fetch_all(session=None):
    session = session or requests.Session()
    last_error = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            response = session.get(DOWNLOAD_URL, timeout=TIMEOUT, headers={"User-Agent": "SIA-veg-taiwan-sync/1.0"})
            if response.ok:
                records = parse_csv(extract_chinese_csv(response.content))
                if not records:
                    raise VegGuideError("觀光署蔬食餐廳資料沒有任何餐廳，已保留原本的清單。")
                records.sort(key=lambda r: (r["city"], r["district"], r["name"]))
                return records
            last_error = f"HTTP {response.status_code}"
        except (requests.Timeout, requests.ConnectionError) as error:
            last_error = type(error).__name__
        if attempt < MAX_RETRIES:
            time.sleep(1 + attempt)
    raise VegGuideError(f"無法下載觀光署蔬食餐廳資料：{last_error}")


# ----------------------------------------------------------------- 資料庫
def ensure_tables(conn):
    for sql in CREATE_SQL:
        run(conn, sql)


COLUMNS = ("name", "category", "city", "district", "address", "phone", "description", "business_hours", "price",
           "traffic", "languages", "website", "latitude", "longitude")


def replace_all(conn, records, meta):
    insert = f"INSERT INTO veg_taiwan_restaurants ({', '.join(COLUMNS)}) VALUES ({', '.join('?' for _ in COLUMNS)})"
    statements = ["DELETE FROM veg_taiwan_restaurants"]
    statements += [(insert, tuple(r[c] for c in COLUMNS)) for r in records]
    statements += [("INSERT OR REPLACE INTO veg_taiwan_meta (key, value) VALUES (?, ?)", (k, str(v))) for k, v in meta.items()]
    cursor = conn.cursor()
    if hasattr(cursor, "execute_transaction"):  # Turso：單一 HTTP 交易
        cursor.execute_transaction(statements)
        return
    try:
        for item in statements:
            sql, params = (item, ()) if isinstance(item, str) else item
            cursor.execute(sql, params)
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def query(conn, filters, page=1, page_size=50):
    where, params = [], []
    for key in ("city", "district"):
        value = clean(filters.get(key)).replace("臺", "台")
        if value:
            where.append(f"{key} = ?")
            params.append(value)
    category = clean(filters.get("category"))
    if category:  # 下拉選單列出清單中的類別原文（例如「全素、奶蛋素」），以完全相同比對
        where.append("category = ?")
        params.append(category)
    for key in TEXT_FILTERS:
        value = clean(filters.get(key))
        if not value:
            continue
        if key == "phone":
            where.append("REPLACE(REPLACE(phone, '-', ''), ' ', '') LIKE ?")
            params.append("%" + re.sub(r"[\s\-]", "", value) + "%")
        elif key == "address":
            where.append("(address LIKE ? OR address LIKE ?)")
            params += [f"%{value}%", f"%{value.replace('台', '臺')}%"]
        else:
            where.append(f"{key} LIKE ?")
            params.append(f"%{value}%")
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    total = run(conn, f"SELECT COUNT(*) FROM veg_taiwan_restaurants{clause}", tuple(params)).fetchone()[0]
    page, page_size = max(1, int(page)), min(200, max(1, int(page_size)))
    rows = run(conn, f"SELECT {', '.join(FIELDS)} FROM veg_taiwan_restaurants{clause} "
                     f"ORDER BY city ASC, district ASC, name ASC, id ASC LIMIT ? OFFSET ?",
               tuple(params) + (page_size, (page - 1) * page_size)).fetchall()
    return {"total": total, "page": page, "page_size": page_size,
            "items": [{field: row[i] for i, field in enumerate(FIELDS)} for row in rows]}


def options(conn):
    rows = run(conn, "SELECT category, city, district FROM veg_taiwan_restaurants").fetchall()
    counts, districts = {}, {}
    for row in rows:  # Turso 的資料列逐一取值會拿到欄位名稱，所以一律用索引
        category, city, district = row[0], row[1], row[2]
        if clean(category):
            counts[clean(category)] = counts.get(clean(category), 0) + 1
        if city and district:
            districts.setdefault(city, set()).add(district)
    # 類別選單＝清單「類別」欄的原文，依餐廳數由多到少排列
    categories = sorted(counts, key=lambda c: (-counts[c], c))
    return {"categories": categories, "category_counts": counts, "cities": sorted({r[1] for r in rows if r[1]}),
            "districts": {city: sorted(values) for city, values in sorted(districts.items())}}


# ----------------------------------------------------------------- FastAPI
def install_veg_taiwan(app, require_admin):
    from fastapi import Depends, HTTPException, Request
    from starlette.concurrency import run_in_threadpool

    def sync_now(user):
        fetched_at = now_taipei()
        records = fetch_all()
        meta = {"updated_at": fetched_at, "total": len(records), "updated_by": user.get("name", ""), "source": DATASET_URL}
        with get_veg_db() as conn:
            ensure_tables(conn)
            replace_all(conn, records, meta)
        return meta

    @app.post("/api/admin/veg-taiwan/sync")
    async def veg_taiwan_sync(user: dict = Depends(require_admin)):
        if user.get("role") not in ("admin", "teacher"):
            raise HTTPException(403, "檢視帳號不能執行批次下載")
        try:
            meta = await run_in_threadpool(sync_now, user)
        except VegGuideError as error:
            raise HTTPException(502, str(error))
        return {"message": f"批次下載完成，共 {meta['total']} 間全台蔬食餐廳（交通部觀光署開放資料）。", **meta}

    @app.get("/api/admin/veg-taiwan")
    def veg_taiwan_list(request: Request, page: int = 1, page_size: int = 50, user: dict = Depends(require_admin)):
        filters = {key: request.query_params.get(key, "") for key in ("category", "city", "district") + TEXT_FILTERS}
        try:
            with get_veg_db() as conn:
                ensure_tables(conn)
                meta = {row[0]: row[1] for row in run(conn, "SELECT key, value FROM veg_taiwan_meta").fetchall()}
                result = query(conn, filters, page, page_size)
                result["options"] = options(conn)
                result["all_total"] = run(conn, "SELECT COUNT(*) FROM veg_taiwan_restaurants").fetchone()[0]
        except VegGuideError as error:
            raise HTTPException(503, str(error))
        result.update({"updated_at": meta.get("updated_at"), "source": DATASET_URL})
        return result
