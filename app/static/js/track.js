// Interaction (clickstream) record for signed-in learners: page views, clicks on controls, scroll depth.
// It never records what you type. Research use is limited to people who joined the study.
(function () {
  const q = []; let maxDepth = 0;
  const path = location.pathname;
  function push(type, target = "", x = null, y = null) {
    q.push({ type, path, target: String(target).slice(0, 120), x, y, client_ts: Date.now() });
    if (q.length >= 25) send();
  }
  function send(beacon) {
    if (!q.length) return;
    const body = JSON.stringify({ events: q.splice(0) });
    fetch("/api/track", { method: "POST", headers: { "content-type": "application/json", "x-quilt": "1" }, body, keepalive: !!beacon, credentials: "same-origin" }).catch(() => {});
  }
  function describe(el) {
    const c = el.closest("a,button,summary,label,input,select,[data-track],.roamer,.pet-walker,[role=menuitem],[role=switch]");
    if (!c) return null;
    if (c.matches("input[type=password],input[type=text],textarea")) return c.tagName.toLowerCase() + "#" + (c.id || c.name || "");
    const label = c.dataset.track || c.getAttribute("aria-label") || (c.textContent || "").trim().replace(/\s+/g, " ").slice(0, 40);
    return c.tagName.toLowerCase() + (c.id ? "#" + c.id : "") + (label ? " " + label : "") + (c.getAttribute("href") ? " -> " + c.getAttribute("href") : "");
  }
  push("page_view", document.title);
  document.addEventListener("click", (e) => { const d = describe(e.target); if (d) push("click", d, Math.round(e.clientX), Math.round(e.clientY)); }, { capture: true, passive: true });
  addEventListener("scroll", () => {
    const h = document.documentElement.scrollHeight - innerHeight; if (h <= 0) return;
    const d = Math.round((scrollY / h) * 4) * 25; if (d > maxDepth) { maxDepth = d; push("scroll_depth", d + "%"); }
  }, { passive: true });
  setInterval(send, 10000);
  addEventListener("pagehide", () => { push("page_hide", ""); send(true); });
})();
