// Shared by the learning loop and assessments: editor, answer collection, local runs (Pyodide),
// and honest telemetry (first keystroke, edits, runs, active vs idle time, paste detection).
import { createEditor } from "/static/vendor/codemirror.js";

export const page = JSON.parse(document.getElementById("page-data").textContent);
export const $ = (s) => document.querySelector(s);

export async function api(path, body) {
  const r = await fetch(path, { method: "POST", headers: { "content-type": "application/json", "x-quilt": "1" },
                                body: JSON.stringify(body), credentials: "same-origin" });
  if (!r.ok) throw Object.assign(new Error("request failed"), { status: r.status, body: await r.json().catch(() => ({})) });
  return r.json();
}

// ---------------------------------------------------------------- telemetry ---
const t0 = performance.now();
export const tele = { first_keystroke_ms: null, edit_count: 0, runs: 0, paste_count: 0, active_ms: 0, idle_ms: 0 };
let lastInput = performance.now(), lastTick = performance.now(), idle = false, queue = [];
const IDLE = (page.idle_stop || 90) * 1000;

export function event(type, payload = {}) {
  queue.push({ type, client_ts: Date.now(), payload });
  if (queue.length >= 20) flush();
}
// Edits are logged as bursts (how many changes, how long the answer is now), never as keystrokes.
let burst = 0, burstTimer = null;
function answerLength() { return editor ? editor.getValue().length : [...document.querySelectorAll("#answer, [data-var]")].reduce((n, el) => n + el.value.length, 0); }
function endBurst() { clearTimeout(burstTimer); if (!burst) return; const edits = burst; burst = 0; event("edit", { edits, length: answerLength() }); }
function edited() { burst += 1; clearTimeout(burstTimer); burstTimer = setTimeout(endBurst, 3000); }
export function flush() {
  endBurst();
  if (!queue.length) return;
  const events = queue; queue = [];
  const body = JSON.stringify({ item_id: page.item.id, events });
  if (!navigator.sendBeacon || document.visibilityState === "visible") {
    fetch("/api/events", { method: "POST", headers: { "content-type": "application/json", "x-quilt": "1" }, body, keepalive: true }).catch(() => {});
  } else {
    fetch("/api/events", { method: "POST", headers: { "content-type": "application/json", "x-quilt": "1" }, body, keepalive: true }).catch(() => {});
  }
}
setInterval(() => {
  const now = performance.now(), dt = now - lastTick; lastTick = now;
  const hidden = document.visibilityState !== "visible";
  const isIdle = hidden || now - lastInput > IDLE;
  if (isIdle) tele.idle_ms += dt; else tele.active_ms += dt;     // hard stop: no time accrues after 90 s without input
  if (isIdle && !idle) { idle = true; event("idle_start", { hidden }); document.dispatchEvent(new CustomEvent("quilt:idle")); }
  if (!isIdle && idle) { idle = false; event("idle_end"); document.dispatchEvent(new CustomEvent("quilt:active")); }
}, 1000);
setInterval(flush, 15000);
addEventListener("pagehide", flush);
document.addEventListener("visibilitychange", () => event(document.visibilityState === "visible" ? "visibility_visible" : "visibility_hidden"));
let typingTimer = null;
function input() {
  lastInput = performance.now();
  if (tele.first_keystroke_ms === null) { tele.first_keystroke_ms = Math.round(performance.now() - t0); event("first_keystroke", { ms: tele.first_keystroke_ms }); }
  document.body.classList.add("typing");            // nothing animates while the learner types
  clearTimeout(typingTimer); typingTimer = setTimeout(() => document.body.classList.remove("typing"), 1200);
}
["keydown", "pointerdown", "wheel"].forEach((e) => addEventListener(e, () => { lastInput = performance.now(); }, { passive: true }));
event("item_view", { type: page.item.type });

// paste detection: in-app (copied from this page) vs external
let lastCopied = "";
document.addEventListener("copy", () => { lastCopied = String(getSelection() || ""); });
function onPaste(e) {
  const text = (e.clipboardData || window.clipboardData)?.getData("text") || "";
  tele.paste_count += 1;
  const source = text && lastCopied && text.trim() === lastCopied.trim() ? "in_app" : "external";
  event("paste", { chars: text.length, source, edits_before: tele.edit_count });
  api("/api/paste", { item_id: page.item.id, chars: text.length, source, text: text.slice(0, 50000) }).catch(() => {});
}

// ------------------------------------------------------------------- editor ---
export let editor = null;
const host = $("#editor");
if (host) {
  editor = createEditor(host, { doc: page.draft || page.item.starter || "", label: "Your Python code",
    onChange: () => { tele.edit_count += 1; edited(); input(); scheduleSave(); } });
  host.addEventListener("paste", onPaste, true);
}
document.querySelectorAll("textarea, input[type=text], input[type=number]").forEach((el) => {
  el.addEventListener("input", () => { tele.edit_count += 1; if (el.matches("#answer, [data-var], #line")) edited(); input(); });
  el.addEventListener("paste", onPaste);
});
let saveTimer = null;
function scheduleSave() {
  if (!page.autosave) return;
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => api("/api/autosave", { item_id: page.item.id, code: editor.getValue() }).catch(() => {}), 1500);
}

export function collect() {
  const it = page.item, val = (s) => ($(s) ? $(s).value : "");
  switch (it.type) {
    case "write_code": case "fix_defect": return { code: editor.getValue() };
    case "predict_output": case "explain_plain": return { text: val("#answer") };
    case "trace_state": {
      const cells = {}; document.querySelectorAll("[data-var]").forEach((i) => { cells[i.dataset.var] = i.value; }); return { cells };
    }
    case "find_defect": return { line: parseInt(val("#line"), 10) || 0, text: val("#answer") };
    case "choose_shape": case "review_generated": {
      const c = document.querySelector("input[name=choice]:checked"); return { choice: c ? parseInt(c.value, 10) : -1, text: val("#answer") };
    }
    case "write_spec": return { spec: val("#answer") };
  }
  return {};
}

export function snapshot() {
  return { ...tele, active_ms: Math.round(tele.active_ms), idle_ms: Math.round(tele.idle_ms) };
}

// ------------------------------------------------------------ local run ---
let worker = null, ready = null, seq = 0;
function boot() {
  if (ready) return ready;
  worker = new Worker("/static/js/pyworker.js");
  ready = new Promise((resolve, reject) => {
    const onMsg = (e) => { if (e.data.type === "ready") { worker.removeEventListener("message", onMsg); resolve(); }
                           if (e.data.type === "fatal") reject(new Error(e.data.message)); };
    worker.addEventListener("message", onMsg);
    worker.postMessage({ type: "init", indexURL: page.pyodide, harnessURL: "/static/py/harness.py" });
    setTimeout(() => reject(new Error("Python took too long to start")), 25000);   // never leave Run spinning
  });
  ready.catch(() => { if (worker) worker.terminate(); worker = null; ready = null; event("worker_timeout", { stage: "boot" }); });
  return ready;
}
export async function runLocal(timeoutMs = 8000) {
  endBurst(); tele.runs += 1; event("run");
  const results = await runInWorker(timeoutMs);
  const err = results.find((r) => r.error);
  event("run_result", { run: tele.runs, passed: results.filter((r) => r.passed).length, total: results.length, error: err ? err.error.type : null });
  return results;
}
async function runInWorker(timeoutMs) {
  await boot();
  const id = ++seq;
  return new Promise((resolve) => {
    const timer = setTimeout(() => { worker.terminate(); worker = null; ready = null; event("worker_timeout");
      resolve([{ passed: false, description: "Your code was still running after 8 seconds (an endless loop?).", got: null }]); }, timeoutMs);
    const onMsg = (e) => { if (e.data.id !== id) return; clearTimeout(timer); worker.removeEventListener("message", onMsg);
      resolve(e.data.results || [{ passed: false, description: e.data.message }]); };
    worker.addEventListener("message", onMsg);
    worker.postMessage({ type: "run", id, code: editor.getValue(), tests: page.item.tests || [] });
  });
}
const whenIdle = window.requestIdleCallback || ((f) => setTimeout(f, 800));
if (host) whenIdle(() => boot().catch(() => {}));
else if (page.pyodide && !(navigator.connection && navigator.connection.saveData)) {
  // no code to run here: quietly fetch Python now, so the next coding question can run straight away
  whenIdle(() => ["pyodide.asm.js", "pyodide.asm.wasm", "python_stdlib.zip"].forEach((f) => {
    const l = document.createElement("link"); l.rel = "prefetch"; l.as = f.endsWith(".js") ? "script" : "fetch"; if (l.as === "fetch") l.crossOrigin = "anonymous";
    l.href = page.pyodide + f; document.head.appendChild(l);
  }));
}

export function testsList(results) {
  const ul = document.createElement("ul"); ul.className = "tests";
  (results || []).forEach((r) => { const li = document.createElement("li"); li.className = r.passed ? "pass" : "fail";
    li.textContent = (r.description || r.name || "") + (r.passed ? "" : (r.got != null ? ` (got ${r.got})` : "") + (r.error ? ` (${r.error.type}: ${r.error.message})` : ""));
    ul.appendChild(li); });
  return ul;
}

export function highlightLine(n) {
  document.querySelectorAll("#code-view .ln").forEach((el, i) => el.classList.toggle("hl", i + 1 === n));
}
