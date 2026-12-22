/* Public pages only: fade sections in as they scroll into view. Without JS or under reduced motion everything is visible. */
(function () {
  var els = document.querySelectorAll(".reveal");
  if (!("IntersectionObserver" in window) || matchMedia("(prefers-reduced-motion: reduce)").matches) {
    els.forEach(function (e) { e.classList.add("in"); }); return;
  }
  var io = new IntersectionObserver(function (es) {
    es.forEach(function (e) { if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); } });
  }, { rootMargin: "0px 0px -8% 0px" });
  // stagger siblings that arrive together (cards in a row), not the whole page
  els.forEach(function (e) {
    var sibs = Array.prototype.filter.call(e.parentNode.children, function (x) { return x.classList.contains("reveal"); });
    e.style.transitionDelay = Math.min(sibs.indexOf(e), 6) * 80 + "ms"; io.observe(e);
  });
})();
