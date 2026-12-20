// The 3D room on the pet page. Loads the 3D pet library (app/static/vendor/study-pets-3d.js, ~0.5 MB, Three.js)
// only when the room scrolls into view, and only on this page. Nothing else in Quilt depends on it.
(function () {
  const room = document.querySelector("[data-pet3d]");
  if (!room) return;
  const stage = room.querySelector(".room-stage"), caption = room.querySelector(".room-caption");
  const name = room.dataset.name, species = room.dataset.pet3d;
  let pet = null, loading = false;
  const hex = (v, fb) => { const m = /^#([0-9a-f]{6})$/i.exec(getComputedStyle(document.documentElement).getPropertyValue(v).trim()); return m ? parseInt(m[1], 16) : fb; };
  function say(text) { caption.textContent = text; }
  function load() {
    if (loading) return; loading = true; say("Setting up the room…");
    const s = document.createElement("script"); s.src = "/static/vendor/study-pets-3d.js"; s.async = true;
    s.onload = () => {
      try {
        pet = window.StudyPets.createStudyPet(stage, { pet: species, showBubble: false, autoWander: !matchMedia("(prefers-reduced-motion: reduce)").matches,
                                                       background: hex("--surface-2", 0xfbe9ef), ground: hex("--accent-soft", 0xfde3ec) });
        pet.setMood("wave", 2400); say(`Hi, I'm ${name}! Drag to look around.`);
        room.classList.add("ready");
      } catch (e) { say("3D isn't available in this browser."); }
    };
    s.onerror = () => say("3D isn't available right now.");
    document.head.appendChild(s);
  }
  new IntersectionObserver((es, io) => { if (es.some((e) => e.isIntersecting)) { io.disconnect(); load(); } }, { rootMargin: "200px" }).observe(room);
  const LINES = { wave: "Hello!", happy: "Yay!", celebrate: "We did it!", eat: "Yum, a revision snack!", think: "Hmm, let me think…", sleep: "Zzz…" };
  room.querySelectorAll("[data-mood]").forEach((b) => b.addEventListener("click", () => {
    if (!pet) return; const m = b.dataset.mood;
    if (m === "eat") pet.tutorEvent("revision", { foodName: "revision snack" }); else pet.setMood(m, m === "sleep" ? 6000 : 2600);
    say(LINES[m] || "");
  }));
  addEventListener("pagehide", () => { try { pet && pet.destroy(); } catch (e) {} });
})();
