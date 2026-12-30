// ImgSearch 前端逻辑（原生 JS，无构建步骤）。
(() => {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const t = (key, vars) => {
    let s = (window.I18N && window.I18N[key]) || key;
    if (vars) for (const k of Object.keys(vars)) s = s.replace(`{${k}}`, vars[k]);
    return s;
  };
  const EXTS = ["jpg", "png", "gif", "webp", "bmp", "tiff", "heic"];

  // ---------- 令牌 ----------
  const params = new URLSearchParams(location.search);
  let token = params.get("token") || localStorage.getItem("token");
  if (params.get("token")) {
    localStorage.setItem("token", token);
    document.cookie = `imgsearch_token=${token}; path=/; SameSite=Strict`;
    history.replaceState(null, "", location.pathname);
  }
  const authHeaders = () => (token ? { "X-Token": token } : {});
  async function api(path, opts = {}) {
    const r = await fetch(path, {
      ...opts,
      headers: { "Content-Type": "application/json", ...authHeaders(), ...(opts.headers || {}) },
    });
    if (r.status === 401) {
      fatal(t("linkExpired"));
      throw new Error("401");
    }
    if (!r.ok) {
      let d = null;
      try { d = await r.json(); } catch (_) { /* ignore */ }
      throw new Error((d && d.detail) || `${t("error")}（HTTP ${r.status}）`);
    }
    return r.json();
  }

  // ---------- 主题 ----------
  const THEMES = ["auto", "light", "dark"];
  let theme = localStorage.getItem("theme") || "auto";
  function applyTheme() {
    document.documentElement.dataset.theme = theme;
    const name = { auto: t("themeAuto"), light: t("themeLight"), dark: t("themeDark") }[theme];
    $("themeBtn").textContent = name;
    $("themeBtn").title = `${t("theme")}：${name}`;
  }
  $("themeBtn").onclick = () => {
    theme = THEMES[(THEMES.indexOf(theme) + 1) % THEMES.length];
    localStorage.setItem("theme", theme);
    applyTheme();
  };

  // ---------- 状态 ----------
  const state = {
    mode: "home", query: "", items: [], offset: 0, total: 0, loading: false, ended: false, gen: 0, queued: false,
    last: null, lbIndex: -1, lbDetail: null,
    filters: { folders: new Set(), exts: new Set(), dateFrom: "", dateTo: "", minRes: 0, name: "", strict: true, collapse: true },
  };

  // ---------- 轮询 ----------
  let pollTimer = null;
  async function poll() {
    try {
      state.last = await api("/api/state");
      renderState();
    } catch (_) { /* 下次再试 */ }
    schedulePoll();
  }
  function schedulePoll() {
    clearTimeout(pollTimer);
    const s = state.last;
    const busy = s && (s.index.running || s.model.download.status === "downloading");
    pollTimer = setTimeout(poll, busy ? 1200 : 8000);
  }
  const pollNow = () => { clearTimeout(pollTimer); poll(); };

  function fmtDate(sec) {
    if (!sec) return t("unknownDate");
    return new Date(sec * 1000).toLocaleDateString("zh-CN", { year: "numeric", month: "2-digit", day: "2-digit" });
  }
  function fmtSize(n) {
    if (n == null) return "";
    if (n >= 1048576) return (n / 1048576).toFixed(1) + " MB";
    if (n >= 1024) return Math.round(n / 1024) + " KB";
    return n + " B";
  }
  function fmtEta(sec) {
    if (sec == null || !isFinite(sec)) return "";
    sec = Math.round(sec);
    if (sec < 60) return `${sec} 秒`;
    if (sec < 3600) return `${Math.ceil(sec / 60)} 分钟`;
    return `${(sec / 3600).toFixed(1)} 小时`;
  }

  function renderState() {
    const s = state.last;
    if (!s) return;
    // 模型
    const mp = $("modelPanel");
    const dl = s.model.download;
    if (!s.model.available && dl.status !== "done") {
      mp.classList.remove("hidden");
      if (dl.status === "downloading") {
        const pct = dl.total ? Math.round((dl.downloaded / dl.total) * 100) : 0;
        const eta = dl.speed ? fmtEta((dl.total - dl.downloaded) / dl.speed / 1e6) : "";
        mp.innerHTML = `<div class="indexbar-text">${t("downloadingModel")}　${dl.file || ""}　${pct}%　${(dl.speed || 0).toFixed(1)} MB/s${eta ? "　剩余 " + eta : ""}</div>
          <div class="progress"><div class="progress-fill" style="width:${pct}%"></div></div>
          <button class="btn small" id="dlCancel">${t("cancel")}</button>`;
        $("dlCancel").onclick = () => api("/api/model/cancel", { method: "POST" }).then(pollNow);
      } else if (dl.status === "error") {
        mp.innerHTML = `<div class="indexbar-text" style="color:var(--danger)">${t("downloadError")}：${dl.error || ""}</div>
          <button class="btn small" id="dlRetry">${t("retry")}</button>
          <span class="indexbar-text">${t("modelManual", { files: s.model.files.join(", "), dir: s.data_dir + "\\model" })}
          <a class="link" href="${s.model.page}" target="_blank" rel="noopener">${t("openModelPage")}</a></span>
          <button class="btn small" id="dlVerify">${t("verifyModel")}</button>`;
        $("dlRetry").onclick = () => api("/api/model/download", { method: "POST" }).then(pollNow);
        $("dlVerify").onclick = () => api("/api/model/verify", { method: "POST" }).then((r) => toast(r.ok ? t("settingsDone") : t("downloadError"))).then(pollNow);
      } else {
        mp.innerHTML = `<div class="indexbar-text">${t("modelMissing")}</div>
          <button class="btn small primary" id="dlStart">${t("downloadModel")}</button>`;
        $("dlStart").onclick = () => api("/api/model/download", { method: "POST" }).then(pollNow);
      }
    } else {
      mp.classList.add("hidden");
    }
    // 索引进度
    const ix = s.index;
    const bar = $("indexBar");
    if (ix.running || ix.paused) {
      bar.classList.remove("hidden");
      const finished = ix.done + ix.failed;
      const pct = finished + ix.pending > 0 ? Math.round((finished / (finished + ix.pending)) * 100) : 0;
      const phase = ix.paused ? t("paused") : ix.phase === "scanning" ? t("scanning") : t("indexing");
      const rate = ix.rate ? `　${ix.rate.toFixed(1)} ${t("imagesUnit")}/秒` : "";
      const eta = ix.eta_seconds != null ? `　剩余 ${fmtEta(ix.eta_seconds)}` : "";
      $("indexText").textContent = `${phase}${ix.message ? "：" + ix.message : ""}　${ix.done}/${ix.done + ix.pending} ${t("imagesUnit")}${rate}${eta}`;
      $("indexFill").style.width = pct + "%";
      $("pauseBtn").textContent = ix.paused ? t("resumeIndex") : t("pauseIndex");
      $("pauseBtn").classList.remove("hidden");
    } else if (s.counts.pending > 0) {
      bar.classList.add("hidden");
    } else {
      bar.classList.add("hidden");
    }
    // 文件夹与页脚
    renderFolders(s.folders, s.counts);
    renderFilterChips(s.folders);
    $("footerInfo").textContent = `${t("settingsVersion")} ${s.version}　${t("indexed", { done: s.counts.done, total: s.counts.total })}　${s.data_dir}`;
  }

  // ---------- 文件夹 ----------
  function shortPath(p) {
    return p.replace(/^C:\\Users\\[^\\]+/i, "~");
  }
  function renderFolders(folders, counts) {
    const box = $("folderList");
    if (!folders.length) {
      box.innerHTML = `<div class="empty-note">${t("noFolders")}</div>`;
      return;
    }
    box.innerHTML = folders.map((f) => {
      const pct = f.total ? Math.round((f.done / f.total) * 100) : 100;
      const failed = f.failed ? ` <span class="warn">${t("failedCount", { n: f.failed })}</span>` : "";
      const warn = f.unavailable ? ` <span class="warn">${t("unavailableFolder")}</span>` : "";
      return `<div class="folder" data-id="${f.id}">
        <div class="folder-main">
          <svg class="folder-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 7.5A2.5 2.5 0 0 1 5.5 5H9l2 2.2h7.5A2.5 2.5 0 0 1 21 9.7v7.8a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 17.5z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg>
          <div class="folder-text">
            <div class="path" title="${escapeHtml(f.path)}">${escapeHtml(shortPath(f.path))}</div>
            <div class="meta">${t("indexed", { done: f.done, total: f.total })}${failed}${warn}</div>
          </div>
        </div>
        <div class="ops">
          <button class="btn small ghost" data-op="rescan">${t("rescan")}</button>
          <button class="btn small ghost danger" data-op="remove">${t("removeFolder")}</button>
        </div>
        <div class="progress"><div class="progress-fill" style="width:${pct}%"></div></div>
      </div>`;
    }).join("");
    box.querySelectorAll("button[data-op]").forEach((b) => {
      b.onclick = async () => {
        const id = Number(b.closest(".folder").dataset.id);
        const f = folders.find((x) => x.id === id);
        if (b.dataset.op === "rescan") {
          await api(`/api/folders/${id}/rescan`, { method: "POST" });
          pollNow();
        } else if (await confirmDialog(t("removeFolderConfirm", { name: shortPath(f.path) }))) {
          await api(`/api/folders/${id}`, { method: "DELETE" });
          state.filters.folders.delete(id);
          if (state.mode === "home") showHome();
          pollNow();
        }
      };
    });
  }
  async function addFolder(path) {
    if (!path) return;
    try {
      await api("/api/folders", { method: "POST", body: JSON.stringify({ path }) });
      pollNow();
    } catch (e) { toast(e.message); }
  }
  $("addFolderBtn").onclick = async () => {
    try {
      const r = await api("/api/folders/pick", { method: "POST" });
      if (r.path) await addFolder(r.path);
    } catch (e) { toast(e.message); }
  };
  $("refreshBtn").onclick = () => api("/api/scan", { method: "POST" }).then(pollNow).catch((e) => toast(e.message));
  $("pauseBtn").onclick = () => {
    const ix = state.last && state.last.index;
    if (!ix) return;
    api(ix.paused ? "/api/index/resume" : "/api/index/pause", { method: "POST" }).then(pollNow).catch((e) => toast(e.message));
  };

  // ---------- 筛选 ----------
  function renderFilterChips(folders) {
    const fc = $("folderChips");
    const sel = state.filters.folders;
    const chips = [`<span class="chip ${sel.size === 0 ? "on" : ""}" data-fid="all" role="button" tabindex="0">${t("allFolders")}</span>`]
      .concat(folders.map((f) => `<span class="chip ${sel.has(f.id) ? "on" : ""}" data-fid="${f.id}" role="button" tabindex="0" title="${escapeHtml(f.path)}">${escapeHtml(shortPath(f.path))}</span>`));
    fc.innerHTML = `<span class="filter-label">${t("folders")}</span><div class="chip-row">${chips.join("")}</div>`;
    fc.querySelectorAll(".chip").forEach((c) => {
      c.onclick = () => {
        const fid = c.dataset.fid;
        if (fid === "all") sel.clear(); else if (sel.has(Number(fid))) sel.delete(Number(fid)); else sel.add(Number(fid));
        renderFilterChips(state.last ? state.last.folders : []);
        reload();
      };
      c.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); c.click(); } };
    });
    const ec = $("extChips");
    if (!ec.dataset.rendered) {
      ec.innerHTML = `<span class="filter-label">${t("formats")}</span><div class="chip-row">${EXTS.map((x) => `<span class="chip" data-ext="${x}" role="button" tabindex="0">${x}</span>`).join("")}</div>`;
      ec.dataset.rendered = "1";
      ec.querySelectorAll(".chip").forEach((c) => {
        c.onclick = () => {
          const x = c.dataset.ext;
          if (state.filters.exts.has(x)) state.filters.exts.delete(x); else state.filters.exts.add(x);
          c.classList.toggle("on");
          reload();
        };
        c.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); c.click(); } };
      });
    }
  }
  function filterParams() {
    const f = state.filters;
    const p = new URLSearchParams();
    if (f.folders.size) p.set("folders", [...f.folders].join(","));
    if (f.dateFrom) p.set("date_from", new Date(f.dateFrom + "T00:00:00").getTime() / 1000);
    if (f.dateTo) p.set("date_to", new Date(f.dateTo + "T23:59:59").getTime() / 1000);
    if (f.exts.size) p.set("exts", [...f.exts].join(","));
    if (f.minRes) p.set("min_w", f.minRes), p.set("min_h", f.minRes);
    if (f.name) p.set("name", f.name);
    if (f.strict) p.set("strict", 1);
    if (!f.collapse) p.set("collapse", 0);
    return p;
  }
  function updateFilterSummary() {
    const f = state.filters;
    const parts = [];
    if (f.folders.size) parts.push(`文件夹 ${f.folders.size} 个`);
    if (f.dateFrom || f.dateTo) parts.push("日期");
    if (f.exts.size) parts.push([...f.exts].join("、").toUpperCase());
    if (f.minRes) parts.push(`≥ ${f.minRes} 像素`);
    if (f.name) parts.push(`文件名含“${f.name}”`);
    const n = parts.length;
    const badge = $("filterCount");
    badge.textContent = String(n);
    badge.classList.toggle("hidden", n === 0);
    $("filterBtn").classList.toggle("has-active", n > 0);
    $("filterHint").textContent = n ? `已启用：${parts.join(" · ")}` : t("filterEmptyHint");
  }
  ["dateFrom", "dateTo"].forEach((id) => { $(id).onchange = (e) => { state.filters[id] = e.target.value; reload(); }; });
  $("minRes").onchange = (e) => { state.filters.minRes = Number(e.target.value); reload(); };
  $("nameFilter").onkeydown = (e) => { if (e.key === "Enter") { state.filters.name = e.target.value.trim(); reload(); } };
  $("strict").onchange = (e) => { state.filters.strict = e.target.checked; reload(); };
  $("collapse").onchange = (e) => { state.filters.collapse = e.target.checked; reload(); };
  $("clearFilters").onclick = () => {
    Object.assign(state.filters, { folders: new Set(), exts: new Set(), dateFrom: "", dateTo: "", minRes: 0, name: "", strict: true, collapse: true });
    $("dateFrom").value = ""; $("dateTo").value = ""; $("minRes").value = "0"; $("nameFilter").value = "";
    $("strict").checked = true; $("collapse").checked = true;
    $("extChips").querySelectorAll(".chip").forEach((c) => c.classList.remove("on"));
    renderFilterChips(state.last ? state.last.folders : []);
    reload();
  };
  $("filterBtn").onclick = () => {
    const f = $("filters");
    f.classList.toggle("hidden");
    $("filterBtn").setAttribute("aria-expanded", String(!f.classList.contains("hidden")));
  };

  // ---------- 搜索 / 浏览 ----------
  $("searchForm").onsubmit = (e) => {
    e.preventDefault();
    const q = $("q").value.trim();
    if (q) runSearch(q);
  };
  function runSearch(q) {
    state.mode = "search"; state.query = q;
    document.body.dataset.mode = "search";
    addHistory(q);
    reload();
  }
  function showHome() {
    state.mode = "home";
    document.body.dataset.mode = "home";
    $("q").value = "";
    $("home").classList.remove("hidden");
    $("resultHead").classList.add("hidden");
    $("filters").classList.add("hidden");
    $("filterBtn").setAttribute("aria-expanded", "false");
    reload();
  }
  function reload() {
    state.gen++;
    state.offset = 0; state.items = []; state.total = 0; state.ended = false;
    $("grid").innerHTML = "";
    $("home").classList.toggle("hidden", state.mode !== "home");
    $("resultHead").classList.toggle("hidden", state.mode !== "search");
    updateFilterSummary();
    if (state.mode === "home") {
      const f = filterParams();
      $("home").querySelectorAll(".filter-group");
      f.delete("strict"); f.delete("collapse"); f.delete("name"); f.delete("min_w"); f.delete("min_h"); f.delete("exts"); f.delete("date_from"); f.delete("date_to");
      state.homeParams = f.toString();
    }
    loadMore();
  }
  async function loadMore() {
    if (state.ended) return;
    if (state.loading) { state.queued = true; return; }
    state.loading = true;
    const g = state.gen;
    $("sentinelText").textContent = t("loading");
    try {
      let r;
      if (state.mode === "search") {
        const p = filterParams();
        p.set("q", state.query); p.set("offset", state.offset); p.set("limit", 100);
        r = await api(`/api/search?${p}`);
        $("resultHead").innerHTML = `<span class="result-count">${t("resultsFound", { n: r.total })}</span><span class="result-time">${t("resultsTime", { ms: r.took_ms })}</span>`;
      } else {
        r = await api(`/api/recent?offset=${state.offset}&limit=100&${state.homeParams || ""}`);
      }
      if (g !== state.gen) return; // 期间又发起了新的搜索，丢弃过期结果
      appendCards(r.results);
      state.total = r.total;
      state.offset += r.results.length;
      state.ended = r.results.length < 100;
      $("sentinelText").textContent = state.items.length === 0 ? (state.mode === "search" ? t("noResults") : "") : (state.ended ? "" : t("loadMore"));
      if (!state.ended) $("sentinel").onclick = loadMore; else $("sentinel").onclick = null;
    } catch (e) {
      $("sentinelText").textContent = e.message;
    } finally {
      state.loading = false;
      if (state.queued) { state.queued = false; loadMore(); }
    }
  }
  const io = new IntersectionObserver((entries) => {
    if (entries.some((e) => e.isIntersecting) && !state.ended && state.items.length > 0) loadMore();
  }, { rootMargin: "600px" });
  io.observe($("sentinel"));

  function appendCards(items) {
    const frag = document.createDocumentFragment();
    items.forEach((it) => {
      const idx = state.items.length;
      state.items.push(it);
      const card = document.createElement("div");
      card.className = "card";
      card.style.aspectRatio = it.width && it.height ? `${it.width} / ${it.height}` : "1 / 1";
      const img = document.createElement("img");
      img.loading = "lazy";
      img.decoding = "async";
      img.src = it.has_thumb ? `/thumbs/${it.id}.jpg` : `/api/file/${it.id}`;
      img.alt = it.filename;
      const cap = document.createElement("div");
      cap.className = "cap";
      cap.innerHTML = `<span title="${escapeHtml(it.path)}">${escapeHtml(it.filename)}</span><span>${fmtDate(it.date)}</span>`;
      card.append(img, cap);
      card.tabIndex = 0;
      card.setAttribute("role", "button");
      card.setAttribute("aria-label", `${it.filename}，${fmtDate(it.date)}`);
      card.onclick = () => openLightbox(idx);
      card.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openLightbox(idx); } };
      frag.append(card);
    });
    $("grid").append(frag);
  }

  // ---------- 灯箱 ----------
  async function openLightbox(i) {
    if (i < 0 || i >= state.items.length) return;
    state.lbIndex = i;
    const it = state.items[i];
    $("lightbox").classList.remove("hidden");
    $("lbImg").src = `/api/file/${it.id}`;
    $("lbImg").alt = it.filename;
    $("lbCount").textContent = `${String(i + 1).padStart(2, "0")} / ${String(Math.max(state.total || 0, state.items.length)).padStart(2, "0")}`;
    $("lbMeta").textContent = `${it.filename}　${it.width}×${it.height} ${t("pixelUnit")}　${fmtDate(it.date)}`;
    $("lbPath").textContent = it.path;
    $("lbPaths").classList.add("hidden");
    $("lbPaths").innerHTML = "";
    try {
      const d = await api(`/api/images/${it.id}`);
      state.lbDetail = d;
      $("lbMeta").textContent = `${d.filename}　${d.width}×${d.height} ${t("pixelUnit")}　${fmtSize(d.size)}　${fmtDate(d.date_taken || d.mtime)}`;
      if (d.paths && d.paths.length > 1) {
        const sel = $("lbPaths");
        sel.classList.remove("hidden");
        sel.innerHTML = d.paths.map((p) => `<option value="${escapeHtml(p)}">${escapeHtml(p)}</option>`).join("");
        sel.title = t("morePaths", { n: d.paths.length - 1 });
      }
    } catch (_) { /* 忽略 */ }
    $("lbPrev").disabled = i <= 0;
    $("lbNext").disabled = i >= state.items.length - 1;
  }
  function closeLightbox() { $("lightbox").classList.add("hidden"); }
  $("lbClose").onclick = closeLightbox;
  $("lbPrev").onclick = () => openLightbox(state.lbIndex - 1);
  $("lbNext").onclick = () => openLightbox(state.lbIndex + 1);
  $("lbOpen").onclick = () => api(`/api/images/${state.items[state.lbIndex].id}/open`, { method: "POST" }).catch((e) => toast(e.message));
  $("lbShow").onclick = () => {
    const it = state.items[state.lbIndex];
    const path = $("lbPaths").value && !$("lbPaths").classList.contains("hidden") ? $("lbPaths").value : null;
    api(`/api/images/${it.id}/show`, { method: "POST", body: JSON.stringify(path ? { path } : {}) }).catch((e) => toast(e.message));
  };
  $("lbCopy").onclick = async () => {
    const path = ($("lbPaths").value && !$("lbPaths").classList.contains("hidden")) ? $("lbPaths").value : state.items[state.lbIndex].path;
    try { await navigator.clipboard.writeText(path); toast(t("copied")); }
    catch (_) { toast(path); }
  };
  document.addEventListener("keydown", (e) => {
    if ($("lightbox").classList.contains("hidden")) return;
    if (e.key === "Escape") closeLightbox();
    if (e.key === "ArrowLeft") openLightbox(state.lbIndex - 1);
    if (e.key === "ArrowRight") openLightbox(state.lbIndex + 1);
  });
  $("lightbox").onclick = (e) => { if (e.target === $("lightbox") || e.target === $("lbImg")) closeLightbox(); };
  $("brand").onclick = (e) => { e.preventDefault(); showHome(); };

  // ---------- 搜索历史 ----------
  function getHistory() { try { return JSON.parse(localStorage.getItem("history") || "[]"); } catch (_) { return []; } }
  function addHistory(q) {
    const h = getHistory().filter((x) => x !== q);
    h.unshift(q);
    localStorage.setItem("history", JSON.stringify(h.slice(0, 20)));
    renderHistory();
  }
  function renderHistory() {
    const h = getHistory();
    const box = $("history");
    box.classList.toggle("hidden", h.length === 0);
    box.innerHTML = `<span class="history-label">${t("history")}</span>` + h.map((q, i) => `<span class="chip" data-i="${i}" role="button" tabindex="0">${escapeHtml(q)}<span class="x" data-x="${i}">×</span></span>`).join("");
    box.querySelectorAll(".chip").forEach((c) => {
      c.onclick = (e) => {
        if (e.target.dataset.x !== undefined) {
          const arr = getHistory(); arr.splice(Number(e.target.dataset.x), 1);
          localStorage.setItem("history", JSON.stringify(arr)); renderHistory(); return;
        }
        $("q").value = c.textContent.replace(/×$/, "");
        runSearch(c.textContent.replace(/×$/, ""));
      };
      c.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); c.click(); } };
    });
  }

  // ---------- 模型信息 ----------
  function modelDialogHtml() {
    const s = state.last || {};
    const m = s.model || {};
    const dl = m.download || {};
    let status = t("modelMissingStatus"), statusCls = "";
    if (m.available) {
      status = m.loaded ? t("modelRunning") : t("modelReady");
      statusCls = "ok";
    } else if (dl.status === "downloading") {
      status = `${t("modelDownloading")} ${dl.total ? Math.round((dl.downloaded / dl.total) * 100) : 0}%`;
      statusCls = "busy";
    } else if (dl.status === "error") {
      status = t("modelDownloadFailed");
      statusCls = "err";
    }
    const files = (m.details || []).map((f) => `<div class="model-file"><span>${escapeHtml(f.path)}</span><span>${f.size ? fmtSize(f.size) : t("modelMissingStatus")}</span></div>`).join("");
    const progress = dl.status === "downloading"
      ? `<div class="model-progress"><div class="progress"><div class="progress-fill" style="width:${dl.total ? Math.round((dl.downloaded / dl.total) * 100) : 0}%"></div></div></div>`
      : "";
    return `<h2>${t("modelTitle")}</h2>
      <div class="model-head">
        <div class="model-name">${escapeHtml(m.name || "Chinese-CLIP ViT-B/16")}</div>
        <span class="model-status ${statusCls}">${status}</span>
      </div>
      <p class="model-desc">${t("modelDesc")}</p>
      <div class="row"><span>规格</span><span>${t("modelSpec")}</span></div>
      <div class="row"><span>占用空间</span><span>${m.total_bytes ? fmtSize(m.total_bytes) : "—"}</span></div>
      <div class="row"><span>存放位置</span><span class="hint">${escapeHtml(m.dir || "")}</span></div>
      <div class="row"><span>来源</span><a class="model-link" href="${escapeHtml(m.page || "")}" target="_blank" rel="noopener">ModelScope · Xenova/chinese-clip-vit-base-patch16</a></div>
      <div class="row"><span>许可</span><span>${t("modelLicense")}</span></div>
      <div class="row model-files-row"><span>文件</span><div class="model-files">${files || "—"}</div></div>
      ${progress}
      <div class="actions">
        <button class="btn" id="mOpenFolder">${t("openModelFolder")}</button>
        <button class="btn" id="mVerify">${t("verifyModel")}</button>
        <button class="btn primary" data-close>${t("close")}</button>
      </div>`;
  }
  $("modelBtn").onclick = () => bindModelDialog(dialog(modelDialogHtml()));
  function bindModelDialog(box) {
    box.querySelector("#mOpenFolder").onclick = () => api("/api/model/open-folder", { method: "POST" }).catch((e) => toast(e.message));
    box.querySelector("#mVerify").onclick = async () => {
      try {
        const r = await api("/api/model/verify", { method: "POST" });
        toast(r.ok ? t("modelVerified") : t("downloadError"));
        pollNow();
        bindModelDialog(dialog(modelDialogHtml()));
      } catch (e) { toast(e.message); }
    };
  }

  // ---------- 设置 / 退出 / 对话框 ----------
  $("settingsBtn").onclick = () => {
    const s = state.last || { settings: {}, data_dir: "", version: "" };
    const box = dialog(`<h2>${t("settingsTitle")}</h2>
      <div class="row"><span>${t("settingsThreads")}</span><input type="number" id="sThreads" min="0" max="64" value="${s.settings.threads ?? 0}" style="width:80px"></div>
      <div class="row"><span>${t("settingsOpenBrowser")}</span><input type="checkbox" id="sBrowser" ${s.settings.open_browser_on_start ? "checked" : ""}></div>
      <div class="row"><span>${t("settingsDataDir")}</span><span class="hint">${escapeHtml(s.data_dir || "")}</span></div>
      <div class="row"><span>${t("settingsVersion")}</span><span>${s.version || ""}</span></div>
      <div class="row"><span>${t("settingsClearIndex")}</span><button class="btn danger" id="sClearIndex">${t("settingsClearIndex")}</button></div>
      <div class="row"><span>${t("settingsClearThumbs")}</span><button class="btn danger" id="sClearThumbs">${t("settingsClearThumbs")}</button></div>
      <div class="row"><span>${t("settingsClearAll")}</span><button class="btn danger" id="sClearAll">${t("settingsClearAll")}</button></div>
      <div class="actions"><button class="btn" data-close>${t("close")}</button><button class="btn primary" id="sSave">${t("settingsSave")}</button></div>`);
    box.querySelector("#sSave").onclick = async () => {
      await api("/api/settings", { method: "POST", body: JSON.stringify({
        threads: Number(box.querySelector("#sThreads").value) || 0,
        open_browser_on_start: box.querySelector("#sBrowser").checked,
      }) });
      toast(t("settingsDone")); closeDialog(); pollNow();
    };
    const clear = async (what, msg) => {
      if (!await confirmDialog(msg)) return;
      const r = await api("/api/clear", { method: "POST", body: JSON.stringify({ what }) });
      toast(t("settingsDone")); closeDialog(); reload(); pollNow();
    };
    box.querySelector("#sClearIndex").onclick = () => clear("index", t("settingsClearIndexConfirm"));
    box.querySelector("#sClearThumbs").onclick = () => clear("thumbs", t("settingsClearThumbs"));
    box.querySelector("#sClearAll").onclick = () => clear("all", t("settingsClearAllConfirm"));
  };
  $("exitBtn").onclick = async () => {
    if (!await confirmDialog(t("exitConfirm"))) return;
    try { await api("/api/exit", { method: "POST" }); } catch (_) { /* 服务已退出 */ }
    document.body.innerHTML = `<div style="padding:40px;text-align:center;color:var(--ink-2)">${t("exitApp")}　${t("settingsDone")}</div>`;
  };

  function dialog(html) {
    $("dialog").classList.remove("hidden");
    const box = $("dialogBox");
    box.innerHTML = html;
    box.querySelectorAll("[data-close]").forEach((b) => { b.onclick = closeDialog; });
    // 模型、设置等弹窗：点击外部遮罩不关闭，只能用弹窗内的按钮关闭
    $("dialog").onclick = null;
    return box;
  }
  function closeDialog() { $("dialog").classList.add("hidden"); }
  function confirmDialog(msg) {
    return new Promise((resolve) => {
      const box = dialog(`<p>${msg}</p><div class="actions"><button class="btn" data-close>${t("cancel")}</button><button class="btn primary" id="cOk">${t("ok")}</button></div>`);
      box.querySelector("#cOk").onclick = () => { resolve(true); closeDialog(); };
      $("dialog").onclick = (e) => { if (e.target === $("dialog")) { resolve(false); closeDialog(); } };
      box.querySelector("[data-close]").onclick = () => { resolve(false); closeDialog(); };
    });
  }
  function toast(msg) {
    const el = document.createElement("div");
    el.className = "toast";
    el.textContent = msg;
    $("toasts").append(el);
    setTimeout(() => el.remove(), 2600);
  }
  function fatal(msg) {
    document.body.innerHTML = `<div style="padding:40px;max-width:640px;margin:auto;color:var(--ink-2)">${msg}</div>`;
    throw new Error("fatal");
  }
  function escapeHtml(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  // ---------- 文案与初始化 ----------
  function renderExamples() {
    const box = $("examples");
    const list = Array.isArray(window.I18N.examples) ? window.I18N.examples : [];
    box.innerHTML = list.length
      ? `<span class="examples-label">${t("examplesLabel")}</span>` + list.map((q) => `<button type="button" class="example-chip">${escapeHtml(q)}</button>`).join("")
      : "";
    box.querySelectorAll(".example-chip").forEach((b) => {
      b.onclick = () => { $("q").value = b.textContent; runSearch(b.textContent); };
    });
  }
  function applyTexts() {
    $("heroLine1").textContent = t("heroLine1");
    $("heroLine2").textContent = t("heroLine2");
    $("heroLede").textContent = t("heroLede");
    $("q").placeholder = t("searchPlaceholder");
    $("searchBtn").textContent = t("search");
    $("filterBtnLabel").textContent = t("filterTitle");
    $("filtersTitle").textContent = t("filterTitle");
    $("modelBtn").textContent = t("model");
    $("clearFilters").textContent = t("clearFilters");
    $("addFolderBtn").textContent = t("addFolderPick");
    $("refreshBtn").textContent = t("refresh");
    $("pauseBtn").textContent = t("pauseIndex");
    $("settingsBtn").textContent = t("settings");
    $("exitBtn").textContent = t("exitApp");
    $("foldersTitle").textContent = t("foldersTitle");
    $("foldersHint").textContent = t("foldersHint");
    $("recentTitle").textContent = t("recent");
    $("lbOpen").textContent = t("openFile"); $("lbShow").textContent = t("showInFolder"); $("lbCopy").textContent = t("copyPath");
    $("nameFilter").placeholder = t("filenameContains");
    $("strict").nextSibling.textContent = " " + t("strict");
    $("collapse").nextSibling.textContent = " " + t("collapse");
    renderExamples();
  }
  applyTheme();
  applyTexts();
  renderHistory();
  poll();
  showHome();
  // 支持用 ?q=句子 直接进入搜索结果
  const initial = params.get("q");
  if (initial) { $("q").value = initial; runSearch(initial); }
})();
