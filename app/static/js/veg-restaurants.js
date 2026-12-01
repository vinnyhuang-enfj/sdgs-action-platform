/* 後台「蔬食餐廳情報站」→［綠．蔬食評鑑餐廳］：批次下載《綠．蔬食評鑑指南》評鑑餐廳並複合查詢 */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
  const STAR = { 3: "三星", 2: "二星", 1: "一星" };
  const STAR_STYLE = { 3: "bg-amber-100 text-amber-800 border-amber-300", 2: "bg-emerald-100 text-emerald-800 border-emerald-300", 1: "bg-sky-100 text-sky-800 border-sky-300" };
  const FILTERS = ["star", "name", "category", "city", "district", "address", "phone", "description", "evaluation_year"];
  const ui = { page: 1, options: null, loaded: false };

  async function api(path, { method = "GET" } = {}) {
    const response = await fetch(`/api${path}`, { method, headers: { Authorization: `Bearer ${state.token}` }, cache: "no-store" });
    let data = {};
    try { data = await response.json(); } catch (e) { /* 非 JSON 回應 */ }
    if (response.status === 401 && typeof handleLogout === "function") handleLogout();
    if (!response.ok) {
      const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("；") : data.detail;
      throw new Error(detail || `伺服器錯誤（HTTP ${response.status}）`);
    }
    return data;
  }
  const toast = (message, type) => (typeof showToast === "function" ? showToast(message, type) : alert(message));
  const field = (name) => $(`vegF_${name}`);

  function open() {
    $("vegSyncBtn").classList.toggle("hidden", !["admin", "teacher"].includes(state.user?.role));
    tab(ui.tab || "guide");
  }

  // 頁籤：綠．蔬食評鑑餐廳／全台蔬食餐廳
  function tab(name) {
    ui.tab = name;
    ["guide", "taiwan"].forEach((t) => {
      $(`vegPane_${t}`).classList.toggle("hidden", t !== name);
      $(`vegTab_${t}`).setAttribute("aria-selected", String(t === name));
    });
    if (name === "taiwan") window.VegTaiwan?.open();
    else search(ui.loaded ? ui.page : 1);
  }

  function fillSelect(select, values, label = (v) => v) {
    const current = select.value;
    select.innerHTML = '<option value="">全部</option>' + values.map((v) => `<option value="${esc(v)}">${esc(label(v))}</option>`).join("");
    if (values.map(String).includes(current)) select.value = current;
  }

  function syncDistricts() {
    const city = field("city").value;
    const districts = ui.options?.districts || {};
    const values = city ? (districts[city] || []) : [...new Set(Object.values(districts).flat())].sort();
    fillSelect(field("district"), values);
  }

  function renderOptions(options) {
    ui.options = options;
    fillSelect(field("star"), options.stars, (s) => `${STAR[s] || s}餐廳`);
    const counts = options.category_counts || {};
    fillSelect(field("category"), options.categories, (c) => (counts[c] ? `${c}（${counts[c]} 間）` : c));
    fillSelect(field("city"), options.cities);
    fillSelect(field("evaluation_year"), options.years, (y) => `${y} 年`);
    syncDistricts();
  }

  function stars(n) {
    return `<span class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-xs font-black whitespace-nowrap ${STAR_STYLE[n] || ""}">${"★".repeat(n)} ${STAR[n] || n}</span>`;
  }

  async function search(page = 1) {
    ui.page = page;
    const tbody = $("vegRows");
    tbody.innerHTML = '<tr><td colspan="9" class="px-3 py-10 text-center text-slate-400">載入中…</td></tr>';
    const params = new URLSearchParams({ page, page_size: 50 });
    FILTERS.forEach((name) => { const v = field(name).value.trim(); if (v) params.set(name, v); });
    try {
      const data = await api(`/admin/veg-restaurants?${params}`);
      ui.loaded = true;
      renderOptions(data.options);
      $("vegUpdatedAt").textContent = data.updated_at || "尚未下載";
      $("vegCount").textContent = data.total === data.all_total ? `${data.all_total}` : `${data.total}（全部 ${data.all_total}）`;
      if (!data.all_total) {
        tbody.innerHTML = '<tr><td colspan="9" class="px-3 py-10 text-center text-slate-400">尚無資料，請按「批次下載」從《綠．蔬食評鑑指南》取得 2025 年度評鑑餐廳。</td></tr>';
      } else if (!data.items.length) {
        tbody.innerHTML = '<tr><td colspan="9" class="px-3 py-10 text-center text-slate-400">沒有符合查詢條件的餐廳</td></tr>';
      } else {
        tbody.innerHTML = data.items.map((r) => `
          <tr class="border-t border-slate-100 hover:bg-slate-50 align-top">
            <td class="px-3 py-2.5">${stars(r.star)}</td>
            <td class="px-3 py-2.5 font-bold text-slate-900 min-w-[10rem]">${/^https?:\/\//i.test(r.url || "") ? `<a href="${esc(r.url)}" target="_blank" rel="noopener" class="hover:text-emerald-700 hover:underline">${esc(r.name)}</a>` : esc(r.name)}</td>
            <td class="px-3 py-2.5 whitespace-nowrap">${esc(r.category)}</td>
            <td class="px-3 py-2.5 whitespace-nowrap">${esc(r.city || "—")}</td>
            <td class="px-3 py-2.5 whitespace-nowrap">${esc(r.district || "—")}</td>
            <td class="px-3 py-2.5 min-w-[14rem]">${esc(r.address || "—")}</td>
            <td class="px-3 py-2.5 whitespace-nowrap font-mono text-xs">${esc(r.phone || "—")}</td>
            <td class="px-3 py-2.5 text-slate-600 min-w-[16rem]">${esc(r.description || "—")}</td>
            <td class="px-3 py-2.5 text-center">${esc(r.evaluation_year)}</td>
          </tr>`).join("");
      }
      const pages = Math.max(1, Math.ceil(data.total / data.page_size));
      $("vegPager").innerHTML = `<span>第 ${data.page} / ${pages} 頁</span><span class="flex gap-2">
        <button type="button" ${data.page <= 1 ? "disabled" : ""} onclick="VegRestaurants.search(${data.page - 1})" class="px-3 py-1 rounded-lg bg-slate-100 disabled:opacity-40">上一頁</button>
        <button type="button" ${data.page >= pages ? "disabled" : ""} onclick="VegRestaurants.search(${data.page + 1})" class="px-3 py-1 rounded-lg bg-slate-100 disabled:opacity-40">下一頁</button></span>`;
    } catch (error) {
      tbody.innerHTML = `<tr><td colspan="9" class="px-3 py-10 text-center text-rose-600">${esc(error.message)}</td></tr>`;
    }
  }

  function reset() {
    FILTERS.forEach((name) => { field(name).value = ""; });
    syncDistricts();
    search(1);
  }

  async function sync() {
    const button = $("vegSyncBtn");
    const status = $("vegStatus");
    button.disabled = true;
    button.textContent = "下載中…";
    status.textContent = "正在讀取一星、二星、三星餐廳頁面與每間餐廳的介紹，約需 20～40 秒…";
    try {
      const result = await api("/admin/veg-restaurants/sync", { method: "POST" });
      status.textContent = result.message;
      toast(result.message, "success");
      await search(1);
    } catch (error) {
      status.textContent = `⚠️ ${error.message}`;
      toast(error.message, "error");
    } finally {
      button.disabled = false;
      button.textContent = "批次下載";
    }
  }

  window.VegRestaurants = { open, tab, search, reset, sync, cityChanged: syncDistricts };
})();
