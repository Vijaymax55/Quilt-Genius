/* Landing page: a playable hero lesson, the "Meet the companions" stage, and a few quiet entrance effects.
   Needs companion.js. Under reduced motion everything still works; only the movement is left out. */
(function () {
  var C = window.QuiltCompanion;
  var reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  var seen = function (k) { try { return !!localStorage.getItem(k); } catch (e) { return false; } };
  var mark = function (k) { try { localStorage.setItem(k, "1"); } catch (e) { /* private mode */ } };

  // ------------------------------------------------------------------ count-up numbers ---
  var counts = document.querySelectorAll("[data-count]");
  function countUp(el) {
    var end = parseInt(el.textContent, 10); if (!end || reduce) return;
    var t0 = null, dur = 900;
    el.textContent = "0";
    function step(t) {
      if (t0 === null) t0 = t;
      var k = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - k, 3);
      el.textContent = Math.round(end * e);
      if (k < 1) requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  }
  if (counts.length && "IntersectionObserver" in window) {
    var cio = new IntersectionObserver(function (es) {
      es.forEach(function (e) { if (e.isIntersecting) { countUp(e.target); cio.unobserve(e.target); } });
    }, { threshold: 0.6 });
    counts.forEach(function (c) { cio.observe(c); });
  }

  function burst(host, x, y) { if (window.quiltBurst) window.quiltBurst(host, x, y); }

  function hintFor(pet, hintEl, key) {
    if (!hintEl) return function () {};
    if (seen(key)) { hintEl.remove(); return function () {}; }
    var follow = setInterval(function () {
      if (!pet || !pet.ready()) return;
      hintEl.style.left = (pet.position().x * 100).toFixed(1) + "%"; hintEl.classList.add("on");
    }, 400);
    return function () { clearInterval(follow); mark(key); hintEl.classList.add("gone"); setTimeout(function () { hintEl.remove(); }, 400); };
  }

  // ------------------------------------------------------------------ hero: a lesson you can play ---
  var lane = document.getElementById("pv-lane");
  if (lane && C) {
    var form = document.getElementById("pv-form"), input = document.getElementById("pv-in"), fb = document.getElementById("pv-fb");
    var coins = document.getElementById("pv-coins"), bar = document.getElementById("pv-bar"), preview = document.getElementById("hero-preview");
    var touched = false, solved = false, misses = 0, coinN = 24;
    var dismiss = function () {};
    var hp = C.create(lane, { species: lane.dataset.species || "cat", bubble: "side", xFraction: 0.14, fit: 3.2, ground: "grass",
      label: "Your companion. Drag it along the grass.", onGrab: function () { dismiss(); } });
    dismiss = hintFor(hp, document.getElementById("pv-hint"), "quilt-hint-hero");

    function coinsTo(n) {
      var from = coinN; if (n <= from) return; coinN = n;
      if (reduce) { coins.textContent = n; return; }
      var i = from; var t = setInterval(function () { i++; coins.textContent = i; coins.classList.remove("pop"); void coins.offsetWidth; coins.classList.add("pop"); if (i >= n) clearInterval(t); }, 120);
    }
    function check() {
      var v = (input.value || "").trim();
      if (!v) { input.focus(); return; }
      if (v === "27") {
        solved = true; preview.classList.remove("pv-wrong"); preview.classList.add("pv-right");
        fb.className = "pv-fb ok"; fb.textContent = "Correct. 4 + 8 + 15 is 27.";
        hp.say(misses ? "You traced it. That's how it sticks." : "Nice! You traced the loop.", { expr: "celebrate", ms: 3600 });
        coinsTo(27); bar.style.width = "62%";
        var r = lane.getBoundingClientRect(), pr = preview.getBoundingClientRect();
        burst(preview, hp.position().x * r.width + (r.left - pr.left), r.top - pr.top + 40);
      } else {
        misses++; preview.classList.remove("pv-wrong"); void preview.offsetWidth; preview.classList.add("pv-wrong");
        fb.className = "pv-fb no";
        fb.textContent = v === "4815" || v === "4 8 15" ? "Close: total adds each number, it doesn't join them." : "Not quite. Try again.";
        hp.say(misses > 1 ? "Write total after each pass: 4, then 12, then…" : "Trace it line by line: what is total after each pass?",
               { expr: misses > 1 ? "study" : "think", ms: 4200 });
      }
    }
    form.addEventListener("submit", function (e) { e.preventDefault(); touched = true; check(); });
    input.addEventListener("input", function () {
      touched = true;
      if (solved) { solved = false; preview.classList.remove("pv-right"); fb.textContent = ""; fb.className = "pv-fb"; }
    });
    input.addEventListener("focus", function () { touched = true; });

    // the demo answers by itself once, if the visitor just watches
    if (!reduce) {
      setTimeout(function () {
        if (touched) return;
        hp.say("Try it! Or watch me…", { expr: "wave", ms: 2400 });
        var chars = "27".split(""), i = 0;
        setTimeout(function typeNext() {
          if (touched) return;
          if (i < chars.length) { input.value += chars[i++]; setTimeout(typeNext, 220); }
          else setTimeout(function () { if (!touched) { check(); setTimeout(function () { if (!touched) { input.value = ""; fb.textContent = ""; preview.classList.remove("pv-right"); } }, 5200); } }, 400);
        }, 1600);
      }, 2600);
    }
  }

  // ------------------------------------------------------------------ meet the companions ---
  var stage = document.getElementById("meet-stage");
  if (!stage || !C) return;
  var tabs = document.querySelectorAll(".species-tabs [data-species]"), chips = document.querySelectorAll(".expr-bar [data-expr]");
  var first = tabs[0] ? tabs[0].dataset.species : "cat";
  var pet = null, meetDismiss = function () {};
  function start() {
    if (pet) return;
    pet = C.create(stage, { species: first, wander: !reduce, fit: 3.4, ground: "grass", xFraction: 0.5, bubble: "above",
      label: "Companion. Drag to move; Enter to say hello; arrow keys walk.", onGrab: function () { meetDismiss(); } });
    meetDismiss = hintFor(pet, document.getElementById("meet-hint"), "quilt-hint-meet");
  }
  if ("IntersectionObserver" in window) {
    var io = new IntersectionObserver(function (es) { if (es[0].isIntersecting) { start(); io.disconnect(); } }, { rootMargin: "300px" });
    io.observe(stage);
  } else start();
  tabs.forEach(function (t) {
    t.addEventListener("click", function () {
      start();
      tabs.forEach(function (x) { x.setAttribute("aria-selected", x === t ? "true" : "false"); });
      pet.setSpecies(t.dataset.species); pet.say("Hi! I'm the " + t.textContent.trim().toLowerCase() + ".", { expr: "wave", ms: 2200 });
      stage.classList.remove("swap"); void stage.offsetWidth; stage.classList.add("swap");
      chips.forEach(function (c) { var img = c.querySelector("img"); if (img) img.src = "/static/pets/" + t.dataset.species + "/" + c.dataset.expr + ".webp"; });
    });
  });
  chips.forEach(function (c) {
    c.addEventListener("click", function () {
      start();
      chips.forEach(function (x) { x.setAttribute("aria-pressed", x === c ? "true" : "false"); });
      pet.setExpression(c.dataset.expr);
    });
  });
  var CARE = {
    pet:  function () { pet.pet(); pet.say("Purr… thank you!", { expr: "love", ms: 2400 }); },
    feed: function () { pet.say("Yum! Reviews keep me fed.", { expr: "eat", ms: 2800 }); },
    play: function () { pet.walkTo(0.15 + Math.random() * 0.7); pet.say("Again! Again!", { expr: "celebrate", ms: 2600 });
                        var r = stage.getBoundingClientRect(); burst(stage, pet.position().x * r.width, r.height * 0.45); },
    nap:  function () { pet.say("Just five minutes…", { expr: "sleep", ms: 2600 }); }
  };
  document.querySelectorAll("[data-care]").forEach(function (b) {
    b.addEventListener("click", function () {
      start(); meetDismiss();
      if (!pet.ready()) return;
      CARE[b.dataset.care]();
      b.classList.remove("did"); void b.offsetWidth; b.classList.add("did");
    });
  });
})();
