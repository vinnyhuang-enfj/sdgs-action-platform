"""批次下載環境部「碳足跡排放係數（CFP_P_02）」完整資料。

用法（在 sdgs-action-platform 資料夾執行）：
    python scripts/fetch_carbon_factors.py                 # 匯出 CSV（UTF-8-SIG）與 Excel 到 output/
    python scripts/fetch_carbon_factors.py --db            # 同時寫入平台資料庫（Turso 或本機 SQLite）
    python scripts/fetch_carbon_factors.py --out D:\\cfp    # 指定輸出資料夾

API 金鑰從 .env 的 MOENV_API_KEY 讀取（請參考 .env.example），不寫在程式碼中。
抓取、分頁、重試、欄位清理規則與後台「批次下載」按鈕共用 app/carbon_factors.py。
"""
import argparse
import csv
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

try:
    import os
    from dotenv import dotenv_values, load_dotenv
    load_dotenv(ROOT / ".env")
    # 也可以把 MOENV_API_KEY 放在共用金鑰檔（.env 的 TURSO_TOKEN_FILE，例如 ../deploy/ipuregreen-demo.env）
    shared = dotenv_values(ROOT / ".env").get("TURSO_TOKEN_FILE")
    if shared and not os.environ.get("MOENV_API_KEY"):
        key = dotenv_values(ROOT / shared, encoding="utf-8-sig").get("MOENV_API_KEY")
        if key:
            os.environ["MOENV_API_KEY"] = key
except ImportError:
    pass

from app import carbon_factors as cfp  # noqa: E402

HEADERS = [("group_name", "四大類別"), ("category_name", "大類別"), ("name", "係數名稱"), ("coe", "碳足跡數值(kgCO2e)"), ("coe_text", "原始數值"), ("unit", "宣告單位"),
           ("department_name", "公告單位"), ("announcement_year", "公告年份"),
           ("scope3_iso", "範疇三類別(ISO14064-1)"), ("scope3_ghg", "範疇三類別(GHG Protocol)")]


def write_csv(records, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow([label for _, label in HEADERS])
        for r in records:
            writer.writerow(["" if r[key] is None else r[key] for key, _ in HEADERS])


def write_xlsx(records, path):
    try:
        from openpyxl import Workbook
    except ImportError:
        return None
    wb = Workbook()
    ws = wb.active
    ws.title = "碳足跡排放係數"
    ws.append([label for _, label in HEADERS])
    for r in records:
        ws.append([r[key] for key, _ in HEADERS])
    for column, width in zip("ABCDEFGHIJ", (10, 20, 40, 18, 14, 12, 24, 10, 28, 28)):
        ws.column_dimensions[column].width = width
    ws.freeze_panes = "A2"
    wb.save(path)
    return path


def main():
    parser = argparse.ArgumentParser(description="批次下載環境部碳足跡排放係數（CFP_P_02）")
    parser.add_argument("--out", default=str(ROOT / "output"), help="輸出資料夾（預設 output/）")
    parser.add_argument("--db", action="store_true", help="同時寫入平台資料庫")
    args = parser.parse_args()

    fetched_at = cfp.now_taipei()
    records = cfp.fetch_all()
    if not records:
        raise SystemExit("環境部 API 沒有回傳任何資料")
    meta = cfp.summary(records, fetched_at)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    csv_path = out / f"carbon_factors_CFP_P_02_{stamp}.csv"
    write_csv(records, csv_path)
    xlsx_path = write_xlsx(records, out / f"carbon_factors_CFP_P_02_{stamp}.xlsx")

    if args.db:
        from app.database import get_db  # 匯入時自動載入 .env / 共用金鑰檔的資料庫設定
        meta.update({"updated_by": "批次下載腳本", "source": cfp.API_URL})
        with get_db(unscoped=True) as conn:
            cfp.ensure_tables(conn)
            cfp.replace_all(conn, records, meta)

    print(f"抓取時間：{fetched_at}")
    print(f"總筆數：{meta['total']}")
    print(f"最新公告年份：{meta['latest_year'] or '-'}")
    print(f"輸出檔案：{csv_path}")
    if xlsx_path:
        print(f"輸出檔案：{xlsx_path}")
    if args.db:
        print("已寫入平台資料庫（後台「碳足跡盤查表(係數)」的更新日期同步更新）")


if __name__ == "__main__":
    try:
        main()
    except cfp.CarbonFactorError as error:
        raise SystemExit(f"錯誤：{error}")
