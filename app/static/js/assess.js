// Assessment page: plain editor (highlighting only), server-side pass counts, honest proctoring telemetry.
import { api, mountEditor } from "/static/js/common.js";

const PAGE = JSON.parse(document.getElementById("page-data").textContent);
const queue = [];
const log = (type, payload = {}) => queue.push({ type, payload, client_ts: Date.now() });
const flush = (keepalive = false) => {
  if (!queue.length) return;
  const events = queue.splice(0);
  api("/assess/api/telemetry", { events }, { keepalive }).catch(() => queue.unshift(...events));
};
setInterval(flush, 5000);

const sections = [...document.querySelectorAll(".assess-item")];
const editors = {};
let current = null, shownAt = Date.now();
const dirty = new Set();

for (const s of sections) {
  const pos = Number(s.dataset.pos);
  const host = s.querySelector(".ed-host");
  editors[pos] = await mountEditor(host, host.querySelector("textarea"),
    { minimal: true, label: `Code for task ${pos}`, onChange: () => dirty.add(pos) });
  let edited = false;
  editors[pos].dom.addEventListener("input", () => (edited = true));
  editors[pos].dom.addEventListener("paste", (e) => {
    const text = (e.clipboardData || window.clipboardData)?.getData("text") || "";
    log("paste", { size: text.length, editing_preceded: edited, position: pos });
  }, true);
  const stepBtn = () => document.querySelector(`.item-tabs button[data-pos="${pos}"]`);
  editors[pos].dom.addEventListener("input", () => { stepBtn().classList.add("answered"); stepBtn().classList.remove("skipped"); });
  s.querySelector(".idk").addEventListener("click", () => {
    // "I don't know" is a fine answer: logged, code left as it is, move on.
    log("item_skip", { position: pos });
    if (!stepBtn().classList.contains("answered")) stepBtn().classList.add("skipped");
    goNext(pos);
  });
  s.querySelector(".next").addEventListener("click", () => goNext(pos));
  s.querySelector(".run").addEventListener("click", async () => {
    const out = s.querySelector(".count");
    out.textContent = "Checking…";
    try {
      const r = await api("/assess/api/run", { position: pos, code: editors[pos].getValue() });
      out.textContent = `${r.passed} of ${r.total} checks passing`;
      dirty.delete(pos);
    } catch { out.textContent = "Couldn't check just now."; }
  });
}

async function save(pos, keepalive = false) {
  if (pos == null) return;
  const seconds = (Date.now() - shownAt) / 1000;
  shownAt = Date.now();
  try { await api("/assess/api/save", { position: pos, code: editors[pos].getValue(), seconds }, { keepalive }); dirty.delete(pos); }
  catch (e) { if (e.status === 409) location.href = `/assess/${PAGE.kind}`; }
}

function goNext(pos) {
  const next = pos < sections.length ? pos + 1 : null;
  if (next) showItem(next); else document.querySelector("#finish-form button").focus();
}

function showItem(pos) {
  if (current !== null) save(current);
  sections.forEach((s) => (s.hidden = Number(s.dataset.pos) !== pos));
  document.querySelectorAll(".item-tabs button").forEach((b) => b.setAttribute("aria-current", String(Number(b.dataset.pos) === pos)));
  current = pos; shownAt = Date.now();
  log("item_view", { position: pos });
  editors[pos].focus();
}
document.querySelectorAll(".item-tabs button").forEach((b) => b.addEventListener("click", () => showItem(Number(b.dataset.pos))));
showItem(1);
setInterval(() => { for (const p of [...dirty]) save(p); }, 8000);

let blurredAt = null;
addEventListener("blur", () => { blurredAt = Date.now(); log("window_blur", {}); save(current, true); });
addEventListener("focus", () => { log("window_focus", { blur_ms: blurredAt ? Date.now() - blurredAt : 0 }); blurredAt = null; });
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") { if (!blurredAt) blurredAt = Date.now(); log("window_blur", { visibility: "hidden" }); flush(true); }
  else if (blurredAt) { log("window_focus", { blur_ms: Date.now() - blurredAt, visibility: "visible" }); blurredAt = null; }
});
document.addEventListener("fullscreenchange", () => log(document.fullscreenElement ? "fullscreen_enter" : "fullscreen_exit", {}));
addEventListener("pagehide", () => { save(current, true); flush(true); });

document.getElementById("begin-btn").addEventListener("click", async () => {
  try { await document.documentElement.requestFullscreen(); } catch {}
  document.getElementById("begin").hidden = true;
  editors[1].focus();
});

document.getElementById("finish-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  for (const s of sections) await save(Number(s.dataset.pos));
  flush(true);
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  e.target.submit();
});

// Tests are timed by design; show minutes left quietly, and finish on the server deadline.
const skew = Date.now() - Date.parse(PAGE.now);
const deadline = Date.parse(PAGE.deadline) + skew;
function tick() {
  const left = Math.max(0, deadline - Date.now());
  document.getElementById("time-left").textContent = `About ${Math.ceil(left / 60000)} min left`;
  if (left <= 0) document.getElementById("finish-form").requestSubmit();
}
tick(); setInterval(tick, 15000);
