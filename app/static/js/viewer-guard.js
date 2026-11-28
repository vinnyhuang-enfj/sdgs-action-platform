/*
 * 系統檢視員（viewer）唯讀模式
 * - 只在登入角色為 viewer 時啟用，其他角色完全不受影響。
 * - 停用所有新增／修改／刪除／編輯／匯入等操作按鈕，並攔截寫入請求。
 * - 真正的權限由伺服器端強制（非 GET 請求一律回 403），此處僅改善介面體驗。
 */
(function () {
  "use strict";

  var WRITE_WORDS = /新增|修改|刪除|編輯|匯入|儲存|上傳|發布|發佈|送出|提交|批次|重設|重置|移除|建立|補登|登記|套用|初始化|清空|還原|排序調整|設為|更新|載入預設值|簽到|請假|補課登錄|取消：/;
  // 指定一律反灰的按鈕（即使含「匯出」等檢視字樣）
  var FORCE_LOCK = /匯出|下載|export|CSV|XLSX|\.docx|Word|批閱評分|批閱|評分送出|^確認$|^確定$/i;
  var SAFE_WORDS = /搜尋|查詢|檢視|預覽|篩選|登入|登出|切換帳號|關閉|返回|上一頁|下一頁|重新整理|列印|重設所有條件|清除篩選|^課程登錄/;
  var EXEMPT_CONTAINERS = "#adminLoginModal, #studentLoginModal, .viewer-guard-banner";
  var MESSAGE = "系統檢視員僅能檢視資料，無法新增、修改、刪除、編輯或匯出";

  function tokenRole() {
    try {
      var token = localStorage.getItem("sdgs_token");
      if (!token) return "";
      var part = token.split(".")[0].replace(/-/g, "+").replace(/_/g, "/");
      while (part.length % 4) part += "=";
      var json = decodeURIComponent(Array.prototype.map.call(atob(part), function (c) {
        return "%" + ("00" + c.charCodeAt(0).toString(16)).slice(-2);
      }).join(""));
      return JSON.parse(json).role || "";
    } catch (e) {
      return "";
    }
  }

  function isViewer() {
    return tokenRole() === "viewer";
  }

  function notify() {
    if (typeof window.showToast === "function") {
      try { window.showToast(MESSAGE, "warning"); return; } catch (e) { /* fall through */ }
    }
    var tip = document.getElementById("viewerGuardTip");
    if (!tip) {
      tip = document.createElement("div");
      tip.id = "viewerGuardTip";
      tip.setAttribute("role", "status");
      tip.style.cssText = "position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:99999;" +
        "background:#92400e;color:#fff;padding:10px 18px;border-radius:12px;font-size:14px;font-weight:700;" +
        "box-shadow:0 8px 24px rgba(0,0,0,.2)";
      document.body.appendChild(tip);
    }
    tip.textContent = MESSAGE;
    tip.style.display = "block";
    clearTimeout(tip._timer);
    tip._timer = setTimeout(function () { tip.style.display = "none"; }, 2600);
  }

  // 1) 攔截寫入請求（GET 以外，登入／登出／切換學年度除外）
  var originalFetch = window.fetch;
  window.fetch = function (input, init) {
    if (isViewer()) {
      var method = ((init && init.method) || (input && input.method) || "GET").toUpperCase();
      var url = typeof input === "string" ? input : (input && input.url) || "";
      if (["GET", "HEAD", "OPTIONS"].indexOf(method) === -1 && !/\/api\/auth\//.test(url)) {
        notify();
        return Promise.resolve(new Response(JSON.stringify({ detail: MESSAGE, code: "VIEWER_READ_ONLY" }), {
          status: 403, headers: { "Content-Type": "application/json" }
        }));
      }
    }
    return originalFetch.apply(this, arguments);
  };

  // 2) 停用操作按鈕
  function labelOf(el) {
    return ((el.textContent || "") + " " + (el.getAttribute("title") || "") + " " +
      (el.getAttribute("aria-label") || "") + " " + (el.value && el.type !== "text" ? el.value : "")).trim();
  }

  function lock(el) {
    if (el.dataset.viewerLocked) return;
    el.dataset.viewerLocked = "1";
    if ("disabled" in el) el.disabled = true;
    if (el.tagName === "A" && el.hasAttribute("href")) {
      el.dataset.viewerHref = el.getAttribute("href");
      el.removeAttribute("href");
    }
    el.setAttribute("aria-disabled", "true");
    el.setAttribute("title", MESSAGE);
    el.classList.add("viewer-locked");
  }

  var LOCK_FIELDS = "#adminGameSettingsForm input, #adminGameSettingsForm select, input[id^='setting-'], " +
    "#edit-target-active, #gradeScoreInput, #gradeCommentInput, #academicYearForm input, #academicYearForm select, " +
    "#masterStaffCb, #masterStudentCb, #topicEditor input, #topicEditor select, #categoryEditor input, " +
    "#categoryEditor select, #categoryEditor textarea, #importStaffTextarea, #importFileInput, #importStaffFileInput, " +
    "#categoryImportFile, #courseExcelInput, #excelUploadInput";

  function scan(root) {
    if (!isViewer()) return;
    var fields = (root || document).querySelectorAll(LOCK_FIELDS);
    for (var f = 0; f < fields.length; f++) {
      if (fields[f].type === "search") continue;
      lock(fields[f]);
      if ("readOnly" in fields[f]) fields[f].readOnly = true;
    }
    var nodes = (root || document).querySelectorAll(
      "button, label, a[onclick], a[download], a[href*='export'], a[href*='sample'], a[href$='.xlsx'], a[href$='.csv'], a[href$='.docx'], " +
      "label[for], [role=button], input[type=submit], input[type=button], input[type=file], .staff-cb, .student-cb, input[type=checkbox][onchange]"
    );
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      if (el.closest(EXEMPT_CONTAINERS)) continue;
      if (el.type === "file") {
        lock(el);
        // 包住檔案欄位的「匯入 Excel」標籤按鈕，以及指向該欄位的標籤，一併反灰
        var wrap = el.closest("label");
        if (wrap) lock(wrap);
        if (el.id) {
          var targets = document.querySelectorAll('label[for="' + el.id + '"]');
          for (var t = 0; t < targets.length; t++) lock(targets[t]);
        }
        continue;
      }
      if (el.type === "checkbox") { lock(el); continue; }
      var text = labelOf(el).replace(/^[^\u4e00-\u9fffA-Za-z0-9＋+]+/, "");
      if (FORCE_LOCK.test(text) || (WRITE_WORDS.test(text) && !SAFE_WORDS.test(text))) lock(el);
    }
  }

  function banner() {
    if (document.querySelector(".viewer-guard-banner")) return;
    var bar = document.createElement("div");
    bar.className = "viewer-guard-banner";
    bar.setAttribute("role", "status");
    bar.textContent = "👁️ 目前為「系統檢視員」唯讀模式：可檢視所有後台資料，無法新增、修改、刪除或編輯";
    bar.style.cssText = "position:sticky;top:0;z-index:9998;background:#fef3c7;color:#92400e;border-bottom:1px solid #fcd34d;" +
      "padding:8px 16px;text-align:center;font-size:13px;font-weight:700";
    document.body.insertBefore(bar, document.body.firstChild);
  }

  function apply() {
    var viewer = isViewer();
    document.documentElement.classList.toggle("viewer-mode", viewer);
    if (!viewer) {
      var old = document.querySelector(".viewer-guard-banner");
      if (old) old.remove();
      var locked = document.querySelectorAll("[data-viewer-locked]");
      for (var i = 0; i < locked.length; i++) {
        var el = locked[i];
        delete el.dataset.viewerLocked;
        if ("disabled" in el) el.disabled = false;
        if (el.dataset.viewerHref) { el.setAttribute("href", el.dataset.viewerHref); delete el.dataset.viewerHref; }
        el.removeAttribute("aria-disabled");
        el.classList.remove("viewer-locked");
        if (el.getAttribute("title") === MESSAGE) el.removeAttribute("title");
      }
      return;
    }
    banner();
    scan(document);
  }

  // 3) 點擊保護（攔截未被停用的 onclick 元素）
  document.addEventListener("click", function (event) {
    if (!isViewer()) return;
    var el = event.target.closest && event.target.closest("[data-viewer-locked]");
    if (el) {
      event.preventDefault();
      event.stopImmediatePropagation();
      notify();
    }
  }, true);

  var style = document.createElement("style");
  style.textContent = ".viewer-locked{opacity:.4!important;cursor:not-allowed!important;filter:grayscale(.6)}";
  document.head.appendChild(style);

  var scheduled = false;
  function schedule() {
    if (scheduled) return;
    scheduled = true;
    requestAnimationFrame(function () { scheduled = false; apply(); });
  }

  function start() {
    apply();
    new MutationObserver(schedule).observe(document.body, { childList: true, subtree: true });
    window.addEventListener("storage", schedule);
    setInterval(apply, 3000); // 登入／切換帳號後自動套用
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
