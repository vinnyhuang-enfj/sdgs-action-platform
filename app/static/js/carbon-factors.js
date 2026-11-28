/* 後台「碳足跡盤查表(係數)」：環境部 CFP_P_02 碳足跡排放係數的批次下載與查詢 */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
  const PAGE_SIZE = 50;
  let current = { page: 1, total: 0 };
  let history = [];
  let tree = [];  // 四大類別 → 大類別（來自後端，依環境部碳足跡資訊網分類清單）

  async function api(path, method = "GET") {
    const token = state.token;
    const response = await fetch(`/api/admin/carbon-factors${path}`, {
      method, headers: { Authorization: `Bearer ${token}` }, cache: "no-store"
    });
    let data = {};
    try { data = await response.json(); } catch (e) { /* 非 JSON 回應 */ }
    if (!response.ok) throw new Error(data.detail || `伺服器錯誤（HTTP ${response.status}）`);
    return data;
  }

  // 數值以科學記號顯示，與環境部原始資料一致（例：4.240E+00 kgCO2e）
  function formatCoe(item) {
    if (typeof item.coe === "number" && isFinite(item.coe)) {
      const [mantissa, exponent] = item.coe.toExponential(3).toUpperCase().split("E");
      const exp = Number(exponent);
      return `${mantissa}E${exp < 0 ? "-" : "+"}${String(Math.abs(exp)).padStart(2, "0")}`;
    }
    return esc(item.coe_text || "-");
  }

  function setStatus(text, tone = "muted") {
    const el = $("carbonFactorStatus");
    if (!el) return;
    el.textContent = text || "";
    el.className = "text-xs " + (tone === "error" ? "text-rose-600 font-bold" : tone === "ok" ? "text-emerald-700 font-bold" : "text-slate-500");
  }

  const option = (value, label, count) =>
    `<option value="${esc(value)}">${esc(label)}${count ? `（${count}）` : ""}</option>`;

  function renderGroups() {
    const el = $("carbonFactorGroup");
    const selected = el.value;
    el.innerHTML = '<option value="">請選擇</option>' + tree.map((g) => option(g.name, g.name, g.count)).join("");
    el.value = tree.some((g) => g.name === selected) ? selected : "";
  }

  function renderCategories(selected = "") {
    const el = $("carbonFactorCategory");
    const group = tree.find((g) => g.name === $("carbonFactorGroup").value);
    el.innerHTML = '<option value="">請選擇</option>' +
      (group ? group.categories.map((c) => option(c.name, c.name, c.count)).join("") : "");
    el.disabled = !group;
    el.value = group && group.categories.some((c) => c.name === selected) ? selected : "";
  }

  function groupChanged() {
    renderCategories();
  }

  function filters() {
    return { group: $("carbonFactorGroup").value, category: $("carbonFactorCategory").value, q: $("carbonFactorKeyword").value.trim() };
  }

  function applyFilters(f) {
    $("carbonFactorGroup").value = f.group;
    renderCategories(f.category);
    $("carbonFactorKeyword").value = f.q;
  }

  function renderRows(data) {
    const rows = $("carbonFactorRows");
    if (!data.items.length) {
      const empty = data.all_total ? "找不到符合條件的係數，請調整查詢條件。" : "尚無資料，請按「批次下載」從環境部取得最新係數。";
      rows.innerHTML = `<tr><td colspan="5" class="px-3 py-10 text-center text-slate-400">${empty}</td></tr>`;
      return;
    }
    rows.innerHTML = data.items.map((item) => `
      <tr class="border-t border-slate-100 hover:bg-slate-50">
        <td class="px-3 py-2.5">
          <button type="button" class="text-left text-blue-700 hover:underline font-semibold" onclick="CarbonFactors.toggle(${item.id})">${esc(item.name)}</button>
          <div id="carbonFactorDetail_${item.id}" class="hidden mt-1.5 text-xs text-slate-500 leading-relaxed">
            分類：${esc(item.group_name || "-")} › ${esc(item.category_name || "-")}<br>
            範疇三類別（ISO 14064-1）：${esc(item.scope3_iso || "-")}<br>
            範疇三類別（GHG Protocol）：${esc(item.scope3_ghg || "-")}<br>
            原始數值：${esc(item.coe_text || "-")} kgCO₂e
          </div>
        </td>
        <td class="px-3 py-2.5 text-center text-slate-700">${esc(item.department_name || "-")}</td>
        <td class="px-3 py-2.5 text-center font-mono text-slate-800">${formatCoe(item)}<div class="text-[11px] text-slate-500">kgCO₂e</div></td>
        <td class="px-3 py-2.5 text-center text-slate-700">${esc(item.unit || "-")}</td>
        <td class="px-3 py-2.5 text-center text-slate-700">${esc(item.announcement_year ?? "-")}</td>
      </tr>`).join("");
  }

  function renderPager(data) {
    const pager = $("carbonFactorPager");
    const pages = Math.max(1, Math.ceil(data.total / data.page_size));
    current = { page: data.page, total: data.total };
    pager.innerHTML = `
      <span>第 ${data.page} / ${pages} 頁，符合條件 ${data.total} 項</span>
      <span class="flex gap-2">
        <button type="button" class="px-3 py-1.5 rounded-lg bg-slate-100 hover:bg-slate-200 disabled:opacity-40" ${data.page <= 1 ? "disabled" : ""} onclick="CarbonFactors.search(${data.page - 1}, true)">上一頁</button>
        <button type="button" class="px-3 py-1.5 rounded-lg bg-slate-100 hover:bg-slate-200 disabled:opacity-40" ${data.page >= pages ? "disabled" : ""} onclick="CarbonFactors.search(${data.page + 1}, true)">下一頁</button>
      </span>`;
  }

  async function search(page = 1, keepHistory = false) {
    const f = filters();
    if (!keepHistory) history.push({ ...f });
    const params = new URLSearchParams({ group: f.group, category: f.category, q: f.q, page, page_size: PAGE_SIZE });
    $("carbonFactorRows").innerHTML = '<tr><td colspan="5" class="px-3 py-10 text-center text-slate-400">讀取中…</td></tr>';
    try {
      const data = await api(`?${params}`);
      tree = data.options || [];
      renderGroups();
      renderCategories(f.category);
      $("carbonFactorUpdatedAt").textContent = data.updated_at || "尚未下載";
      $("carbonFactorCount").textContent = data.all_total;
      renderRows(data);
      renderPager(data);
      if (!data.api_key_configured && !data.all_total) {
        setStatus("尚未設定環境部 API 金鑰（MOENV_API_KEY），設定後才能批次下載。", "error");
      }
    } catch (error) {
      $("carbonFactorRows").innerHTML = `<tr><td colspan="5" class="px-3 py-10 text-center text-rose-600">${esc(error.message)}</td></tr>`;
    }
  }

  async function sync() {
    const btn = $("carbonFactorSyncBtn");
    if (btn.disabled) return;
    btn.disabled = true;
    const label = btn.textContent;
    btn.textContent = "下載中…";
    setStatus("正在從環境部環境資料開放平臺批次下載，約需數十秒…");
    try {
      const result = await api("/sync", "POST");
      setStatus(result.message + (result.latest_year ? `（最新公告年份 ${result.latest_year}）` : ""), "ok");
      $("carbonFactorUpdatedAt").textContent = result.updated_at;
      history = [];
      await search(1);
    } catch (error) {
      setStatus("批次下載失敗：" + error.message, "error");
    } finally {
      btn.disabled = false;
      btn.textContent = label;
    }
  }

  // 回上一頁：回到上一次的查詢條件；沒有更早的查詢時，回到全部係數
  function reset() {
    history.pop();
    const previous = history.pop() || { group: "", category: "", q: "" };
    applyFilters(previous);
    search(1);
  }

  function toggle(id) {
    $(`carbonFactorDetail_${id}`)?.classList.toggle("hidden");
  }

  window.CarbonFactors = { load: () => { history = []; search(1); }, search, sync, reset, toggle, groupChanged };
})();
