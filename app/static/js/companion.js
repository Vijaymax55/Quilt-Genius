/* Quilt companion: the 3D study pet (app/static/pet3d) inside a container, a "lane" or a "stage".

     const pet = QuiltCompanion.create(laneEl, { species: "cat", name: "Mochi", bubble: "side" });
     pet.setExpression("think"); pet.say("Nearly there.", { expr: "happy" }); pet.freeze(true);

   The pet renders in a same-origin frame that fills the container, so it can never sit on top of the page's
   content. It can be dragged (and walks where the floor is tapped); the container is keyboard-focusable:
   Enter says hello, arrow keys walk. Speech bubbles are ordinary HTML in the container, placed next to the pet's
   head. Until the 3D scene is ready (or if WebGL is unavailable) a rendered still of the same pet is shown. */
(function (global) {
  "use strict";
  var EXPRESSIONS = ["happy", "wave", "think", "study", "celebrate", "love", "eat", "hungry", "sleep", "sad", "cry", "sick"];
  var LABELS = { happy: "Happy", wave: "Wave", think: "Think", study: "Study", celebrate: "Celebrate", love: "Love", eat: "Eat",
                 hungry: "Hungry", sleep: "Sleep", sad: "Sad", cry: "Cry", sick: "Unwell" };
  var MOOD = { happy: "happy", wave: "wave", think: "think", study: "study", celebrate: "dance", love: "love", eat: "eat",
               hungry: "hungry", sleep: "sleep", sad: "sad", cry: "cry", sick: "sick" };
  var reduced = global.matchMedia && global.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var all = [];
  function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }
  function theme() { var t = document.documentElement.getAttribute("data-theme"); return t || (global.matchMedia && global.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"); }

  function create(stage, o) {
    o = o || {};
    var species = o.species || "cat", mode = o.mode === "room" ? "room" : "solo";
    var bubbleMode = o.bubble || "above", frozen = !!o.frozen, onTap = o.onTap || null;
    var ready = false, failed = false, queue = [], bubbleTimer = null, expression = "happy", resting = "idle";
    var head = { x: o.xFraction == null ? 0.5 : o.xFraction, y: 0.3 };

    var el = document.createElement("div");
    el.className = "qc3d qc3d-" + mode + (o.passthrough ? " qc3d-pass" : "") + (o.className ? " " + o.className : "");
    el.tabIndex = 0;
    el.setAttribute("role", "button");
    el.setAttribute("aria-label", o.label || ((o.name || "Companion") + ". Drag to move. Enter to say hello; arrow keys walk."));
    var params = new URLSearchParams({ mode: mode, pet: species, theme: theme(), tap: "parent" });
    if (o.name) params.set("name", o.name);
    if (o.fit) params.set("fit", String(o.fit));
    if (o.ground) params.set("ground", o.ground);
    if (o.xFraction != null) params.set("x", String(o.xFraction));
    if (!o.wander || frozen) params.set("wander", "0");
    if (reduced) params.set("reduce", "1");
    el.innerHTML =
      '<img class="qc3d-still" alt="" draggable="false">' +
      '<iframe class="qc3d-frame" title="" tabindex="-1" aria-hidden="true"></iframe>' +
      (o.passthrough ? '<span class="qc3d-handle" aria-hidden="true"></span>' : "");
    stage.appendChild(el);
    // the name tag and speech bubble sit beside the pet's button (same place on screen), not inside it, so the
    // button's accessible name stays its label and the bubble is announced on its own as a status message
    var extras = document.createElement("div");
    extras.className = "qc3d-extras";
    extras.innerHTML = (o.name ? '<span class="qc-tag"></span>' : "") +
      '<div class="qc-bubble qc-' + bubbleMode + '" role="status" aria-live="polite" hidden></div>';
    stage.appendChild(extras);
    var frame = el.querySelector("iframe"), still = el.querySelector(".qc3d-still"), bubble = extras.querySelector(".qc-bubble");
    var tag = extras.querySelector(".qc-tag"), handle = el.querySelector(".qc3d-handle");
    if (tag) tag.textContent = o.name;
    still.src = "/static/pets/" + species + "/" + (o.rest && o.rest !== "idle" ? o.rest : "wave") + ".webp";
    if (mode === "solo") still.style.left = (head.x * 100) + "%";

    function send(action, value, text) {
      if (failed) return;
      var msg = { type: "quilt-pet", action: action, value: value };
      if (text) msg.text = text;
      if (!ready) { queue.push(msg); return; }
      try { frame.contentWindow.postMessage(msg, location.origin); } catch (e) { /* frame gone */ }
    }

    function onMessage(e) {
      if (!frame.contentWindow || e.source !== frame.contentWindow || e.origin !== location.origin) return;
      var d = e.data;
      if (!d || d.type !== "quilt-pet") return;
      if (d.event === "ready") {
        ready = true; clearTimeout(readyTimer); el.classList.add("qc3d-ready");
        queue.splice(0).forEach(function (m) { frame.contentWindow.postMessage(m, location.origin); });
      } else if (d.event === "error" && !ready) {
        fail();
      } else if (d.event === "pos") {
        head.x = d.x; head.y = d.y; place();
      } else if (d.event === "tap") {
        tap(); if (typeof o.onGrab === "function") o.onGrab("tap");
      } else if (d.event === "grab") {
        if (typeof o.onGrab === "function") o.onGrab("drag");
      } else if (d.event === "moved") {
        if (typeof o.onMove === "function") o.onMove(clamp(d.x, 0, 1));
      } else if (d.event === "state") {
        el.dataset.state = d.state;
        if (typeof o.onState === "function") o.onState(d.state, d.label);
      } else if (d.event === "say" && o.chatty && !frozen && bubble.hidden) {
        say(d.text, { ms: 5000, auto: true });
      }
    }
    global.addEventListener("message", onMessage);

    function fail() {
      if (failed) return;
      failed = true; el.classList.add("qc3d-failed"); frame.remove();
    }
    var readyTimer = setTimeout(function () { if (!ready) fail(); }, 15000);

    // the bubble and the name tag follow the pet's head
    function place() {
      // the frame can be taller than the stage (invisible headroom above it), so map its fractions into stage pixels
      var w = stage.clientWidth, h = stage.clientHeight, x = head.x * w;
      var hy = head.y * (frame.clientHeight || h) + (frame.offsetTop || 0);
      if (tag) tag.style.left = x + "px";
      if (handle) {                                  // the only part of a pass-through lane that takes the pointer
        var top = Math.max(0, hy - 10), ph = h * 0.9 - top;
        handle.style.cssText = "left:" + (x - ph * 0.42) + "px;top:" + top + "px;width:" + (ph * 0.84) + "px;height:" + ph + "px";
      }
      if (bubble.hidden) return;
      var bw = bubble.offsetWidth, bh = bubble.offsetHeight, left, top;
      if (failed && mode === "solo") x = parseFloat(still.style.left || "50") / 100 * w;
      if (bubbleMode === "side") {
        var right = x + 48 + bw < w - 8;
        left = right ? x + 46 : x - 46 - bw;
        top = h - bh - 10;
      } else {
        left = x - bw / 2; top = hy - bh - 12;
      }
      bubble.style.left = clamp(left, 6, Math.max(6, w - bw - 6)) + "px";
      bubble.style.top = clamp(top, 6, Math.max(6, h - bh - 6)) + "px";
    }

    function setExpression(e) {
      if (EXPRESSIONS.indexOf(e) < 0) return api;
      if (frozen) return api;
      expression = e;
      if (failed) { still.src = "/static/pets/" + species + "/" + e + ".webp"; return api; }
      if (resting === "sleep" && e !== "sleep") resting = "idle";
      send("setMood", MOOD[e]);
      return api;
    }
    function setRest(e) {
      if (e === "sleep" && resting !== "sleep") { resting = "sleep"; if (!frozen) send("setMood", "sleep"); }
      else if (e !== "sleep" && resting === "sleep") { resting = "idle"; send("setMood", "wake"); }
      return api;
    }
    function hush() { clearTimeout(bubbleTimer); bubble.hidden = true; bubble.innerHTML = ""; return api; }
    function say(text, opts) {
      opts = opts || {};
      if (frozen) return api;
      clearTimeout(bubbleTimer);
      if (!text) return hush();
      bubble.innerHTML = "";
      var p = document.createElement("p"); p.textContent = text; bubble.appendChild(p);
      if (opts.actions && opts.actions.length) {
        var row = document.createElement("div"); row.className = "qc-actions";
        opts.actions.forEach(function (a) {
          var b = document.createElement("button"); b.type = "button"; b.className = "btn sm " + (a[2] || "ghost"); b.textContent = a[0];
          b.addEventListener("click", function (ev) { ev.stopPropagation(); a[1](); }); row.appendChild(b);
        });
        bubble.appendChild(row);
      }
      bubble.classList.toggle("qc-auto", !!opts.auto);
      bubble.hidden = false; place();
      if (opts.expr) setExpression(opts.expr);
      var ms = opts.ms === 0 ? 0 : (opts.ms || (opts.actions && opts.actions.length ? 14000 : 6000));
      if (ms) bubbleTimer = setTimeout(hush, ms);
      return api;
    }
    function tap() {
      if (onTap) return onTap(api);
      if (!frozen) send("tap");
    }

    // pass-through lanes: drag and tap arrive through the handle and are forwarded to the scene
    if (handle) {
      var down = null, dragging = false;
      function frac(e) { var r = frame.getBoundingClientRect(); return { x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height }; }
      handle.addEventListener("pointerdown", function (e) {
        if (e.button !== 0) return;
        e.preventDefault(); handle.setPointerCapture(e.pointerId); down = { x: e.clientX, y: e.clientY }; dragging = false;
      });
      handle.addEventListener("pointermove", function (e) {
        if (!down) return;
        if (!dragging && Math.abs(e.clientX - down.x) + Math.abs(e.clientY - down.y) < 6) return;
        if (!dragging) { dragging = true; el.classList.add("qc3d-held"); hush(); send("dragStart"); }
        send("dragTo", frac(e));
      });
      function up() {
        if (!down) return;
        down = null; el.classList.remove("qc3d-held");
        if (dragging) send("dragEnd"); else tap();
        dragging = false;
      }
      handle.addEventListener("pointerup", up);
      handle.addEventListener("pointercancel", up);
    }

    el.addEventListener("keydown", function (e) {
      if (e.target !== el) return;
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); tap(); }
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        e.preventDefault(); send("walkBy", e.key === "ArrowLeft" ? -0.25 : 0.25);
        setTimeout(function () { if (typeof o.onMove === "function") o.onMove(head.x); }, 1600);
      }
    });

    // render only while on screen
    var onScreen = true;
    if ("IntersectionObserver" in global) {
      new IntersectionObserver(function (es) {
        var v = es[0].isIntersecting;
        if (v !== onScreen) { onScreen = v; send(v ? "resume" : "pause"); }
      }).observe(stage);
    }
    if ("ResizeObserver" in global) new ResizeObserver(place).observe(stage);

    var api = {
      el: el, body: el,
      setExpression: setExpression, setRest: setRest, say: say, hush: hush,
      walkTo: function (f) { if (!frozen) send("walkTo", clamp(f, 0, 1)); return api; },
      moveTo: function (f) { send("place", clamp(f, 0, 1)); return api; },
      freeze: function (on) {
        frozen = !!on; send("wander", !frozen && !!o.wander);
        if (frozen) { hush(); send("setMood", "idle"); }
        return api;
      },
      hold: function (on) { send("hold", !!on); return api; },
      zone: function (z) { send("zone", z); return api; },
      vitals: function (m) { send("setMeters", m); return api; },
      setSpecies: function (s) { species = s; send("setPet", s); still.src = "/static/pets/" + s + "/wave.webp"; return api; },
      setName: function (n) { if (tag) tag.textContent = n; send("setName", n); return api; },
      sound: function (on) { send("sound", !!on); return api; },
      resetCamera: function () { send("resetCamera"); return api; },
      pause: function () { send("pause"); return api; },
      resume: function () { if (onScreen) send("resume"); return api; },
      expression: function () { return expression; },
      position: function () { return { x: head.x }; },
      setTap: function (fn) { onTap = fn; return api; },
      pet: function () { if (!frozen) send("tap"); return api; },
      preloadAll: function () { return api; },
      theme: function (t) { send("theme", t); return api; },
      ready: function () { return ready; },
      destroy: function () {
        clearTimeout(readyTimer); global.removeEventListener("message", onMessage); el.remove(); extras.remove();
        all = all.filter(function (p) { return p !== api; });
      }
    };
    all.push(api);
    frame.src = "/static/pet3d/pet.html?" + params.toString();
    return api;
  }

  // keep every pet's lighting in step with the theme (the eclipse switch fires this)
  document.addEventListener("quilt:theme", function (e) { all.forEach(function (p) { p.theme(e.detail); }); });

  /* Auto-mount: any page can host the companion with one element, so every page shows the same pet the same way.
       <div class="perch" data-companion data-species="cat" data-name="Mochi" data-expr="wave" data-line="…"></div>
     The scene loads only when the perch scrolls into view. The learner's choice to hide the pet (set on the learning
     screen) is respected everywhere; with reduced motion the perch shows a still picture instead. */
  function mount(host) {
    if (host.dataset.mounted) return;
    host.dataset.mounted = "1";
    var sp = host.dataset.species || "cat", name = host.dataset.name || "", expr = host.dataset.expr || "wave";
    var line = host.dataset.line || "";
    if (global.localStorage && localStorage.getItem("quilt-pet-hidden")) { host.hidden = true; return; }
    var stage = host.querySelector(".perch-stage") || host;
    if (reduced) {
      var img = document.createElement("img");
      img.className = "perch-still"; img.alt = ""; img.width = 112; img.height = 112; img.draggable = false;
      img.src = "/static/pets/" + sp + "/" + expr + ".webp";
      stage.appendChild(img); return;
    }
    var pet = create(stage, { species: sp, name: "", fit: parseFloat(host.dataset.fit || "3.2"), xFraction: 0.5, wander: false,
                              ground: host.dataset.ground || "grass", bubble: "above", label: (name || "Your companion") + ". Tap to say hello." });
    pet.setExpression(expr);
    host._pet = pet;
  }
  function mountAll() {
    var hosts = [].slice.call(document.querySelectorAll("[data-companion]"));
    if (!hosts.length) return;
    if (!("IntersectionObserver" in global)) { hosts.forEach(mount); return; }
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) { if (e.isIntersecting) { io.unobserve(e.target); mount(e.target); } });
    }, { rootMargin: "120px" });
    hosts.forEach(function (h) { io.observe(h); });
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mountAll); else mountAll();

  global.QuiltCompanion = { create: create, mount: mount, EXPRESSIONS: EXPRESSIONS, LABELS: LABELS };
})(window);
