// Pyodide in a terminable Web Worker. An infinite loop kills this worker, never the learner's page.
// Results here are for fast feedback only; the server re-runs the same harness and decides.
let ready = null;

async function init(indexURL, harnessURL) {
  importScripts(indexURL + "pyodide.js");
  const pyodide = await loadPyodide({ indexURL });
  const src = await (await fetch(harnessURL)).text();
  pyodide.runPython(src);
  return pyodide;
}

self.onmessage = async (e) => {
  const msg = e.data;
  try {
    if (msg.type === "init") {
      ready = init(msg.indexURL, msg.harnessURL);
      await ready;
      self.postMessage({ type: "ready" });
    } else if (msg.type === "run") {
      const pyodide = await ready;
      const runJson = pyodide.globals.get("run_json");
      const out = runJson(JSON.stringify({ code: msg.code, tests: msg.tests, timeout: null }));
      runJson.destroy();
      self.postMessage({ type: "result", id: msg.id, results: JSON.parse(out) });
    }
  } catch (err) {
    self.postMessage({ type: "fatal", id: msg.id, message: String(err) });
  }
};
