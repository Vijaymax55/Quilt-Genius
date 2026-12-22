/* Shared UI: the lunar-eclipse theme switch, liquid-glass light, the command palette (Ctrl/Cmd+K) and shortcuts (?). */
(function () {
  "use strict";
  var root = document.documentElement;
  var reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  function cur() { return root.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"); }
  function typing(el) { el = el || document.activeElement; return !!el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) || !!el.closest(".cm-editor")); }

  // ---------------------------------------------------------------- theme: a lunar eclipse ---
  // The moon slides across the sun (the switch), then night spreads from the switch like the moon's shadow
  // (a circular view transition). Companions dim or brighten their rooms at the same time.
  var switches = document.querySelectorAll("[data-theme-toggle]");
  function sync() {
    var d = cur() === "dark";
    switches.forEach(function (b) {
      b.setAttribute("aria-checked", d ? "true" : "false");
      b.title = d ? "Switch to light theme" : "Switch to dark theme";
    });
  }
  document.addEventListener("quilt:theme", sync);   // e.g. changed from Settings > Preferences
  function apply(next) {
    root.dataset.theme = next;
    localStorage.setItem("quilt-theme", next);
    sync();
    document.dispatchEvent(new CustomEvent("quilt:theme", { detail: next }));
  }
  function toggle(btn) {
    var next = cur() === "dark" ? "light" : "dark";
    if (reduce || !document.startViewTransition || !btn) { apply(next); return; }
    var r = btn.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
    var end = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
    btn.classList.add("ec-run");
    root.classList.add("ec-transition");
    var t = document.startViewTransition(function () { apply(next); });
    t.ready.then(function () {
      root.animate({ clipPath: ["circle(0px at " + x + "px " + y + "px)", "circle(" + end + "px at " + x + "px " + y + "px)"] },
        { duration: 760, easing: "cubic-bezier(.45,0,.2,1)", pseudoElement: "::view-transition-new(root)" });
    }).catch(function () { /* skipped */ });
    function done() { btn.classList.remove("ec-run"); root.classList.remove("ec-transition"); }
    t.finished.then(done, done);                      // a skipped transition (e.g. a double click) is fine
    if (t.updateCallbackDone) t.updateCallbackDone.catch(function () { /* theme already applied */ });
  }
  switches.forEach(function (b) { b.addEventListener("click", function () { toggle(b); }); });
  sync();

  // ---------------------------------------------------------------- press ripple ---
  if (!reduce) document.addEventListener("pointerdown", function (e) {
    if (e.button !== 0) return;
    var b = e.target.closest && e.target.closest(".btn, .icon-btn, .pal-btn");
    if (!b || b.disabled) return;
    var r = b.getBoundingClientRect(), d = Math.max(r.width, r.height) * 2.2, s = document.createElement("span");
    s.className = "press-ripple"; s.style.setProperty("--r", d + "px");
    s.style.left = (e.clientX - r.left) + "px"; s.style.top = (e.clientY - r.top) + "px";
    b.appendChild(s); s.addEventListener("animationend", function () { s.remove(); });
  }, { passive: true });

  // ---------------------------------------------------------------- command palette ---
  var dlg = document.getElementById("palette");
  if (dlg) {
    var input = dlg.querySelector("input"), list = dlg.querySelector(".pal-list"), items = [], sel = 0;
    var data = JSON.parse(document.getElementById("palette-data").textContent);
    var actions = {
      theme: function () { toggle(document.querySelector(".site-head [data-theme-toggle], .loop-top [data-theme-toggle]")); },
      shortcuts: function () { openShortcuts(); },
      focus: function () { if (window.quiltFocus) window.quiltFocus(); },
      pet: function () { var b = document.getElementById("pet-hide"), r = document.getElementById("pet-restore"); if (b && !document.body.classList.contains("pet-hidden")) b.click(); else if (r) r.click(); }
    };
    if (!document.getElementById("pet-hide")) data = data.filter(function (d) { return d.action !== "pet"; });
    if (!document.querySelector("[data-focus-toggle]")) data = data.filter(function (d) { return d.action !== "focus"; });
    function render(q) {
      var words = (q || "").trim().toLowerCase().split(/\s+/).filter(Boolean);
      items = data.filter(function (d) {
        var hay = (d.label + " " + (d.group || "") + " " + (d.keys || "")).toLowerCase();
        return words.every(function (w) { return hay.indexOf(w) >= 0 || (w.length > 3 && hay.indexOf(w.replace(/s$/, "")) >= 0); });
      }).slice(0, 40);
      sel = 0; list.innerHTML = "";
      var group = null;
      items.forEach(function (d, i) {
        if (d.group !== group) { group = d.group; var h = document.createElement("li"); h.className = "pal-group"; h.setAttribute("role", "presentation"); h.textContent = group; list.appendChild(h); }
        var li = document.createElement("li");
        li.id = "pal-" + i; li.setAttribute("role", "option"); li.className = "pal-item";
        li.innerHTML = "<span></span>" + (d.hint ? "<small></small>" : "");
        li.firstChild.textContent = d.label;
        if (d.hint) li.lastChild.textContent = d.hint;
        li.addEventListener("click", function () { run(d); });
        li.addEventListener("pointermove", function () { mark(i); });
        list.appendChild(li);
      });
      if (!items.length) { var e = document.createElement("li"); e.className = "pal-empty"; e.textContent = "No matches"; list.appendChild(e); }
      mark(0);
    }
    function mark(i) {
      sel = i;
      list.querySelectorAll(".pal-item").forEach(function (li, k) { li.setAttribute("aria-selected", k === i ? "true" : "false"); });
      var a = document.getElementById("pal-" + i);
      if (a) { input.setAttribute("aria-activedescendant", a.id); a.scrollIntoView({ block: "nearest" }); }
    }
    function run(d) {
      dlg.close();
      if (d.href) location.href = d.href; else if (actions[d.action]) actions[d.action]();
    }
    window.openPalette = function () { if (dlg.open) return; input.value = ""; render(""); dlg.showModal(); input.focus(); };
    input.addEventListener("input", function () { render(input.value); });
    input.addEventListener("keydown", function (e) {
      if (e.key === "ArrowDown") { e.preventDefault(); mark(Math.min(items.length - 1, sel + 1)); }
      if (e.key === "ArrowUp") { e.preventDefault(); mark(Math.max(0, sel - 1)); }
      if (e.key === "Enter" && items[sel]) { e.preventDefault(); run(items[sel]); }
    });
    dlg.addEventListener("click", function (e) { if (e.target === dlg) dlg.close(); });
    document.querySelectorAll("[data-palette]").forEach(function (b) { b.addEventListener("click", window.openPalette); });
  }

  // ---------------------------------------------------------------- celebration: a small burst of quilt patches ---
  // Used after a correct answer (Learn, the landing demo) and when playing with a companion. Skipped under reduced motion.
  function burst(host, x, y) {
    if (reduce || !host) return;
    if (getComputedStyle(host).position === "static") host.style.position = "relative";
    var colors = ["var(--primary)", "var(--teal)", "var(--amber)", "var(--success)", "#E879A6"];
    for (var i = 0; i < 18; i++) {
      var s = document.createElement("i");
      s.className = "patch-bit";
      var a = (Math.PI * (0.15 + 0.7 * Math.random())), d = 50 + Math.random() * 70;
      s.style.cssText = "left:" + x + "px;top:" + y + "px;background:" + colors[i % colors.length] +
        ";--dx:" + (Math.cos(a) * d * (Math.random() < 0.5 ? -1 : 1)).toFixed(1) + "px;--dy:" + (-Math.sin(a) * d - 20).toFixed(1) +
        "px;--r:" + Math.round(Math.random() * 360) + "deg;animation-delay:" + Math.round(Math.random() * 80) + "ms";
      host.appendChild(s);
      setTimeout(function (el) { el.remove(); }.bind(null, s), 1100);
    }
  }

  window.quiltBurst = burst;

  // ---------------------------------------------------------------- focus mode (learning screen) ---
  // Hides everything but the question, the answer and the progress bar: the companion, the goal, coins and menus.
  // Remembered for the session; Esc or the same button leaves it. The companion keeps its own hide setting.
  var focusBtn = document.querySelector("[data-focus-toggle]");
  function setFocus(on) {
    document.body.classList.toggle("focus-mode", on);
    if (focusBtn) { focusBtn.setAttribute("aria-pressed", on ? "true" : "false"); focusBtn.title = on ? "Leave focus mode (Esc)" : "Focus mode (Ctrl .)"; }
    try { sessionStorage.setItem("quilt-focus", on ? "1" : ""); } catch (e) { /* private mode */ }
    document.dispatchEvent(new CustomEvent("quilt:focus", { detail: on }));
  }
  if (focusBtn) {
    window.quiltFocus = function () { setFocus(!document.body.classList.contains("focus-mode")); };
    focusBtn.addEventListener("click", window.quiltFocus);
    var f = sessionStorage.getItem("quilt-focus");
    if (f === "1" || (f === null && localStorage.getItem("quilt-focus-default"))) setFocus(true);
    document.addEventListener("keydown", function (e) {
      if ((e.ctrlKey || e.metaKey) && e.key === ".") { e.preventDefault(); window.quiltFocus(); }
      else if (e.key === "Escape" && document.body.classList.contains("focus-mode") && !document.querySelector("dialog[open], .panel.open")) setFocus(false);
    });
  }

  // ---------------------------------------------------------------- shortcuts ---
  var help = document.getElementById("shortcuts");
  function openShortcuts() { if (help && !help.open) help.showModal(); }
  if (help) help.addEventListener("click", function (e) { if (e.target === help || e.target.closest("[data-close]")) help.close(); });
  document.addEventListener("keydown", function (e) {
    var mod = e.metaKey || e.ctrlKey;
    if (mod && (e.key === "k" || e.key === "K") && window.openPalette) { e.preventDefault(); window.openPalette(); return; }
    if (e.key === "?" && !typing(e.target) && !mod) { e.preventDefault(); openShortcuts(); }
  });
})();
