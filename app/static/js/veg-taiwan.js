/* 後台「蔬食餐廳情報站」→［全台蔬食餐廳］：批次下載交通部觀光署「蔬食餐廳」開放資料並複合查詢 */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
  const FILTERS = ["name", "category", "city", "district", "address", "phone", "description"];
  const ui = { page: 1, options: null, loaded: false };
  const field = (name) => $(`vtF_${name}`);
  const toast = (message, type) => (typeof showToast === "function" ? showToast(message, type) : alert(message));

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

  function fillSelect(select, values, counts) {
    const current = select.value;
    select.innerHTML = '<option value="">全部</option>' + values.map((v) =>
      `<option value="${esc(v)}">${esc(v)}${counts && counts[v] ? `（${counts[v]} 間）` : ""}</option>`).join("");
    if (values.includes(current)) select.value = current;
  }

  // 點清單中的類別，直接以該類別查詢
  function pickCategory(value) {
    field("category").value = value;
    search(1);
  }

  function cityChanged() {
    const districts = ui.options?.districts || {};
    const city = field("city").value;
    fillSelect(field("district"), city ? (districts[city] || []) : [...new Set(Object.values(districts).flat())].sort());
  }

  function open() {
    $("vtSyncBtn").classList.toggle("hidden", !["admin", "teacher"].includes(state.user?.role));
    search(ui.loaded ? ui.page : 1);
  }

  async function search(page = 1) {
    ui.page = page;
    const tbody = $("vtRows");
    tbody.innerHTML = '<tr><td colspan="7" class="px-3 py-10 text-center text-slate-400">載入中…</td></tr>';
    const params = new URLSearchParams({ page, page_size: 50 });
    FILTERS.forEach((name) => { const v = field(name).value.trim(); if (v) params.set(name, v); });
    try {
      const data = await api(`/admin/veg-taiwan?${params}`);
      ui.loaded = true;
      ui.options = data.options;
      fillSelect(field("category"), data.options.categories, data.options.category_counts);
      fillSelect(field("city"), data.options.cities);
      cityChanged();
      $("vtUpdatedAt").textContent = data.updated_at || "尚未下載";
      $("vtCount").textContent = data.total === data.all_total ? `${data.all_total}` : `${data.total}（全部 ${data.all_total}）`;
      if (!data.all_total) {
        tbody.innerHTML = '<tr><td colspan="7" class="px-3 py-10 text-center text-slate-400">尚無資料，請按「批次下載」從交通部觀光署開放資料取得全台蔬食餐廳。</td></tr>';
      } else if (!data.items.length) {
        tbody.innerHTML = '<tr><td colspan="7" class="px-3 py-10 text-center text-slate-400">沒有符合查詢條件的餐廳</td></tr>';
      } else {
        tbody.innerHTML = data.items.map((r) => `
          <tr class="border-t border-slate-100 hover:bg-slate-50 align-top">
            <td class="px-3 py-2.5 font-bold text-slate-900 min-w-[10rem]">${/^https?:\/\//i.test(r.website || "") ? `<a href="${esc(r.website)}" target="_blank" rel="noopener" class="hover:text-emerald-700 hover:underline">${esc(r.name)}</a>` : esc(r.name)}</td>
            <td class="px-3 py-2.5 min-w-[7rem]">${r.category ? `<button type="button" onclick="VegTaiwan.pickCategory(this.dataset.v)" data-v="${esc(r.category)}" title="只看「${esc(r.category)}」" class="text-left hover:text-emerald-700 hover:underline">${esc(r.category)}</button>` : "—"}</td>
            <td class="px-3 py-2.5 whitespace-nowrap">${esc(r.city || "—")}</td>
            <td class="px-3 py-2.5 whitespace-nowrap">${esc(r.district || "—")}</td>
            <td class="px-3 py-2.5 min-w-[14rem]">${esc(r.address || "—")}</td>
            <td class="px-3 py-2.5 font-mono text-xs min-w-[8rem]">${esc(r.phone || "—").replace(/、/g, "<br>")}</td>
            <td class="px-3 py-2.5 text-slate-600 min-w-[18rem]">${esc(r.description || "—").replace(/｜/g, "<br>")}</td>
          </tr>`).join("");
      }
      const pages = Math.max(1, Math.ceil(data.total / data.page_size));
      $("vtPager").innerHTML = `<span>第 ${data.page} / ${pages} 頁</span><span class="flex gap-2">
        <button type="button" ${data.page <= 1 ? "disabled" : ""} onclick="VegTaiwan.search(${data.page - 1})" class="px-3 py-1 rounded-lg bg-slate-100 disabled:opacity-40">上一頁</button>
        <button type="button" ${data.page >= pages ? "disabled" : ""} onclick="VegTaiwan.search(${data.page + 1})" class="px-3 py-1 rounded-lg bg-slate-100 disabled:opacity-40">下一頁</button></span>`;
    } catch (error) {
      tbody.innerHTML = `<tr><td colspan="7" class="px-3 py-10 text-center text-rose-600">${esc(error.message)}</td></tr>`;
    }
  }

  function reset() {
    FILTERS.forEach((name) => { field(name).value = ""; });
    cityChanged();
    search(1);
  }

  async function sync() {
    const button = $("vtSyncBtn"), status = $("vtStatus");
    button.disabled = true;
    button.textContent = "下載中…";
    status.textContent = "正在下載交通部觀光署蔬食餐廳開放資料…";
    try {
      const result = await api("/admin/veg-taiwan/sync", { method: "POST" });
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

  window.VegTaiwan = { open, search, reset, sync, cityChanged, pickCategory };
})();
