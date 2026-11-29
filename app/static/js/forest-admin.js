/* 後台「森林生態觀察儀」：[守護挑戰]、[植物圖鑑]、[SDGs配對] 題型維護，[實地觀察單] 檢視已送出成果證書的學員紀錄 */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
  const TABS = ["quiz", "plant", "sdg", "worksheets"];
  const KIND_LABEL = { quiz: "守護挑戰題目", plant: "植物", sdg: "SDGs 配對組" };
  const CATEGORY_STYLE = {
    pioneer: "bg-emerald-100 text-emerald-800", mature: "bg-teal-100 text-teal-800", invasive: "bg-rose-100 text-rose-800"
  };
  const ACTION_LABEL = {
    pass: "答對", wrong: "答錯", reset: "重新挑戰", check: "打勾", uncheck: "取消打勾", demo_fill: "載入範例", match: "配對成功"
  };
  const ui = { tab: "quiz", content: null, page: 1, editing: null, image: null };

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
  const canEdit = () => ["admin", "teacher"].includes(state.user?.role);
  const toast = (message, type) => (typeof showToast === "function" ? showToast(message, type) : alert(message));
  const empty = (cols, text) => `<tr><td colspan="${cols}" class="px-3 py-8 text-center text-slate-400">${esc(text)}</td></tr>`;
  const statusPill = (on) => `<span class="px-2 py-0.5 rounded-full text-xs font-bold ${on ? "bg-emerald-100 text-emerald-800" : "bg-slate-100 text-slate-500"}">${on ? "啟用" : "停用"}</span>`;
  const plantImage = (p) => p.img || p.builtin_image || "";

  // ------------------------------------------------------------------ 頁籤
  function open() {
    $("faAddBtn").classList.toggle("hidden", !canEdit() || ui.tab === "worksheets");
    tab(ui.tab);
  }

  function tab(name) {
    ui.tab = name;
    TABS.forEach((t) => {
      $(`faPane_${t}`).classList.toggle("hidden", t !== name);
      $(`faTab_${t}`).setAttribute("aria-selected", String(t === name));
    });
    $("faAddBtn").classList.toggle("hidden", !canEdit() || name === "worksheets");
    if (name !== "worksheets") $("faAddBtn").textContent = `＋ 新增${KIND_LABEL[name]}`;
    if (name === "worksheets") search(ui.page || 1);
    else loadContent();
  }

  async function loadContent() {
    const tbody = $(`faRows_${ui.tab}`);
    const cols = { quiz: 7, plant: 7, sdg: 5 }[ui.tab];
    tbody.innerHTML = empty(cols, "載入中…");
    try {
      ui.content = await api("/admin/forest/content");
      renderContent();
    } catch (error) {
      tbody.innerHTML = empty(cols, error.message);
    }
  }

  function actions(kind, item) {
    if (!canEdit()) return `<button type="button" class="px-3 py-1 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-bold" onclick="ForestAdmin.edit('${kind}', ${item.id})">檢視</button>`;
    return `<div class="flex justify-center gap-1.5">
      <button type="button" class="px-3 py-1 rounded-lg bg-emerald-50 hover:bg-emerald-100 text-emerald-800 text-xs font-bold" onclick="ForestAdmin.edit('${kind}', ${item.id})">編輯</button>
      <button type="button" class="px-3 py-1 rounded-lg bg-rose-50 hover:bg-rose-100 text-rose-700 text-xs font-bold" onclick="ForestAdmin.remove('${kind}', ${item.id})">刪除</button>
    </div>`;
  }

  function renderContent() {
    const c = ui.content;
    const enabled = (list) => list.filter((x) => x.enabled).length;
    $("faSummary_quiz").textContent = `共 ${c.quizzes.length} 題，前台顯示啟用中的 ${enabled(c.quizzes)} 題。`;
    $("faSummary_plant").textContent = `共 ${c.plants.length} 種植物，前台顯示啟用中的 ${enabled(c.plants)} 種。`;
    $("faSummary_sdg").textContent = `共 ${c.sdgs.length} 組，前台顯示啟用中的 ${enabled(c.sdgs)} 組。`;

    $("faRows_quiz").innerHTML = c.quizzes.length ? c.quizzes.map((q) => {
      const right = q.options.find((o) => o.correct);
      return `<tr class="border-t border-slate-100 hover:bg-slate-50 align-top">
        <td class="px-3 py-2 text-center">${q.sort_order}</td>
        <td class="px-3 py-2 font-bold text-slate-800 whitespace-nowrap">${esc(q.short_title)}</td>
        <td class="px-3 py-2">${esc(q.question)}</td>
        <td class="px-3 py-2 text-emerald-800">${esc(right ? right.text : "—")}</td>
        <td class="px-3 py-2 text-center">${q.options.length}</td>
        <td class="px-3 py-2 text-center">${statusPill(q.enabled)}</td>
        <td class="px-3 py-2 text-center">${actions("quiz", q)}</td></tr>`;
    }).join("") : empty(7, "尚無題目");

    $("faRows_plant").innerHTML = c.plants.length ? c.plants.map((p) => `
      <tr class="border-t border-slate-100 hover:bg-slate-50 align-top">
        <td class="px-3 py-2 text-center">${p.sort_order}</td>
        <td class="px-3 py-2">${plantImage(p) ? `<img src="${esc(plantImage(p))}" alt="" class="w-14 h-14 rounded-xl object-cover border border-slate-200">` : '<div class="w-14 h-14 rounded-xl bg-emerald-50 grid place-items-center text-2xl">🌿</div>'}</td>
        <td class="px-3 py-2"><div class="font-bold text-slate-800">${esc(p.name)}</div><div class="text-xs italic text-slate-500">${esc(p.sci)}</div></td>
        <td class="px-3 py-2"><div>${esc(p.role)}</div><span class="inline-block mt-1 px-2 py-0.5 rounded-full text-xs font-bold ${CATEGORY_STYLE[p.category] || ""}">${esc(c.categories[p.category] || p.category)}</span></td>
        <td class="px-3 py-2 text-slate-600">${esc(p.description)}</td>
        <td class="px-3 py-2 text-center">${statusPill(p.enabled)}</td>
        <td class="px-3 py-2 text-center">${actions("plant", p)}</td></tr>`).join("") : empty(7, "尚無植物");

    $("faRows_sdg").innerHTML = c.sdgs.length ? c.sdgs.map((s) => `
      <tr class="border-t border-slate-100 hover:bg-slate-50">
        <td class="px-3 py-2 text-center">${s.sort_order}</td>
        <td class="px-3 py-2 font-bold text-slate-800 whitespace-nowrap">${esc(s.label)}</td>
        <td class="px-3 py-2">${esc(s.target_desc)}</td>
        <td class="px-3 py-2 text-center">${statusPill(s.enabled)}</td>
        <td class="px-3 py-2 text-center">${actions("sdg", s)}</td></tr>`).join("") : empty(5, "尚無配對組");
  }

  // ------------------------------------------------------------------ 新增／編輯
  function find(kind, id) {
    const list = { quiz: "quizzes", plant: "plants", sdg: "sdgs" }[kind];
    return (ui.content?.[list] || []).find((x) => x.id === id) || null;
  }

  function add() { edit(ui.tab, null); }

  function edit(kind, id) {
    const item = id == null ? null : find(kind, id);
    ui.editing = { kind, id: item ? item.id : null };
    ui.image = undefined;
    const readOnly = !canEdit();
    $("faEditTitle").textContent = `${readOnly ? "檢視" : item ? "編輯" : "新增"}${KIND_LABEL[kind]}`;
    const order = item ? item.sort_order : "";
    const on = item ? item.enabled : true;
    const common = `
      <div class="grid grid-cols-2 gap-3">
        <label class="text-sm font-bold text-slate-700">排序
          <input id="faF_sort" type="number" step="1" value="${esc(order)}" placeholder="自動排在最後" class="mt-1 w-full text-sm border border-slate-300 rounded-xl px-3 py-2"></label>
        <label class="text-sm font-bold text-slate-700 flex items-end gap-2 pb-2">
          <input id="faF_enabled" type="checkbox" ${on ? "checked" : ""} class="w-4 h-4 accent-emerald-700"> 在前台顯示（啟用）</label>
      </div>`;
    let html = "";
    if (kind === "quiz") {
      const options = item ? item.options : [{ text: "", correct: true, exp: "" }, { text: "", correct: false, exp: "" }];
      html = `
        <label class="block text-sm font-bold text-slate-700">關卡名稱<span class="text-rose-600"> *</span>
          <input id="faF_short" maxlength="20" value="${esc(item?.short_title)}" placeholder="例如：4. 水循環" class="mt-1 w-full text-sm border border-slate-300 rounded-xl px-3 py-2"></label>
        <label class="block text-sm font-bold text-slate-700">題目<span class="text-rose-600"> *</span>
          <textarea id="faF_question" maxlength="300" rows="2" class="mt-1 w-full text-sm border border-slate-300 rounded-xl px-3 py-2">${esc(item?.question)}</textarea></label>
        <fieldset class="space-y-2">
          <legend class="text-sm font-bold text-slate-700">選項（2～5 個，點選「正確答案」標示唯一正解）<span class="text-rose-600"> *</span></legend>
          <div id="faOptions" class="space-y-2">${options.map(optionRow).join("")}</div>
          <button type="button" id="faAddOption" onclick="ForestAdmin.addOption()" class="px-3 py-1.5 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-bold">＋ 新增選項</button>
        </fieldset>${common}`;
    } else if (kind === "plant") {
      const cats = ui.content.categories;
      const preview = item ? plantImage(item) : "";
      html = `
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <label class="text-sm font-bold text-slate-700">植物名稱<span class="text-rose-600"> *</span>
            <input id="faF_name" maxlength="30" value="${esc(item?.name)}" class="mt-1 w-full text-sm border border-slate-300 rounded-xl px-3 py-2"></label>
          <label class="text-sm font-bold text-slate-700">學名
            <input id="faF_sci" maxlength="60" value="${esc(item?.sci)}" class="mt-1 w-full text-sm italic border border-slate-300 rounded-xl px-3 py-2"></label>
          <label class="text-sm font-bold text-slate-700">生態角色<span class="text-rose-600"> *</span>
            <input id="faF_role" maxlength="30" value="${esc(item?.role)}" placeholder="例如：先驅樹種" class="mt-1 w-full text-sm border border-slate-300 rounded-xl px-3 py-2"></label>
          <label class="text-sm font-bold text-slate-700">分類<span class="text-rose-600"> *</span>
            <select id="faF_category" class="mt-1 w-full text-sm border border-slate-300 rounded-xl px-3 py-2 bg-white">
              ${Object.entries(cats).map(([k, v]) => `<option value="${k}" ${item?.category === k ? "selected" : ""}>${esc(v)}</option>`).join("")}
            </select></label>
        </div>
        <label class="block text-sm font-bold text-slate-700">植物說明<span class="text-rose-600"> *</span>
          <textarea id="faF_desc" maxlength="300" rows="3" class="mt-1 w-full text-sm border border-slate-300 rounded-xl px-3 py-2">${esc(item?.description)}</textarea></label>
        <div class="flex items-center gap-4">
          <div id="faImgPreview" class="w-24 h-24 rounded-2xl border border-slate-200 overflow-hidden bg-emerald-50 grid place-items-center text-3xl shrink-0">${preview ? `<img src="${esc(preview)}" alt="" class="w-full h-full object-cover">` : "🌿"}</div>
          <div class="space-y-2 text-sm">
            <label class="inline-block px-3 py-1.5 rounded-lg bg-emerald-50 hover:bg-emerald-100 text-emerald-800 font-bold cursor-pointer ${readOnly ? "hidden" : ""}">📷 上傳植物照片
              <input id="faF_img" type="file" accept="image/*" class="sr-only" onchange="ForestAdmin.pickImage(this)"></label>
            ${item && item.has_custom_image && item.builtin_image && !readOnly ? `<button type="button" onclick="ForestAdmin.resetImage()" class="block px-3 py-1.5 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-bold">恢復原本照片</button>` : ""}
            <p class="text-xs text-slate-500">照片會自動縮小為正方形縮圖；未上傳時${item?.builtin_image ? "使用原本照片" : "顯示 🌿 圖示"}。</p>
          </div>
        </div>${common}`;
    } else {
      html = `
        <label class="block text-sm font-bold text-slate-700">SDG 名稱<span class="text-rose-600"> *</span>
          <input id="faF_label" maxlength="40" value="${esc(item?.label)}" placeholder="例如：SDG 15｜陸域生命" class="mt-1 w-full text-sm border border-slate-300 rounded-xl px-3 py-2"></label>
        <label class="block text-sm font-bold text-slate-700">對應的森林行動說明（學員要配對的右欄卡片）<span class="text-rose-600"> *</span>
          <textarea id="faF_target" maxlength="200" rows="2" class="mt-1 w-full text-sm border border-slate-300 rounded-xl px-3 py-2">${esc(item?.target_desc)}</textarea></label>${common}`;
    }
    $("faEditBody").innerHTML = html;
    $("faEditError").classList.add("hidden");
    $("faEditSave").classList.toggle("hidden", readOnly);
    if (readOnly) $("faEditBody").querySelectorAll("input, textarea, select, button").forEach((el) => { el.disabled = true; });
    $("faEditModal").classList.remove("hidden");
    setTimeout(() => $("faEditBody").querySelector("input:not([type=checkbox]):not([type=file]), textarea")?.focus(), 30);
  }

  function optionRow(option, index) {
    return `<div class="fa-option grid grid-cols-[auto,1fr,auto] gap-2 items-start p-2.5 rounded-xl border border-slate-200 bg-slate-50">
      <label class="flex items-center gap-1 text-xs font-bold text-emerald-800 pt-2 whitespace-nowrap">
        <input type="radio" name="faCorrect" ${option.correct ? "checked" : ""} class="accent-emerald-700"> 正確答案</label>
      <div class="space-y-1.5">
        <input maxlength="200" value="${esc(option.text)}" placeholder="選項文字，例如：A. 涵養水源" class="fa-opt-text w-full text-sm border border-slate-300 rounded-lg px-2.5 py-1.5 bg-white">
        <input maxlength="300" value="${esc(option.exp)}" placeholder="解析說明（學員選了這個選項後顯示）" class="fa-opt-exp w-full text-xs border border-slate-300 rounded-lg px-2.5 py-1.5 bg-white">
      </div>
      <button type="button" onclick="ForestAdmin.removeOption(this)" class="px-2 py-1.5 rounded-lg text-rose-600 hover:bg-rose-50 text-xs font-bold" aria-label="刪除選項 ${index + 1}">✕</button>
    </div>`;
  }

  function addOption() {
    const box = $("faOptions");
    if (box.children.length >= 5) return toast("每一題最多 5 個選項", "warning");
    box.insertAdjacentHTML("beforeend", optionRow({ text: "", correct: false, exp: "" }, box.children.length));
  }

  function removeOption(button) {
    const box = $("faOptions");
    if (box.children.length <= 2) return toast("每一題至少要有 2 個選項", "warning");
    button.closest(".fa-option").remove();
  }

  function pickImage(input) {
    const file = input.files && input.files[0];
    if (!file) return;
    if (!/^image\//.test(file.type)) return toast("請選擇圖片檔", "warning");
    const reader = new FileReader();
    reader.onload = () => {
      const img = new Image();
      img.onload = () => {  // 置中裁切成 360×360 的 JPEG
        const size = 360, side = Math.min(img.width, img.height);
        const canvas = document.createElement("canvas");
        canvas.width = canvas.height = size;
        canvas.getContext("2d").drawImage(img, (img.width - side) / 2, (img.height - side) / 2, side, side, 0, 0, size, size);
        ui.image = canvas.toDataURL("image/jpeg", 0.82);
        $("faImgPreview").innerHTML = `<img src="${ui.image}" alt="" class="w-full h-full object-cover">`;
      };
      img.onerror = () => toast("無法讀取這張圖片", "error");
      img.src = reader.result;
    };
    reader.readAsDataURL(file);
  }

  function resetImage() {
    const item = find("plant", ui.editing.id);
    ui.image = "";
    $("faImgPreview").innerHTML = item?.builtin_image ? `<img src="${esc(item.builtin_image)}" alt="" class="w-full h-full object-cover">` : "🌿";
  }

  function collect(kind) {
    const sortText = $("faF_sort").value.trim();
    const base = { enabled: $("faF_enabled").checked, sort_order: sortText === "" ? null : Number(sortText) };
    if (kind === "quiz") {
      const options = [...document.querySelectorAll("#faOptions .fa-option")].map((row) => ({
        text: row.querySelector(".fa-opt-text").value.trim(),
        exp: row.querySelector(".fa-opt-exp").value.trim(),
        correct: row.querySelector("input[type=radio]").checked
      }));
      if (!$("faF_short").value.trim()) throw new Error("請填寫關卡名稱");
      if (!$("faF_question").value.trim()) throw new Error("請填寫題目");
      const missing = options.findIndex((o) => !o.text || !o.exp);
      if (missing >= 0) throw new Error(`第 ${missing + 1} 個選項的「選項文字」與「解析說明」都要填寫`);
      if (options.filter((o) => o.correct).length !== 1) throw new Error("請標示 1 個正確答案");
      return { ...base, short_title: $("faF_short").value.trim(), question: $("faF_question").value.trim(), options };
    }
    if (kind === "plant") {
      for (const [id, label] of [["faF_name", "植物名稱"], ["faF_role", "生態角色"], ["faF_desc", "植物說明"]]) {
        if (!$(id).value.trim()) throw new Error(`請填寫${label}`);
      }
      return { ...base, name: $("faF_name").value.trim(), sci: $("faF_sci").value.trim(), role: $("faF_role").value.trim(),
               category: $("faF_category").value, description: $("faF_desc").value.trim(),
               img: ui.image === undefined ? "keep" : ui.image };
    }
    if (!$("faF_label").value.trim()) throw new Error("請填寫 SDG 名稱");
    if (!$("faF_target").value.trim()) throw new Error("請填寫對應的森林行動說明");
    return { ...base, label: $("faF_label").value.trim(), target_desc: $("faF_target").value.trim() };
  }

  async function save() {
    const { kind, id } = ui.editing;
    const errorBox = $("faEditError");
    let body;
    try { body = collect(kind); } catch (error) {
      errorBox.textContent = `⚠️ ${error.message}`;
      errorBox.classList.remove("hidden");
      return;
    }
    if (body.sort_order === null) delete body.sort_order;
    const button = $("faEditSave");
    button.disabled = true;
    try {
      const result = await api(id == null ? `/admin/forest/${kind}` : `/admin/forest/${kind}/${id}`,
                               { method: id == null ? "POST" : "PUT", body });
      closeModal("faEditModal");
      toast(result.message || "已儲存", "success");
      await loadContent();
    } catch (error) {
      errorBox.textContent = `⚠️ ${error.message}`;
      errorBox.classList.remove("hidden");
    } finally {
      button.disabled = false;
    }
  }

  async function remove(kind, id) {
    const item = find(kind, id);
    const name = item ? (item.short_title || item.name || item.label) : "";
    if (!confirm(`確定要刪除${KIND_LABEL[kind]}「${name}」嗎？刪除後前台不會再出現（學員已有的紀錄仍會保留）。\n若只是暫時不用，建議改為「停用」。`)) return;
    try {
      const result = await api(`/admin/forest/${kind}/${id}`, { method: "DELETE" });
      toast(result.message || "已刪除", "success");
      await loadContent();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  // ------------------------------------------------------------------ 實地觀察單
  const wsNo = (row) => String(row.seq ?? row.id);  // 同一學年度依送出先後從 1 開始編號
  const ratio = (a, b) => `${a ?? 0} / ${b ?? 0}`;

  async function search(page = 1) {
    ui.page = page;
    const tbody = $("faRows_worksheets");
    tbody.innerHTML = empty(11, "載入中…");
    const params = new URLSearchParams({ page, page_size: 20, q: $("faWsKeyword").value.trim() });
    try {
      const data = await api(`/admin/forest/worksheets?${params}`);
      $("faWsSummary").textContent = `已送出成果證書的實地觀察單：${data.total} 份`;
      tbody.innerHTML = data.items.length ? data.items.map((r) => `
        <tr class="border-t border-slate-100 hover:bg-slate-50">
          <td class="px-3 py-2 font-bold text-slate-700">${wsNo(r)}</td>
          <td class="px-3 py-2 font-bold text-slate-800 whitespace-nowrap">${esc(r.student_name || r.user_name)}</td>
          <td class="px-3 py-2">${esc([r.unit_code && r.unit_code !== "-" ? r.unit_code : "", r.unit_name].filter(Boolean).join(" ") || "—")}</td>
          <td class="px-3 py-2 whitespace-nowrap">${esc(r.observe_date)}</td>
          <td class="px-3 py-2 text-center">${ratio(r.quiz_count, r.quiz_total)}</td>
          <td class="px-3 py-2 text-center">${ratio(r.plant_count, r.plant_total)}</td>
          <td class="px-3 py-2 text-center">${ratio(r.sdg_count, r.sdg_total)}</td>
          <td class="px-3 py-2 text-center font-bold ${r.progress_pct >= 60 ? "text-emerald-700" : "text-amber-700"}">${r.progress_pct}%</td>
          <td class="px-3 py-2 text-center">${r.certificate_count}</td>
          <td class="px-3 py-2 text-xs text-slate-500 whitespace-nowrap">${esc(r.updated_at || "")}</td>
          <td class="px-3 py-2 text-center"><button type="button" onclick="ForestAdmin.detail(${r.id})" class="px-3 py-1 rounded-lg bg-emerald-700 hover:bg-emerald-800 text-white text-xs font-bold">檢視</button></td>
        </tr>`).join("") : empty(11, "目前沒有符合條件的實地觀察單");
      const pages = Math.max(1, Math.ceil(data.total / data.page_size));
      $("faWsPager").innerHTML = `<span>第 ${data.page} / ${pages} 頁</span><span class="flex gap-2">
        <button type="button" ${data.page <= 1 ? "disabled" : ""} onclick="ForestAdmin.search(${data.page - 1})" class="px-3 py-1 rounded-lg bg-slate-100 disabled:opacity-40">上一頁</button>
        <button type="button" ${data.page >= pages ? "disabled" : ""} onclick="ForestAdmin.search(${data.page + 1})" class="px-3 py-1 rounded-lg bg-slate-100 disabled:opacity-40">下一頁</button></span>`;
    } catch (error) {
      tbody.innerHTML = empty(11, error.message);
    }
  }

  function clearSearch() {
    $("faWsKeyword").value = "";
    search(1);
  }

  function section(title, badge, body) {
    return `<section class="rounded-2xl border border-slate-200 overflow-hidden">
      <h4 class="px-4 py-2.5 bg-slate-50 border-b border-slate-200 font-black text-sm text-slate-800 flex items-center justify-between gap-2">
        <span>${title}</span>${badge ? `<span class="text-xs font-bold px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800">${badge}</span>` : ""}</h4>
      <div class="p-4">${body}</div></section>`;
  }

  async function detail(id) {
    $("faDetailTitle").textContent = "實地觀察單";
    $("faDetailBody").innerHTML = '<p class="text-center text-slate-400 py-10">載入中…</p>';
    $("faDetailModal").classList.remove("hidden");
    try {
      const data = await api(`/admin/forest/worksheets/${id}`);
      const ws = data.worksheet, passed = data.passed, content = data.content;
      $("faDetailTitle").textContent = `實地觀察單 編號 ${wsNo(ws)}`;
      const has = (list, key) => (list || []).map(String).includes(String(key));
      const byModule = (module) => data.events.filter((e) => e.module === module);

      const info = `<dl class="grid grid-cols-2 md:grid-cols-4 gap-3 text-sm">
        ${[["編號", wsNo(ws)], ["學員姓名", ws.student_name || ws.user_name], ["分會單位", [ws.unit_code && ws.unit_code !== "-" ? ws.unit_code : "", ws.unit_name].filter(Boolean).join(" ") || "—"],
           ["觀察日期", ws.observe_date], ["探索進度", `${ws.progress_pct}%`], ["成果證書", `${ws.certificate_count} 次`],
           ["第一次送出", ws.created_at || "—"], ["最後送出", ws.updated_at || "—"]]
          .map(([k, v]) => `<div class="p-3 rounded-xl bg-slate-50 border border-slate-100"><dt class="text-xs text-slate-500">${k}</dt><dd class="font-bold text-slate-900 mt-0.5">${esc(v)}</dd></div>`).join("")}
      </dl>`;

      const quizEvents = byModule("quiz");
      const quizHtml = content.quizzes.map((q, index) => {
        const ok = has(passed.quiz_passed, q.code) || has(passed.quiz_passed, index);  // 舊紀錄以題目順序記錄
        const answers = quizEvents.filter((e) => e.item_id === q.code || e.item_id === String(index))
          .filter((e) => e.action === "pass" || e.action === "wrong").reverse();
        const right = q.options.find((o) => o.correct);
        return `<div class="p-3 rounded-xl border ${ok ? "border-emerald-200 bg-emerald-50/60" : "border-slate-200"}">
          <div class="flex items-start justify-between gap-3"><div class="font-bold text-slate-900 text-sm">${esc(q.short_title)}｜${esc(q.question)}</div>
          <span class="shrink-0 text-xs font-black px-2 py-0.5 rounded-full ${ok ? "bg-emerald-600 text-white" : "bg-slate-200 text-slate-600"}">${ok ? "✔ 已通過" : "未通過"}</span></div>
          <div class="text-xs text-emerald-800 mt-1">正確答案：${esc(right ? right.text : "—")}</div>
          ${answers.length ? `<ol class="mt-2 space-y-1 text-xs">${answers.map((e) => `<li class="flex gap-2"><span class="font-bold ${e.action === "pass" ? "text-emerald-700" : "text-rose-600"}">${ACTION_LABEL[e.action]}</span><span class="text-slate-700">${esc(e.detail)}</span><span class="ml-auto text-slate-400 whitespace-nowrap">${esc(e.created_at)}</span></li>`).join("")}</ol>` : '<div class="text-xs text-slate-400 mt-2">沒有作答紀錄</div>'}
        </div>`;
      }).join("") || '<p class="text-sm text-slate-400">目前沒有題目</p>';

      const plantHtml = `<div class="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2">${content.plants.map((p) => {
        const ok = has(passed.plant_checked, p.code);
        return `<div class="flex items-center gap-2 p-2 rounded-xl border ${ok ? "border-emerald-300 bg-emerald-50" : "border-slate-200 opacity-70"}">
          <span class="text-base">${ok ? "☑" : "☐"}</span><div class="min-w-0"><div class="font-bold text-sm text-slate-900 truncate">${esc(p.name)}</div>
          <div class="text-[11px] text-slate-500 truncate">${esc(p.role)}｜${esc(data.categories[p.category] || "")}</div></div></div>`;
      }).join("")}</div>`;

      const sdgHtml = `<ul class="space-y-1.5">${content.sdgs.map((s) => {
        const ok = has(passed.sdg_matched, s.code);
        const wrong = byModule("sdg").filter((e) => e.item_id === s.code && e.action === "wrong").length;
        return `<li class="flex items-start gap-2 p-2 rounded-xl border ${ok ? "border-emerald-300 bg-emerald-50" : "border-slate-200"} text-sm">
          <span class="font-black ${ok ? "text-emerald-700" : "text-slate-400"}">${ok ? "✔" : "—"}</span>
          <div><span class="font-bold text-slate-900">${esc(s.label)}</span> ↔ <span class="text-slate-700">${esc(s.target_desc)}</span>
          ${wrong ? `<span class="ml-1 text-xs text-rose-600">（配錯 ${wrong} 次）</span>` : ""}</div></li>`;
      }).join("")}</ul>`;

      const stations = (ws.stations || []).map((st) => `<tr class="border-t border-slate-100">
        <td class="px-3 py-2 font-bold whitespace-nowrap">${esc(st.name)}</td><td class="px-3 py-2 text-center">${st.sky} / 10</td>
        <td class="px-3 py-2 text-center">${st.cover_pct ?? (10 - st.sky) * 10}%</td><td class="px-3 py-2">${esc(st.overhead)}</td><td class="px-3 py-2">${esc(st.underfoot)}</td></tr>`).join("");
      const note = (label, value) => `<div><div class="text-xs font-bold text-slate-500">${label}</div><p class="mt-0.5 p-2.5 rounded-xl bg-slate-50 border border-slate-100 text-sm text-slate-800 whitespace-pre-wrap">${esc(value || "—")}</p></div>`;
      const wsHtml = `<div class="text-xs font-bold text-slate-600 mb-2">測站順序：${esc(ws.station_group || "—")}</div>
        <div class="overflow-x-auto rounded-xl border border-slate-200"><table class="w-full min-w-[640px] text-sm">
          <thead class="bg-slate-50 text-xs text-slate-600"><tr><th class="px-3 py-2 text-left">測站</th><th class="px-3 py-2">天空</th><th class="px-3 py-2">遮蔽</th><th class="px-3 py-2 text-left">頭頂</th><th class="px-3 py-2 text-left">腳下</th></tr></thead>
          <tbody>${stations || '<tr><td colspan="5" class="px-3 py-4 text-center text-slate-400">沒有測站紀錄</td></tr>'}</tbody></table></div>
        <div class="grid grid-cols-1 md:grid-cols-2 gap-3 mt-3">
          ${note("① 我看見了什麼", ws.obs_seen)}${note("② 它跟什麼有關", ws.obs_related)}${note("③ 這跟我有什麼關係", ws.obs_me)}
          ${note("最先消失的生物", ws.obs_disappear_first)}${note("消失的原因", ws.obs_disappear_reason)}</div>`;

      $("faDetailBody").innerHTML = info +
        section("🛡️ 守護挑戰", ratio(ws.quiz_count, ws.quiz_total), `<div class="space-y-2">${quizHtml}</div>`) +
        section("🌿 植物圖鑑", ratio(ws.plant_count, ws.plant_total), plantHtml) +
        section("🏆 SDGs配對", ratio(ws.sdg_count, ws.sdg_total), sdgHtml) +
        section("📋 實地觀察單", "", wsHtml);
    } catch (error) {
      $("faDetailBody").innerHTML = `<p class="text-center text-rose-600 py-10">${esc(error.message)}</p>`;
    }
  }

  function closeModal(id) { $(id)?.classList.add("hidden"); }

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    ["faEditModal", "faDetailModal"].forEach((id) => { if (!$(id)?.classList.contains("hidden")) closeModal(id); });
  });

  window.ForestAdmin = {
    open, tab, add, edit, save, remove, addOption, removeOption, pickImage, resetImage, search, clearSearch, detail, closeModal
  };
})();
