// The learning loop: one question, a single primary action, help one tap away and never pushed.
// The assistant can never write into the editor: nothing in this file replaces or inserts editor content.
import { $, api, collect, event, flush, highlightLine, page, runLocal, snapshot, testsList } from "/static/js/item.js";

page.autosave = true;
const panel = $("#panel"), stream = $("#stream"), petLabel = $("#pet-state-label"), laneStage = $("#lane-stage");
const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
const petName = page.pet_name || "Your companion";
const quiet = page.context === "gate" || page.context === "comprehension";   // checkpoints: the companion is still and silent
let currentQuestion = null, busy = false, submitted = false;
const started = performance.now();
const ICON_OK = '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/></svg>';
const ICON_NO = '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16h.01"/></svg>';

// ------------------------------------------------------------ companion ---
// The 3D companion lives in its own lane at the bottom of the screen; the page reserves that space, so it never covers
// the question or the editor. Drag it along the lane, tap it for help, or hide it. It never types into the editor and
// shares the answer only in words, at the third step. Its expression follows the learner's performance:
//   correct -> happy · 3 in a row -> celebrate · topic mastered -> love · module complete -> celebrate · review done -> eat
//   wrong -> think · 2 misses in a row -> sad · 3+ -> cry (with an offer of steps) · Python failed to start -> sick
//   reviews due on arrival -> hungry · away a week+ -> sick · typing -> study · idle 3 min / long session -> sleep
const STATE_EXPR = { idle: "happy", pleased: "happy", proud: "love", concerned: "think", thinking: "study", resting: "sleep" };
const vit = page.vitals || {};
// Size the pet so its ears stay inside the lane: the frame is the lane plus 72px of headroom (for hops and hearts only),
// and a pet stands about 3.1 scene units tall (ears included) above the bottom edge, so fit = 3.1 x frame / lane.
const laneH = laneStage.getBoundingClientRect().height || 188;
const laneFit = Math.round(3.1 * (laneH + 72) / laneH * 100) / 100;
const comp = window.QuiltCompanion.create(laneStage, {
  species: page.pet_species || laneStage.dataset.species, name: petName, bubble: "side", wander: !quiet, fit: laneFit, passthrough: true, ground: "grass",
  frozen: quiet, xFraction: parseFloat(localStorage.getItem("quilt-pet-x") || "0.06"),
  label: panel ? `${petName}. Press Enter for a nudge; arrow keys walk.` : `${petName}, cheering you on.`,
  onTap: () => { if (panel) { panel.classList.contains("open") ? closePanel() : openPanel(); } else if (!quiet) comp.setExpression("wave"); },
  onMove: (f) => localStorage.setItem("quilt-pet-x", f.toFixed(3)),
  onState: (s, label) => { if (petLabel) petLabel.textContent = `${petName}: ${label}`; },
});
if (vit.memory != null) comp.vitals({ memory: vit.memory, energy: vit.energy, tummy: vit.tummy });

// performance this session (kept across questions in this tab)
const perf = JSON.parse(sessionStorage.getItem("quilt-perf") || '{"streak":0,"misses":0}');
if (!perf.since) perf.since = Date.now();
const savePerf = () => sessionStorage.setItem("quilt-perf", JSON.stringify(perf));
savePerf();
function reactTo(r, topicDone) {
  if (r.correct) {
    perf.streak += 1; perf.misses = 0; savePerf();
    if (r.module_complete) return "celebrate";
    if (topicDone || r.pet.state === "proud") return "love";
    if (page.context === "warmup") return "eat";               // a review "feeds" the companion
    if (perf.streak >= 3 && perf.streak % 3 === 0) return "celebrate";
    return "happy";
  }
  perf.streak = 0; perf.misses += 1; savePerf();
  return perf.misses >= 3 ? "cry" : perf.misses === 2 ? "sad" : "think";
}
function setPet(state, line, exprOverride) {
  const e = exprOverride || STATE_EXPR[state] || "happy";
  if (line) comp.say(line, { expr: e, ms: 6000 }); else comp.setExpression(e);
}
function say(text, opts = {}) { comp.say(text, opts); }
if (!quiet) {
  if (page.context === "warmup") comp.say("A quick review first. Revisiting earlier topics keeps them fresh.", { expr: "hungry", ms: 5000 });
  else if (vit.mood === "sick") comp.say(`It's been ${vit.days_away} days. A short review will bring it all back.`, { expr: "sick", ms: 6000 });
  else if (vit.mood === "hungry") comp.say("Some earlier topics are due for review. They'll come up as warm-ups.", { expr: "hungry", ms: 5000 });
  else comp.setExpression("wave");
}
// reading along while the learner types (and not wandering off meanwhile); asleep after a long quiet spell
let typingHold = 0, typingTimer = 0;
addEventListener("keydown", () => {
  if (quiet) return;
  comp.hold(true); clearTimeout(typingTimer); typingTimer = setTimeout(() => comp.hold(false), 4000);
  const now = Date.now();
  if (now - typingHold > 15000 && comp.el.dataset.state === "idle") { typingHold = now; comp.setExpression("study"); }
}, { passive: true });
document.addEventListener("quilt:idle", () => comp.setRest("sleep"));
document.addEventListener("quilt:active", () => comp.setRest("happy"));

// hide / restore (remembered on this device)
const hideBtn = $("#pet-hide"), restoreBtn = $("#pet-restore"), laneEl = $("#pet-lane");
function setHidden(h) {
  document.body.classList.toggle("pet-hidden", h); laneEl.hidden = h; restoreBtn.hidden = !h;
  localStorage.setItem("quilt-pet-hidden", h ? "1" : ""); event(h ? "pet_hidden" : "pet_shown");
}
hideBtn.addEventListener("click", () => { setHidden(true); comp.pause(); restoreBtn.focus(); });
restoreBtn.addEventListener("click", () => { setHidden(false); comp.resume(); comp.setExpression("wave"); hideBtn.focus(); });
if (localStorage.getItem("quilt-pet-hidden")) { document.body.classList.add("pet-hidden"); laneEl.hidden = true; restoreBtn.hidden = false; }

// a gentle offer of help after a quiet minute on a question (never the help itself until asked); asleep after three
let lastInputAt = performance.now();
["keydown", "pointerdown"].forEach((e) => addEventListener(e, () => { lastInputAt = performance.now(); comp.setRest("happy"); }, { passive: true }));
let breakOffered = false, nudgeAt = null;   // when help was last offered on this question
setInterval(() => {
  const quietFor = performance.now() - lastInputAt;
  if (quietFor > 180000) { comp.setRest("sleep"); return; }
  // a break reminder after 50 minutes of continuous work (once per session)
  if (!breakOffered && !quiet && Date.now() - perf.since > 50 * 60000) {
    breakOffered = true;
    comp.say("You've been at it for 50 minutes. A five-minute break helps it stick.", { expr: "sleep", ms: 15000,
      actions: [["Keep going", () => { comp.hush(); comp.setRest("happy"); }, "secondary"]] });
    perf.since = Date.now() + 10 * 60000; savePerf();
  }
  if (submitted || !page.assist || quiet || (panel && panel.classList.contains("open"))) return;
  if (quietFor > 45000) { event("nudge_shown", { quiet_ms: Math.round(quietFor) }); lastInputAt = nudgeAt = performance.now();
    say("Want a hand? I can point you in the right direction.", { expr: "think", actions: [["Nudge me", () => openPanel(), "secondary"], ["I'm fine", () => { event("nudge_dismissed", { since_nudge_ms: Math.round(performance.now() - nudgeAt) }); comp.hush(); }]], ms: 12000 }); }
}, 5000);

function msg(text, cls = "") {
  if (!stream || !text) return;
  const d = document.createElement("div"); d.className = "msg " + cls; d.textContent = text; stream.appendChild(d);
  stream.scrollTop = stream.scrollHeight;
}
function showHelp(h) {
  if (!h) return;
  if (h.lead) msg(h.lead, "lead");
  if (h.text) msg(h.text);
  if (h.question) { currentQuestion = h.question; msg(h.question.ask, "q"); $("#q-row").hidden = false; }
  else { currentQuestion = null; if ($("#q-row")) $("#q-row").hidden = true; }
  if (h.kind === "direction") {
    const m = /line (\d+)/i.exec(h.text || ""); if (m) highlightLine(parseInt(m[1], 10));   // point at a line, never edit it
  }
}

// ---------------------------------------------------------------- panel ---
function openPanel() {
  if (!panel) return;
  panel.classList.add("open"); panel.setAttribute("aria-hidden", "false"); document.body.classList.add("panel-open");
  $("#pet-btn").setAttribute("aria-expanded", "true"); event("panel_open", { since_nudge_ms: nudgeAt === null ? null : Math.round(performance.now() - nudgeAt) });
  if (!stream.childElementCount) requestHelp();
  comp.hush(); setTimeout(() => { const f = $("#panel-close"); if (f) f.focus({ preventScroll: true }); }, 220);
}
function closePanel() {
  panel.classList.remove("open"); panel.setAttribute("aria-hidden", "true"); document.body.classList.remove("panel-open");
  $("#pet-btn").setAttribute("aria-expanded", "false"); event("panel_close"); $("#pet-btn").focus();
}
async function requestHelp() {
  setPet("thinking", "");
  try { showHelp(await api("/api/assist", { item_id: page.item.id })); setPet("idle"); }
  catch (e) { msg("Help isn't available right now."); setPet("idle"); }
}
if (panel) {
  $("#pet-btn").addEventListener("click", () => panel.classList.contains("open") ? closePanel() : openPanel());
  $("#panel-close").addEventListener("click", closePanel);
  $("#more").addEventListener("click", requestHelp);
  addEventListener("keydown", (e) => { if (e.key === "Escape" && panel.classList.contains("open")) closePanel(); });
  $("#q-send").addEventListener("click", async () => {
    const a = $("#q-input").value.trim(); if (!a || !currentQuestion) return;
    msg(a, "me"); $("#q-input").value = "";
    const r = await api("/api/question", { item_id: page.item.id, index: currentQuestion.index, answer: a });
    msg(r.text); if (r.correct) { $("#q-row").hidden = true; setPet("pleased", ""); }
  });
  $("#q-input").addEventListener("keydown", (e) => { if (e.key === "Enter") $("#q-send").click(); });
  const send = $("#chat-send");
  if (send) {
    let busy = false;
    const ask = async (m) => {
      if (!m || busy) return;
      busy = true; msg(m, "me"); $("#chat-input").value = ""; setPet("thinking", "");
      // A typing indicator only appears if the reply is not instant (prepared nudges come back straight away).
      let typing = null;
      const timer = setTimeout(() => { typing = document.createElement("div"); typing.className = "msg typing";
        typing.setAttribute("aria-label", "Thinking"); typing.innerHTML = "<i></i><i></i><i></i>"; $("#stream").append(typing);
        typing.scrollIntoView({ block: "nearest" }); }, 250);
      try { const r = await api("/api/chat", { item_id: page.item.id, message: m, code: collect().code || "" });
        clearTimeout(timer); typing?.remove(); showHelp({ text: r.text, question: r.question }); }
      catch { clearTimeout(timer); typing?.remove(); msg("Help isn't available right now."); }
      setPet("idle"); busy = false;
    };
    send.addEventListener("click", () => ask($("#chat-input").value.trim()));
    $("#chat-input").addEventListener("keydown", (e) => { if (e.key === "Enter") send.click(); });
  }
}

// --------------------------------------------------------------- effects ---
// Correct: a green check, a short highlight and the coins earned. One stitched-patch moment when a module is complete.
function updateBalance(n) {
  const bal = $("#balance"); if (!bal || n === undefined) return;
  bal.textContent = n; bal.classList.remove("tick"); void bal.offsetWidth; bal.classList.add("tick");
}
function milestone(title, sub) {
  const m = document.createElement("div"); m.className = "milestone";
  m.innerHTML = '<svg class="patch" viewBox="0 0 40 40" aria-hidden="true"><rect x="3" y="3" width="34" height="34" rx="6"/><path d="m12 20 6 6 10-12"/></svg><div><strong></strong><span></span></div>';
  m.querySelector("strong").textContent = title; m.querySelector("span").textContent = sub || ""; return m;
}

// --------------------------------------------------------------- actions ---
const result = $("#result");
function feedback(ok, text, extra, coins) {
  result.innerHTML = "";
  const d = document.createElement("div"); d.className = "feedback " + (ok ? "ok" : "no");
  const head = document.createElement("div"); head.className = "head";
  head.innerHTML = (ok ? ICON_OK : ICON_NO) + `<span>${ok ? "Correct" : "Not yet"}</span>`;
  if (ok && coins) { const e = document.createElement("span"); e.className = "earned"; e.textContent = `+${coins} coins`; head.appendChild(e); }
  d.appendChild(head);
  if (!ok && text) { const b = document.createElement("div"); b.className = "body"; b.textContent = text; d.appendChild(b); }
  if (extra) d.appendChild(extra);
  result.appendChild(d); d.setAttribute("tabindex", "-1"); d.focus({ preventScroll: false });
  if (ok && window.quiltBurst) window.quiltBurst(d, 28, 22);
}

const runBtn = $("#run");
if (runBtn) runBtn.addEventListener("click", async () => {
  runBtn.disabled = true; const runLabel = runBtn.innerHTML; runBtn.textContent = "Running…"; if (!quiet) comp.setExpression("think");
  try {
    const res = await runLocal();
    const out = res.map((r) => r.stdout || "").filter(Boolean).join("\n");
    $("#output").hidden = !out; $("#output-pre").textContent = out;
    const passed = res.filter((r) => r.passed).length;
    result.innerHTML = ""; const d = document.createElement("div"); d.className = "feedback";
    d.textContent = `${passed} of ${res.length} checks pass in your browser. Select Check to have it marked.`; d.appendChild(testsList(res)); result.appendChild(d);
    if (!quiet && passed === res.length) comp.setExpression("happy");
  } catch { result.textContent = "Python couldn't start in this browser. You can still Check."; if (!quiet) comp.setExpression("sick"); }
  runBtn.disabled = false; runBtn.innerHTML = runLabel;
});

$("#submit").addEventListener("click", async () => {
  if (busy) return; busy = true; $("#submit").disabled = true; flush();
  try {
    const r = await api("/api/submit", { item_id: page.item.id, answer: collect(), telemetry: snapshot() });
    if (r.unavailable) {
      result.innerHTML = ""; const d = document.createElement("div"); d.className = "feedback"; d.textContent = r.feedback; result.appendChild(d);
      $("#submit").hidden = true; $("#next").hidden = false; $("#next").focus(); busy = false; return;
    }
    const extra = document.createElement("div");
    if (r.verdict && r.verdict.tests) extra.appendChild(testsList(r.verdict.tests));
    if (r.stderr) { const p = document.createElement("pre"); p.textContent = r.stderr.split("\n").slice(-6).join("\n"); extra.appendChild(p); }
    const topicDone = r.events && r.events.includes("topic_advanced");
    if (r.module_complete) extra.appendChild(milestone("Module complete", r.module_complete));
    else if (topicDone) extra.appendChild(milestone("Topic mastered", "Another patch stitched into your quilt."));
    feedback(r.correct, r.feedback, extra, r.coins);
    submitted = true;
    updateBalance(r.balance);
    if (["practice", "warmup", "interleave"].includes(page.context)) bumpGoal();
    if (r.pet && !quiet) {
      const expr = reactTo(r, topicDone);
      if (r.correct) {
        const line = expr === "celebrate" && !r.module_complete ? "You're on a roll. Nicely done." : expr === "eat" ? "Reviewed and remembered. That one will stick." : (r.pet.line || "Well done.");
        say(line, { expr, ms: 5000 });
      } else if (r.help && (r.help.text || r.help.question)) {
        comp.setExpression(expr);
        const short = (r.help.text || "").length < 220 && !(r.help.text || "").includes("\n");
        setTimeout(() => {
          if (short && r.help.text) say(`Not quite. Here's a nudge: ${r.help.text}`, { actions: r.help.question ? [["Answer my question", () => openPanel(), "secondary"]] : [] });
          else say(r.help.step >= 3 ? "This is a tricky one. I've written the answer out in words, so you can finish it." : "Not quite. I've explained what it's asking and where to start.", { actions: [["Show me", () => openPanel(), "secondary"]] });
          showHelp(r.help);
        }, 500);
      } else if (expr === "cry") {
        say("This one's tough. Let's slow down: one small step at a time.", { expr, ms: 9000, actions: page.assist && panel ? [["Show me the steps", () => openPanel(), "secondary"]] : [] });
      } else { say(r.pet.line || "Not quite yet. Have another look.", { expr, ms: 7000 }); }
    } else if (r.pet === undefined && !quiet) { reactTo(r, topicDone); }
    if (r.next === "next") { $("#submit").hidden = true; $("#move-on").hidden = true; $("#next").hidden = false; $("#next").focus(); const s = $("#skip"); if (s) s.hidden = true; if (runBtn) runBtn.hidden = true; }
    else { $("#move-on").hidden = page.context === "gate" || page.context === "comprehension"; }
    askEffort();
  } catch (e) {
    if (e.status === 409) location.reload(); else { feedback(false, "That didn't send. Check your connection and try again."); if (!quiet) comp.setExpression("sick"); }
  }
  busy = false; $("#submit").disabled = false;
});
$("#next").addEventListener("click", () => location.reload());
$("#retry").addEventListener("click", () => { result.innerHTML = ""; });
$("#move-on").addEventListener("click", async () => { await api("/api/move-on", { item_id: page.item.id }); location.reload(); });
const skip = $("#skip");
if (skip) skip.addEventListener("click", async () => {
  if (!confirm(`Skip this question for ${page.skip_cost} coins?`)) return;
  try { await api("/api/skip", { item_id: page.item.id, seconds: (performance.now() - started) / 1000 }); location.reload(); }
  catch (e) { feedback(false, `You need ${page.skip_cost} coins to skip.`); comp.setExpression("hungry"); }
});

let effortAsked = false;
function askEffort() {
  if (effortAsked || !page.ask_checkin) return; effortAsked = true;   // two one-tap questions, once a session
  const wrap = document.createElement("div"); wrap.className = "effort";
  wrap.innerHTML = '<span id="cl-label">How much mental effort did that take? (1 = very, very low, 9 = very, very high)</span> ';
  for (let v = 1; v <= 9; v++) { const b = document.createElement("button"); b.className = "btn secondary sm"; b.textContent = v; b.setAttribute("aria-describedby", "cl-label");
    b.onclick = () => { event("cognitive_load", { value: v }); flush(); wrap.textContent = "Thanks."; }; wrap.appendChild(b); }
  result.appendChild(wrap);
  askExternalAi();
}
function askExternalAi() {   // once a session
  const wrap = document.createElement("div"); wrap.className = "effort words";
  wrap.innerHTML = '<span id="ext-label">Did you use another AI tool on any of today\'s questions?</span> ';
  ["No", "A little", "A lot"].forEach((label, v) => { const b = document.createElement("button"); b.className = "btn secondary sm"; b.textContent = label; b.setAttribute("aria-describedby", "ext-label");
    b.onclick = () => { event("external_ai", { value: v }); flush(); wrap.textContent = "Thanks."; }; wrap.appendChild(b); });
  result.appendChild(wrap);
}

// today's goal ring: fills as practice answers come in; a single quiet acknowledgement when it closes
function bumpGoal() {
  const g = $("#goal"); if (!g) return;
  const done = +g.dataset.done + 1, goal = +g.dataset.goal; g.dataset.done = done;
  g.querySelector(".goal-ring").style.setProperty("--p", Math.min(100, Math.round(done * 100 / goal)));
  g.querySelector(".goal-txt b").textContent = done;
  g.setAttribute("aria-label", `${done} of ${goal} questions today`);
  if (done === goal) { g.classList.add("goal-met"); if (!quiet) setTimeout(() => say(`That's ${goal} today. Daily goal reached.`, { expr: "love", ms: 5000 }), 5200); }
}

// keyboard: Ctrl/Cmd+Enter checks (or moves on), Ctrl/Cmd+Shift+Enter runs. Captured before the editor sees it.
addEventListener("keydown", (e) => {
  if (!(e.metaKey || e.ctrlKey) || e.key !== "Enter") return;
  const visible = (el) => el && !el.hidden && !el.disabled;
  const target = e.shiftKey ? runBtn : (visible($("#next")) ? $("#next") : $("#submit"));
  if (!visible(target)) return;
  e.preventDefault(); e.stopPropagation(); target.click();
}, true);
