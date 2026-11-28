# 碳足跡排放係數（CFP_P_02）批次下載

後台「碳足跡盤查表(係數)」的資料來自環境部環境資料開放平臺：

- 資料集：https://data.moenv.gov.tw/dataset/detail/CFP_P_02
- API：`https://data.moenv.gov.tw/api/v2/CFP_P_02?api_key=...&limit=1000&offset=0&format=json`

## 1. 申請與設定 API 金鑰

1. 到 https://data.moenv.gov.tw/ 註冊會員並登入，在「會員中心 → API 金鑰」取得金鑰。
2. 把金鑰加到 `deploy/ipuregreen-demo.env`（部署會自動設成 Vercel 環境變數）：

   ```
   MOENV_API_KEY=你的金鑰
   ```

   本機執行也可以寫在 `sdgs-action-platform/.env`（格式見 `.env.example`）。金鑰不會寫進程式碼，也不會上傳到 GitHub。

## 2. 後台操作

管理後台 →「碳足跡盤查表(係數)」→ 按「批次下載」：

- 從環境部 API 以每頁 1,000 筆分頁抓取，直到回傳筆數少於 1,000 或為空陣列。
- 每次請求逾時 30 秒；網路瞬斷或 5xx 錯誤時最多重試 3 次（等待 1、2、4 秒）。
- 範疇三欄位官方拼成 `Scpoe3_iso` / `Scpoe3_ghg` 且大小寫不一，統一整理成 `scope3_iso` / `scope3_ghg`；`coe`、`announcementyear` 安全轉成數值，空值或非數字不會出錯。
- 下載完成後整批取代資料庫裡的係數（同一筆交易），並把完成時間（台灣時間）顯示在「更新日期」。下載失敗時保留原本的資料。
- 查詢選單「四大類別 → 大類別」依環境部碳足跡資訊網「碳足跡係數資料庫」（https://cfp.moenv.gov.tw/WebPage/WebSites/CoefficientDB.aspx）的分類清單。CFP_P_02 API 本身不含分類欄位，系統依係數名稱的關鍵字自動歸類（以最長、最具體的關鍵字為準）；若官方資料日後帶有分類欄位，會優先採用。分類規則在 `app/carbon_factors.py` 的 `CATEGORY_TREE`。
- 系統檢視員可以查詢，但「批次下載」按鈕會反灰。

## 3. 命令列批次下載腳本

在 `sdgs-action-platform` 資料夾執行（套件已列在 `requirements.txt`：`requests`、`python-dotenv`、`openpyxl`）：

```powershell
pip install -r requirements.txt
python scripts/fetch_carbon_factors.py          # 匯出 output/ 下的 CSV（UTF-8-SIG）與 Excel
python scripts/fetch_carbon_factors.py --db     # 同時寫入平台資料庫，後台「更新日期」同步更新
```

執行完成會印出：抓取時間、總筆數、最新公告年份、輸出檔案路徑。

## 4. 排程

### Windows 工作排程器（每月 1 日 03:00）

```powershell
schtasks /Create /TN "SIA 碳足跡係數下載" /SC MONTHLY /D 1 /ST 03:00 ^
  /TR "cmd /c cd /d C:\0-SIA\social-impact-assessment\sdgs-action-platform && python scripts\fetch_carbon_factors.py --db >> output\fetch.log 2>&1"
```

### GitHub Actions（每月 2 日台灣時間 03:00）

在 GitHub 儲存庫設定 Secrets：`MOENV_API_KEY`、`TURSO_DATABASE_URL`、`TURSO_AUTH_TOKEN`，再新增 `.github/workflows/carbon-factors.yml`：

```yaml
name: 碳足跡係數下載
on:
  schedule:
    - cron: "0 19 1 * *"   # GitHub 使用 UTC：每月 1 日 19:00 UTC = 台灣 2 日 03:00
  workflow_dispatch:
jobs:
  fetch:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.12" }
      - run: pip install -r requirements.txt
      - run: python scripts/fetch_carbon_factors.py --db
        env:
          MOENV_API_KEY: ${{ secrets.MOENV_API_KEY }}
          TURSO_DATABASE_URL: ${{ secrets.TURSO_DATABASE_URL }}
          TURSO_AUTH_TOKEN: ${{ secrets.TURSO_AUTH_TOKEN }}
      - uses: actions/upload-artifact@v4
        with: { name: carbon-factors, path: output/ }
```
