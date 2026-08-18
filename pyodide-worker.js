"use strict";

/*
 * Runs the real Python core in the browser, under Pyodide.
 *
 * This lives in a Web Worker on purpose. Pyodide is synchronous: a scan of a
 * few thousand glyphs would hold the main thread for ten seconds or more, and
 * the progress bar would sit frozen for exactly as long as the user needed
 * reassurance. In a worker the page stays live and events arrive as they
 * happen.
 *
 * Nothing here reimplements anything. It fetches cdf/*.py — the same files the
 * CLI and the local server import — and calls cdf.service.analyze_font.
 */

const PYODIDE_VERSION = "0.28.3";
const PYODIDE_URL = `https://cdn.jsdelivr.net/pyodide/v${PYODIDE_VERSION}/full/`;

// Geometry has to land before the rest. __init__.py is written empty below:
// GitHub Pages runs Jekyll by default, and Jekyll silently drops files whose
// names start with an underscore — so fetching cdf/__init__.py 404s unless a
// hidden .nojekyll made it into the repo.
const CORE_FILES = [
  "geometry.py", "detectors.py", "fontsource.py", "report.py", "service.py",
];

let pyodide = null;
let analyzeFont = null;

function say(type, extra) {
  self.postMessage(Object.assign({ type }, extra || {}));
}

async function boot() {
  if (analyzeFont) return;

  say("status", { text: "Loading the Python runtime…" });
  importScripts(PYODIDE_URL + "pyodide.js");
  pyodide = await loadPyodide({ indexURL: PYODIDE_URL });

  say("status", { text: "Installing fontTools…" });
  await pyodide.loadPackage("micropip");
  const micropip = pyodide.pyimport("micropip");
  await micropip.install("fonttools");

  say("status", { text: "Loading the detectors…" });
  pyodide.FS.mkdirTree("/core/cdf");
  pyodide.FS.writeFile("/core/cdf/__init__.py", "");
  const here = new URL("./", self.location.href);
  const sources = await Promise.all(CORE_FILES.map(async name => {
    const url = new URL("cdf/" + name, here);
    const res = await fetch(url);
    if (!res.ok) {
      throw new Error("Could not load " + url.pathname + " (" + res.status + ")");
    }
    return [name, await res.text()];
  }));
  for (const [name, text] of sources) {
    pyodide.FS.writeFile("/core/cdf/" + name, text);
  }

  pyodide.runPython(`
import sys
if "/core" not in sys.path:
    sys.path.insert(0, "/core")
`);
  analyzeFont = pyodide.pyimport("cdf.service").analyze_font;
  say("ready");
}

async function analyze(buffer, fileName, opts) {
  await boot();

  // Python hands each event over as a JSON string. Converting a dict to a JS
  // object across the bridge would mean proxies the worker has to destroy by
  // hand; a string just crosses postMessage and is done with.
  const emit = (line) => self.postMessage({ type: "event", line });

  const data = pyodide.toPy(new Uint8Array(buffer));
  const options = pyodide.toPy(opts);
  try {
    analyzeFont(data, fileName, options, emitBridge(emit));
  } finally {
    data.destroy();
    options.destroy();
  }
}

function emitBridge(emit) {
  // cdf.service calls emit(dict); wrap it so Python does the serialising.
  return pyodide.runPython(`
import json
def _make(sink):
    def emit(obj):
        sink(json.dumps(obj, ensure_ascii=False))
    return emit
_make
`)(emit);
}

self.onmessage = async (e) => {
  const msg = e.data || {};
  try {
    if (msg.cmd === "boot") {
      await boot();
    } else if (msg.cmd === "analyze") {
      await analyze(msg.buffer, msg.fileName, msg.opts);
      self.postMessage({ type: "finished" });
    }
  } catch (err) {
    self.postMessage({ type: "failed", message: String(err && err.message || err) });
  }
};
