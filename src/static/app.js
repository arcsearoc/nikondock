/* NikonDock 前端逻辑(无构建依赖, 原生 JS) */
"use strict";

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

const state = {
  settings: null,
  sources: [],
  selectedSource: null,
  previewFiles: [],
  activeJobId: null,
  pollTimer: null,
};

/* ---------- 工具 ---------- */

function fmtSize(bytes) {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  let i = 0;
  let v = bytes;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return `${v >= 100 ? v.toFixed(0) : v.toFixed(1)} ${units[i]}`;
}

function fmtTime(ts) {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  return d.toLocaleString("zh-CN", { hour12: false });
}

function toast(msg, ms = 2600) {
  const el = $("#toast");
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { el.hidden = true; }, ms);
}

async function api(path, opts) {
  const res = await fetch(path, opts);
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch { /* noop */ }
    throw new Error(detail);
  }
  return res.json();
}

/* ---------- Tabs ---------- */

$$(".tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    $$(".tab").forEach((b) => b.classList.toggle("active", b === btn));
    $$(".panel").forEach((p) => { p.hidden = p.id !== `tab-${btn.dataset.tab}`; });
    if (btn.dataset.tab === "library") loadLibrary();
    if (btn.dataset.tab === "jobs") loadJobs();
    if (btn.dataset.tab === "settings") loadSettingsPage();
  });
});

/* ---------- 来源探测 ---------- */

async function loadSources() {
  const list = $("#source-list");
  list.innerHTML = '<p class="hint">正在探测…</p>';
  try {
    const data = await api("/api/settings");
    state.settings = data;
    state.sources = data.sources || [];
    renderSources();
  } catch (err) {
    list.innerHTML = `<p class="hint">探测失败: ${err.message}</p>`;
  }
}

function renderSources() {
  const list = $("#source-list");
  if (!state.sources.length) {
    list.innerHTML =
      '<div class="source-empty">未发现照片源。<br/>' +
      '把相机用 USB 线连到 NAS（USB 模式选 MTP/PTP），或插入 SD 卡读卡器后点「重新探测」。</div>';
    return;
  }
  list.innerHTML = "";
  for (const src of state.sources) {
    const el = document.createElement("div");
    el.className = "source-item" + (state.selectedSource === src.path ? " selected" : "");
    el.innerHTML = `
      <span class="badge ${src.kind}">${src.kind === "mtp" ? "相机 USB" : "读卡器/挂载"}</span>
      <div>
        <div><b>${escapeHtml(src.label)}</b></div>
        <div class="hint" style="margin:2px 0 0"><code>${escapeHtml(src.path)}</code></div>
      </div>
      <div class="meta">${src.mediaCount}+ 个媒体文件${src.hasDCIM ? "<br/>含 DCIM" : ""}</div>`;
    el.addEventListener("click", () => selectSource(src));
    list.appendChild(el);
  }
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

async function selectSource(src) {
  state.selectedSource = src.path;
  renderSources();
  const area = $("#preview-area");
  area.innerHTML = '<p class="hint empty">扫描中…</p>';
  $("#import-controls").hidden = true;
  try {
    const data = await api(`/api/sources/scan?source=${encodeURIComponent(src.path)}`);
    state.previewFiles = data.files;
    renderPreview(src);
  } catch (err) {
    area.innerHTML = `<p class="hint empty">扫描失败: ${escapeHtml(err.message)}</p>`;
  }
}

function renderPreview(src) {
  const area = $("#preview-area");
  const files = state.previewFiles;
  if (!files.length) {
    area.innerHTML = '<p class="hint empty">该目录下没有照片/视频文件</p>';
    $("#import-controls").hidden = true;
    return;
  }
  const rows = files.map((f, i) => `
    <tr>
      <td style="width:34px"><input type="checkbox" class="file-check" data-i="${i}" checked /></td>
      <td>${escapeHtml(f.name)}</td>
      <td class="num">${fmtSize(f.size)}</td>
    </tr>`).join("");
  area.innerHTML = `
    <table>
      <thead><tr><th></th><th>文件（${escapeHtml(src.label)}）</th><th style="text-align:right">大小</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
  $("#import-controls").hidden = false;
  updateImportSummary();
  area.querySelectorAll(".file-check").forEach((cb) =>
    cb.addEventListener("change", updateImportSummary));
}

function updateImportSummary() {
  const checks = $$(".file-check");
  const n = checks.filter((c) => c.checked).length;
  let bytes = 0;
  checks.forEach((c) => { if (c.checked) bytes += state.previewFiles[+c.dataset.i].size; });
  $("#import-summary").textContent = `${n} 个文件 · ${fmtSize(bytes)}`;
  const total = state.previewFiles.length;
  $("#opt-select-all").checked = n === total;
}

$("#opt-select-all").addEventListener("change", (e) => {
  $$(".file-check").forEach((c) => { c.checked = e.target.checked; });
  updateImportSummary();
});

$("#btn-refresh-sources").addEventListener("click", loadSources);

/* ---------- 导入 ---------- */

$("#btn-import").addEventListener("click", async () => {
  if (!state.selectedSource) return toast("请先选择来源");
  const files = $$(".file-check").filter((c) => c.checked)
    .map((c) => state.previewFiles[+c.dataset.i].path);
  if (!files.length) return toast("没有勾选文件");
  const btn = $("#btn-import");
  btn.disabled = true;
  try {
    const job = await api("/api/jobs/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source: state.selectedSource,
        kind: state.sources.find((s) => s.path === state.selectedSource)?.kind || "mount",
        dedupe: $("#opt-dedupe").checked,
        files: files.length === state.previewFiles.length ? null : files,
      }),
    });
    state.activeJobId = job.id;
    toast("导入任务已开始");
    trackJob(job.id);
  } catch (err) {
    toast(`启动失败: ${err.message}`);
  } finally {
    btn.disabled = false;
  }
});

function trackJob(jobId) {
  state.activeJobId = jobId;
  $("#active-job-card").hidden = false;
  clearInterval(state.pollTimer);
  const tick = async () => {
    try {
      const job = await api(`/api/jobs/${jobId}`);
      renderActiveJob(job);
      if (job.status === "done" || job.status === "error" || job.status === "canceled") {
        clearInterval(state.pollTimer);
        toast(`任务结束：${job.message}`);
      }
    } catch { clearInterval(state.pollTimer); }
  };
  tick();
  state.pollTimer = setInterval(tick, 1500);
}

function renderActiveJob(job) {
  const pct = job.total ? Math.round(((job.imported + job.skipped + job.failed) / job.total) * 100) : 0;
  const el = $("#active-job");
  el.innerHTML = `
    <div class="head">
      <span class="title">${escapeHtml(job.source)}</span>
      <span class="status-pill ${job.status}">${statusText(job.status)}</span>
      <span class="kind-pill">${job.kind}</span>
    </div>
    <div class="progress ${job.status === "done" ? "done" : ""}"><div class="bar" style="width:${pct}%"></div></div>
    <div class="meta">${job.imported} 导入 · ${job.skipped} 跳过 · ${job.failed} 失败 / 共 ${job.total} · ${fmtSize(job.bytes)}</div>
    ${job.status === "running" ? '<div class="row"><button class="btn danger" id="btn-cancel">取消</button></div>' : ""}`;
  const cancel = $("#btn-cancel");
  if (cancel) cancel.addEventListener("click", async () => {
    await api(`/api/jobs/${jobId}/cancel`, { method: "POST" });
    toast("已发送取消");
  });
}

function statusText(s) {
  return { pending: "等待中", running: "进行中", done: "完成", error: "出错", canceled: "已取消" }[s] || s;
}

/* ---------- 上传 ---------- */

const dropzone = $("#dropzone");
const fileInput = $("#file-input");
let uploadQueue = [];

$("#btn-pick").addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", () => {
  addToQueue(Array.from(fileInput.files));
  fileInput.value = "";
});
["dragenter", "dragover"].forEach((ev) =>
  dropzone.addEventListener(ev, (e) => { e.preventDefault(); dropzone.classList.add("over"); }));
["dragleave", "drop"].forEach((ev) =>
  dropzone.addEventListener(ev, (e) => { e.preventDefault(); dropzone.classList.remove("over"); }));
dropzone.addEventListener("drop", (e) => {
  addToQueue(Array.from(e.dataTransfer.files));
});

function addToQueue(files) {
  for (const f of files) {
    if (!uploadQueue.some((q) => q.file === f)) uploadQueue.push({ file: f });
  }
  renderQueue();
}

function renderQueue() {
  const ul = $("#upload-queue");
  ul.innerHTML = uploadQueue.map((q, i) => `
    <li><span>${escapeHtml(q.file.name)}</span><span>${fmtSize(q.file.size)}</span></li>`).join("");
  $("#upload-actions").hidden = uploadQueue.length === 0;
  $("#upload-summary").textContent = `${uploadQueue.length} 个文件 · ${fmtSize(uploadQueue.reduce((a, q) => a + q.file.size, 0))}`;
}

$("#btn-upload").addEventListener("click", async () => {
  if (!uploadQueue.length) return;
  const btn = $("#btn-upload");
  btn.disabled = true;
  try {
    const fd = new FormData();
    for (const q of uploadQueue) fd.append("files", q.file);
    const job = await api("/api/upload", { method: "POST", body: fd });
    uploadQueue = [];
    renderQueue();
    toast("上传任务已开始");
    trackJob(job.id);
  } catch (err) {
    toast(`上传失败: ${err.message}`);
  } finally {
    btn.disabled = false;
  }
});

/* ---------- 照片库 ---------- */

async function loadLibrary() {
  try {
    const stats = await api("/api/library/stats");
    $("#lib-stats").textContent = `共 ${stats.total} 个文件`;
    const yearSel = $("#lib-year");
    yearSel.innerHTML = '<option value="">全部年份</option>' +
      stats.years.map((y) => `<option value="${y.year}">${y.year} 年（${y.count}）</option>`).join("");
    yearSel.onchange = () => { fillMonths(stats, yearSel.value); loadTree(); };
    fillMonths(stats, "");
    await loadTree();
  } catch (err) {
    $("#lib-stats").textContent = `加载失败: ${err.message}`;
  }
}

function fillMonths(stats, year) {
  const monthSel = $("#lib-month");
  const entry = stats.years.find((y) => y.year === year);
  const months = entry ? entry.months : [];
  monthSel.innerHTML = '<option value="">全部月份</option>' +
    months.map((m) => `<option value="${m.month}">${+m.month} 月（${m.count}）</option>`).join("");
  monthSel.onchange = loadTree;
}

async function loadTree() {
  const year = $("#lib-year").value;
  const month = $("#lib-month").value;
  const qs = new URLSearchParams();
  if (year) qs.set("year", year);
  if (month) qs.set("month", month);
  try {
    const data = await api(`/api/library/tree?${qs}`);
    const grid = $("#lib-grid");
    if (!data.items.length) {
      grid.innerHTML = '<p class="hint">该目录下暂无文件</p>';
      return;
    }
    grid.innerHTML = data.items.map((it) => `
      <div class="tile">
        <a href="/api/library/file?path=${encodeURIComponent(it.path)}" target="_blank" title="${escapeHtml(it.path)}">
          <div class="thumb">${it.isImage ? `<img loading="lazy" src="/api/library/file?path=${encodeURIComponent(it.path)}" onerror="this.parentNode.innerHTML='📷'" />` : "🎬"}</div>
          <div class="name">${escapeHtml(it.name)}<br/><span class="hint">${fmtSize(it.size)}</span></div>
        </a>
      </div>`).join("");
  } catch (err) {
    $("#lib-grid").innerHTML = `<p class="hint">加载失败: ${escapeHtml(err.message)}</p>`;
  }
}

/* ---------- 导入记录 ---------- */

async function loadJobs() {
  const wrap = $("#jobs-list");
  try {
    const data = await api("/api/jobs");
    if (!data.jobs.length) {
      wrap.innerHTML = '<p class="hint">还没有导入记录</p>';
      return;
    }
    wrap.innerHTML = data.jobs.map((j) => `
      <div class="job-item">
        <div class="head">
          <span class="title">${escapeHtml(j.source)}</span>
          <span class="status-pill ${j.status}">${statusText(j.status)}</span>
          <span class="kind-pill">${j.kind}</span>
        </div>
        <div class="meta">
          ${fmtTime(j.created)} · ${j.imported} 导入 / ${j.skipped} 跳过 / ${j.failed} 失败 · ${fmtSize(j.bytes)}
          ${j.message ? ` · ${escapeHtml(j.message)}` : ""}
        </div>
        ${j.items && j.items.length ? `<details class="meta"><summary>明细（${j.items.length}）</summary>
          <div style="max-height:200px;overflow:auto;margin-top:6px">
          ${j.items.map((it) => `<div>· ${escapeHtml(it.name)} ${it.skipped ? `— <i>${escapeHtml(it.reason || "跳过")}</i>` : `→ ${escapeHtml(it.dest || "")}`}</div>`).join("")}
          </div></details>` : ""}
      </div>`).join("");
  } catch (err) {
    wrap.innerHTML = `<p class="hint">加载失败: ${escapeHtml(err.message)}</p>`;
  }
}

/* ---------- 设置页 ---------- */

async function loadSettingsPage() {
  try {
    const s = state.settings || await api("/api/settings");
    $("#lib-path").textContent = s.library;
    $("#settings-table").innerHTML = `
      <tr><td>照片库目录</td><td><code>${escapeHtml(s.library)}</code></td></tr>
      <tr><td>共享目录</td><td><code>${escapeHtml(s.share)}</code></td></tr>
      <tr><td>默认去重</td><td>${s.dedupe ? "开" : "关"}</td></tr>
      <tr><td>exiftool</td><td>${s.exiftool ? "✓ 可用" : "✗ 缺失"}</td></tr>
      <tr><td>gphoto2</td><td>${s.gphoto2 ? "✓ 可用" : "✗ 缺失（不影响 MTP 挂载导入）"}</td></tr>
      <tr><td>支持格式</td><td>${(s.extensions || []).join(" ")}</td></tr>`;
  } catch { /* noop */ }
}

/* ---------- 启动 ---------- */

(async function init() {
  try {
    const h = await api("/api/health");
    $("#head-status").innerHTML = `<span class="dot"></span>服务正常 · ${escapeHtml(h.library)}`;
  } catch {
    $("#head-status").textContent = "服务连接失败";
  }
  loadSources();
})();