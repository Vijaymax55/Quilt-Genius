// The learning loop: one question, a single primary action, help one tap away and never pushed.
// The assistant can never write into the editor: nothing in this file replaces or inserts editor content.
import { $, api, collect, event, flush, highlightLine, page, runLocal, snapshot, testsList } from "/static/js/item.js";

page.autosave = true;
const pet = $("#pet"), bubble = $("#bubble"), panel = $("#panel"), stream = $("#stream"), petLabel = $("#pet-state-label");
const walker = $("#walker"), lane = $("#pet-lane"), fx = $("#fx");
const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
const petName = page.pet_name || "Your companion";
let currentQuestion = null, busy = false, submitted = false;
const started = performance.now();

// ------------------------------------------------------------ companion ---
// The companion walks along its own lane at the bottom of the screen (content is padded so it never sits on top of it),
// sits still while you type, and comes over to help. It never types into the editor and never gives the exact answer.
let bubbleTimer = null;
function say(text, { actions = [], ms = 0 } = {}) {
  clearTimeout(bubbleTimer);
  if (!text) { bubble.hidden = true; return; }
  bubble.innerHTML = ""; const p = document.createElement("p"); p.textContent = text; bubble.appendChild(p);
  if (actions.length) { const row = document.createElement("div"); row.className = "bb-actions";
    actions.forEach(([label, fn, cls]) => { const b = document.createElement("button"); b.type = "button"; b.className = "btn " + (cls || "quiet"); b.textContent = label;
      b.addEventListener("click", (e) => { e.stopPropagation(); fn(); }); row.appendChild(b); }); bubble.appendChild(row); }
  bubble.hidden = false; placeBubble();
  if (ms) bubbleTimer = setTimeout(() => { bubble.hidden = true; }, ms);
}
function setPet(state, line) {
  if (document.body.classList.contains("typing") && state !== "idle") state = "idle";
  pet.dataset.state = "idle"; void pet.offsetWidth; pet.dataset.state = state;
  if (petLabel) petLabel.textContent = `${petName} is ${state}`;
  if (line !== undefined) say(line, { ms: line ? 6000 : 0 });
}
document.addEventListener("quilt:idle", () => { if (pet.dataset.state === "idle") pet.dataset.state = "resting"; });
document.addEventListener("quilt:active", () => { if (pet.dataset.state === "resting") setPet("idle"); });

const W = { x: 24, target: 24, dir: 1, wait: 1.5, last: 0, hold: 0 };
function laneWidth() { return lane.clientWidth - walker.offsetWidth - 16; }
function placeBubble() { const right = W.x > lane.clientWidth / 2; bubble.classList.toggle("left", right); }
function walkTo(x, holdSec = 6) { W.target = Math.max(16, Math.min(laneWidth(), x)); W.hold = holdSec; W.wait = 0; }
function tick(t) {
  const dt = Math.min(0.05, (t - (W.last || t)) / 1000); W.last = t;
  const still = document.body.classList.contains("typing") || document.hidden || pet.dataset.state === "resting";
  walker.classList.toggle("walking", false);
  if (!still) {
    const d = W.target - W.x;
    if (Math.abs(d) > 2) { W.dir = Math.sign(d); W.x += W.dir * Math.min(Math.abs(d), 70 * dt); walker.classList.add("walking"); }
    else if (W.hold > 0) W.hold -= dt;
    else if ((W.wait -= dt) <= 0 && bubble.hidden) { W.target = 16 + Math.random() * laneWidth(); W.wait = 2.5 + Math.random() * 4; }
  }
  walker.style.transform = `translateX(${W.x}px)`; walker.classList.toggle("face-left", W.dir < 0);
  if (!bubble.hidden) placeBubble();
  requestAnimationFrame(tick);
}
if (walker && !reduce) requestAnimationFrame(tick); else if (walker) walker.style.transform = "translateX(24px)";
addEventListener("resize", () => { W.target = Math.min(W.target, laneWidth()); W.x = Math.min(W.x, laneWidth()); });

// a gentle offer of help after a quiet minute on a question (never the help itself until asked)
let lastInputAt = performance.now();
["keydown", "pointerdown"].forEach((e) => addEventListener(e, () => { lastInputAt = performance.now(); }, { passive: true }));
setInterval(() => {
  if (submitted || !page.assist || !bubble.hidden || (panel && panel.classList.contains("open"))) return;
  if (performance.now() - lastInputAt > 45000) { lastInputAt = performance.now();
    walkTo(lane.clientWidth * 0.45); setPet("thinking"); say(`Stuck? I can give you a nudge, ${"not the answer"}.`, { actions: [["Nudge me", () => openPanel(), "secondary"], ["I'm fine", () => say("")]], ms: 12000 }); }
}, 5000);

function msg(text, cls = "") {
  if (!stream || !text) return;
  const d = document.createElement("div"); d.className = "msg " + cls; d.textContent = text; stream.appendChild(d);
  stream.scrollTop = stream.scrollHeight;
}
function showHelp(h) {
  if (!h) return;
  if (h.text) msg(h.text);
  if (h.question) { currentQuestion = h.question; msg(h.question.ask, "q"); $("#q-row").hidden = false; }
  if (h.kind === "hint_locational" || h.kind === "hint_specific") {
    const m = /line (\d+)/i.exec(h.text || ""); if (m) highlightLine(parseInt(m[1], 10));   // point at a line, never edit it
  }
}

// ---------------------------------------------------------------- panel ---
function openPanel() {
  if (!panel) return;
  panel.classList.add("open"); panel.setAttribute("aria-hidden", "false"); document.body.classList.add("panel-open");
  $("#pet-btn").setAttribute("aria-expanded", "true"); event("panel_open");
  if (!stream.childElementCount) requestHelp();
  say("");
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
    send.addEventListener("click", async () => {
      const m = $("#chat-input").value.trim(); if (!m) return;
      msg(m, "me"); $("#chat-input").value = ""; setPet("thinking", "");
      try { const r = await api("/api/chat", { item_id: page.item.id, message: m, code: collect().code || "" }); msg(r.text); }
      catch { msg("Help isn't available right now."); }
      setPet("idle");
    });
    $("#chat-input").addEventListener("keydown", (e) => { if (e.key === "Enter") send.click(); });
  }
} else {
  bubble.textContent = ""; // assessment-style items: the pet is neutral and silent
}

// --------------------------------------------------------------- effects ---
function sparkles(el) {
  if (reduce || !fx) return;
  const r = el.getBoundingClientRect(), cx = r.left + Math.min(120, r.width / 2), cy = r.top + 24;
  for (let i = 0; i < 26; i++) {
    const s = document.createElement("span"); s.className = "spark" + (i % 3 ? "" : " star");
    const a = Math.random() * Math.PI * 2, d = 60 + Math.random() * 110;
    s.style.left = cx + "px"; s.style.top = cy + "px";
    s.style.setProperty("--dx", Math.cos(a) * d + "px"); s.style.setProperty("--dy", Math.sin(a) * d - 30 + "px");
    s.style.animationDelay = Math.random() * 120 + "ms"; fx.appendChild(s); setTimeout(() => s.remove(), 1400);
  }
}
function flyCoins(fromEl, coins, newBalance) {
  const bal = $("#balance"); if (!bal) return;
  const done = () => { bal.textContent = newBalance; bal.classList.remove("bump"); void bal.offsetWidth; bal.classList.add("bump"); };
  if (reduce || !fx || !coins) return done();
  const a = fromEl.getBoundingClientRect(), b = bal.getBoundingClientRect(), n = Math.min(8, Math.max(3, Math.round(coins / 2)));
  for (let i = 0; i < n; i++) {
    const c = document.createElement("span"); c.className = "fly-coin"; c.style.left = a.left + 40 + i * 10 + "px"; c.style.top = a.top + 20 + "px"; fx.appendChild(c);
    const dx = b.left - (a.left + 40 + i * 10), dy = b.top - (a.top + 20);
    c.animate([{ transform: "translate(0,0) scale(1)", opacity: 1 }, { transform: `translate(${dx * 0.5}px, ${dy * 0.5 - 60}px) scale(1.2)`, opacity: 1 },
               { transform: `translate(${dx}px, ${dy}px) scale(.6)`, opacity: .2 }], { duration: 750 + i * 70, easing: "cubic-bezier(.5,0,.6,1)" })
      .onfinish = () => { c.remove(); if (i === n - 1) done(); };
  }
}
const CHEERS = ["Congratulations!", "Nailed it!", "Brilliant!", "You got it!", "Awesome work!"];
function celebrate(r, anchor) {
  const banner = document.createElement("div"); banner.className = "congrats";
  banner.innerHTML = `<span class="cg-title"></span>${r.coins ? `<span class="cg-coins">+${r.coins} coins</span>` : ""}`;
  banner.querySelector(".cg-title").textContent = r.module_complete ? "Module complete!" : CHEERS[Math.floor(Math.random() * CHEERS.length)];
  anchor.prepend(banner);
  sparkles(banner); flyCoins(banner, r.coins || 0, r.balance);
  if (walker) { walker.classList.remove("hop"); void walker.offsetWidth; walker.classList.add("hop"); }
}

// --------------------------------------------------------------- actions ---
const result = $("#result");
function feedback(ok, text, extra) {
  result.innerHTML = "";
  const d = document.createElement("div"); d.className = "feedback " + (ok ? "ok" : "no");
  const icon = document.createElement("span"); icon.className = "icon"; icon.textContent = ok ? "✓ Correct." : "Not yet.";
  d.appendChild(icon); d.appendChild(document.createTextNode(" " + (ok ? "" : text)));
  if (extra) d.appendChild(extra);
  result.appendChild(d); d.setAttribute("tabindex", "-1"); d.focus({ preventScroll: false });
}

const runBtn = $("#run");
if (runBtn) runBtn.addEventListener("click", async () => {
  runBtn.disabled = true; runBtn.textContent = "Running…";
  try {
    const res = await runLocal();
    const out = res.map((r) => r.stdout || "").filter(Boolean).join("\n");
    $("#output").hidden = !out; $("#output-pre").textContent = out;
    const passed = res.filter((r) => r.passed).length;
    result.innerHTML = ""; const d = document.createElement("div"); d.className = "feedback";
    d.textContent = `${passed} of ${res.length} checks pass on your machine. Check to have it marked.`; d.appendChild(testsList(res)); result.appendChild(d);
  } catch { result.textContent = "Python couldn't start in this browser. You can still Check."; }
  runBtn.disabled = false; runBtn.textContent = "Run";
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
    if (r.module_complete) { const c = document.createElement("div"); c.className = "celebrate"; c.textContent = r.module_complete; extra.appendChild(c); }
    if (r.events && r.events.includes("topic_advanced")) { const c = document.createElement("div"); c.className = "celebrate"; c.textContent = "Topic complete."; extra.appendChild(c); }
    feedback(r.correct, r.feedback, extra);
    submitted = true;
    if (r.correct) { celebrate(r, result.querySelector(".feedback")); }
    else if (r.balance !== undefined) $("#balance").textContent = r.balance;
    if (r.pet) {
      setPet(r.pet.state);
      if (r.correct) { say(r.pet.line || "Yes! Well done.", { ms: 5000 }); }
      else if (r.help && (r.help.text || r.help.question)) {
        walkTo(lane.clientWidth * 0.4);
        const short = (r.help.text || "").length < 220 && !(r.help.text || "").includes("\n");
        setTimeout(() => {
          if (short && r.help.text) say(`Not quite. Here's a nudge: ${r.help.text}`, { actions: r.help.question ? [["Answer my question", () => openPanel(), "secondary"]] : [] });
          else say("Not quite. I've laid out some steps for you, but the last one is yours.", { actions: [["Show me", () => openPanel(), "secondary"]] });
          showHelp(r.help);
        }, 500);
      } else { say(r.pet.line || "Not quite yet. Have another look.", { ms: 7000 }); }
    }
    if (r.next === "next") { $("#submit").hidden = true; $("#move-on").hidden = true; $("#next").hidden = false; $("#next").focus(); const s = $("#skip"); if (s) s.hidden = true; if (runBtn) runBtn.hidden = true; }
    else { $("#move-on").hidden = page.context === "gate" || page.context === "comprehension"; }
    askEffort();
  } catch (e) {
    if (e.status === 409) location.reload(); else feedback(false, "That didn't send. Check your connection and try again.");
  }
  busy = false; $("#submit").disabled = false;
});
$("#next").addEventListener("click", () => location.reload());
$("#retry").addEventListener("click", () => { result.innerHTML = ""; });
$("#move-on").addEventListener("click", async () => { await api("/api/move-on", { item_id: page.item.id }); location.reload(); });
const skip = $("#skip");
if (skip) skip.addEventListener("click", async () => {
  if (!confirm(`Skip this question for ${page.skip_cost} coins? It counts toward the module but never as correct.`)) return;
  try { await api("/api/skip", { item_id: page.item.id, seconds: (performance.now() - started) / 1000 }); location.reload(); }
  catch (e) { feedback(false, `You need ${page.skip_cost} coins to skip.`); }
});

let effortAsked = false;
function askEffort() {
  if (effortAsked || !page.in_study) return; effortAsked = true;   // a one-tap rating, only for study participants
  const wrap = document.createElement("div"); wrap.className = "small muted"; wrap.style.marginTop = "12px";
  wrap.innerHTML = '<span id="cl-label">How much mental effort did that take? (1 = very, very low, 9 = very, very high)</span> ';
  for (let v = 1; v <= 9; v++) { const b = document.createElement("button"); b.className = "btn quiet"; b.textContent = v; b.setAttribute("aria-describedby", "cl-label");
    b.onclick = () => { event("cognitive_load", { value: v }); flush(); wrap.textContent = "Thanks."; }; wrap.appendChild(b); }
  result.appendChild(wrap);
}
