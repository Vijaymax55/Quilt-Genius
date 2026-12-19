// Shared helpers: JSON API calls, a batched telemetry queue, and the editor loader.
// The browser decides nothing about fading: it edits, runs locally, and asks.

export async function api(path, body, { method = "POST", keepalive = false } = {}) {
  const res = await fetch(path, {
    method,
    keepalive,
    headers: { "Content-Type": "application/json", "X-Quilt": "1" },
    body: method === "GET" ? undefined : JSON.stringify(body || {}),
    credentials: "same-origin",
  });
  if (res.status === 401) { location.href = "/"; throw new Error("login"); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) { const e = new Error(data.detail || res.status); e.status = res.status; e.data = data; throw e; }
  return data;
}

export function telemetry(endpoint, extra = {}) {
  let queue = [];
  const flush = (keepalive = false) => {
    if (!queue.length) return;
    const events = queue; queue = [];
    api(endpoint, { ...extra, events }, { keepalive }).catch(() => { queue = events.concat(queue); });
  };
  setInterval(flush, 5000);
  addEventListener("pagehide", () => flush(true));
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "hidden") flush(true); });
  return {
    log(type, payload = {}) { queue.push({ type, payload, client_ts: Date.now() }); if (queue.length > 50) flush(); },
    flush,
  };
}

// CodeMirror loads after first paint; until then (or if it fails) the plain textarea works.
export async function mountEditor(host, fallback, { onChange, onKey, minimal = false, label } = {}) {
  const plain = {
    getValue: () => fallback.value,
    setValue: (v) => { fallback.value = v; },
    focusLine: (line) => {
      const lines = fallback.value.split("\n");
      let pos = 0;
      for (let i = 0; i < Math.max(0, (line || 1) - 1) && i < lines.length; i++) pos += lines[i].length + 1;
      fallback.focus(); fallback.setSelectionRange(pos, pos);
    },
    focus: () => fallback.focus(),
    dom: fallback,
  };
  fallback.addEventListener("input", (e) => onChange && onChange({ inserted: e.data ? e.data.length : 0, deleted: 0 }));
  fallback.addEventListener("keydown", (e) => {
    onKey && onKey();
    if (e.key === "Tab" && !e.shiftKey) {
      e.preventDefault();
      const s = fallback.selectionStart;
      fallback.setRangeText("    ", s, fallback.selectionEnd, "end");
    }
  });
  try {
    const { createEditor } = await import("/static/vendor/codemirror.js");
    const doc = fallback.value;
    const wrap = document.createElement("div");
    wrap.style.height = "100%";
    host.replaceChildren(wrap);
    const ed = createEditor(wrap, {
      doc, minimal, label,
      onKey: () => onKey && onKey(),
      onChange: (u) => {
        let inserted = 0, deleted = 0;
        u.changes.iterChanges((fa, ta, fb, tb) => { deleted += ta - fa; inserted += tb - fb; });
        onChange && onChange({ inserted, deleted });
      },
    });
    ed.dom = ed.view.dom;
    return ed;
  } catch (err) {
    console.warn("Editor enhancement unavailable; using plain text area.", err);
    return plain;
  }
}

export function el(tag, attrs = {}, ...children) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") n.className = v; else if (k === "text") n.textContent = v; else n.setAttribute(k, v);
  }
  for (const c of children) n.append(c);
  return n;
}
