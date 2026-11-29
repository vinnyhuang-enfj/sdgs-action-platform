"""蔬食餐廳情報站：《綠．蔬食評鑑指南》評鑑餐廳（後台批次下載與複合查詢）。

資料來源（財團法人綠色公益基金會 綠・蔬食評鑑指南）：
  一星餐廳 https://ipuregreen.org/veg/?page_id=1972
  二星餐廳 https://ipuregreen.org/veg/?page_id=1956
  三星餐廳 https://ipuregreen.org/veg/?page_id=1940
列表頁每張餐廳卡片的 class 帶有評鑑標籤（例如 tag-3star2025），只保留指定年度（預設 2025 年）獲評的餐廳；
再進入每間餐廳的文章頁讀取電話、地址與簡介。網站沒有「料理類別」欄位，類別依店名與簡介的關鍵字自動判斷。
按［批次下載］時整批更新：全部抓取成功才取代舊資料，任何一頁失敗都保留原本的清單。

資料庫：sdgs-vegetarian-restaurant 的 Turso 資料庫（Vercel 環境變數，值來自 ipuregreen-demo.env）
  VEG_DATABASE_URL  ← sdgs-vegetarian-restaurant_TURSO_AUTH_URL
  VEG_AUTH_TOKEN    ← sdgs-vegetarian-restaurant_TURSO_AUTH_TOKEN
本機未設定時改用平台本機資料庫，方便測試。
"""
import html as html_lib
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import requests

from app.carbon_factors import now_taipei, run
from app.database import TursoConnection, get_db as platform_db

BASE_URL = "https://ipuregreen.org/veg/"
STAR_PAGES = {3: 1940, 2: 1956, 1: 1972}
STAR_LABELS = {3: "三星", 2: "二星", 1: "一星"}
EVALUATION_YEAR = 2025
TIMEOUT = 20
MAX_RETRIES = 2
WORKERS = 4  # 對方是一般 WordPress 網站，限制同時連線數
USER_AGENT = "Mozilla/5.0 (compatible; SIA-veg-guide-sync/1.0; +https://sdgs-action-platform-demo.vercel.app)"

CITY_RE = re.compile(r"(臺北|台北|新北|桃園|臺中|台中|臺南|台南|高雄|基隆|新竹|苗栗|彰化|南投|雲林|嘉義|屏東|宜蘭|花蓮|臺東|台東|澎湖|金門|連江)(市|縣)")
PHONE_RE = re.compile(r"(\+886[\s\d\-()#]{7,}\d|0\d[\d\-\s()#]{6,}\d)")
ADDRESS_HINT_RE = re.compile(r"[路街道段巷弄號村里鄰]")
DISTRICT_RE = re.compile(r"^(\S{1,3}?(?:區|鄉|鎮|市))")
CARD_RE = re.compile(r'class="(h-column[^"]*\bpost-(\d+)\b[^"]*)"')
TAG_LINK_RE = re.compile(r'href="[^"]*\?tag=([\w-]+)"[^>]*>([^<]+)<')

# 網站沒有料理類別欄位：依店名（優先）與簡介的關鍵字判斷，依序比對，第一個符合的就是類別
CATEGORY_RULES = (
    ("港式飲茶", r"茶樓|港點|港式"),
    ("餐酒館", r"餐酒|酒館|bistro|lounge|酒吧"),
    ("咖啡輕食", r"咖啡|café|cafe|coffee|輕食|茶苑"),
    ("日式料理", r"日式|和食|拉麵|ラーメン|つけ麺|懷石|町屋|壽司|丼"),
    ("韓式料理", r"韓式|韓國"),
    ("越式／東南亞料理", r"越南|越式|viet|泰式|南洋|印尼|東南亞"),
    ("義式／西式料理", r"義式|義大利|洋食|西式|pizza|pasta|法式"),
    ("台式熱炒", r"熱炒|台菜|台式|古早味"),
    ("無菜單創作料理", r"無菜單|創作料理|創意料理|私廚"),
    ("亞洲料理", r"亞洲"),
    ("中式料理", r"中式|川菜|粵菜|御廚|北方|中華|婚宴|素食餐廳"),
)
DEFAULT_CATEGORY = "綜合蔬食"

CREATE_SQL = (
    """CREATE TABLE IF NOT EXISTS veg_restaurants (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        post_id INTEGER,
        star INTEGER NOT NULL,
        name TEXT NOT NULL,
        category TEXT,
        city TEXT,
        district TEXT,
        address TEXT,
        phone TEXT,
        description TEXT,
        evaluation_year INTEGER,
        url TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS veg_restaurant_meta (
        key TEXT PRIMARY KEY,
        value TEXT
    )""",
)
FIELDS = ("id", "post_id", "star", "name", "category", "city", "district", "address", "phone", "description",
          "evaluation_year", "url")


class VegGuideError(Exception):
    pass


# ----------------------------------------------------------------- 解析
def strip_tags(fragment):
    return html_lib.unescape(re.sub(r"<[^>]+>", "", fragment or "")).replace("\xa0", " ").strip()


def html_lines(fragment):
    text = re.sub(r"<(script|style)\b[\s\S]*?</\1>", "", fragment, flags=re.I)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</(p|h\d|div|li|blockquote|figure)>", "\n", text, flags=re.I)
    text = html_lib.unescape(re.sub(r"<[^>]+>", "", text)).replace("\xa0", " ")
    return [re.sub(r"\s+", " ", line).strip() for line in text.split("\n") if line.strip()]


def parse_listing(page_html, year=EVALUATION_YEAR):
    """列表頁 → [(post_id, star, 縣市標籤)]，只保留該年度獲評的餐廳；另回傳 標籤代碼 → 名稱。"""
    tags = {slug: strip_tags(name) for slug, name in TAG_LINK_RE.findall(page_html)}
    cards, seen = [], set()
    for classes, post_id in CARD_RE.findall(page_html):
        found = re.search(rf"\btag-(\d)star{year}\b", classes)
        if not found or post_id in seen:
            continue
        seen.add(post_id)
        city_tags = [tags[t] for t in re.findall(r"\btag-([a-z]+)\b", classes) if t in tags]
        cards.append({"post_id": int(post_id), "star": int(found.group(1)), "city_tag": city_tags[0] if city_tags else ""})
    return cards, tags


def normalize_phone(text):
    phone = (text or "").strip()
    if phone.startswith("+886"):
        parts = [p for p in re.split(r"[\s\-()]+", phone[4:]) if p]
        if parts:
            phone = "0" + parts[0] + ("-" + "-".join(parts[1:]) if len(parts) > 1 else "")
    return phone


def split_address(address):
    """新竹縣竹北市自強五路126號 → (新竹縣, 竹北市)。"""
    match = CITY_RE.search(address or "")
    if not match:
        return "", ""
    city = (match.group(1) + match.group(2)).replace("臺", "台")
    district = DISTRICT_RE.match(address[match.end():].strip())
    return city, district.group(1) if district else ""


def classify(name, description):
    for text in (name or "", description or ""):
        for label, pattern in CATEGORY_RULES:
            if re.search(pattern, text, re.I):
                return label
    return DEFAULT_CATEGORY


def parse_post(page_html):
    """餐廳文章頁 → 店名、電話、地址、簡介。"""
    title = re.search(r"<h1[^>]*>([\s\S]*?)</h1>", page_html)
    start = page_html.find('class="colibri-post-content')
    if start < 0:
        raise VegGuideError("餐廳頁面格式已變更，找不到文章內容")
    content = page_html[start:]
    content = content[content.find(">") + 1:]
    for marker in ("jp-relatedposts", "post-navigation", "<footer"):
        cut = content.find(marker)
        if cut >= 0:
            content = content[:cut]
    headline = re.search(r"<h2[^>]*>([\s\S]*?)</h2>", content)
    lines = html_lines(content)
    # 餐廳資訊卡：同一個段落裡有電話與地址（例如「+886 2 2775-3005／台北市大安區…」）；
    # 有些餐廳在內文另外列出分店，所以優先使用資訊卡段落
    for block in re.findall(r"<p\b[^>]*>([\s\S]*?)</p>", content, flags=re.I):
        block_lines = html_lines(block)
        text = " ".join(block_lines)
        if len(text) > 150 or not PHONE_RE.search(text) or not CITY_RE.search(text):
            continue
        phone = PHONE_RE.search(text).group(1).strip()
        rest = [PHONE_RE.sub("", line).strip() for line in block_lines]
        start = next((i for i, line in enumerate(rest) if CITY_RE.search(line)), None)
        if start is not None:
            address = "".join(line for line in rest[start:] if line)
            address = address[CITY_RE.search(address).start():]
            address = re.sub(r"\s+", "", re.split(r"[，,；;（(]|訂位|電話|營業", address)[0])
            return {"name": strip_tags(title.group(1)) if title else "", "phone": normalize_phone(phone),
                    "address": address, "description": pick_description(headline, lines)}
    phone, address, address_at = "", "", -1
    for index, line in enumerate(lines):
        if not phone and len(line) < 60:
            match = PHONE_RE.search(line)
            if match:
                phone = match.group(1).strip()
        if address_at < 0 and len(line) < 90 and CITY_RE.search(line) and ADDRESS_HINT_RE.search(line):
            address_at, address = index, line[CITY_RE.search(line).start():]
    if address_at >= 0:
        address = PHONE_RE.sub("", address)
        nxt = lines[address_at + 1] if address_at + 1 < len(lines) else ""
        if (nxt and len(nxt) <= 20 and not PHONE_RE.search(nxt) and not re.search(r"[。，！]", nxt)
                and re.search(r"\d|號|樓", nxt) and not address.rstrip().endswith(("號", "樓"))):
            address += nxt  # 地址被換行拆成兩行
        address = re.split(r"[，,；;（(]|訂位|電話|營業", address)[0]
        address = re.sub(r"\s+", "", address)
    return {"name": strip_tags(title.group(1)) if title else "", "phone": normalize_phone(phone),
            "address": address, "description": pick_description(headline, lines)}


def pick_description(headline, lines):
    """簡介：文章開頭的標語（h2）；沒有標語時取第一段文字。"""
    description = strip_tags(headline.group(1)) if headline else ""
    if not description:
        description = next((l for l in lines if len(l) >= 8 and not PHONE_RE.search(l) and not CITY_RE.search(l)), "")
    return description[:500]


# ----------------------------------------------------------------- 抓取
def fetch(session, url):
    last_error = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            response = session.get(url, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT})
            if response.ok:
                response.encoding = "utf-8"
                return response.text
            last_error = f"HTTP {response.status_code}"
            if response.status_code < 500 and response.status_code != 429:
                break
        except (requests.Timeout, requests.ConnectionError) as error:
            last_error = type(error).__name__
        if attempt < MAX_RETRIES:
            time.sleep(1 + attempt)
    raise VegGuideError(f"無法讀取綠・蔬食評鑑指南（{url}）：{last_error}")


def fetch_all(year=EVALUATION_YEAR, session=None):
    session = session or requests.Session()
    cards = []
    for star, page_id in STAR_PAGES.items():
        listing, _ = parse_listing(fetch(session, f"{BASE_URL}?page_id={page_id}"), year)
        if not listing:
            raise VegGuideError(f"{STAR_LABELS[star]}餐廳頁面沒有找到 {year} 年度的餐廳，可能是網站格式已變更，已保留原本的清單。")
        cards.extend(listing)
    unique = {card["post_id"]: card for card in cards}  # 同一間餐廳只留一筆（以星級較高者為準）
    for card in cards:
        if card["star"] > unique[card["post_id"]]["star"]:
            unique[card["post_id"]] = card

    def detail(card):
        url = f"{BASE_URL}?p={card['post_id']}"
        for attempt in range(MAX_RETRIES + 1):  # 偶爾會拿到不完整的頁面，重新讀取
            page = fetch(session, url)
            if "colibri-post-content" in page or attempt == MAX_RETRIES:
                break
            time.sleep(1 + attempt)
        post = parse_post(page)
        city, district = split_address(post["address"])
        if not city and card["city_tag"]:
            city = card["city_tag"] + ("縣" if card["city_tag"] in ("新竹", "苗栗", "彰化", "南投", "雲林", "屏東", "宜蘭", "花蓮", "台東", "澎湖", "金門", "連江") else "市")
        return {"post_id": card["post_id"], "star": card["star"], "name": post["name"],
                "category": classify(post["name"], post["description"]), "city": city, "district": district,
                "address": post["address"], "phone": post["phone"], "description": post["description"],
                "evaluation_year": year, "url": url}

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        records = list(pool.map(detail, unique.values()))
    records = [r for r in records if r["name"]]
    records.sort(key=lambda r: (-r["star"], r["city"], r["name"]))
    return records


# ----------------------------------------------------------------- 資料庫
def veg_db_configured():
    return bool(os.getenv("VEG_DATABASE_URL", "").strip() and os.getenv("VEG_AUTH_TOKEN", "").strip())


@contextmanager
def get_veg_db():
    """sdgs-vegetarian-restaurant 的 Turso 資料庫；本機未設定時使用平台資料庫。"""
    if veg_db_configured():
        connection = TursoConnection(os.environ["VEG_DATABASE_URL"], os.environ["VEG_AUTH_TOKEN"])
        try:
            ensure_tables(connection)
            yield connection
        finally:
            connection.close()
        return
    if os.getenv("VERCEL"):
        raise VegGuideError("尚未設定蔬食餐廳情報站的 Turso 資料庫（VEG_DATABASE_URL／VEG_AUTH_TOKEN）")
    with platform_db(unscoped=True) as connection:
        ensure_tables(connection)
        yield connection


def ensure_tables(conn):
    for sql in CREATE_SQL:
        run(conn, sql)


def replace_all(conn, records, meta):
    insert = ("INSERT INTO veg_restaurants (post_id, star, name, category, city, district, address, phone, description, "
              "evaluation_year, url) VALUES (?,?,?,?,?,?,?,?,?,?,?)")
    statements = ["DELETE FROM veg_restaurants"]
    for r in records:
        statements.append((insert, (r["post_id"], r["star"], r["name"], r["category"], r["city"], r["district"],
                                    r["address"], r["phone"], r["description"], r["evaluation_year"], r["url"])))
    for key, value in meta.items():
        statements.append(("INSERT OR REPLACE INTO veg_restaurant_meta (key, value) VALUES (?, ?)", (key, str(value))))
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


def read_meta(conn):
    return {row[0]: row[1] for row in run(conn, "SELECT key, value FROM veg_restaurant_meta").fetchall()}


TEXT_FILTERS = ("name", "address", "phone", "description")
EXACT_FILTERS = ("star", "category", "city", "district", "evaluation_year")


def query(conn, filters, page=1, page_size=50):
    where, params = [], []
    for key in EXACT_FILTERS:
        value = str(filters.get(key) or "").strip()
        if value:
            where.append(f"{key} = ?")
            params.append(int(value) if key in ("star", "evaluation_year") and value.isdigit() else value)
    for key in TEXT_FILTERS:
        value = str(filters.get(key) or "").strip()
        if value:
            if key == "phone":
                where.append("REPLACE(REPLACE(phone, '-', ''), ' ', '') LIKE ?")
                params.append("%" + re.sub(r"[\s\-]", "", value) + "%")
            else:
                where.append(f"{key} LIKE ?")
                params.append(f"%{value}%")
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    total = run(conn, f"SELECT COUNT(*) FROM veg_restaurants{clause}", tuple(params)).fetchone()[0]
    page, page_size = max(1, int(page)), min(200, max(1, int(page_size)))
    rows = run(conn, f"SELECT {', '.join(FIELDS)} FROM veg_restaurants{clause} "
                     f"ORDER BY star DESC, city ASC, district ASC, name ASC, id ASC LIMIT ? OFFSET ?",
               tuple(params) + (page_size, (page - 1) * page_size)).fetchall()
    return {"total": total, "page": page, "page_size": page_size,
            "items": [{field: row[i] for i, field in enumerate(FIELDS)} for row in rows]}


def options(conn):
    rows = run(conn, "SELECT star, category, city, district, evaluation_year FROM veg_restaurants").fetchall()
    districts, counts = {}, {}
    for row in rows:  # Turso 資料列一律用索引取值
        if row[1]:
            counts[row[1]] = counts.get(row[1], 0) + 1
        if row[2] and row[3]:
            districts.setdefault(row[2], set()).add(row[3])
    return {"stars": sorted({r[0] for r in rows}, reverse=True),
            # 類別選單依餐廳數由多到少排列，並附上各類別的間數
            "categories": sorted(counts, key=lambda c: (-counts[c], c)), "category_counts": counts,
            "cities": sorted({r[2] for r in rows if r[2]}),
            "districts": {city: sorted(values) for city, values in sorted(districts.items())},
            "years": sorted({r[4] for r in rows if r[4]}, reverse=True)}


# ----------------------------------------------------------------- FastAPI
def install_veg_restaurants(app, require_admin):
    from fastapi import Depends, HTTPException, Request
    from starlette.concurrency import run_in_threadpool

    def sync_now(user):
        fetched_at = now_taipei()
        records = fetch_all()
        meta = {"updated_at": fetched_at, "total": len(records), "evaluation_year": EVALUATION_YEAR,
                "updated_by": user.get("name", ""), "source": BASE_URL}
        with get_veg_db() as conn:
            replace_all(conn, records, meta)
        return meta, records

    @app.post("/api/admin/veg-restaurants/sync")
    async def veg_restaurant_sync(user: dict = Depends(require_admin)):
        if user.get("role") not in ("admin", "teacher"):
            raise HTTPException(403, "檢視帳號不能執行批次下載")
        try:
            meta, records = await run_in_threadpool(sync_now, user)
        except VegGuideError as error:
            raise HTTPException(502, str(error))
        counts = {label: sum(1 for r in records if r["star"] == star) for star, label in STAR_LABELS.items()}
        return {"message": f"批次下載完成，共 {meta['total']} 間 {EVALUATION_YEAR} 年度評鑑餐廳"
                           f"（三星 {counts['三星']}、二星 {counts['二星']}、一星 {counts['一星']}）。", **meta}

    @app.get("/api/admin/veg-restaurants")
    def veg_restaurant_list(request: Request, page: int = 1, page_size: int = 50, user: dict = Depends(require_admin)):
        filters = {key: request.query_params.get(key, "") for key in EXACT_FILTERS + TEXT_FILTERS}
        try:
            with get_veg_db() as conn:
                meta = read_meta(conn)
                result = query(conn, filters, page, page_size)
                result["options"] = options(conn)
                result["all_total"] = run(conn, "SELECT COUNT(*) FROM veg_restaurants").fetchone()[0]
        except VegGuideError as error:
            raise HTTPException(503, str(error))
        result.update({"updated_at": meta.get("updated_at"), "evaluation_year": EVALUATION_YEAR,
                       "star_labels": STAR_LABELS, "sources": {label: f"{BASE_URL}?page_id={STAR_PAGES[star]}"
                                                               for star, label in STAR_LABELS.items()}})
        return result
