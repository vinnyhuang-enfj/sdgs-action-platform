/* 前台「碳足跡盤查表」（學員填寫）與後台「碳足跡盤查表(評分)」（盤查表評分、活動階段） */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
  const REQUIRED = ["work_item", "group_name", "category_name", "factor_name", "coe", "unit", "quantity"];
  const STATUS_STYLE = {
    draft: "bg-slate-100 text-slate-600", submitted: "bg-amber-100 text-amber-800", graded: "bg-emerald-100 text-emerald-800"
  };
  const STATUS_LABEL = { draft: "草稿", submitted: "待評分", graded: "已評分" };

  const ui = {
    options: null,          // { groups:[{name,categories:[]}], stages:[{id,name,no,label}] }
    factors: new Map(),     // "四大類別|大類別" → [{id,name,coe,unit,label}]
    form: null,             // { id, status, score, teacher_comment, items:[...] }
    history: [],
    seq: 0,
    admin: { tab: "scores", page: 1, stages: [], editing: null }
  };

  async function api(path, { method = "GET", body } = {}) {
    const headers = { Authorization: `Bearer ${state.token}` };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const response = await fetch(`/api${path}`, {
      method, headers, cache: "no-store", body: body === undefined ? undefined : JSON.stringify(body)
    });
    let data = {};
    try { data = await response.json(); } catch (e) { /* 非 JSON 回應 */ }
    if (response.status === 401 && typeof handleLogout === "function") handleLogout();
    if (!response.ok) {
      const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("；") : data.detail;
      throw new Error(detail || `伺服器錯誤（HTTP ${response.status}）`);
    }
    return data;
  }

  // ------------------------------------------------------------------ 數值格式
  function sci(value) {  // 6.060E-01（與環境部原始資料相同的科學記號）
    if (typeof value !== "number" || !isFinite(value)) return "";
    const [mantissa, exponent] = value.toExponential(3).toUpperCase().split("E");
    const exp = Number(exponent);
    return `${mantissa}E${exp < 0 ? "-" : "+"}${String(Math.abs(exp)).padStart(2, "0")}`;
  }
  function decimal(value) {  // 十進位：0.606
    if (typeof value !== "number" || !isFinite(value)) return "";
    let text = String(Number(value.toPrecision(12)));
    if (/e/i.test(text)) text = value.toFixed(12).replace(/0+$/, "").replace(/\.$/, "");
    return text;
  }
  const four = (value) => (typeof value === "number" && isFinite(value) ? value.toFixed(4) : "");
  const num = (value) => {
    if (value === null || value === undefined || String(value).trim() === "") return null;
    const n = Number(String(value).replace(/,/g, ""));
    return isFinite(n) ? n : null;
  };
  const emission = (item) => (item.coe != null && item.quantity != null ? item.coe * item.quantity : null);

  // ------------------------------------------------------------------ 選單資料
  async function loadOptions(force = false) {
    if (ui.options && !force) return ui.options;
    ui.options = await api("/carbon-inventory/options");
    const hint = $("ciFactorHint");
    if (hint) {
      hint.classList.toggle("hidden", ui.options.factor_total > 0);
      hint.textContent = "後台尚未下載碳足跡排放係數，請聯絡管理員到「碳足跡盤查表(係數)」按［批次下載］。";
    }
    return ui.options;
  }

  async function loadFactors(group, category) {
    const key = `${group}|${category}`;
    if (!group || !category) return [];
    if (ui.factors.has(key)) return ui.factors.get(key);
    const data = await api(`/carbon-inventory/factors?group=${encodeURIComponent(group)}&category=${encodeURIComponent(category)}`);
    const counts = {};
    data.items.forEach((f) => { counts[f.name] = (counts[f.name] || 0) + 1; });
    const used = new Set();
    const items = data.items.map((f) => {
      let label = f.name;
      if (counts[f.name] > 1) label = `${f.name}｜${f.unit || "-"}${f.announcement_year ? `｜${f.announcement_year}年` : ""}`;
      if (used.has(label)) label = `${label}｜#${f.id}`;
      used.add(label);
      return { ...f, label };
    });
    ui.factors.set(key, items);
    ensureDatalist(key, items);
    return items;
  }

  function datalistId(key) {
    let hash = 0;
    for (const ch of key) hash = (hash * 31 + ch.codePointAt(0)) >>> 0;
    return `ciFactorList_${hash.toString(36)}`;
  }

  function ensureDatalist(key, items) {
    const id = datalistId(key);
    if ($(id)) return id;
    const list = document.createElement("datalist");
    list.id = id;
    list.innerHTML = items.map((f) => `<option value="${esc(f.label)}"></option>`).join("");
    $("ciDatalists").appendChild(list);
    return id;
  }

  // ------------------------------------------------------------------ 表單
  function blankItem(stageId) {
    ui.seq += 1;
    return { key: `r${ui.seq}`, stage_id: stageId, work_item: "", group_name: "", category_name: "", factor_id: null,
             factor_name: "", factor_label: "", coe: null, coe_text: "", unit: "", quantity: null, note: "" };
  }

  function blankForm() {
    const items = [];
    (ui.options?.stages || []).forEach((stage) => { items.push(blankItem(stage.id), blankItem(stage.id)); });
    return { id: null, status: "draft", items };
  }

  const locked = () => ui.form?.status === "graded";

  function fillHeader(data = {}) {
    const profile = state.user || {};
    $("ci_userName").value = data.user_name || profile.name || "";
    $("ci_unitName").value = data.unit_name ?? (profile.unit_name || profile.profile?.unit_name || "");
    $("ci_startDate").value = data.start_date || "";
    $("ci_endDate").value = data.end_date || "";
    $("ci_activityName").value = data.activity_name || "";
  }

  function banner() {
    const el = $("ciStatusBanner");
    const form = ui.form;
    const submitBtn = $("ciSubmitBtn");
    const draftBtn = $("ciSaveDraftBtn");
    submitBtn.disabled = locked();
    draftBtn.disabled = locked() || form.status === "submitted";
    [submitBtn, draftBtn].forEach((b) => b.classList.toggle("opacity-50", b.disabled));
    submitBtn.innerHTML = form.status === "submitted" ? "🚀 更新正式提交內容" : "🚀 正式提交盤查表";
    if (!form.id || form.status === "draft") {
      el.className = form.id ? "rounded-2xl border p-4 text-sm bg-slate-50 border-slate-200 text-slate-700" : "hidden";
      el.textContent = form.id ? "目前編輯的是草稿，完成後請按［正式提交盤查表］。" : "";
      return;
    }
    if (form.status === "submitted") {
      el.className = "rounded-2xl border p-4 text-sm bg-amber-50 border-amber-200 text-amber-900";
      el.textContent = "這份盤查表已正式提交，等待評分中。評分前仍可修改並按［更新正式提交內容］。";
      return;
    }
    el.className = "rounded-2xl border p-4 text-sm bg-emerald-50 border-emerald-200 text-emerald-900";
    el.innerHTML = `<strong>已完成評分：${esc(form.score)} 分</strong>${form.teacher_comment ? `<div class="mt-1 whitespace-pre-line">導師講評：${esc(form.teacher_comment)}</div>` : ""}<div class="mt-1 text-xs">已評分的盤查表僅供檢視，無法再修改。</div>`;
  }

  function cellSelect(item, field, values, disabled) {
    const options = ['<option value="">請選擇</option>']
      .concat(values.map((v) => `<option value="${esc(v)}"${v === item[field] ? " selected" : ""}>${esc(v)}</option>`));
    return `<select data-key="${item.key}" data-field="${field}" aria-label="${field === "group_name" ? "四大類別" : "大類別"}"${disabled ? " disabled" : ""}>${options.join("")}</select>`;
  }

  function rowHtml(item, stage, index, count) {
    const ro = locked();
    const groups = (ui.options?.groups || []).map((g) => g.name);
    if (item.group_name && !groups.includes(item.group_name)) groups.push(item.group_name);
    const group = (ui.options?.groups || []).find((g) => g.name === item.group_name);
    const categories = group ? [...group.categories] : [];
    if (item.category_name && !categories.includes(item.category_name)) categories.push(item.category_name);
    const listKey = `${item.group_name}|${item.category_name}`;
    const listAttr = ui.factors.has(listKey) ? ` list="${datalistId(listKey)}"` : "";
    const stageCell = index === 0 ? `<th scope="rowgroup" rowspan="${count}" class="text-left align-top bg-white">
        <div class="font-extrabold text-slate-800">${esc(stage.label)}</div>
        ${ro ? "" : `<button type="button" class="mt-2 px-2 py-1 rounded-lg bg-emerald-50 border border-emerald-300 text-emerald-800 text-[11px] font-bold" data-add-stage="${stage.id}">＋ 新增一列</button>`}
      </th>` : "";
    const code = `${stage.no}-${index + 1}`;
    return `<tr data-row="${item.key}" data-code="${code}">
      ${stageCell}
      <td class="text-center font-mono">${code}</td>
      <td><input data-key="${item.key}" data-field="work_item" value="${esc(item.work_item)}" maxlength="200" aria-label="編號${code} 工作事項"${ro ? " disabled" : ""}></td>
      <td class="ci-pick">${cellSelect(item, "group_name", groups, ro)}</td>
      <td class="ci-pick">${cellSelect(item, "category_name", categories, ro || !item.group_name)}</td>
      <td class="ci-pick"><input data-key="${item.key}" data-field="factor_label" value="${esc(item.factor_label || item.factor_name)}"${listAttr} placeholder="${item.category_name ? "輸入關鍵字搜尋" : "請先選大類別"}" aria-label="編號${code} 碳係數名稱" autocomplete="off"${ro || !item.category_name ? " disabled" : ""}></td>
      <td class="ci-pick"><input readonly tabindex="-1" data-out="sci" value="${esc(sci(item.coe))}" aria-label="編號${code} 數值"></td>
      <td class="ci-pick"><input readonly tabindex="-1" data-out="dec" value="${esc(decimal(item.coe))}" aria-label="編號${code} 數值十進位"></td>
      <td class="ci-pick"><input readonly tabindex="-1" data-out="unit" value="${esc(item.unit)}" aria-label="編號${code} 宣告單位"></td>
      <td><input data-key="${item.key}" data-field="quantity" type="number" min="0" step="any" inputmode="decimal" value="${item.quantity ?? ""}" aria-label="編號${code} 數量"${ro ? " disabled" : ""}></td>
      <td><input data-key="${item.key}" data-field="note" value="${esc(item.note)}" maxlength="500" aria-label="編號${code} 備註"${ro ? " disabled" : ""}></td>
      <td class="text-right font-mono" data-out="emission">${esc(four(emission(item)))}</td>
      <td class="text-center">${ro ? "" : `<button type="button" data-remove="${item.key}" class="px-1.5 py-1 rounded-lg text-rose-600 hover:bg-rose-50" aria-label="刪除編號${code}這一列" title="刪除這一列">🗑</button>`}</td>
    </tr>`;
  }

  function render() {
    const tbody = $("ciRows");
    if (!tbody || !ui.form) return;
    const stages = ui.options?.stages || [];
    const html = [];
    stages.forEach((stage) => {
      const rows = ui.form.items.filter((i) => i.stage_id === stage.id);
      if (!rows.length) {
        html.push(`<tr><th scope="rowgroup" class="text-left align-top bg-white"><div class="font-extrabold text-slate-800">${esc(stage.label)}</div>
          ${locked() ? "" : `<button type="button" class="mt-2 px-2 py-1 rounded-lg bg-emerald-50 border border-emerald-300 text-emerald-800 text-[11px] font-bold" data-add-stage="${stage.id}">＋ 新增一列</button>`}</th>
          <td colspan="12" class="text-slate-400 text-center">此階段沒有活動內容</td></tr>`);
        return;
      }
      rows.forEach((item, index) => html.push(rowHtml(item, stage, index, rows.length)));
    });
    tbody.innerHTML = html.join("") || '<tr><td colspan="13" class="text-center text-slate-500 py-6">後台尚未設定活動階段</td></tr>';
    updateTotal();
  }

  function updateTotal() {
    const total = ui.form.items.reduce((sum, item) => sum + (emission(item) || 0), 0);
    $("ciTotal").textContent = total.toFixed(4);
  }

  function updateRowOutputs(item) {
    const row = document.querySelector(`#ciRows tr[data-row="${item.key}"]`);
    if (!row) return;
    row.querySelector('[data-out="sci"]').value = sci(item.coe);
    row.querySelector('[data-out="dec"]').value = decimal(item.coe);
    row.querySelector('[data-out="unit"]').value = item.unit || "";
    row.querySelector('[data-out="emission"]').textContent = four(emission(item));
    updateTotal();
  }

  function clearFactor(item) {
    Object.assign(item, { factor_id: null, factor_name: "", factor_label: "", coe: null, coe_text: "", unit: "" });
  }

  const findItem = (key) => ui.form.items.find((i) => i.key === key);

  async function onChange(event) {
    const el = event.target;
    const item = el.dataset.key && findItem(el.dataset.key);
    if (!item) return;
    const field = el.dataset.field;
    el.classList.remove("ci-missing");
    el.closest("tr")?.classList.remove("ci-row-error");
    if (field === "group_name") {
      item.group_name = el.value;
      item.category_name = "";
      clearFactor(item);
      render();
      document.querySelector(`#ciRows [data-key="${item.key}"][data-field="category_name"]`)?.focus();
    } else if (field === "category_name") {
      item.category_name = el.value;
      clearFactor(item);
      try { await loadFactors(item.group_name, item.category_name); }
      catch (error) { showToast(error.message, "error"); }
      render();
      document.querySelector(`#ciRows [data-key="${item.key}"][data-field="factor_label"]`)?.focus();
    } else if (field === "factor_label") {
      const factors = ui.factors.get(`${item.group_name}|${item.category_name}`) || [];
      const value = el.value.trim();
      const match = factors.find((f) => f.label === value) || factors.find((f) => f.name === value);
      if (match) {
        Object.assign(item, { factor_id: match.id, factor_name: match.name, factor_label: match.label,
                              coe: typeof match.coe === "number" ? match.coe : null,
                              coe_text: match.coe_text || sci(match.coe), unit: match.unit || "" });
        el.value = match.label;
      } else if (event.type === "change") {
        clearFactor(item);
        item.factor_label = value;
        if (value) {
          el.classList.add("ci-missing");
          showToast("請從清單中選擇碳係數名稱（可輸入關鍵字搜尋）", "warning");
        }
      }
      updateRowOutputs(item);
    } else if (field === "quantity") {
      item.quantity = num(el.value);
      updateRowOutputs(item);
    } else {
      item[field] = el.value;
    }
  }

  function onClick(event) {
    const add = event.target.closest("[data-add-stage]");
    if (add) {
      const stageId = Number(add.dataset.addStage);
      const item = blankItem(stageId);
      const last = ui.form.items.map((i) => i.stage_id).lastIndexOf(stageId);
      if (last >= 0) ui.form.items.splice(last + 1, 0, item);
      else {
        const order = ui.options.stages.map((s) => s.id);
        const at = ui.form.items.findIndex((i) => order.indexOf(i.stage_id) > order.indexOf(stageId));
        ui.form.items.splice(at < 0 ? ui.form.items.length : at, 0, item);
      }
      render();
      document.querySelector(`#ciRows [data-key="${item.key}"][data-field="work_item"]`)?.focus();
      return;
    }
    const remove = event.target.closest("[data-remove]");
    if (remove) {
      const row = remove.closest("tr");
      const item = findItem(remove.dataset.remove);
      const filled = item && (item.work_item || item.factor_name || item.quantity != null || item.note);
      if (filled && !confirm(`確定要刪除編號[${row.dataset.code}]這一列嗎？`)) return;
      ui.form.items = ui.form.items.filter((i) => i.key !== remove.dataset.remove);
      render();
    }
  }

  // ------------------------------------------------------------------ 檢核
  function markMissing(el) { if (el) el.classList.add("ci-missing"); }

  function validate() {
    document.querySelectorAll("#ciForm .ci-missing").forEach((el) => el.classList.remove("ci-missing"));
    document.querySelectorAll("#ciRows .ci-row-error").forEach((el) => el.classList.remove("ci-row-error"));
    const header = [
      ["ci_unitName", "請填寫所屬分會／分團／童軍團"],
      ["ci_startDate", "請填寫活動日期區間的開始日期"],
      ["ci_endDate", "請填寫活動日期區間的結束日期"],
    ];
    for (const [id, message] of header) {
      if (!$(id).value.trim()) return fail($(id), message);
    }
    if ($("ci_endDate").value < $("ci_startDate").value) return fail($("ci_endDate"), "活動結束日期不可早於開始日期");
    if (!$("ci_activityName").value.trim()) return fail($("ci_activityName"), "請填寫活動名稱");
    if (!ui.form.items.length) return fail(null, "活動內容至少需要填寫一列，請按［＋ 新增一列］");
    for (const tr of document.querySelectorAll("#ciRows tr[data-row]")) {
      const item = findItem(tr.dataset.row);
      const missing = REQUIRED.filter((f) => (f === "quantity" ? !(item.quantity > 0) : item[f] === null || item[f] === undefined || String(item[f]).trim() === ""));
      if (!missing.length) continue;
      tr.classList.add("ci-row-error");
      const fields = new Set(missing.map((f) => (["factor_name", "coe", "unit"].includes(f) ? "factor_label" : f)));
      fields.forEach((f) => markMissing(tr.querySelector(`[data-field="${f}"]`)));
      const first = tr.querySelector(".ci-missing:not([disabled])") || tr.querySelector(".ci-missing");
      return fail(first, `編號[${tr.dataset.code}]該列標示 * 為必填，請填寫完整。`, tr);
    }
    return true;
  }

  function fail(el, message, row) {
    if (el) { markMissing(el); }
    (row || el)?.scrollIntoView({ behavior: "smooth", block: "center" });
    if (el && !el.disabled) setTimeout(() => el.focus({ preventScroll: true }), 300);
    showToast(message, "error");
    return false;
  }

  function payload(status) {
    return {
      unit_name: $("ci_unitName").value.trim(), start_date: $("ci_startDate").value, end_date: $("ci_endDate").value,
      activity_name: $("ci_activityName").value.trim(), status,
      items: ui.form.items.map((i) => ({
        stage_id: i.stage_id, work_item: i.work_item, group_name: i.group_name, category_name: i.category_name,
        factor_id: i.factor_id, factor_name: i.factor_name, coe: i.coe, coe_text: i.coe_text, unit: i.unit,
        quantity: i.quantity, note: i.note
      }))
    };
  }

  let saving = false;
  async function save(status) {
    if (!ui.form || saving || locked()) return;
    if (status === "submitted" && !validate()) return;
    if (status === "draft" && ui.form.status === "submitted") return;
    saving = true;
    const button = status === "submitted" ? $("ciSubmitBtn") : $("ciSaveDraftBtn");
    button.disabled = true;
    try {
      const path = ui.form.id ? `/carbon-inventories/${ui.form.id}` : "/carbon-inventories";
      const result = await api(path, { method: ui.form.id ? "PUT" : "POST", body: payload(status) });
      ui.form.id = result.id;
      ui.form.status = result.status;
      showToast(result.message, "success");
      await loadHistory();
      banner();
    } catch (error) {
      const match = /^編號\[([^\]]+)\]/.exec(error.message);
      const row = match && document.querySelector(`#ciRows tr[data-code="${match[1]}"]`);
      if (row) row.classList.add("ci-row-error");
      showToast(error.message, "error");
    } finally {
      saving = false;
      banner();
    }
  }

  // ------------------------------------------------------------------ 開啟／歷史紀錄
  async function open() {
    if (!state.token || !state.user) return;
    try {
      await loadOptions(true);
      if (!ui.form) newForm(false);
      else render();
      void loadHistory();
    } catch (error) {
      $("ciRows").innerHTML = `<tr><td colspan="13" class="text-center text-rose-600 py-6">${esc(error.message)}</td></tr>`;
    }
  }

  function newForm(confirmFirst = true) {
    if (!ui.options) return;
    if (confirmFirst && ui.form && !ui.form.id && ui.form.items.some((i) => i.work_item || i.factor_name)
        && !confirm("目前的內容尚未儲存，確定要開新的空白表單嗎？")) return;
    ui.form = blankForm();
    fillHeader();
    banner();
    render();
  }

  async function loadHistory() {
    try {
      const data = await api("/carbon-inventories");
      ui.history = data.items;
      $("ciHistoryCount").textContent = data.items.length;
    } catch (error) { /* 歷史數量讀取失敗不影響填寫 */ }
    return ui.history;
  }

  async function openHistory() {
    await loadHistory();
    const list = $("ciHistoryList");
    list.innerHTML = ui.history.length ? ui.history.map((h) => `
      <div class="border border-slate-200 rounded-2xl p-4 flex flex-wrap items-center justify-between gap-3">
        <div class="min-w-0">
          <div class="font-bold text-slate-900 truncate">${esc(h.activity_name || "（未命名活動）")}</div>
          <div class="text-xs text-slate-500 mt-1">${esc(h.start_date || "—")} ～ ${esc(h.end_date || "—")}｜${h.item_count} 項｜總碳排放量 ${four(h.total_emission || 0)} KgCO2e｜更新：${esc(h.updated_at || "")}</div>
        </div>
        <div class="flex items-center gap-2">
          <span class="px-2 py-0.5 rounded-full text-xs font-bold ${STATUS_STYLE[h.status] || ""}">${esc(STATUS_LABEL[h.status] || h.status)}${h.status === "graded" ? `：${esc(h.score)} 分` : ""}</span>
          <button type="button" onclick="CarbonInventory.load(${h.id})" class="px-3 py-1.5 rounded-xl bg-emerald-600 text-white text-xs font-bold">開啟</button>
          ${h.status === "draft" ? `<button type="button" onclick="CarbonInventory.remove(${h.id})" class="px-3 py-1.5 rounded-xl bg-rose-50 text-rose-700 border border-rose-200 text-xs font-bold">刪除</button>` : ""}
        </div>
      </div>`).join("") : '<p class="text-center text-sm text-slate-500 py-8">目前還沒有盤查表紀錄。</p>';
    $("ciHistoryModal").classList.remove("hidden");
  }

  async function loadInventory(id) {
    try {
      const data = await api(`/carbon-inventories/${id}`);
      await loadOptions();
      await Promise.all([...new Set(data.items.map((i) => `${i.group_name}|${i.category_name}`))]
        .map((key) => loadFactors(...key.split("|")).catch(() => [])));
      const known = new Set(ui.options.stages.map((s) => s.id));
      ui.form = {
        id: data.id, status: data.status, score: data.score, teacher_comment: data.teacher_comment,
        items: data.items.filter((i) => known.has(i.stage_id)).map((i) => {
          const item = { ...blankItem(i.stage_id), ...i, key: blankItem(i.stage_id).key };
          const list = ui.factors.get(`${i.group_name}|${i.category_name}`) || [];
          const match = list.find((f) => f.id === i.factor_id && f.name === i.factor_name)
            || list.find((f) => f.name === i.factor_name && f.unit === i.unit);
          item.factor_label = match ? match.label : i.factor_name;
          return item;
        })
      };
      fillHeader(data);
      banner();
      render();
      closeModal("ciHistoryModal");
      showToast("已開啟盤查表", "success");
    } catch (error) {
      showToast(error.message, "error");
    }
  }

  async function removeDraft(id) {
    if (!confirm("確定要刪除這份草稿嗎？刪除後無法復原。")) return;
    try {
      const result = await api(`/carbon-inventories/${id}`, { method: "DELETE" });
      showToast(result.message, "success");
      if (ui.form?.id === id) newForm(false);
      await openHistory();
    } catch (error) { showToast(error.message, "error"); }
  }

  function closeModal(id) { $(id)?.classList.add("hidden"); }

  function reset() {
    ui.form = null;
    ui.options = null;
    ui.factors.clear();
    ui.history = [];
    const lists = $("ciDatalists");
    if (lists) lists.innerHTML = "";
    if ($("ciHistoryCount")) $("ciHistoryCount").textContent = "0";
  }

  // ------------------------------------------------------------------ 後台
  const isViewer = () => state.user?.role === "viewer";

  function adminTab(tab) {
    ui.admin.tab = tab;
    ["scores", "stages"].forEach((name) => {
      $(`ciAdminPane_${name}`).classList.toggle("hidden", name !== tab);
      $(`ciAdminTab_${name}`).setAttribute("aria-selected", String(name === tab));
    });
    if (tab === "scores") adminSearch(ui.admin.page || 1);
    else loadStages();
  }

  function admin() {
    if (isViewer()) ["ciStageName", "ciStageOrder"].forEach((id) => { if ($(id)) $(id).disabled = true; });
    adminTab(ui.admin.tab);
  }

  async function adminSearch(page = 1) {
    ui.admin.page = page;
    const tbody = $("ciAdminRows");
    tbody.innerHTML = '<tr><td colspan="10" class="px-3 py-8 text-center text-slate-400">載入中…</td></tr>';
    const params = new URLSearchParams({ page, page_size: 20, status: $("ciAdminStatus").value, q: $("ciAdminKeyword").value.trim() });
    try {
      const data = await api(`/admin/carbon-inventories?${params}`);
      const c = data.counts || {};
      $("ciAdminSummary").textContent = `查詢結果 ${data.total} 份｜待評分 ${c.submitted || 0} 份、已評分 ${c.graded || 0} 份、草稿 ${c.draft || 0} 份`;
      tbody.innerHTML = data.items.length ? data.items.map((r) => `
        <tr class="border-t border-slate-100 hover:bg-slate-50">
          <td class="px-3 py-2 font-bold text-slate-800">${esc(r.user_name)}</td>
          <td class="px-3 py-2">${esc(r.unit_name)}</td>
          <td class="px-3 py-2">${esc(r.activity_name || "（未命名活動）")}</td>
          <td class="px-3 py-2 whitespace-nowrap">${esc(r.start_date || "—")}<br><span class="text-slate-400">～ ${esc(r.end_date || "—")}</span></td>
          <td class="px-3 py-2 text-right">${r.item_count}</td>
          <td class="px-3 py-2 text-right font-mono">${four(r.total_emission || 0)}</td>
          <td class="px-3 py-2 text-center"><span class="px-2 py-0.5 rounded-full text-xs font-bold ${STATUS_STYLE[r.status] || ""}">${esc(r.status_label)}</span></td>
          <td class="px-3 py-2 text-center font-bold">${r.score ?? "—"}</td>
          <td class="px-3 py-2 text-xs text-slate-500 whitespace-nowrap">${esc(r.updated_at || "")}</td>
          <td class="px-3 py-2 text-center whitespace-nowrap">
            <button type="button" onclick="CarbonInventory.detail(${r.id})" class="px-3 py-1 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-bold">檢視</button>
            ${r.status === "draft" ? "" : `<button type="button" onclick="CarbonInventory.detail(${r.id}, true)" class="px-3 py-1 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold">批閱評分</button>`}
          </td>
        </tr>`).join("") : '<tr><td colspan="10" class="px-3 py-8 text-center text-slate-400">查無符合條件的盤查表</td></tr>';
      $("ciAdminPager").innerHTML = data.pages > 1 ? `
        <span>第 ${data.page} / ${data.pages} 頁</span>
        <span class="flex gap-2">
          <button type="button" ${data.page <= 1 ? "disabled" : ""} onclick="CarbonInventory.adminSearch(${data.page - 1})" class="px-3 py-1 rounded-lg bg-slate-100 disabled:opacity-40">上一頁</button>
          <button type="button" ${data.page >= data.pages ? "disabled" : ""} onclick="CarbonInventory.adminSearch(${data.page + 1})" class="px-3 py-1 rounded-lg bg-slate-100 disabled:opacity-40">下一頁</button>
        </span>` : "";
    } catch (error) {
      tbody.innerHTML = `<tr><td colspan="10" class="px-3 py-8 text-center text-rose-600">${esc(error.message)}</td></tr>`;
    }
  }

  function adminClear() {
    $("ciAdminStatus").value = "";
    $("ciAdminKeyword").value = "";
    adminSearch(1);
  }

  function detailTable(data) {
    const groups = [];
    data.items.forEach((item) => {
      const last = groups[groups.length - 1];
      if (last && last.stage_id === item.stage_id) last.items.push(item);
      else groups.push({ stage_id: item.stage_id, label: `${String(item.code).split("-")[0]}. ${item.stage_name}`, items: [item] });
    });
    const rows = groups.map((g) => g.items.map((i, index) => `<tr>
        ${index === 0 ? `<th scope="rowgroup" rowspan="${g.items.length}" class="text-left align-top bg-white">${esc(g.label)}</th>` : ""}
        <td class="text-center font-mono">${esc(i.code)}</td><td>${esc(i.work_item)}</td>
        <td class="ci-pick">${esc(i.group_name)}</td><td class="ci-pick">${esc(i.category_name)}</td><td class="ci-pick">${esc(i.factor_name)}</td>
        <td class="ci-pick font-mono">${esc(sci(i.coe))}</td><td class="ci-pick font-mono">${esc(decimal(i.coe))}</td><td class="ci-pick">${esc(i.unit)}</td>
        <td class="text-right font-mono">${esc(decimal(i.quantity))}</td><td>${esc(i.note)}</td><td class="text-right font-mono">${four(i.emission)}</td>
      </tr>`).join("")).join("");
    return `<div class="overflow-x-auto rounded-2xl border border-slate-300"><table class="ci-table min-w-[1100px] w-full text-xs border-collapse">
      <thead class="bg-slate-50"><tr><th>活動階段</th><th>編號</th><th>工作事項</th><th class="ci-pick">四大類別</th><th class="ci-pick">大類別</th><th class="ci-pick">碳係數名稱</th><th class="ci-pick">數值 (kgCO₂e)</th><th class="ci-pick">數值 (kgCO₂e)<br>十進位</th><th class="ci-pick">宣告單位</th><th>數量</th><th>備註</th><th>碳排放量<br>KgCO2e</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="12" class="text-center text-slate-400 py-6">沒有活動內容</td></tr>'}</tbody>
      <tfoot><tr class="bg-emerald-50"><td colspan="11" class="text-right font-bold">總碳排放量 KgCO2e</td><td class="text-right font-black text-emerald-800">${four(data.total_emission || 0)}</td></tr></tfoot>
    </table></div>`;
  }

  async function detail(id, focusScore = false) {
    const body = $("ciDetailBody");
    body.innerHTML = '<p class="text-center text-slate-400 py-10">載入中…</p>';
    $("ciDetailModal").classList.remove("hidden");
    try {
      const data = await api(`/carbon-inventories/${id}`);
      $("ciDetailTitle").textContent = `碳足跡盤查表｜${data.activity_name || "（未命名活動）"}`;
      const gradeBox = data.status === "draft" ? '<p class="text-sm text-slate-500">此份為草稿，學員正式提交後才能評分。</p>' : `
        <form id="ciGradeForm" class="rounded-2xl border border-emerald-200 bg-emerald-50/60 p-4 grid grid-cols-1 md:grid-cols-[12rem_1fr_auto] gap-3 items-end" onsubmit="event.preventDefault(); CarbonInventory.grade(${data.id});">
          <label class="text-xs font-bold text-slate-700">評分 (0 ~ 100 分)<span class="text-red-600"> *</span>
            <input id="ciScoreInput" type="number" min="0" max="100" step="1" required value="${data.score ?? ""}" class="mt-1 w-full text-sm border border-slate-300 rounded-xl p-2.5 bg-white"></label>
          <label class="text-xs font-bold text-slate-700">導師指導講評
            <textarea id="ciCommentInput" rows="2" maxlength="2000" class="mt-1 w-full text-sm border border-slate-300 rounded-xl p-2.5 bg-white" placeholder="例如：交通排放占比最高，可改搭大眾運輸…">${esc(data.teacher_comment || "")}</textarea></label>
          <button type="submit" class="px-5 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-sm font-bold">儲存評分</button>
          ${data.graded_at ? `<p class="md:col-span-3 text-xs text-slate-500">最後評分：${esc(data.graded_by_name || "")} ${esc(data.graded_at)}</p>` : ""}
        </form>`;
      body.innerHTML = `
        <dl class="grid grid-cols-2 md:grid-cols-4 gap-3 text-sm">
          <div><dt class="text-xs text-slate-500">學員姓名</dt><dd class="font-bold">${esc(data.user_name)}</dd></div>
          <div><dt class="text-xs text-slate-500">所屬分會／分團／童軍團</dt><dd class="font-bold">${esc(data.unit_name)}</dd></div>
          <div><dt class="text-xs text-slate-500">活動日期區間</dt><dd class="font-bold">${esc(data.start_date || "—")} ～ ${esc(data.end_date || "—")}</dd></div>
          <div><dt class="text-xs text-slate-500">狀態</dt><dd><span class="px-2 py-0.5 rounded-full text-xs font-bold ${STATUS_STYLE[data.status] || ""}">${esc(data.status_label)}</span>${data.submitted_at ? `<span class="ml-1 text-xs text-slate-500">提交：${esc(data.submitted_at)}</span>` : ""}</dd></div>
        </dl>
        ${detailTable(data)}
        ${gradeBox}`;
      if (isViewer()) {
        ["ciScoreInput", "ciCommentInput"].forEach((fid) => { if ($(fid)) $(fid).disabled = true; });
        const submit = document.querySelector("#ciGradeForm button[type=submit]");
        if (submit) { submit.disabled = true; submit.classList.add("opacity-50", "cursor-not-allowed"); submit.title = "系統檢視員僅能檢視資料"; }
      }
      if (focusScore && $("ciScoreInput") && !isViewer()) setTimeout(() => $("ciScoreInput").focus(), 50);
    } catch (error) {
      body.innerHTML = `<p class="text-center text-rose-600 py-10">${esc(error.message)}</p>`;
    }
  }

  async function grade(id) {
    const score = Number($("ciScoreInput").value);
    if ($("ciScoreInput").value === "" || !Number.isInteger(score) || score < 0 || score > 100) {
      $("ciScoreInput").focus();
      showToast("請輸入 0 ~ 100 的整數分數", "error");
      return;
    }
    try {
      const result = await api(`/admin/carbon-inventories/${id}/grade`, { method: "PUT", body: { score, comment: $("ciCommentInput").value } });
      showToast(result.message, "success");
      closeModal("ciDetailModal");
      adminSearch(ui.admin.page);
    } catch (error) { showToast(error.message, "error"); }
  }

  // 活動階段
  async function loadStages() {
    const tbody = $("ciStageRows");
    try {
      const data = await api("/admin/carbon-stages");
      ui.admin.stages = data.items;
      renderStages();
    } catch (error) {
      tbody.innerHTML = `<tr><td colspan="5" class="px-3 py-8 text-center text-rose-600">${esc(error.message)}</td></tr>`;
    }
  }

  function renderStages() {
    const editing = ui.admin.editing;
    $("ciStageRows").innerHTML = ui.admin.stages.map((s) => editing === s.id ? `
      <tr class="border-t border-slate-100 bg-amber-50/50">
        <td class="px-3 py-2"><input id="ciStageEditOrder" type="number" step="1" value="${s.sort_order}" class="w-20 text-sm border border-slate-300 rounded-lg px-2 py-1" aria-label="排序"></td>
        <td class="px-3 py-2"><input id="ciStageEditName" maxlength="30" value="${esc(s.name)}" class="w-full text-sm border border-slate-300 rounded-lg px-2 py-1" aria-label="活動階段名稱"></td>
        <td class="px-3 py-2 text-right">${s.used_count}</td>
        <td class="px-3 py-2 text-xs text-slate-500">${esc(s.updated_at || "")}</td>
        <td class="px-3 py-2 text-center whitespace-nowrap">
          <button type="button" onclick="CarbonInventory.updateStage(${s.id})" class="px-3 py-1 rounded-lg bg-emerald-600 text-white text-xs font-bold">儲存</button>
          <button type="button" onclick="CarbonInventory.editStage(null)" class="px-3 py-1 rounded-lg bg-slate-100 text-slate-700 text-xs font-bold">返回</button>
        </td>
      </tr>` : `
      <tr class="border-t border-slate-100">
        <td class="px-3 py-2 font-mono">${s.sort_order}</td>
        <td class="px-3 py-2 font-bold text-slate-800">${esc(s.label)}</td>
        <td class="px-3 py-2 text-right">${s.used_count}</td>
        <td class="px-3 py-2 text-xs text-slate-500">${esc(s.updated_at || "")}</td>
        <td class="px-3 py-2 text-center whitespace-nowrap">
          <button type="button" onclick="CarbonInventory.editStage(${s.id})" class="px-3 py-1 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-bold">修改</button>
          <button type="button" onclick="CarbonInventory.deleteStage(${s.id})" ${s.deletable ? "" : 'disabled title="已被盤查表引用，不可刪除"'} class="px-3 py-1 rounded-lg bg-rose-50 text-rose-700 border border-rose-200 text-xs font-bold disabled:opacity-40 disabled:cursor-not-allowed">刪除</button>
        </td>
      </tr>`).join("") || '<tr><td colspan="5" class="px-3 py-8 text-center text-slate-400">尚未設定活動階段</td></tr>';
    if (editing) $("ciStageEditName")?.focus();
  }

  function editStage(id) { ui.admin.editing = id; renderStages(); }

  async function stageRequest(path, method, body, done) {
    try {
      const result = await api(path, { method, body });
      showToast(result.message, "success");
      ui.admin.editing = null;
      ui.options = null;  // 前台下次開啟時重新讀取活動階段
      if (done) done();
      await loadStages();
    } catch (error) { showToast(error.message, "error"); }
  }

  function createStage() {
    const name = $("ciStageName").value.trim();
    if (!name) { $("ciStageName").focus(); showToast("請輸入活動階段名稱", "error"); return; }
    const order = $("ciStageOrder").value.trim();
    stageRequest("/admin/carbon-stages", "POST", { name, sort_order: order === "" ? null : Number(order) },
      () => { $("ciStageName").value = ""; $("ciStageOrder").value = ""; });
  }

  function updateStage(id) {
    const name = $("ciStageEditName").value.trim();
    if (!name) { $("ciStageEditName").focus(); showToast("請輸入活動階段名稱", "error"); return; }
    const order = $("ciStageEditOrder").value.trim();
    stageRequest(`/admin/carbon-stages/${id}`, "PUT", { name, sort_order: order === "" ? null : Number(order) });
  }

  function deleteStage(id) {
    const stage = ui.admin.stages.find((s) => s.id === id);
    if (!stage || !confirm(`確定要刪除活動階段「${stage.name}」嗎？`)) return;
    stageRequest(`/admin/carbon-stages/${id}`, "DELETE");
  }

  // ------------------------------------------------------------------ 事件
  document.addEventListener("DOMContentLoaded", () => {
    const tbody = $("ciRows");
    if (!tbody) return;
    tbody.addEventListener("change", onChange);
    tbody.addEventListener("input", (event) => {
      const field = event.target.dataset.field;
      if (field === "quantity" || field === "work_item" || field === "note") onChange(event);
      if (field === "factor_label") onChange(event);  // 從 datalist 點選時立即帶入數值
    });
    tbody.addEventListener("click", onClick);
    ["ci_unitName", "ci_startDate", "ci_endDate", "ci_activityName"].forEach((id) =>
      $(id).addEventListener("input", () => $(id).classList.remove("ci-missing")));
    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape") return;
      ["ciHistoryModal", "ciDetailModal"].forEach(closeModal);
    });
  });

  window.CarbonInventory = {
    open, newForm, save, openHistory, load: loadInventory, remove: removeDraft, closeModal, reset,
    admin, adminTab, adminSearch, adminClear, detail, grade, editStage, createStage, updateStage, deleteStage
  };
})();
