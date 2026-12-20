/* Pet playground (landing page and the pet page only). Pets wander along the floor; drag to pick one up, toss it,
   it falls and lands with a squash; tap (or Enter) to make it react. Keyboard: arrow keys walk the focused pet.
   Transform-only motion; pauses off-screen and in hidden tabs; under reduced motion pets stay put (drag still works). */
(function () {
  var reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  var REACT = ["pleased", "proud", "concerned", "thinking", "resting"];
  var G = 2400, HEART = '<svg class="ic" viewBox="0 0 24 24"><path d="M12 20s-7.5-4.6-7.5-10A4.3 4.3 0 0 1 12 7.4 4.3 4.3 0 0 1 19.5 10c0 5.4-7.5 10-7.5 10z"/></svg>';

  document.querySelectorAll("[data-playground]").forEach(function (stage) {
    var pets = [], running = true, last = 0, W = 0, H = 0;
    function measure() { W = stage.clientWidth; H = stage.clientHeight; }
    measure();
    stage.querySelectorAll(".roamer").forEach(function (el, i, all) {
      var size = el.offsetWidth || 104;
      var p = { el: el, pet: el.querySelector(".pet"), size: size, x: (W - size) * (all.length === 1 ? .5 : (i + .5) / all.length), y: -size - i * 60,
                vx: 0, vy: 0, held: false, target: null, wait: 400 + Math.random() * 1600, react: 0, moodT: 0 };
      if (reduce) p.y = floor(p);
      pets.push(p); bind(p); place(p);
    });
    function floor(p) { return H - p.size - Math.round(H * .06); }
    function place(p) { p.el.style.transform = "translate3d(" + p.x.toFixed(1) + "px," + p.y.toFixed(1) + "px,0)"; }
    function mood(p, s, ms) { p.pet.dataset.state = "idle"; void p.pet.offsetWidth; p.pet.dataset.state = s; p.moodT = ms || 1400; }
    function heart(p) {
      if (reduce) return;
      var h = document.createElement("span"); h.className = "pp-heart"; h.innerHTML = HEART;
      h.style.left = (p.x + p.size / 2 - 13) + "px"; h.style.top = (p.y + 6) + "px"; h.style.setProperty("--hx", (Math.random() * 40 - 20) + "px");
      stage.appendChild(h); setTimeout(function () { h.remove(); }, 950);
    }
    function poke(p) { mood(p, REACT[p.react++ % REACT.length]); heart(p); }

    function bind(p) {
      var start = null, moved = false, hist = [];
      p.el.addEventListener("pointerdown", function (e) {
        e.preventDefault(); p.el.setPointerCapture(e.pointerId); measure();
        start = { px: e.clientX, py: e.clientY, x: p.x, y: p.y }; moved = false; hist = [[e.timeStamp, e.clientX, e.clientY]];
      });
      p.el.addEventListener("pointermove", function (e) {
        if (!start) return;
        var dx = e.clientX - start.px, dy = e.clientY - start.py;
        if (!moved && Math.abs(dx) + Math.abs(dy) < 6) return;
        if (!moved) { moved = true; p.held = true; p.el.classList.add("held"); p.el.classList.remove("walking"); mood(p, "thinking", 1e9); }
        p.x = Math.max(0, Math.min(W - p.size, start.x + dx)); p.y = Math.max(0, Math.min(floor(p), start.y + dy)); place(p);
        hist.push([e.timeStamp, e.clientX, e.clientY]); if (hist.length > 6) hist.shift();
      });
      function release(e) {
        if (!start) return;
        start = null; p.el.classList.remove("held");
        if (!moved) { poke(p); return; }
        p.held = false;
        var a = hist[0], b = hist[hist.length - 1], dt = Math.max(16, b[0] - a[0]) / 1000;
        p.vx = reduce ? 0 : Math.max(-1400, Math.min(1400, (b[1] - a[1]) / dt));
        p.vy = reduce ? 0 : Math.max(-1400, Math.min(1400, (b[2] - a[2]) / dt));
        if (reduce) { p.y = floor(p); place(p); }
        mood(p, "pleased"); p.target = null; p.wait = 900;
      }
      p.el.addEventListener("pointerup", release); p.el.addEventListener("pointercancel", release);
      p.el.addEventListener("keydown", function (e) {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); poke(p); }
        if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
          e.preventDefault(); var d = e.key === "ArrowLeft" ? -1 : 1;
          p.target = Math.max(0, Math.min(W - p.size, p.x + d * 90)); p.el.classList.toggle("left", d < 0);
          if (reduce) { p.x = p.target; p.target = null; place(p); }
        }
        if (e.key === "ArrowUp" && !reduce && p.y >= floor(p) - 1) { e.preventDefault(); p.vy = -900; mood(p, "proud"); }
      });
    }

    function step(t) {
      if (!running) { last = 0; return; }
      var dt = last ? Math.min(.05, (t - last) / 1000) : 0; last = t;
      pets.forEach(function (p) {
        if (p.moodT > 0 && (p.moodT -= dt * 1000) <= 0) p.pet.dataset.state = "idle";
        if (p.held) return;
        var fl = floor(p), airborne = p.y < fl - .5 || p.vy < 0;
        if (airborne) {
          p.vy += G * dt; p.x += p.vx * dt; p.y += p.vy * dt;
          if (p.x < 0) { p.x = 0; p.vx = -p.vx * .5; } if (p.x > W - p.size) { p.x = W - p.size; p.vx = -p.vx * .5; }
          if (p.y >= fl) {
            p.y = fl;
            if (p.vy > 500) { p.vy = -p.vy * .32; p.vx *= .6; } else { p.vy = 0; p.vx = 0; }
            p.el.classList.remove("landed"); void p.el.offsetWidth; p.el.classList.add("landed");
          }
          p.el.classList.remove("walking");
        } else if (!reduce) {
          if (p.target === null) {
            if ((p.wait -= dt * 1000) <= 0) { p.target = Math.random() * (W - p.size); p.el.classList.toggle("left", p.target < p.x); }
          } else {
            var dir = p.target > p.x ? 1 : -1, sp = 70;
            p.x += dir * sp * dt; p.el.classList.add("walking");
            if ((dir > 0 && p.x >= p.target) || (dir < 0 && p.x <= p.target)) {
              p.x = p.target; p.target = null; p.wait = 1500 + Math.random() * 3500; p.el.classList.remove("walking");
              if (Math.random() < .35) mood(p, "pleased", 900);
            }
          }
        }
        place(p);
      });
      requestAnimationFrame(step);
    }
    function setRunning(v) { if (v && !running) { running = true; requestAnimationFrame(step); } else if (!v) running = false; }
    if ("IntersectionObserver" in window) new IntersectionObserver(function (es) { setRunning(es[0].isIntersecting && !document.hidden); }).observe(stage);
    document.addEventListener("visibilitychange", function () { setRunning(!document.hidden); });
    addEventListener("resize", function () { measure(); pets.forEach(function (p) { p.x = Math.min(p.x, W - p.size); p.y = Math.min(p.y, floor(p)); place(p); }); });
    requestAnimationFrame(step);
  });
})();
