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
        group_name TEXT DEFAULT '其他',
        category_name TEXT DEFAULT '其他',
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


def with_category(record):
    group, category = classify(record)
    return {**record, "group_name": group, "category_name": category}


# ----------------------------------------------------------------- 分類
# 四大類別 → 大類別：依環境部碳足跡資訊網「碳足跡係數資料庫」
# https://cfp.moenv.gov.tw/WebPage/WebSites/CoefficientDB.aspx 的分類清單。
# 每個大類別附上判斷關鍵字（比對係數名稱與宣告單位），依清單順序比對，先符合者為準；
# 若官方 API 回傳資料本身帶有分類欄位，優先採用。
CATEGORY_TREE = {
    "能源類": {
        "能資源": ["電力", "電", "天然氣", "液化石油氣", "瓦斯", "汽油", "柴油", "燃料油", "重油", "煤油", "航空燃油",
                   "煤", "焦炭", "潤滑油", "電場發電", "模組發電", "機組發電", "蒸氣", "蒸汽", "自來水", "用水", "水"],
    },
    "材料類": {
        "塑膠原料": ["樹脂", "聚乙烯", "聚丙烯", "聚苯乙烯", "聚氯乙烯", "PVC", "PET", "ABS", "PE", "PP", "PS",
                     "PC", "尼龍", "工程塑膠", "塑膠粒", "塑膠原料", "聚醯胺", "聚甲醛", "共聚物", "共聚合物", "聚對苯二甲酸", "聚碳酸酯", "聚甲基丙烯酸甲酯"],
        "塑膠製品": ["塑膠", "接著劑", "膠帶", "塑化劑", "添加劑", "保鮮膜", "塑膠袋", "保鮮盒", "寶特瓶瓶身", "熱熔膠", "免釘膠", "白膠", "合成皮", "奶瓶", "蛋盤"],
        "橡膠原料": ["橡膠原料", "生膠", "合成橡膠", "天然橡膠", "丁苯", "丁二烯"],
        "橡膠製品": ["橡膠", "輪胎", "手套"],
        "金屬": ["不銹鋼", "不鏽鋼", "合金鋼", "碳鋼", "鋼", "鐵", "鋁", "銅", "鋅", "鎳", "錫", "鉛", "金屬", "金", "鉑", "銀", "錳", "鎂", "盤元", "鋼捲", "鋼胚", "螺絲", "電解銅", "焊帶"],
        "化學品或氣體等": ["界面活性劑", "化合物", "氣體", "氧氣", "氮氣", "氫氣", "二氧化碳", "酸", "鹼", "溶劑",
                           "化學", "甲醇", "乙醇", "苯", "氨", "醇", "酮", "醛", "醚", "腈", "胺", "銨",
                           "醯胺", "氫氧化", "過氧化氫", "氧", "氯", "氬氣", "氦氣", "乙炔", "乙烯", "丙烯",
                           "二氧化鈦", "碳黑", "氯化", "硫化", "環氧", "呋喃", "石蠟", "沸石", "矽藻土", "螢石", "氨水", "水楊酸"],
        "紙": ["紙", "紙漿", "紙箱", "紙容器", "衛生紙", "面紙", "紙巾", "影印紙", "木漿", "機械紙漿"],
        "纖維": ["纖維", "紗", "棉", "聚酯", "布", "紡織", "聚醯胺絲"],
        "玻璃": ["玻璃"],
        "建材": ["水泥", "混凝土", "砂", "石料", "礦石", "磚", "瓷磚", "窯業", "板材", "管材", "石膏", "建材", "石灰", "地質改良", "粒料", "瀝青", "人孔", "噴凝土", "回填材料",
                 "CLSM", "礦物細料", "地工", "水泥板", "纖維板", "鐵渣"],
        "化學肥料 ＆ 農藥": ["肥料", "農藥", "尿素", "硫酸銨", "殺蟲", "除草", "過磷酸鈣", "硝酸銨鈣"],
        "染顏料": ["油墨", "染料", "顏料", "紡織染料"],
        "塗料": ["塗料", "油漆", "水泥漆", "漆"],
        "電機＆電子": ["晶圓", "電路板", "PCB", "被動元件", "主動元件", "連接器", "電線", "電纜", "組件", "裝置",
                       "電子", "電機", "馬達", "半導體", "面板", "電池", "振盪器", "LED", "燈具", "路燈", "滑鼠", "晶片", "晶碇", "矽晶", "銀漿", "電腦", "電容", "積體電路", "鍵盤", "觸控板", "電源線", "照相機模組", "水龍頭", "光電模組", "銅箔基板"],
    },
    "食品類": {
        "穀豆類及其加工品": ["米", "麥", "麵", "穀", "豆", "玉米", "燕麥", "麵包", "饅頭", "豆腐", "豆漿", "雜糧", "玉蜀黍", "馬鈴薯", "番薯", "花生", "芝麻", "炊粉", "麩皮", "胚芽", "鳳梨酥"],
        "蔬果類及其加工品": ["茶葉", "蔬", "菜", "果", "瓜", "菇", "筍", "蘿蔔", "番茄", "香蕉", "鳳梨", "芒果", "柑",
                             "橘", "蘋果", "葡萄", "芭樂", "柿", "蔥", "梨", "水梨", "咖啡菇", "手提盒草莓"],
        "肉品及其加工品": ["肉", "豬", "牛", "雞", "鴨", "羊", "火腿", "香腸", "培根", "牛肉", "豬肉", "雞肉", "摃丸"],
        "水產品及其加工品": ["魚", "蝦", "蟹", "貝", "蚵", "蛤", "花枝", "魷", "海鮮", "水產", "牡蠣", "鱸", "鯛", "海苔"],
        "蛋品及其加工品": ["蛋", "雞蛋", "鴨蛋", "皮蛋", "鹹蛋", "茶葉蛋"],
        "醬油及調味品": ["醬油", "醬", "調味", "鹽", "糖", "醋", "味精", "味噌", "油膏", "蜂蜜", "芝麻醬", "豆豉", "番茄醬", "二砂", "特砂", "精製細砂"],
        "食用油脂": ["食用油", "沙拉油", "橄欖油", "豬油", "油脂", "植物油", "芝麻油", "麻油", "花生油", "葵花油", "酥油", "瑪琪琳", "大豆油", "牛油"],
        "乳品及其加工品": ["乳", "奶", "牛奶", "牛乳", "羊奶", "鮮乳", "起司", "優格", "優酪", "布丁", "調味乳"],
        "飲品": ["酒", "啤酒", "飲料", "飲品", "茶飲", "咖啡", "果汁", "汽水", "沖泡", "礦泉水", "包裝水", "茶", "可樂", "柳橙汁", "精力湯", "奶茶", "飲用水", "瓶裝水"],
    },
    "服務類": {
        "運輸服務": ["貨車運輸", "公路運輸", "海上運輸", "航空運輸", "軌道運輸", "運輸", "貨運", "貨車", "卡車", "汽車", "機車", "公車", "客運", "火車", "高鐵", "捷運", "軌道",
                     "船", "海運", "航空", "飛機", "空運", "物流", "鐵路", "客車", "腳踏車", "人公里", "延噸公里", "噸公里"],
        "廢棄物回收處理服務": ["回收", "廢輪胎", "廢鉛蓄電池", "廢機動車輛", "廢照明", "廢乾電池", "廢容器",
                               "廢電子", "爐石", "再生料-", "冷媒", "回收處理服務"],
        "廢棄物處理服務": ["廢棄物", "焚化", "掩埋", "垃圾", "清運", "最終處置", "污泥"],
        "廢水處理服務": ["廢水", "污水", "汙水"],
    },
    "其他": {
        "民生相關": ["清潔", "洗衣", "洗碗", "洗髮", "沐浴", "牙膏", "衛生", "盥洗", "家庭用品", "肥皂", "洗潔精", "香皂", "牙刷", "拖鞋", "精華霜", "吸管",
                     "住宿服務", "展覽", "會議", "百貨零售", "郵件", "保險", "銀行", "信用卡", "膳食", "竹炭", "竹醋液", "洗手乳", "護髮"],
        "其他": [],
    },
}
GROUP_OF = {category: group for group, categories in CATEGORY_TREE.items() for category in categories}
CATEGORY_FIELD_HINTS = ("class", "category", "type", "類別", "分類")


def classify(record):
    """回傳（四大類別, 大類別）。"""
    raw = record.get("raw") or {}
    for key, value in raw.items():  # 官方資料若帶有分類欄位，優先採用
        if isinstance(value, str) and any(h in str(key).lower() for h in CATEGORY_FIELD_HINTS):
            text = value.strip()
            if text in GROUP_OF:
                return GROUP_OF[text], text
    name = str(record.get("name", "")).upper()
    # 先以去掉括號說明（包裝、製程、年份）後的主名稱判斷，例如「紅茶(250ml，鋁箔包裝)」應歸飲品而非金屬
    main = re.sub(r"[\(（][^\)）]*[\)）]", "", name).strip()
    return _match(main) or _match(name) or ("其他", "其他")


def _match(text):
    best = None  # 以「最長的關鍵字」為準，避免「電」誤判「電子」、「水」誤判「水產品」
    for category, group, keyword in _KEYWORDS:
        if keyword in text and (best is None or len(keyword) > best[0]):
            best = (len(keyword), group, category)
    return (best[1], best[2]) if best else None


_KEYWORDS = [(category, group, keyword.upper())
             for group, categories in CATEGORY_TREE.items()
             for category, keywords in categories.items() for keyword in keywords]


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
    return [with_category(normalize_record(r)) for r in rows if isinstance(r, dict)]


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
    # 舊版資料表補上分類欄位
    columns = {row[1] for row in run(conn, "PRAGMA table_info(carbon_factors)").fetchall()}
    for column in ("group_name", "category_name"):
        if column not in columns:
            run(conn, f"ALTER TABLE carbon_factors ADD COLUMN {column} TEXT DEFAULT '其他'")


def replace_all(conn, records, meta):
    """整批取代：同一筆交易內刪除舊資料並寫入新資料，失敗時保留舊資料。"""
    insert = ("INSERT INTO carbon_factors (name, coe, coe_text, unit, department_name, announcement_year, "
              "scope3_iso, scope3_ghg, group_name, category_name, raw_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)")
    statements = ["DELETE FROM carbon_factors"]
    for r in records:
        statements.append((insert, (r["name"], r["coe"], r["coe_text"], r["unit"], r["department_name"],
                                    r["announcement_year"], r["scope3_iso"], r["scope3_ghg"],
                                    r.get("group_name", "其他"), r.get("category_name", "其他"),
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
               "scope3_iso", "scope3_ghg", "group_name", "category_name")


def query(conn, group="", category="", keyword="", page=1, page_size=50):
    where, params = [], []
    if group:
        where.append("group_name = ?")
        params.append(group)
    if category:
        where.append("category_name = ?")
        params.append(category)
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
    """四大類別 → 大類別 選單（依官方清單順序），附上各類別目前的筆數。"""
    counts = {(r[0], r[1]): r[2] for r in run(conn,
        "SELECT group_name, category_name, COUNT(*) FROM carbon_factors GROUP BY group_name, category_name").fetchall()}
    return [{"name": group, "count": sum(counts.get((group, c), 0) for c in categories),
             "categories": [{"name": c, "count": counts.get((group, c), 0)} for c in categories]}
            for group, categories in CATEGORY_TREE.items()]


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
    def carbon_factor_list(group: str = "", category: str = "", q: str = "", page: int = 1,
                           page_size: int = 50, user: dict = Depends(require_admin)):
        with get_db(unscoped=True) as conn:
            ensure_tables(conn)
            meta = read_meta(conn)
            result = query(conn, group.strip(), category.strip(), q.strip(), page, page_size)
            result["options"] = options(conn)
            all_total = run(conn, "SELECT COUNT(*) FROM carbon_factors").fetchone()[0]
        result.update({"updated_at": meta.get("updated_at"), "all_total": all_total,
                       "latest_year": meta.get("latest_year") or None, "source": DATASET_URL,
                       "api_key_configured": bool(os.environ.get("MOENV_API_KEY", "").strip())})
        return result
