// Practice page. Thin client: edit, run locally for speed, ask the server for everything that matters.
import { api, telemetry, mountEditor, el } from "/static/js/common.js";

const PAGE = JSON.parse(document.getElementById("page-data").textContent);
const tele = telemetry("/api/events", { problem_id: PAGE.problem_id });
const $ = (id) => document.getElementById(id);
const status = $("runner-status");
const dot = $("runner-dot");
const icon = (name, cls = "ic") => {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", cls); svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", "/static/icons.svg#i-" + name);
  svg.append(use);
  return svg;
};
const resultsBox = $("results");
const helpToggle = $("help-toggle");
const panel = $("help-panel");

// ---------------------------------------------------------------- activity / idle salience cue
let lastActivity = Date.now();
let cued = false;
function activity() {
  lastActivity = Date.now();
  if (cued) {
    cued = false;
    helpToggle.classList.remove("cue");
    tele.log("idle_end", { idle_ms: Date.now() - cueAt });
  }
}
let cueAt = 0;
setInterval(() => {
  if (!cued && panel.hidden && Date.now() - lastActivity >= PAGE.idle_seconds * 1000) {
    cued = true; cueAt = Date.now();
    helpToggle.classList.add("cue");          // weight and border only: no text, no motion loop, no popup
    tele.log("idle_start", {});
    tele.log("salience_cue", { idle_seconds: PAGE.idle_seconds });
  }
}, 1000);

// ---------------------------------------------------------------- editor, edits, paste, autosave
let pendingEdit = { inserted: 0, deleted: 0 }, editTimer = null, everEdited = false, dirty = false;
function onChange({ inserted, deleted }) {
  activity(); dirty = true; everEdited = true;
  pendingEdit.inserted += inserted; pendingEdit.deleted += deleted;
  clearTimeout(editTimer);
  editTimer = setTimeout(() => {   // debounced: a character delta, never keystrokes
    tele.log("edit", { ...pendingEdit, delta: pendingEdit.inserted - pendingEdit.deleted });
    pendingEdit = { inserted: 0, deleted: 0 };
  }, 3000);
}
const editor = await mountEditor($("editor"), $("code-fallback"), { onChange, onKey: activity });

const chatTexts = () => [...document.querySelectorAll(".chat-turn.assistant")].map((n) => n.textContent);
editor.dom.addEventListener("paste", (e) => {
  const text = (e.clipboardData || window.clipboardData)?.getData("text") || "";
  const probe = text.trim().slice(0, 80);
  const fromChat = probe.length >= 20 && chatTexts().some((t) => t.includes(probe));
  tele.log("paste", { size: text.length, editing_preceded: everEdited, from_chat: fromChat });
}, true);

async function autosave(keepalive = false) {
  if (!dirty) return;
  dirty = false;
  try { await api("/api/autosave", { code: editor.getValue() }, { keepalive }); } catch { dirty = true; }
}
setInterval(autosave, 5000);
let blurredAt = null;
addEventListener("blur", () => { blurredAt = Date.now(); tele.log("window_blur", {}); autosave(true); });
addEventListener("focus", () => { tele.log("window_focus", { blur_ms: blurredAt ? Date.now() - blurredAt : 0 }); blurredAt = null; });
addEventListener("pagehide", () => autosave(true));

// ---------------------------------------------------------------- local runner (Pyodide in a worker)
let worker = null, runnerReady = false, runSeq = 0;
const pending = new Map();
const harnessURL = new URL("/static/harness.py", location.href).href;
function startWorker() {
  runnerReady = false;
  dot.classList.remove("ready");
  worker = new Worker("/static/js/pyworker.js");
  worker.onmessage = (e) => {
    const m = e.data;
    if (m.type === "ready") { runnerReady = true; dot.classList.add("ready"); status.textContent = "Ready to run."; tele.log("runner_ready", {}); }
    else if (m.type === "result" || m.type === "fatal") { const cb = pending.get(m.id); if (cb) { pending.delete(m.id); cb(m); } }
  };
  worker.postMessage({ type: "init", indexURL: PAGE.pyodide, harnessURL });
}
// Lazy-load Python after first paint so the page is readable and typable first.
(window.requestIdleCallback || ((f) => setTimeout(f, 300)))(startWorker);

function runLocal(code) {
  return new Promise((resolve) => {
    const id = ++runSeq;
    const timer = setTimeout(() => {
      pending.delete(id);
      worker.terminate();          // kill the loop, not the session
      tele.log("worker_timeout", {});
      startWorker();
      resolve({ type: "timeout" });
    }, 8000);
    pending.set(id, (m) => { clearTimeout(timer); resolve(m); });
    worker.postMessage({ type: "run", id, code, tests: PAGE.tests });
  });
}

$("run").addEventListener("click", async () => {
  activity();
  if (!runnerReady) { status.textContent = "The runner is still warming up. It will be ready in a moment."; return; }
  status.textContent = "Running…";
  tele.log("run", {});
  const m = await runLocal(editor.getValue());
  status.textContent = runnerReady ? "Ready to run." : "The runner is restarting. Your code is safe.";
  if (m.type === "timeout") {
    renderNote("This run was still going after 8 seconds, so it was stopped. A loop that never ends is a common cause.");
    return;
  }
  if (m.type === "fatal") { renderNote("The runner needs a moment. Try again, or submit to check on the server."); return; }
  const passed = m.results.filter((r) => r.passed).length;
  tele.log("test_result", { passed, total: m.results.length });
  renderResults(m.results, { submitted: false });
});

// ---------------------------------------------------------------- results (failure framing)
const show = (v) => (v === null || v === undefined ? "nothing" : v);
function firstOpenMessage(r) {
  const err = r.error || {};
  if (r.kind === "syntax") return `Python can't read line ${err.line ?? "?"} yet. Look at the punctuation and indentation there.`;
  if (r.kind === "timeout") return "This check was still running when time ran out. A loop that never ends is a common cause.";
  if (r.kind === "exception") {
    if (err.line) return `This check stopped at line ${err.line} before it finished.`;
    if (err.type === "NameError") return "This check looks for a name your code hasn't created yet.";
    return "This check stopped before it finished.";
  }
  return `This check expects ${show(r.expected)}; it got ${show(r.got)}.`;
}
function renderNote(text) {
  resultsBox.replaceChildren(el("p", { class: "checks-line", text }));
}
function renderResults(results, { submitted, server } = {}) {
  const passed = results.filter((r) => r.passed).length, total = results.length;
  const bar = el("span", { class: "segbar", "aria-hidden": "true" });
  results.forEach((r) => bar.append(el("span", { class: "seg " + (r.passed ? "pass" : "open") })));
  const line = el("p", { class: "checks-line" }, bar,
    el("span", { text: `${submitted && passed < total ? "Not yet — " : ""}${passed} of ${total} checks passing` }));
  const nodes = [line];
  const list = el("ul", { class: "check-list" });
  results.forEach((r) => {
    const li = el("li", { class: r.passed ? "pass" : "open" });
    li.append(icon(r.passed ? "check-circle" : "circle"),
      el("span", { text: (r.description || r.name) + (r.passed ? "" : " (still open)") }));
    list.append(li);
  });
  nodes.push(list);
  const open = results.find((r) => !r.passed);
  if (open) {
    const detail = el("div", { class: "check-detail" });
    if (open.description) detail.append(el("p", { class: "muted", text: "Check: " + open.description }));
    detail.append(el("p", { class: "expect", text: firstOpenMessage(open) }));
    const raw = [open.error ? (open.error.traceback || `${open.error.type}: ${open.error.message}`) : "",
                 open.stdout ? "Printed output:\n" + open.stdout : ""].filter(Boolean).join("\n\n");
    if (raw) {
      const d = el("details", {}, el("summary", { text: "Show details" }), el("pre", { text: raw }));
      detail.append(d);
    }
    nodes.push(detail);
  } else if (!submitted) {
    nodes.push(el("p", { class: "muted", text: "Every check is passing here. Submit when you're ready." }));
  }
  resultsBox.replaceChildren(...nodes);
  return open;
}

function updateMeter(m) {
  const node = document.getElementById("meter");
  node.setAttribute("aria-label", `Independence: ${m.filled} of 4. ${m.label}`);
  node.querySelectorAll(".rung").forEach((r, i) => {
    // Rungs only ever fill. Never animate a rung emptying (spec §10).
    if (i < m.filled && !r.classList.contains("filled")) { r.classList.add("filled", "just-filled"); }
  });
  node.querySelector(".meter-count").textContent = `${m.filled}/4`;
  node.querySelector(".meter-label").textContent = m.label;
}

function confetti() {
  const box = el("div", { class: "confetti", "aria-hidden": "true" });
  const colours = ["var(--primary)", "var(--good)", "#a9b8f2", "#f2c14e", "#cfe9db"];
  for (let i = 0; i < 18; i++) {
    const bit = el("i");
    bit.style.left = `${5 + Math.random() * 90}%`;
    bit.style.background = colours[i % colours.length];
    bit.style.animationDelay = `${Math.random() * 0.25}s`;
    box.append(bit);
  }
  return box;
}

$("submit").addEventListener("click", async () => {
  activity();
  const btn = $("submit");
  btn.disabled = true; status.textContent = "Checking on the server…";
  try {
    const out = await api("/api/submit", { code: editor.getValue() });
    status.textContent = runnerReady ? "Ready to run." : "The runner is warming up.";
    updateMeter(out.meter);
    if (out.all_passed) {
      const next = el("a", { class: "btn good big", href: "/practice" });
      next.append(el("span", { text: out.gate_open ? "Continue" : "Next problem" }), icon("arrow-right"));
      const check = el("span", { class: "big-check" }); check.append(icon("check", "ic-lg"));
      const words = el("div", {},
        el("h3", { text: `Solved! All ${out.total} checks passing.` }),
        el("p", { text: out.assisted ? "Nicely worked through. Every solve builds the skill." : "You solved this one on your own." }));
      resultsBox.replaceChildren(el("div", { class: "passbox" }, confetti(), check, words, next));
      if (out.gate_open) {
        $("topic-next").textContent = out.next_concept ? `Next up: ${out.next_concept}` : "That was the last topic.";
        setTimeout(() => { $("topic-complete").hidden = false; $("topic-complete").querySelector(".btn").focus(); }, 900);
      }
      next.focus();
      $("run").disabled = true; btn.disabled = true;
      return;
    }
    const open = renderResults(out.results, { submitted: true, server: true });
    if (out.levels) renderLevels(out.levels);
    editor.focusLine(open && open.error && open.error.line);   // keep the code; focus where the check points
  } catch (e) {
    renderNote(e.status === 403 ? "This page is out of date. Reload to continue." : "We couldn't reach the server. Your code is saved here; try again in a moment.");
  } finally {
    if (status.textContent.startsWith("Checking")) status.textContent = runnerReady ? "Ready to run." : "The runner is warming up.";
    if (!resultsBox.querySelector(".passbox")) btn.disabled = false;
  }
});

// ---------------------------------------------------------------- help panel (opened only by choice)
function openPanel() {
  activity();
  panel.hidden = false; helpToggle.setAttribute("aria-expanded", "true");
  tele.log("help_panel_open", {});
  (panel.querySelector(".level-btn, #chat-input, a[data-doc]") || $("help-close")).focus();
}
function closePanel() {
  if (panel.hidden) return;
  panel.hidden = true; helpToggle.setAttribute("aria-expanded", "false");
  tele.log("help_panel_close", {});
  helpToggle.focus();
}
helpToggle.addEventListener("click", () => (panel.hidden ? openPanel() : closePanel()));
$("help-close").addEventListener("click", closePanel);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closePanel(); });

function mdLite(text) {
  const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  return text.split(/\n\s*\n/).map((p) => "<p>" + esc(p.trim()).replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\n/g, "<br>") + "</p>").join("");
}

const channel = panel.dataset.channel;
if (channel === "ladder") {
  let chosen = null, shownAt = 0;
  const confirmBox = $("confirm"), selfexp = $("selfexp"), body = $("hint-body");

  function bindLevels() {
    panel.querySelectorAll(".level-btn").forEach((b) => b.addEventListener("click", () => {
      chosen = Number(b.dataset.level); shownAt = Date.now();
      $("confirm-text").textContent = b.dataset.confirm;
      confirmBox.hidden = false; selfexp.hidden = true;
      tele.log("hint_confirm_shown", { level: chosen });
      $("confirm-yes").focus();
    }));
  }
  window.renderLevels = (levels) => {
    const ul = $("levels");
    ul.replaceChildren(...levels.map((lv) => el("li", {}, (() => {
      const b = el("button", { class: "btn level-btn", type: "button", "data-level": lv.n, "data-confirm": lv.confirm });
      const tile = el("span", { class: "icon-tile sm" }); tile.append(icon(lv.icon));
      b.append(tile, el("span", {}, el("strong", { text: lv.name }), el("span", { class: "gives", text: lv.gives })));
      return b;
    })())));
    bindLevels();
  };
  bindLevels();

  $("confirm-no").addEventListener("click", () => {
    tele.log("hint_confirm_declined", { level: chosen, dwell_ms: Date.now() - shownAt });
    confirmBox.hidden = true; chosen = null;
  });

  async function fetchHint(level, selfExplanation) {
    const out = await api("/api/hint", { level, code: editor.getValue(), dwell_ms: Date.now() - shownAt, self_explanation: selfExplanation });
    body.hidden = false;
    if (level === 4) {
      body.innerHTML = "";
      body.append(el("p", {}, el("strong", { text: "Worked example" })));
      const prob = el("div"); prob.innerHTML = mdLite(out.example_problem); body.append(prob);
      body.append(el("pre", { text: out.example_solution }));
      const ex = el("div"); ex.innerHTML = mdLite(out.explanation); body.append(ex);
    } else {
      body.innerHTML = mdLite(out.text);
    }
    body.focus?.();
  }

  $("confirm-yes").addEventListener("click", async () => {
    confirmBox.hidden = true;
    const level = chosen;
    try {
      if (level === 4) {
        const pre = await api("/api/hint/preview", {});
        $("selfexp-problem").innerHTML = mdLite(pre.example_problem);
        $("selfexp-prompt").textContent = pre.prompt;
        selfexp.hidden = false; $("selfexp-text").value = ""; $("selfexp-submit").disabled = true;
        $("selfexp-text").focus();
      } else {
        await fetchHint(level);
      }
    } catch (e) {
      body.hidden = false; body.textContent = "That couldn't open just now. Try again in a moment.";
    }
  });
  $("selfexp-text").addEventListener("input", (e) => {
    const v = e.target.value.trim();
    $("selfexp-submit").disabled = !(v.length >= 10 && v.includes(" "));   // once a sentence is typed
  });
  $("selfexp-submit").addEventListener("click", async () => {
    selfexp.hidden = true;
    try { await fetchHint(4, $("selfexp-text").value.trim()); }
    catch { body.hidden = false; body.textContent = "That couldn't open just now. Try again in a moment."; }
  });
} else {
  window.renderLevels = () => {};
}

if (channel === "chat") {
  const log = $("chat-log");
  $("chat-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    activity();
    const input = $("chat-input"), msg = input.value.trim();
    if (!msg) return;
    log.append(el("div", { class: "chat-turn user", text: msg }));
    input.value = ""; $("chat-send").disabled = true;
    try {
      const out = await api("/api/chat", { message: msg, code: editor.getValue() });
      log.append(el("div", { class: "chat-turn assistant", text: out.reply }));
    } catch {
      log.append(el("div", { class: "chat-turn assistant", text: "That message didn't go through. Try again in a moment." }));
    } finally { $("chat-send").disabled = false; }
  });
}

if (channel === "docs") {
  panel.querySelectorAll("a[data-doc]").forEach((a) => a.addEventListener("click", () => tele.log("docs_open", { url: a.dataset.doc })));
}

// ---------------------------------------------------------------- session arc and soft end (never a countdown)
const started = Date.parse(PAGE.session_started);
const softKey = "quilt-soft-" + PAGE.session_started;
function tickArc() {
  const elapsed = (Date.now() - started) / 1000;
  const f = Math.min(elapsed / (PAGE.session_minutes * 60), 1);
  const arc = $("session-arc");
  arc.querySelector(".done").setAttribute("stroke-dasharray", `${(f * 62.8).toFixed(1)} 63`);
  arc.setAttribute("aria-label", `${Math.floor(elapsed / 60)} minutes into this session`);
  if (f >= 1 && !sessionStorage.getItem(softKey)) {
    sessionStorage.setItem(softKey, "1");
    tele.log("session_soft_boundary", { elapsed_s: Math.round(elapsed) });
    api("/api/session/summary", null, { method: "GET" }).then((s) => {
      $("session-end-summary").textContent =
        `You solved ${s.solved} problem${s.solved === 1 ? "" : "s"}${s.solved ? `, ${s.unaided} of them unaided` : ""}.`;
      $("sum-solved").textContent = s.solved;
      $("sum-unaided").textContent = s.unaided;
      $("sum-minutes").textContent = Math.round(elapsed / 60);
      $("session-end").hidden = false;
    }).catch(() => {});
  }
}
tickArc(); setInterval(tickArc, 30000);
$("keep-going").addEventListener("click", () => { $("session-end").hidden = true; editor.focus(); });
document.querySelectorAll("#external-use button").forEach((b) => b.addEventListener("click", async () => {
  try { await api("/api/external-use", { use: b.dataset.use }); } catch {}
  document.querySelectorAll("#external-use button").forEach((x) => (x.disabled = true));
  b.setAttribute("aria-pressed", "true");
}));
