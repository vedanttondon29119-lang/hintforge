(() => {
  "use strict";

  const CSRF_HEADER = { "X-Requested-With": "HintForge" };
  const LEVEL_NAMES = { 1: "Nudge", 2: "Trace", 3: "Killer Case", 4: "Minimal Fix" };
  const LEVEL_PROMPTS = {
    1: (lang, verdict) => `My ${lang} code has an issue (${verdict}). Give me a Level 1 conceptual nudge without spoiling the fix.`,
    2: () => "I'm still stuck. Give me a Level 2 hint to narrow down the suspicious condition or state transition and dry-run it.",
    3: () => "Still can't spot it. Give me a Level 3 minimal killer test case and trace where actual behavior diverges.",
    4: () => "I'm unlocking Level 4. Show only the minimal buggy vs. fixed lines and explain the root cause.",
  };

  const ACE_MODES = {
    "C++": "ace/mode/c_cpp",
    "Python": "ace/mode/python",
  };

  const STARTER_TEMPLATES = {
    cpp_main: {
      lang: "C++",
      code: `#include <bits/stdc++.h>
using namespace std;

int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);

    int n;
    if (!(cin >> n)) return 0;
    vector<long long> a(n);
    for (int i = 0; i < n; i++) cin >> a[i];

    // Write your solution here
    cout << n << "\\n";
    return 0;
}
`,
    },
    cpp_lc: {
      lang: "C++",
      code: `class Solution {
public:
    vector<int> solve(vector<int>& nums, int target) {
        return {};
    }
};
`,
    },
    py_script: {
      lang: "Python",
      code: `import sys

def solve():
    data = sys.stdin.read().split()
    if not data:
        return
    n = int(data[0])
    arr = list(map(int, data[1:1 + n]))
    print(len(arr))

if __name__ == "__main__":
    solve()
`,
    },
    py_lc: {
      lang: "Python",
      code: `class Solution:
    def solve(self, nums: list[int], target: int) -> list[int]:
        return []
`,
    },
  };

  const state = {
    user: null,
    quota: null,
    meta: null,
    authMode: "login",
    activeView: "coach",
    sessionId: null,
    drillId: null,
    selectedLevel: 1,
    reachedLevel: 0,
    messages: [],
    lastSentCode: null,
    firstCode: "",
    l3Code: "",
    runProof: "",
    ranSinceEdit: false,
    dirty: false,
    testCases: [{ stdin: "", expected_output: "" }],
    activeCaseIdx: 0,
    lastSuiteResult: null,
    streaming: false,
    abortCtrl: null,
    sessions: [],
    cards: [],
    focusedCardId: null,
    revealedCardIds: new Set(),
    reviewedTodayCount: 0,
    initialDueCount: 0,
    pendingDeleteKey: null,
    deleteResetTimer: null,
    searchTimer: null,
    draftTimer: null,
    runningSuite: false,
    runSeq: 0,
    cancelPyRun: null,
    openSeq: 0,
    ratingInFlight: false,
    fontSize: 13.5,
    wordWrap: false,
    swSec: 0,
    swRunning: false,
    swTimer: null,
  };

  const $ = (id) => document.getElementById(id);
  let editor = null;
  let authChannel = null;
  let suppressCodeChange = false;
  let pyWorker = null;
  let pyWorkerReady = false;

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function toast(msg, type = "ok") {
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    $("toast-root").appendChild(el);
    setTimeout(() => el.remove(), 3400);
  }

  function normalizeLang(lang) {
    return lang === "Python" ? "Python" : "C++";
  }

  function unlockBaselineFor(lvl) {
    return lvl >= 4 ? (state.l3Code || state.lastSentCode || state.firstCode || "") : (state.firstCode || "");
  }

  function hasEditedForLevel(lvl) {
    const cur = getCode().trim();
    const base = unlockBaselineFor(lvl).trim();
    return Boolean(cur && base && cur !== base);
  }

  function isLevelUnlocked(lvl) {
    if (lvl <= 1) return true;
    if (lvl > state.reachedLevel + 1) return false;
    if (state.drillId) return true;
    if (lvl >= 3 && lvl > state.reachedLevel) {
      return hasEditedForLevel(lvl) && state.ranSinceEdit && Boolean(state.runProof);
    }
    return true;
  }

  function levelLockReason(lvl) {
    if (lvl <= 1) return "";
    if (lvl > state.reachedLevel + 1) return `Complete Level ${lvl - 1} first.`;
    if (state.drillId) return "";
    if (lvl >= 3 && lvl > state.reachedLevel) {
      if (!hasEditedForLevel(lvl)) {
        return lvl >= 4
          ? "Edit your code using the Level 3 killer case first."
          : "Edit your code from your initial attempt first.";
      }
      if (!state.ranSinceEdit || !state.runProof) {
        return "Press Run Tests on your edited code to unlock.";
      }
    }
    return "";
  }

  function setDirty(flag) {
    state.dirty = Boolean(flag && state.sessionId);
    const btn = $("btn-save-session");
    btn.classList.toggle("hidden", !state.sessionId);
    btn.textContent = state.dirty ? "Save \u2022" : "Save";
  }

  function getByok() {
    try { return (sessionStorage.getItem("hf_byok_gemini") || "").trim(); } catch (_) { return ""; }
  }

  function draftKey() {
    return state.user ? `hf_draft_${state.user.workspace_id || state.user.id}` : null;
  }

  function saveDraft() {
    const key = draftKey();
    if (!key) return;
    try {
      localStorage.setItem(
        key,
        JSON.stringify({
          title: $("inp-title").value,
          lang: normalizeLang($("inp-lang").value),
          verdict: $("inp-verdict").value,
          constraints: $("inp-constraints").value,
          statement: $("inp-statement").value,
          code: getCode(),
          testCases: state.testCases,
        })
      );
    } catch (_) {}
  }

  function scheduleDraftSave() {
    clearTimeout(state.draftTimer);
    state.draftTimer = setTimeout(saveDraft, 450);
  }

  function clearDraft() {
    clearTimeout(state.draftTimer);
    const key = draftKey();
    if (!key) return;
    try { localStorage.removeItem(key); } catch (_) {}
  }

  function restoreDraftIfEmpty() {
    const key = draftKey();
    if (!key || state.sessionId || getCode().trim()) return;
    try {
      const raw = localStorage.getItem(key);
      if (!raw) return;
      const d = JSON.parse(raw);
      if (d.title) $("inp-title").value = d.title;
      const lang = normalizeLang(d.lang);
      $("inp-lang").value = lang;
      setEditorMode(lang);
      if (d.verdict) $("inp-verdict").value = d.verdict;
      if (d.constraints) $("inp-constraints").value = d.constraints;
      if (d.statement) $("inp-statement").value = d.statement;
      if (d.code) setCode(d.code, { silent: true });
      if (Array.isArray(d.testCases) && d.testCases.length) state.testCases = d.testCases.slice(0, 10);
      updateStatementDot();
    } catch (_) {}
  }

  function loadEditorPrefs() {
    try {
      const fs = parseFloat(localStorage.getItem("hf_font_size") || "13.5");
      if (fs >= 11 && fs <= 22) state.fontSize = fs;
      state.wordWrap = localStorage.getItem("hf_word_wrap") === "1";
    } catch (_) {}
  }

  function applyEditorPrefs() {
    if (editor) {
      editor.setFontSize(`${state.fontSize}px`);
      editor.session.setUseWrapMode(state.wordWrap);
    }
    $("code-fallback").style.fontSize = `${state.fontSize}px`;
    $("btn-word-wrap").classList.toggle("active-toggle", state.wordWrap);
    try {
      localStorage.setItem("hf_font_size", String(state.fontSize));
      localStorage.setItem("hf_word_wrap", state.wordWrap ? "1" : "0");
    } catch (_) {}
  }

  function authHeaders(extra = {}) {
    const headers = { ...CSRF_HEADER, ...extra };
    const byok = getByok();
    if (byok) headers["X-User-Gemini-Key"] = byok;
    return headers;
  }

  async function api(url, opts = {}) {
    const headers = authHeaders(opts.headers || {});
    if (opts.body && !(opts.body instanceof FormData)) {
      headers["Content-Type"] = "application/json";
    }
    const res = await fetch(url, { ...opts, headers, credentials: "same-origin" });
    if (res.status === 401 && !url.startsWith("/api/auth/")) {
      showAuth();
      throw new Error("Session expired. Please sign in again.");
    }
    if (!res.ok) {
      let detail = `Request failed (${res.status})`;
      try {
        const data = await res.json();
        detail = Array.isArray(data.detail)
          ? data.detail.map((e) => e.msg).join("; ")
          : (data.detail || detail);
      } catch (_) {}
      throw new Error(detail);
    }
    return res.json();
  }

  async function downloadExport(format) {
    try {
      const res = await fetch(`/api/vault/export?format=${format}`, {
        headers: authHeaders(),
        credentials: "same-origin",
      });
      if (res.status === 401) {
        showAuth();
        return toast("Session expired. Sign in to export.", "err");
      }
      if (!res.ok) throw new Error(`Export failed (${res.status})`);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = format === "csv" ? "hintforge_anki.csv" : "hintforge_vault.md";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      toast(`Downloaded ${a.download}`);
    } catch (err) {
      toast(err.message, "err");
    }
  }

  if (window.DOMPurify) {
    DOMPurify.addHook("afterSanitizeAttributes", (node) => {
      if (node.tagName === "A" && node.hasAttribute("href")) {
        node.setAttribute("target", "_blank");
        node.setAttribute("rel", "noopener noreferrer");
      }
    });
  }

  function sanitizeHtml(rawHtml) {
    if (window.DOMPurify) {
      return DOMPurify.sanitize(rawHtml, {
        USE_PROFILES: { html: true },
        FORBID_TAGS: ["style", "iframe", "object", "embed", "form", "input", "button", "textarea", "select"],
        FORBID_ATTR: ["style", "id", "name"],
      });
    }
    return esc(rawHtml);
  }

  function renderMd(text, enhanceCode = false) {
    if (!window.marked || !window.DOMPurify) return `<p style="white-space:pre-wrap">${esc(text || "")}</p>`;
    const raw = marked.parse(text || "");
    const clean = sanitizeHtml(raw);
    if (!enhanceCode) return clean;

    const wrap = document.createElement("div");
    wrap.innerHTML = clean;
    wrap.querySelectorAll("pre").forEach((pre) => {
      const codeEl = pre.querySelector("code");
      if (codeEl && window.hljs) hljs.highlightElement(codeEl);
      const langClass = codeEl?.className.match(/language-([a-z0-9_+#-]+)/i);
      const langLabel = langClass ? langClass[1] : "text";

      const box = document.createElement("div");
      box.className = "code-block";
      box.innerHTML =
        `<div class="code-block-head">` +
        `<span>${esc(langLabel)}</span>` +
        `<div class="code-block-actions">` +
        `<button class="code-add-test-btn" type="button" title="Add block as a new test case">+ Test</button>` +
        `<button class="code-copy-btn" type="button">Copy</button>` +
        `</div></div>`;
      pre.replaceWith(box);
      box.appendChild(pre);
    });
    return wrap.innerHTML;
  }

  function detectExecutionMode(lang, code) {
    const cleanLang = normalizeLang(lang);
    const trimmed = (code || "").trim();
    if (!trimmed) return "Standalone";
    if (cleanLang === "C++") {
      if (/\bmain\s*\(/.test(trimmed)) return "Standalone";
      if (/\bclass\s+Solution\b/.test(trimmed)) return "LeetCode Auto-Wrap";
      return "Standalone";
    }
    if (/\bclass\s+Solution\b/.test(trimmed)) return "LeetCode Auto-Wrap";
    return "Standalone";
  }

  function updateExecutionStatus() {
    const lang = normalizeLang($("inp-lang").value);
    const mode = detectExecutionMode(lang, getCode());
    $("editor-status-lang").textContent = lang;
    $("editor-status-mode").textContent = mode;
    $("editor-status-engine").textContent = lang === "Python" ? "Python / Pyodide" : "G++20 / Sandbox";
  }

  function checkLanguageMismatch() {
    const bar = $("lang-mismatch-bar");
    const code = getCode().trim();
    const cur = normalizeLang($("inp-lang").value);
    if (!code) {
      bar.classList.add("hidden");
      return;
    }
    const looksCpp = /#include\s*<|\bint\s+main\s*\(|\bvector\s*<|\bstd::/.test(code);
    const looksPy = /^\s*(def\s+\w+\s*\(|import\s+\w+|from\s+\w+\s+import|elif\s+)/m.test(code) && !/#include/.test(code);
    let suggested = null;
    if (cur === "C++" && looksPy && !looksCpp) suggested = "Python";
    else if (cur === "Python" && looksCpp && !looksPy) suggested = "C++";

    if (!suggested) {
      bar.classList.add("hidden");
      return;
    }
    bar.innerHTML = `<span>This looks like <strong>${suggested}</strong> code, but <strong>${cur}</strong> is selected.</span><button id="btn-switch-lang" class="btn btn-amber btn-xs" type="button">Switch to ${suggested}</button>`;
    bar.classList.remove("hidden");
    $("btn-switch-lang").addEventListener("click", () => {
      setEditorMode(suggested);
      bar.classList.add("hidden");
      scheduleDraftSave();
      toast(`Switched language to ${suggested}`);
    });
  }

  function clearEditorAnnotations() {
    if (editor) editor.session.clearAnnotations();
  }

  function applyErrorAnnotations(errText, lang) {
    if (!editor || !errText) return;
    const notes = [];
    const lines = String(errText).split("\n");
    if (lang === "C++") {
      const re = /(?:solution\.cpp|main\.cpp):(\d+):(?:\d+:)?\s*(error|warning):\s*(.+)/i;
      lines.forEach((ln) => {
        const m = ln.match(re);
        if (m) notes.push({ row: Math.max(0, Number(m[1]) - 1), column: 0, text: m[3].trim(), type: m[2].toLowerCase() === "warning" ? "warning" : "error" });
      });
    } else {
      const re = /line\s+(\d+)/i;
      const m = errText.match(re);
      if (m) notes.push({ row: Math.max(0, Number(m[1]) - 1), column: 0, text: lines[lines.length - 1] || errText, type: "error" });
    }
    editor.session.setAnnotations(notes);
  }

  function onCodeChanged() {
    if (suppressCodeChange) return;
    state.drillId = null;
    state.runProof = "";
    state.ranSinceEdit = false;
    setDirty(true);
    clearEditorAnnotations();
    updateExecutionStatus();
    checkLanguageMismatch();
    updateFirstDiffButton();
    updateCoachControls();
    updateGuide();
    scheduleDraftSave();
  }

  function initEditor() {
    if (editor) return;
    loadEditorPrefs();
    if (!window.ace) {
      $("code-editor").classList.add("hidden");
      $("code-fallback").classList.remove("hidden");
      applyEditorPrefs();
      return;
    }
    ace.config.set("basePath", "https://cdnjs.cloudflare.com/ajax/libs/ace/1.45.2/");
    editor = ace.edit("code-editor");
    editor.setTheme("ace/theme/tomorrow_night");
    editor.session.setMode("ace/mode/c_cpp");
    editor.setOptions({
      fontFamily: '"JetBrains Mono", Consolas, monospace',
      fontSize: `${state.fontSize}px`,
      tabSize: 4,
      useSoftTabs: true,
      showPrintMargin: false,
      scrollPastEnd: 0.3,
    });
    applyEditorPrefs();
    editor.commands.addCommand({
      name: "runSuite",
      bindKey: { win: "Ctrl-Enter", mac: "Command-Enter" },
      exec: () => runSuite(false),
    });
    editor.selection.on("changeCursor", () => {
      const pos = editor.getCursorPosition();
      $("editor-status-cursor").textContent = `Ln ${pos.row + 1}, Col ${pos.column + 1}`;
    });
    editor.session.on("change", onCodeChanged);
  }

  function getCode() {
    return editor ? editor.getValue() : $("code-fallback").value;
  }

  function setCode(val, { silent = false } = {}) {
    const nextVal = val || "";
    if (editor) {
      const prev = suppressCodeChange;
      suppressCodeChange = silent;
      try {
        editor.setValue(nextVal, -1);
      } finally {
        suppressCodeChange = prev;
      }
    } else {
      $("code-fallback").value = nextVal;
      if (!silent) onCodeChanged();
    }
    clearEditorAnnotations();
    updateExecutionStatus();
    checkLanguageMismatch();
    updateFirstDiffButton();
  }

  function setEditorMode(lang) {
    const cleanLang = normalizeLang(lang);
    $("inp-lang").value = cleanLang;
    if (editor) editor.session.setMode(ACE_MODES[cleanLang] || "ace/mode/c_cpp");
    updateExecutionStatus();
    checkLanguageMismatch();
  }

  function updateStatementDot() {
    $("stmt-dot").classList.toggle("hidden", !$("inp-statement").value.trim());
    updateGuide();
  }

  function makeDiffText(beforeText, afterText) {
    const a = String(beforeText || "").split("\n");
    const b = String(afterText || "").split("\n");
    const m = a.length;
    const n = b.length;
    const lines = ["--- initial submission", "+++ current code"];

    if (m * n > 250000) {
      const maxLen = Math.max(m, n);
      let diffs = 0;
      for (let i = 0; i < maxLen; i++) {
        if (a[i] === b[i]) continue;
        diffs += 1;
        if (a[i] !== undefined) lines.push(`-${a[i]}`);
        if (b[i] !== undefined) lines.push(`+${b[i]}`);
      }
      return diffs ? lines.join("\n") : "(No differences from initial submission)";
    }

    const dp = Array.from({ length: m + 1 }, () => new Uint16Array(n + 1));
    for (let i = m - 1; i >= 0; i--) {
      for (let j = n - 1; j >= 0; j--) {
        dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
      }
    }

    let i = 0;
    let j = 0;
    let diffs = 0;
    while (i < m || j < n) {
      if (i < m && j < n && a[i] === b[j]) {
        lines.push(` ${a[i]}`);
        i += 1;
        j += 1;
      } else if (j < n && (i === m || dp[i][j + 1] >= dp[i + 1][j])) {
        lines.push(`+${b[j]}`);
        j += 1;
        diffs += 1;
      } else {
        lines.push(`-${a[i]}`);
        i += 1;
        diffs += 1;
      }
    }
    return diffs ? lines.join("\n") : "(No differences from initial submission)";
  }

  function updateFirstDiffButton() {
    const show = Boolean(state.firstCode && getCode().trim() && getCode().trim() !== state.firstCode.trim());
    $("btn-view-first-diff").classList.toggle("hidden", !show);
  }

  function initResizer() {
    const resizer = $("pane-resizer");
    const split = $("ide-split");
    const leftPane = $("pane-code");
    const rightPane = $("pane-coach");
    let dragging = false;

    resizer.addEventListener("mousedown", (e) => {
      dragging = true;
      resizer.classList.add("dragging");
      document.body.style.cursor = "col-resize";
      e.preventDefault();
    });

    window.addEventListener("mousemove", (e) => {
      if (!dragging) return;
      const rect = split.getBoundingClientRect();
      const pct = Math.min(72, Math.max(28, ((e.clientX - rect.left) / rect.width) * 100));
      leftPane.style.flex = `0 0 ${pct}%`;
      rightPane.style.flex = `1 1 ${100 - pct}%`;
      if (editor) editor.resize();
    });

    window.addEventListener("mouseup", () => {
      if (!dragging) return;
      dragging = false;
      resizer.classList.remove("dragging");
      document.body.style.cursor = "";
    });
  }

  // --- Lightweight Practice Stopwatch ---
  function renderStopwatch() {
    const mins = String(Math.floor(state.swSec / 60)).padStart(2, "0");
    const secs = String(state.swSec % 60).padStart(2, "0");
    const el = $("btn-stopwatch");
    el.textContent = `${mins}:${secs}`;
    el.classList.toggle("running", state.swRunning);
  }

  $("btn-stopwatch").addEventListener("click", () => {
    if (state.swRunning) {
      clearInterval(state.swTimer);
      state.swRunning = false;
    } else {
      state.swRunning = true;
      state.swTimer = setInterval(() => { state.swSec += 1; renderStopwatch(); }, 1000);
    }
    renderStopwatch();
  });

  $("btn-stopwatch").addEventListener("dblclick", () => {
    clearInterval(state.swTimer);
    state.swRunning = false;
    state.swSec = 0;
    renderStopwatch();
  });

  // --- Persistent Warm Browser Pyodide v0.27.8 Fallback ---
  const PY_WORKER_SRC = `
    importScripts("https://cdn.jsdelivr.net/pyodide/v0.27.8/full/pyodide.js");
    const PY_HARNESS = [
      "import io, sys, json, traceback",
      "_out, _err = io.StringIO(), io.StringIO()",
      "_old = sys.stdin, sys.stdout, sys.stderr",
      "sys.stdin, sys.stdout, sys.stderr = io.StringIO(__hf_in), _out, _err",
      "_status = 'OK'",
      "try:",
      "    exec(compile(__hf_code, 'main.py', 'exec'), {'__name__': '__main__'})",
      "except SystemExit as exc:",
      "    _status = 'OK' if exc.code in (None, 0) else 'Runtime Error'",
      "except BaseException:",
      "    _status = 'Runtime Error'",
      "    traceback.print_exc(file=_err)",
      "finally:",
      "    sys.stdin, sys.stdout, sys.stderr = _old",
      "json.dumps({'status': _status, 'stdout': _out.getvalue()[:20000], 'stderr': _err.getvalue()[:8000]})",
    ].join(String.fromCharCode(10));
    const pyReady = loadPyodide();
    pyReady.then(() => self.postMessage({ type: "ready" }), (e) => self.postMessage({ type: "fatal", error: String(e) }));
    self.onmessage = async (e) => {
      const { code, stdin } = e.data;
      try {
        const py = await pyReady;
        py.globals.set("__hf_code", code);
        py.globals.set("__hf_in", stdin);
        const t0 = performance.now();
        const parsed = JSON.parse(py.runPython(PY_HARNESS));
        self.postMessage({ type: "result", result: { ...parsed, runtime_ms: Math.round(performance.now() - t0) } });
      } catch (err) {
        self.postMessage({ type: "fatal", error: String(err) });
      }
    };
  `;

  function resetPyWorker() {
    if (pyWorker) {
      pyWorker.onmessage = null;
      pyWorker.onerror = null;
      pyWorker.terminate();
      pyWorker = null;
    }
    pyWorkerReady = false;
  }

  function runPythonInBrowser(code, testCases, timeoutMs = 4000) {
    return new Promise((resolve, reject) => {
      let worker = pyWorker;
      const isWarm = Boolean(worker && pyWorkerReady);
      if (!worker) {
        try {
          const blobUrl = URL.createObjectURL(new Blob([PY_WORKER_SRC], { type: "application/javascript" }));
          worker = new Worker(blobUrl);
          URL.revokeObjectURL(blobUrl);
          pyWorker = worker;
          pyWorkerReady = false;
        } catch (err) {
          reject(err);
          return;
        }
      }

      const results = [];
      let timer = null;
      let settled = false;

      const finish = (error, killWorker = false) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        if (killWorker) {
          resetPyWorker();
        } else if (pyWorker === worker) {
          worker.onmessage = null;
          worker.onerror = null;
        }
        state.cancelPyRun = null;
        if (error) return reject(error);
        const passed = results.filter((r) => r.status === "AC" || r.status === "OK").length;
        resolve({ compile_status: "OK", compile_stderr: "", passed, total: testCases.length, results });
      };
      state.cancelPyRun = () => finish(new DOMException("Run cancelled", "AbortError"), true);

      const record = (r) => {
        const i = results.length;
        const tc = testCases[i];
        const norm = (s) => String(s || "").trim().split("\n").map((l) => l.trimEnd()).join("\n");
        let status = r.status;
        if (status === "OK" && String(tc.expected_output || "").trim()) {
          status = norm(r.stdout) === norm(tc.expected_output) ? "AC" : "WA";
        }
        results.push({
          index: i + 1, status, stdin: tc.stdin, stdout: r.stdout,
          expected_output: tc.expected_output, stderr: r.stderr, runtime_ms: r.runtime_ms,
        });
      };

      const onTimeout = () => {
        record({ status: "TLE", stdout: "", stderr: "Timed out in browser WASM sandbox.", runtime_ms: timeoutMs });
        while (results.length < testCases.length) {
          record({ status: "Skipped", stdout: "", stderr: "Not run: an earlier case timed out.", runtime_ms: 0 });
        }
        finish(null, true);
      };

      const runNext = () => {
        if (results.length >= testCases.length) return finish(null, false);
        const stdin = String(testCases[results.length].stdin || "").replace(/\r\n?/g, "\n");
        clearTimeout(timer);
        timer = setTimeout(onTimeout, timeoutMs);
        worker.postMessage({ code, stdin });
      };

      worker.onmessage = (e) => {
        if (settled) return;
        if (e.data.type === "ready") {
          pyWorkerReady = true;
          return runNext();
        }
        if (e.data.type === "fatal") return finish(new Error(e.data.error), true);
        record(e.data.result);
        runNext();
      };
      worker.onerror = (err) => finish(new Error(err.message || "Pyodide worker failed"), true);

      if (isWarm) runNext();
      else timer = setTimeout(() => finish(new Error("Python runtime took too long to load."), true), 60000);
    });
  }

  // --- Auth & Multi-Tab Sync ---
  function initBroadcast() {
    if (!("BroadcastChannel" in window)) return;
    authChannel = new BroadcastChannel("hintforge_auth");
    authChannel.onmessage = (e) => {
      if (e.data?.type === "logout" || e.data?.type === "login") {
        wipeLocalSecrets();
        window.location.reload();
      }
    };
  }

  function wipeLocalSecrets() {
    abortActiveStream();
    resetPyWorker();
    clearDraft();
    state.user = null;
    try { sessionStorage.removeItem("hf_byok_gemini"); } catch (_) {}
  }

  function hideBootLoader() {
    $("boot-loader")?.classList.add("hidden");
  }

  function showAuth() {
    hideBootLoader();
    abortActiveStream();
    $("auth-overlay").classList.remove("hidden");
    $("app-shell").classList.add("hidden");
    syncAuthModeUi();
  }

  function formatResetTime(sec) {
    if (typeof sec !== "number" || sec <= 0) return "";
    const hrs = Math.floor(sec / 3600);
    const mins = Math.floor((sec % 3600) / 60);
    return `Resets in ${hrs}h ${mins}m`;
  }

  function updateQuotaPill(quota) {
    if (!quota) return;
    state.quota = quota;
    const pill = $("quota-pill");
    pill.textContent = getByok() ? "BYOK" : `${quota.remaining}/${quota.limit} left`;
    const resetNote = formatResetTime(quota.resets_in_seconds);
    pill.title = getByok() ? "Using your personal Gemini API key" : `Daily AI hints remaining${resetNote ? ` · ${resetNote}` : ""}`;
  }

  function syncAuthModeUi() {
    const isReg = state.authMode === "register";
    $("tab-login").classList.toggle("active", !isReg);
    $("tab-register").classList.toggle("active", isReg);
    $("auth-username-wrap").classList.toggle("hidden", !isReg);
    $("auth-keep-demo-wrap").classList.toggle("hidden", !(isReg && state.user?.is_demo));
    $("auth-password").minLength = isReg ? 8 : 1;
    $("auth-submit").textContent = isReg ? "Create Account" : "Sign In";
    $("auth-error").classList.add("hidden");
  }

  async function enterApp(user, quota) {
    hideBootLoader();
    if (state.user && state.user.workspace_id !== user.workspace_id) {
      resetSession();
      state.revealedCardIds.clear();
    }
    state.user = user;
    $("auth-overlay").classList.add("hidden");
    $("app-shell").classList.remove("hidden");
    $("user-pill").textContent = user.is_demo ? "demo sandbox" : user.username;
    $("account-delete-section").classList.toggle("hidden", Boolean(user.is_demo));
    updateQuotaPill(quota);
    if (window.matchMedia("(max-width: 1024px)").matches) $("sidebar").classList.add("collapsed");

    initEditor();
    await loadMeta();
    restoreDraftIfEmpty();
    await Promise.all([loadSessions(), loadCards(), loadAnalytics()]);
    renderTestCases();
    renderChat();
    updateCoachControls();
    updateGuide();
    switchSubtab(getCode().trim() ? "code" : "problem");
    if (editor) editor.resize();
  }

  async function bootstrap() {
    initBroadcast();
    initResizer();
    syncAuthModeUi();
    const coldTimer = setTimeout(() => {
      const msg = $("boot-loader-msg");
      if (msg) msg.textContent = "Waking up free-tier server, hang tight\u2026";
    }, 4000);
    try {
      const data = await api("/api/auth/me");
      clearTimeout(coldTimer);
      await enterApp(data.user, data.quota);
    } catch (_) {
      clearTimeout(coldTimer);
      showAuth();
    }
  }

  // --- Meta & Example Drills ---
  function fillSelect(el, items, includeAll = false) {
    el.innerHTML = "";
    if (includeAll) {
      const opt = document.createElement("option");
      opt.value = "All";
      opt.textContent = "All";
      el.appendChild(opt);
    }
    (items || []).forEach((v) => {
      const opt = document.createElement("option");
      opt.value = v;
      opt.textContent = v;
      el.appendChild(opt);
    });
  }

  async function loadMeta() {
    if (state.meta) return;
    const meta = await api("/api/meta");
    state.meta = meta;

    fillSelect($("inp-lang"), meta.languages);
    fillSelect($("inp-verdict"), meta.verdicts);
    fillSelect($("filter-topic"), meta.topics, true);
    fillSelect($("filter-bug"), meta.bug_categories, true);
    fillSelect($("card-topic"), meta.topics);
    fillSelect($("card-bug"), meta.bug_categories);
    fillSelect($("card-lang"), meta.languages);

    const picker = $("drill-picker");
    picker.innerHTML = `<option value="">Examples...</option>`;
    (meta.drills || []).forEach((d) => {
      const opt = document.createElement("option");
      opt.value = d.id;
      opt.textContent = `${d.title} (${d.language})`;
      picker.appendChild(opt);
    });

    const provs = (meta.providers || []).length ? meta.providers.join(" \u2192 ") : "None";
    $("settings-system-info").textContent = `Storage: ${meta.storage} \u00b7 AI Pool: ${provs}`;
  }

  function loadDrill(drillId) {
    const drill = state.meta?.drills.find((d) => d.id === drillId);
    if (!drill) return;
    resetSession();
    state.drillId = drill.id;
    state.firstCode = drill.code_snippet || "";
    $("inp-title").value = drill.title;
    $("inp-lang").value = normalizeLang(drill.language);
    $("inp-verdict").value = drill.verdict;
    $("inp-constraints").value = drill.constraints || "";
    $("inp-statement").value = drill.problem_statement || "";
    setCode(drill.code_snippet, { silent: true });
    setEditorMode(drill.language);
    state.lastSentCode = drill.code_snippet;
    state.testCases = (drill.test_cases || [{ stdin: "", expected_output: "" }]).map((tc) => ({ ...tc }));
    state.activeCaseIdx = 0;
    updateStatementDot();
    updateFirstDiffButton();
    renderTestCases();
    updateCoachControls();
    updateGuide();
    switchView("coach");
    switchSubtab("code");
    toast(`Loaded example: ${drill.title}`);
  }

  // --- Sessions ---
  function abortActiveStream() {
    if (state.abortCtrl) {
      state.abortCtrl.abort();
      state.abortCtrl = null;
    }
    state.streaming = false;
    state.runSeq += 1;
    state.cancelPyRun?.();
    state.runningSuite = false;
    $("btn-run-suite").disabled = false;
    $("btn-run-one").disabled = false;
  }

  function resetSession(wipeDraft = false) {
    abortActiveStream();
    if (wipeDraft) clearDraft();
    state.sessionId = null;
    state.drillId = null;
    state.selectedLevel = 1;
    state.reachedLevel = 0;
    state.messages = [];
    state.lastSentCode = null;
    state.firstCode = "";
    state.l3Code = "";
    state.runProof = "";
    state.ranSinceEdit = false;
    state.lastSuiteResult = null;
    state.testCases = [{ stdin: "", expected_output: "" }];
    state.activeCaseIdx = 0;
    setDirty(false);

    $("inp-title").value = "";
    $("inp-constraints").value = "";
    $("inp-statement").value = "";
    $("inp-lang").value = state.meta?.languages?.[0] || "C++";
    $("inp-verdict").value = state.meta?.verdicts?.[0] || "Wrong Output / WA";
    $("template-picker").value = "";
    setCode("", { silent: true });
    setEditorMode($("inp-lang").value);
    updateStatementDot();
    updateFirstDiffButton();
    $("compile-error-box").classList.add("hidden");
    $("solved-banner").classList.add("hidden");
    $("btn-send-failure").classList.add("hidden");
    $("runner-summary").textContent = "Ready";
    renderTestCases();
    renderChat();
    updateCoachControls();
    updateGuide();
    renderSessions();
  }

  async function saveCurrentSession(silent = false) {
    if (!state.sessionId) return;
    try {
      const res = await api(`/api/sessions/${state.sessionId}`, {
        method: "PATCH",
        body: JSON.stringify({
          title: $("inp-title").value,
          language: normalizeLang($("inp-lang").value),
          verdict: $("inp-verdict").value,
          constraints: $("inp-constraints").value,
          problem_statement: $("inp-statement").value,
          code_snippet: getCode(),
          test_cases: state.testCases,
        }),
      });
      if (res.title && !$("inp-title").value.trim()) $("inp-title").value = res.title;
      setDirty(false);
      loadSessions();
      if (!silent) toast("Session saved (0 quota used)");
    } catch (err) {
      if (!silent) toast(err.message, "err");
    }
  }

  async function loadSessions() {
    const data = await api("/api/sessions?limit=100");
    state.sessions = data.sessions || [];
    renderSessions();
  }

  function renderSessions() {
    const list = $("sessions-list");
    const q = ($("sidebar-search")?.value || "").trim().toLowerCase();
    const filtered = q
      ? state.sessions.filter((s) => `${s.title} ${s.language}`.toLowerCase().includes(q))
      : state.sessions;
    if (!filtered.length) {
      list.innerHTML = `<div class="session-meta" style="padding:8px 4px">${q ? "No matching sessions." : "No saved sessions yet."}</div>`;
      return;
    }
    list.innerHTML = filtered
      .map((s) => {
        const key = `sess:${s.id}`;
        const confirming = state.pendingDeleteKey === key;
        const lang = normalizeLang(s.language);
        return `
        <div class="session-item ${s.id === state.sessionId ? "active" : ""}" data-id="${s.id}">
          <div class="session-info">
            <div class="session-title">${esc(s.title)}</div>
            <div class="session-meta">${esc(lang)} \u00b7 L${s.hint_level}</div>
          </div>
          <button class="session-del ${confirming ? "confirming" : ""}" data-del="${s.id}" title="Delete session">${confirming ? "Sure?" : "\u2715"}</button>
        </div>`;
      })
      .join("");
  }

  async function openSession(id) {
    abortActiveStream();
    const seq = ++state.openSeq;
    try {
      const s = await api(`/api/sessions/${id}`);
      if (seq !== state.openSeq) return;
      state.sessionId = s.id;
      state.drillId = null;
      state.messages = s.messages || [];
      state.reachedLevel = Number(s.reached_level ?? (state.messages.length ? (s.hint_level || 1) : 0));
      state.selectedLevel = Math.max(1, Math.min(4, s.hint_level || state.reachedLevel || 1));
      state.lastSentCode = s.code_snippet || "";
      state.firstCode = s.first_code || s.code_snippet || "";
      state.l3Code = s.l3_code || "";
      state.runProof = "";
      state.ranSinceEdit = false;
      state.lastSuiteResult = null;
      state.testCases = Array.isArray(s.test_cases) && s.test_cases.length
        ? s.test_cases
        : [{ stdin: "", expected_output: "" }];
      state.activeCaseIdx = 0;

      $("inp-title").value = s.title || "";
      $("inp-lang").value = normalizeLang(s.language);
      $("inp-verdict").value = s.verdict || state.meta?.verdicts?.[0] || "Wrong Output / WA";
      $("inp-constraints").value = s.constraints || "";
      $("inp-statement").value = s.problem_statement || "";
      setCode(s.code_snippet || "", { silent: true });
      setEditorMode($("inp-lang").value);
      setDirty(false);
      updateStatementDot();
      updateFirstDiffButton();
      $("compile-error-box").classList.add("hidden");
      $("solved-banner").classList.add("hidden");
      $("btn-send-failure").classList.add("hidden");
      $("runner-summary").textContent = "Ready";
      renderTestCases();
      renderChat();
      updateCoachControls();
      updateGuide();
      renderSessions();
      switchView("coach");
      switchSubtab("code");
    } catch (err) {
      toast(err.message, "err");
    }
  }

  // --- Compact Tabbed Test Suite & Multiline WA Diff ---
  function visualizeWs(s) {
    return String(s ?? "").replace(/ /g, "\u00b7").replace(/\t/g, "\u2192");
  }

  function renderWaDiff(expected, actual) {
    const expLines = String(expected || "").trim().split("\n").map((l) => l.trimEnd());
    const actLines = String(actual || "").trim().split("\n").map((l) => l.trimEnd());
    const maxLen = Math.max(expLines.length, actLines.length);
    let idx = 0;
    for (; idx < maxLen; idx++) {
      if ((expLines[idx] ?? "") !== (actLines[idx] ?? "")) break;
    }
    const eLine = expLines[idx] ?? "(missing line)";
    const aLine = actLines[idx] ?? "(missing line)";
    const wsOnly = eLine.trim() === aLine.trim() && eLine !== aLine;
    return `
      <div class="wa-compare">
        <div class="wa-mismatch-head">First mismatch at line ${idx + 1}${wsOnly ? " (whitespace difference)" : ""}</div>
        <div class="wa-line-exp">Expected: ${esc(wsOnly ? visualizeWs(eLine) : eLine)}</div>
        <div class="wa-line-act">Actual:   ${esc(wsOnly ? visualizeWs(aLine) : aLine)}</div>
      </div>`;
  }

  function renderTestCases() {
    if (state.activeCaseIdx >= state.testCases.length) {
      state.activeCaseIdx = Math.max(0, state.testCases.length - 1);
    }
    const results = state.lastSuiteResult?.results || [];

    $("tc-tabs").innerHTML =
      state.testCases
        .map((_, i) => {
          const r = results[i];
          const dotCls = !r ? "" : (r.status === "AC" || r.status === "OK" ? "ac" : (r.status === "TLE" || r.status === "Skipped" ? "tle" : "wa"));
          const active = i === state.activeCaseIdx ? "active" : "";
          const rm = state.testCases.length > 1 ? `<span class="tc-tab-rm" data-rm="${i}" title="Remove case">\u2715</span>` : "";
          return `<button class="tc-tab ${active}" data-case="${i}" type="button"><span class="tc-dot ${dotCls}"></span>Case ${i + 1}${rm}</button>`;
        })
        .join("") +
      (state.testCases.length < 10 ? `<button id="btn-add-case-inline" class="tc-tab-add" type="button">+ Add</button>` : "");

    const idx = state.activeCaseIdx;
    const tc = state.testCases[idx];
    const res = results[idx];
    let resHtml = "";
    if (res) {
      const cls = res.status === "AC" || res.status === "OK" ? "badge-ac" : (res.status === "TLE" || res.status === "Skipped" ? "badge-tle" : "badge-wa");
      const outText = res.stdout ? `stdout:\n${res.stdout}` : "(no stdout)";
      const waHtml = res.status === "WA" && String(res.expected_output || "").trim()
        ? renderWaDiff(res.expected_output, res.stdout)
        : "";
      const stderrHtml = res.stderr
        ? `<details class="stderr-details" ${res.status === "Runtime Error" ? "open" : ""}><summary>Debug Output (stderr)</summary><pre>${esc(res.stderr)}</pre></details>`
        : "";

      resHtml = `
        <div class="tc-result-bar">
          <div class="tc-result-head">
            <span class="badge ${cls}">${esc(res.status)}</span>
            <span style="color:var(--dim)">${res.runtime_ms} ms</span>
          </div>
          <pre class="tc-result-pre">${esc(outText)}</pre>
          ${waHtml}
          ${stderrHtml}
        </div>`;
    }

    $("tc-editor-wrap").innerHTML = `
      <div class="tc-grid">
        <div>
          <div class="tc-field-label"><span>stdin</span></div>
          <textarea class="tc-stdin" data-idx="${idx}" rows="2" placeholder="LeetCode Solution: one argument per line, e.g. [1,2,3]. Standalone: as stdin reads it">${esc(tc.stdin)}</textarea>
        </div>
        <div>
          <div class="tc-field-label"><span>expected stdout (optional)</span></div>
          <textarea class="tc-exp" data-idx="${idx}" rows="2" placeholder="Expected output...">${esc(tc.expected_output)}</textarea>
        </div>
      </div>
      ${resHtml}`;
  }

  function updateSolvedBanner(data, singleCaseOnly = false) {
    const resList = data?.results || [];
    const hasExpected = resList.some((r) => String(r.expected_output || "").trim().length > 0);
    const allPass = !singleCaseOnly && data?.compile_status === "OK" && resList.length > 0 && hasExpected && data.passed === data.total;
    $("solved-banner").classList.toggle("hidden", !allPass);
    if (allPass && state.sessionId) saveCurrentSession(true);
  }

  async function runSuite(singleCaseOnly = false) {
    if (state.runningSuite) return;
    const code = getCode();
    if (!code.trim()) return toast("Paste your C++ or Python code first.", "err");
    const lang = normalizeLang($("inp-lang").value);
    if (code.length > 15000) return toast("Code is over the 15,000 character limit.", "err");
    const seq = ++state.runSeq;
    const stale = () => seq !== state.runSeq;
    const targetIdx = state.activeCaseIdx;
    const cases = singleCaseOnly
      ? [{ ...state.testCases[targetIdx] }]
      : state.testCases.map((tc) => ({ ...tc }));

    state.runningSuite = true;
    $("btn-run-suite").disabled = true;
    $("btn-run-one").disabled = true;
    $("runner-summary").textContent = singleCaseOnly ? `Running Case ${targetIdx + 1}...` : "Running...";
    $("compile-error-box").classList.add("hidden");
    $("solved-banner").classList.add("hidden");
    $("runner-body").classList.remove("hidden");
    clearEditorAnnotations();

    try {
      let data = await api("/api/run/suite", {
        method: "POST",
        body: JSON.stringify({
          language: lang,
          code,
          test_cases: cases,
          timeout_sec: 4,
        }),
      });
      if (stale()) return;

      const serverProof = data.run_proof || "";

      if (lang === "Python" && data.browser_fallback === true) {
        $("runner-summary").textContent = pyWorkerReady
          ? "Running Python in browser..."
          : "Loading Python in your browser (first load can take a minute)...";
        $("editor-status-engine").textContent = "Pyodide WASM";
        data = await runPythonInBrowser(data.wrapped_code || code, data.cases || cases, 4000);
      }
      if (stale()) return;

      if (singleCaseOnly && data.compile_status === "OK" && data.results?.length) {
        const merged = state.lastSuiteResult?.results ? [...state.lastSuiteResult.results] : [];
        merged[targetIdx] = { ...data.results[0], index: targetIdx + 1 };
        state.lastSuiteResult = { ...data, results: merged };
      } else {
        state.lastSuiteResult = data;
      }

      if (data.compile_status !== "OK") {
        state.runProof = "";
        state.ranSinceEdit = false;
        const errText = data.compile_stderr || data.compile_status;
        $("compile-error-box").textContent = errText;
        $("compile-error-box").classList.remove("hidden");
        $("runner-summary").textContent = data.compile_status;
        $("btn-send-failure").classList.toggle("hidden", data.compile_status === "Unavailable");
        applyErrorAnnotations(errText, lang);
      } else {
        state.runProof = serverProof;
        state.ranSinceEdit = Boolean(serverProof);
        $("runner-summary").textContent = singleCaseOnly
          ? `Case ${targetIdx + 1}: ${data.results[0]?.status || "OK"}`
          : `${data.passed}/${data.total} passed`;
        const failIdx = (state.lastSuiteResult.results || []).findIndex((r) => r && !["AC", "OK"].includes(r.status));
        if (!singleCaseOnly && failIdx >= 0) state.activeCaseIdx = failIdx;
        $("btn-send-failure").classList.toggle("hidden", failIdx < 0);
        if (failIdx >= 0 && state.lastSuiteResult.results[failIdx]?.stderr) {
          applyErrorAnnotations(state.lastSuiteResult.results[failIdx].stderr, lang);
        }
        updateSolvedBanner(data, singleCaseOnly);
      }
      renderTestCases();
      updateCoachControls();
      updateGuide();
    } catch (err) {
      if (stale()) return;
      toast(err.message, "err");
      $("runner-summary").textContent = "Run failed";
    } finally {
      if (!stale()) {
        state.runningSuite = false;
        $("btn-run-suite").disabled = false;
        $("btn-run-one").disabled = false;
      }
    }
  }

  function sendFailureToCoach() {
    const res = state.lastSuiteResult;
    if (!res) return;
    const clip = (text, max) => {
      const t = String(text || "").trim();
      return t.length > max ? `${t.slice(0, max)}\n[truncated]` : t;
    };
    const block = (label, text, max) => `${label}:\n\`\`\`\n${clip(text, max)}\n\`\`\`\n`;
    if (res.compile_status !== "OK") {
      return sendChat(block("My code failed to compile with", res.compile_stderr, 2400) + "Give me a hint without rewriting everything.");
    }
    const fail = (res.results || []).find((r) => r && !["AC", "OK"].includes(r.status));
    if (!fail) return;
    const msg =
      `Test Case #${fail.index} got **${fail.status}** (${fail.runtime_ms}ms).\n` +
      block("Input", fail.stdin, 600) +
      (fail.expected_output ? block("Expected", fail.expected_output, 500) : "") +
      block("Actual stdout", fail.stdout || "(empty)", 600) +
      (fail.stderr ? block("stderr", fail.stderr, 800) : "") +
      `Guide me toward why this failed.`;
    sendChat(msg);
  }

  // --- Socratic Coach Controls & Stepper ---
  function getNextActionLevel() {
    if (!state.messages.length) return state.selectedLevel;
    if (state.reachedLevel < 4) return state.reachedLevel + 1;
    return null;
  }

  function updateCoachControls() {
    const hasChat = state.messages.length > 0;
    const nextLvl = getNextActionLevel();

    document.querySelectorAll("#hint-stepper .step-pill").forEach((pill) => {
      const lvl = Number(pill.dataset.level);
      const unlocked = isLevelUnlocked(lvl);
      const reason = levelLockReason(lvl);
      pill.classList.toggle("active", lvl === state.selectedLevel);
      pill.classList.toggle("done", lvl <= state.reachedLevel && lvl !== state.selectedLevel);
      pill.classList.toggle("locked", !unlocked);
      pill.setAttribute("aria-disabled", String(!unlocked));
      const baseTitle = pill.getAttribute("data-base-title") || pill.getAttribute("title") || "";
      if (!pill.getAttribute("data-base-title")) pill.setAttribute("data-base-title", baseTitle);
      pill.title = reason ? `${baseTitle} — Locked: ${reason}` : baseTitle;
    });

    const needsEffortNotice = hasChat && (state.reachedLevel === 2 || state.reachedLevel === 3) && !state.drillId;
    const chkEl = $("unlock-checklist");
    chkEl.classList.toggle("hidden", !needsEffortNotice);
    if (needsEffortNotice) {
      const target = state.reachedLevel + 1;
      const editedOk = hasEditedForLevel(target);
      const ranOk = state.ranSinceEdit && Boolean(state.runProof);
      chkEl.innerHTML =
        `Level ${target} unlock: ` +
        `<span class="${editedOk ? "chk-ok" : "chk-no"}">${editedOk ? "\u2713" : "\u25cb"} Edited code</span> \u00b7 ` +
        `<span class="${ranOk ? "chk-ok" : "chk-no"}">${ranOk ? "\u2713" : "\u25cb"} Ran tests</span>`;
    }

    const levelPill = $("composer-level-pill");
    levelPill.classList.toggle("hidden", !hasChat);
    levelPill.textContent = `Asking at L${state.selectedLevel} \u00b7 ${LEVEL_NAMES[state.selectedLevel] || ""}`;

    const hintBtn = $("btn-hint-action");
    const cardBtn = $("btn-extract-card");
    const manualBtn = $("btn-manual-card-coach");
    const hasCode = Boolean(getCode().trim());
    $("btn-stop-stream").classList.toggle("hidden", !state.streaming);
    $("btn-send").classList.toggle("hidden", state.streaming);
    cardBtn.classList.toggle("hidden", !hasChat && !hasCode);
    manualBtn.classList.toggle("hidden", !hasChat && !hasCode);

    if (!hasChat) {
      hintBtn.textContent = state.selectedLevel === 1 ? "Get first hint" : `Start Level ${state.selectedLevel} Hint`;
      hintBtn.disabled = state.streaming || !isLevelUnlocked(state.selectedLevel);
      hintBtn.className = "btn btn-primary";
      cardBtn.className = "btn btn-secondary";
    } else if (nextLvl !== null) {
      const unlocked = isLevelUnlocked(nextLvl);
      hintBtn.textContent = nextLvl === 4 ? "Unlock Minimal Fix (L4)" : `Need More Help \u2192 Level ${nextLvl}`;
      hintBtn.disabled = state.streaming || !unlocked;
      hintBtn.className = "btn btn-secondary";
      cardBtn.className = "btn btn-primary";
    } else {
      hintBtn.textContent = "All 4 Levels Unlocked";
      hintBtn.disabled = true;
      hintBtn.className = "btn btn-secondary";
      cardBtn.className = "btn btn-primary";
    }
  }

  function updateGuide() {
    const el = $("flow-guide");
    if (!el) return;
    const hasProblem = Boolean($("inp-statement").value.trim());
    const hasCode = Boolean(getCode().trim());
    const chatting = state.messages.length > 0 || state.streaming;

    let text = "Step 3: run tests (recommended), then press \u201cGet first hint\u201d.";
    if (chatting) {
      if ((state.reachedLevel === 2 || state.reachedLevel === 3) && !state.drillId) {
        const target = state.reachedLevel + 1;
        text = `To unlock Level ${target}: edit your code using the hints, then press Run All / Run Case.`;
      } else {
        text = "Fix your code using the hint, run tests, then ask for more help if you\u2019re still stuck.";
      }
    } else if (!hasCode && !hasProblem) {
      text = "Step 1: paste a problem link and press Import, or type the problem.";
    } else if (!hasCode) {
      text = "Step 2: open \u201c2 \u00b7 Code & Test\u201d and paste your C++ or Python solution.";
    }
    el.textContent = text;

    [$("coach-head"), $("audit-chips")].forEach((node) => node.classList.toggle("hidden", !chatting));
  }

  function renderChat() {
    const feed = $("chat-feed");
    if (!state.messages.length) {
      feed.innerHTML = `
        <div class="empty-coach">
          <h3>Debug C++ &amp; Python without spoilers</h3>
          <p><em>AI hints can be wrong. Verify every claim against test cases.</em></p>
          <p>HintForge guides you step by step instead of dumping answers.</p>
          <div class="empty-steps">
            <div class="empty-step"><span class="empty-step-idx">1</span><span>Add the <strong>Problem</strong>: import a link or type it.</span></div>
            <div class="empty-step"><span class="empty-step-idx">2</span><span>Paste your <strong>Code</strong> and run test cases.</span></div>
            <div class="empty-step"><span class="empty-step-idx">3</span><span>Ask for a <strong>Hint</strong>, one level at a time. Save your mistake to the <strong>Vault</strong>.</span></div>
          </div>
          <button id="btn-empty-sample" class="btn btn-primary btn-xs" type="button">Load Sample Bug</button>
        </div>`;
      const btn = $("btn-empty-sample");
      if (btn) btn.addEventListener("click", () => {
        const firstId = state.meta?.drills?.[0]?.id;
        if (firstId) loadDrill(firstId);
      });
      return;
    }

    feed.innerHTML = "";
    state.messages.forEach((m) => appendBubble(m.role, m.content, m.cached, true));
    feed.scrollTop = feed.scrollHeight;
  }

  function appendBubble(role, content, cached = false, enhance = false) {
    const feed = $("chat-feed");
    const empty = feed.querySelector(".empty-coach");
    if (empty) empty.remove();

    const div = document.createElement("div");
    div.className = `msg ${role}`;
    if (role === "user") {
      div.textContent = content;
    } else {
      const tag = cached ? `<div class="msg-tag">Instant Example Cache \u00b7 0 quota used</div>` : "";
      div.innerHTML = tag + renderMd(content, enhance);
    }
    feed.appendChild(div);
    feed.scrollTop = feed.scrollHeight;
    return div;
  }

  async function sendChat(userText, useCache = false, explicitLevel = null) {
    if (state.streaming) return false;
    const code = getCode();
    if (!code.trim()) { switchSubtab("code"); toast("Paste your C++ or Python code first.", "err"); return false; }
    if (!userText.trim()) return false;
    if (code.length > 15000) { toast("Code is over the 15,000 character limit.", "err"); return false; }

    const reqLevel = explicitLevel ?? state.selectedLevel;
    const wasNewSession = state.sessionId === null;
    const ctrl = new AbortController();
    state.abortCtrl = ctrl;
    state.streaming = true;
    updateCoachControls();
    $("btn-stop-stream").disabled = true;

    const userEl = appendBubble("user", userText);
    const assistantEl = appendBubble("assistant", "");
    assistantEl.classList.add("streaming-pulse");

    let accumulated = "";
    let wasCached = false;
    let rafPending = false;
    let persisted = false;
    let finished = false;

    const keepTurn = () => {
      state.lastSentCode = code;
      if (!state.firstCode) state.firstCode = code;
      if (reqLevel >= 3 && !state.l3Code) state.l3Code = code;
      state.messages.push({ role: "user", content: userText });
      if (accumulated.trim()) {
        state.messages.push({ role: "assistant", content: accumulated, cached: wasCached });
        state.reachedLevel = Math.max(state.reachedLevel, reqLevel);
      }
      setDirty(false);
      updateFirstDiffButton();
    };

    const paintFrame = () => {
      rafPending = false;
      if (finished || ctrl.signal.aborted) return;
      assistantEl.innerHTML = renderMd(accumulated, false);
      $("chat-feed").scrollTop = $("chat-feed").scrollHeight;
    };

    const handleNdjsonLine = (line) => {
      if (!line.trim() || ctrl.signal.aborted) return;
      let evt;
      try { evt = JSON.parse(line); } catch (_) { return; }
      if (evt.type === "meta") {
        state.sessionId = evt.session_id;
        if (!state.firstCode) state.firstCode = code;
        persisted = true;
        $("btn-stop-stream").disabled = false;
        if (evt.quota) updateQuotaPill(evt.quota);
      } else if (evt.type === "chunk") {
        accumulated += evt.text;
        if (!rafPending) {
          rafPending = true;
          requestAnimationFrame(paintFrame);
        }
      } else if (evt.type === "done") {
        wasCached = Boolean(evt.cached);
        if ("session_id" in evt) state.sessionId = evt.session_id;
        if (typeof evt.reached_level === "number") state.reachedLevel = Math.max(state.reachedLevel, evt.reached_level);
        if (evt.quota) updateQuotaPill(evt.quota);
      } else if (evt.type === "error") {
        if ("session_id" in evt) state.sessionId = evt.session_id;
        if (typeof evt.reached_level === "number") state.reachedLevel = evt.reached_level;
        if (evt.quota) updateQuotaPill(evt.quota);
        throw new Error(evt.message);
      }
    };

    try {
      const res = await fetch("/api/chat/stream", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        credentials: "same-origin",
        signal: ctrl.signal,
        body: JSON.stringify({
          session_id: state.sessionId,
          drill_id: state.drillId,
          use_cache: useCache,
          run_proof: state.runProof || "",
          problem_title: $("inp-title").value,
          problem_statement: $("inp-statement").value,
          language: normalizeLang($("inp-lang").value),
          verdict: $("inp-verdict").value,
          constraints: $("inp-constraints").value,
          code_snippet: code,
          previous_code: state.lastSentCode,
          test_cases: state.testCases,
          hint_level: reqLevel,
          user_input: userText,
        }),
      });

      if (res.status === 401) {
        showAuth();
        throw new Error("Session expired. Please sign in again.");
      }
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        const detail = Array.isArray(errData.detail) ? errData.detail.map((e) => e.msg).join("; ") : errData.detail;
        throw new Error(detail || `Request failed (${res.status})`);
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buf = "";

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const lines = buf.split("\n");
        buf = lines.pop();
        lines.forEach(handleNdjsonLine);
      }
      buf += decoder.decode();
      if (buf.trim()) handleNdjsonLine(buf);

      finished = true;
      assistantEl.classList.remove("streaming-pulse");
      const tag = wasCached ? `<div class="msg-tag">Instant Example Cache \u00b7 0 quota used</div>` : "";
      assistantEl.innerHTML = tag + renderMd(accumulated, true);
      $("chat-feed").scrollTop = $("chat-feed").scrollHeight;

      keepTurn();
      loadSessions();
      return true;
    } catch (err) {
      finished = true;
      assistantEl.classList.remove("streaming-pulse");
      if (!assistantEl.isConnected) return true;

      const hasText = Boolean(accumulated.trim());
      if (!persisted || !hasText) {
        userEl.remove();
        assistantEl.remove();
        if (err.name === "AbortError" && persisted && wasNewSession) {
          state.sessionId = null;
        }
        if (state.messages.length === 0) renderChat();
        if (persisted) loadSessions();
        if (err.name !== "AbortError") toast(err.message, "err");
        return false;
      }

      if (err.name === "AbortError") {
        assistantEl.innerHTML = renderMd(accumulated + "\n\n*(Stopped)*", true);
      } else {
        assistantEl.innerHTML = `${renderMd(accumulated, true)}<span style="color:#fda4af">${esc(err.message)}</span>`;
        toast(err.message, "err");
      }
      keepTurn();
      loadSessions();
      return true;
    } finally {
      if (state.abortCtrl === ctrl || state.abortCtrl === null) {
        state.abortCtrl = null;
        state.streaming = false;
        updateCoachControls();
        updateGuide();
      }
    }
  }

  // --- Revision Vault & Keyboard Focus ---
  async function loadCards() {
    const q = new URLSearchParams({
      due_only: String($("filter-due").checked),
      topic: $("filter-topic").value || "All",
      bug_category: $("filter-bug").value || "All",
      search: $("filter-search").value || "",
    });
    const data = await api(`/api/cards?${q.toString()}`);
    state.cards = data.cards || [];
    if (!state.cards.some((c) => c.id === state.focusedCardId)) {
      state.focusedCardId = state.cards[0]?.id ?? null;
    }

    const s = data.stats;
    if (state.initialDueCount === 0 && s.due_today > 0) state.initialDueCount = s.due_today;
    const prog = $("vault-review-progress");
    const totalDue = Math.max(state.initialDueCount, s.due_today + state.reviewedTodayCount);
    if (totalDue > 0) {
      prog.textContent = `Reviewed ${state.reviewedTodayCount}/${totalDue} due`;
      prog.classList.remove("hidden");
    } else {
      prog.classList.add("hidden");
    }

    $("kpi-due").textContent = s.due_today;
    $("kpi-total").textContent = s.total;
    const [topName, topCnt] = s.top_bug;
    $("kpi-top-bug").textContent = topCnt ? `${topName} (${topCnt})` : topName;

    const badge = $("nav-due-badge");
    badge.textContent = s.due_today;
    badge.classList.toggle("hidden", s.due_today <= 0);
    renderVaultCards(s.total);
  }

  function formatDiffHtml(diffText) {
    return String(diffText || "")
      .split("\n")
      .map((line) => {
        if (line.startsWith("+") && !line.startsWith("+++")) return `<span class="diff-line add">${esc(line)}</span>`;
        if (line.startsWith("-") && !line.startsWith("---")) return `<span class="diff-line del">${esc(line)}</span>`;
        return `<span>${esc(line)}</span>\n`;
      })
      .join("");
  }

  function practiceCardInIde(card) {
    resetSession();
    const lang = normalizeLang(card.language);
    $("inp-title").value = card.problem_title || "";
    $("inp-lang").value = lang;
    setEditorMode(lang);
    setCode(card.buggy_snippet || "", { silent: true });
    state.firstCode = card.buggy_snippet || "";
    state.lastSentCode = card.buggy_snippet || "";
    if (card.killer_test_case) {
      if (card.killer_test_case.includes("=")) {
        $("inp-statement").value = `Killer Case / Edge Condition:\n${card.killer_test_case}`;
        updateStatementDot();
      } else {
        state.testCases = [{ stdin: card.killer_test_case, expected_output: "" }];
        state.activeCaseIdx = 0;
      }
    }
    updateFirstDiffButton();
    renderTestCases();
    updateCoachControls();
    updateGuide();
    switchView("coach");
    switchSubtab("code");
    toast(`Loaded "${card.problem_title}" into IDE`);
  }

  function renderVaultCards(totalCards = state.cards.length) {
    const root = $("vault-cards");
    if (!state.cards.length) {
      const seedBtn = totalCards === 0
        ? ` <button id="btn-seed-samples" class="btn btn-secondary btn-xs" type="button" style="margin-left:8px">Add 2 Sample Cards</button>`
        : "";
      root.innerHTML = `<div class="info-box">No revision cards match your current filters.${seedBtn}</div>`;
      $("btn-seed-samples")?.addEventListener("click", async () => {
        try {
          await api("/api/cards/seed", { method: "POST" });
          toast("Added 2 sample Revision Cards");
          await Promise.all([loadCards(), loadAnalytics()]);
        } catch (err) {
          toast(err.message, "err");
        }
      });
      return;
    }
    root.innerHTML = state.cards
      .map((c) => {
        const revealed = state.revealedCardIds.has(c.id);
        const focused = c.id === state.focusedCardId;
        const delKey = `card:${c.id}`;
        const confirming = state.pendingDeleteKey === delKey;
        const lang = normalizeLang(c.language);
        const hlLang = lang === "Python" ? "language-python" : "language-cpp";
        return `
        <article class="vcard ${focused ? "focused" : ""}" data-id="${c.id}">
          <div class="vcard-head">
            <div>
              <h3>${esc(c.problem_title)}</h3>
              <div class="vcard-tags">
                <span class="tag tag-accent">${esc(c.topic)}</span>
                <span class="tag">${esc(c.bug_category)}</span>
                <span class="tag">${esc(lang)}</span>
                <span class="tag">Due ${esc(c.next_review_date)} \u00b7 ${c.interval_days}d</span>
              </div>
            </div>
            <div class="vcard-actions">
              <button class="btn btn-secondary btn-xs vcard-practice" data-id="${c.id}" type="button">Practice in IDE</button>
              <button class="btn btn-ghost btn-xs vcard-edit" data-id="${c.id}" type="button">Edit</button>
              <button class="btn btn-danger btn-xs vcard-del" data-id="${c.id}" type="button">${confirming ? "Confirm Delete?" : "Delete"}</button>
            </div>
          </div>
          <div>
            <div class="tc-field-label"><span>Buggy Snippet</span></div>
            <pre class="vcard-code"><code class="vcard-buggy-code ${hlLang}">${esc(c.buggy_snippet)}</code></pre>
          </div>
          <div style="font-size:12.5px;color:var(--muted)"><strong>Killer Case:</strong> <code>${esc(c.killer_test_case)}</code></div>
          ${
            !revealed
              ? `<button class="btn btn-primary vcard-reveal" data-id="${c.id}" type="button">Reveal Fix &amp; Rule (Space)</button>`
              : `
                <div>
                  <div class="tc-field-label"><span>Minimal Diff</span></div>
                  <pre class="vcard-code">${formatDiffHtml(c.diff)}</pre>
                </div>
                <div class="rule-box"><strong>Rule:</strong> ${esc(c.one_line_rule)}${c.complexity_note ? `<br><small style="color:#a5b4fc">${esc(c.complexity_note)}</small>` : ""}</div>
                <div class="rate-row">
                  <button class="btn btn-danger vcard-rate" data-id="${c.id}" data-rating="forgot" type="button">1 \u00b7 Forgot (1d)</button>
                  <button class="btn btn-amber vcard-rate" data-id="${c.id}" data-rating="shaky" type="button">2 \u00b7 Shaky (3d)</button>
                  <button class="btn btn-success vcard-rate" data-id="${c.id}" data-rating="solid" type="button">3 \u00b7 Solid (7d+)</button>
                </div>`
          }
        </article>`;
      })
      .join("");

    if (window.hljs) {
      root.querySelectorAll(".vcard-buggy-code").forEach((el) => hljs.highlightElement(el));
    }
  }

  async function rateCard(cardId, rating, triggerBtn = null) {
    if (state.ratingInFlight) return;
    state.ratingInFlight = true;
    if (triggerBtn) triggerBtn.disabled = true;
    const idx = state.cards.findIndex((c) => c.id === cardId);
    const nextCard = state.cards[idx + 1] || state.cards[idx - 1];
    try {
      const data = await api(`/api/cards/${cardId}/review`, {
        method: "POST",
        body: JSON.stringify({ rating }),
      });
      state.revealedCardIds.delete(cardId);
      state.reviewedTodayCount += 1;
      if (nextCard) state.focusedCardId = nextCard.id;
      toast(`Rescheduled for ${data.next_review_date}`);
      await loadCards();
    } catch (err) {
      toast(err.message, "err");
      if (triggerBtn) triggerBtn.disabled = false;
    } finally {
      state.ratingInFlight = false;
    }
  }

  function armDeleteConfirm(key, onConfirmed) {
    if (state.pendingDeleteKey === key) {
      state.pendingDeleteKey = null;
      clearTimeout(state.deleteResetTimer);
      Promise.resolve(onConfirmed()).catch((err) => toast(err.message, "err"));
      return;
    }
    state.pendingDeleteKey = key;
    clearTimeout(state.deleteResetTimer);
    state.deleteResetTimer = setTimeout(() => {
      state.pendingDeleteKey = null;
      renderSessions();
      renderVaultCards();
    }, 3500);
    renderSessions();
    renderVaultCards();
  }

  function openCardModal(card, editId = null) {
    $("card-modal-title").textContent = editId ? "Edit Revision Card" : "Save Revision Card";
    $("card-edit-id").value = editId ? String(editId) : "";
    $("card-title").value = card.problem_title || "";
    $("card-topic").value = card.topic || state.meta.topics[0];
    $("card-bug").value = card.bug_category || state.meta.bug_categories[0];
    $("card-lang").value = normalizeLang(card.language || $("inp-lang").value);
    $("card-buggy").value = card.buggy_snippet || "";
    $("card-fixed").value = card.fixed_snippet || "";
    $("card-killer").value = card.killer_test_case || "";
    $("card-rule").value = card.one_line_rule || "";
    $("card-complexity").value = card.complexity_note || "";
    $("card-due-today").checked = false;
    $("card-due-wrap").classList.toggle("hidden", Boolean(editId));
    $("card-modal").classList.remove("hidden");
  }

  function openManualCardModal(fromCoach = false) {
    if (fromCoach) {
      openCardModal({
        problem_title: $("inp-title").value.trim(),
        topic: state.meta?.topics?.[0] || "General / Other",
        bug_category: state.meta?.bug_categories?.[0] || "Other",
        language: normalizeLang($("inp-lang").value),
        buggy_snippet: (state.firstCode || getCode()).trim(),
        fixed_snippet: getCode().trim(),
        killer_test_case: state.testCases?.[state.activeCaseIdx]?.stdin || "",
        one_line_rule: "",
        complexity_note: "",
      }, null);
      return;
    }
    openCardModal({
      problem_title: "",
      topic: state.meta?.topics?.[0] || "General / Other",
      bug_category: state.meta?.bug_categories?.[0] || "Other",
      language: normalizeLang($("inp-lang").value),
      buggy_snippet: "",
      fixed_snippet: "",
      killer_test_case: "",
      one_line_rule: "",
      complexity_note: "",
    }, null);
  }

  // --- Analytics ---
  function renderBarChart(elId, rows) {
    const el = $(elId);
    if (!rows || !rows.length) {
      el.innerHTML = `<div class="help-text">No data yet. Save cards after debugging to populate insights.</div>`;
      return;
    }
    const max = Math.max(...rows.map((r) => r.count), 1);
    el.innerHTML = rows
      .map(
        (r) => `
      <div class="bar-row">
        <div class="bar-meta"><span>${esc(r.label)}</span><strong>${r.count}</strong></div>
        <div class="bar-track"><div class="bar-fill" style="width:${Math.round((r.count / max) * 100)}%"></div></div>
      </div>`
      )
      .join("");
  }

  async function loadRecommendations() {
    const container = $("recommendations-list");
    if (!container) return;
    container.replaceChildren();

    try {
      const data = await api("/api/recommendations?limit=5");
      const items = Array.isArray(data.recommendations) ? data.recommendations : [];

      if (!items.length) {
        const empty = document.createElement("p");
        empty.className = "rec-meta";
        empty.textContent = "Save a few Revision Cards to unlock targeted lecture recommendations.";
        container.appendChild(empty);
        return;
      }

      for (const item of items) {
        if (typeof item.url !== "string" || !item.url.startsWith("https://")) continue;

        const card = document.createElement("article");
        card.className = "rec-card";

        const meta = document.createElement("div");
        meta.className = "rec-meta";
        meta.textContent = `${item.topic} \u00b7 ${item.bug_category} (${item.card_count} card${item.card_count === 1 ? "" : "s"})`;

        const link = document.createElement("a");
        link.className = "rec-title";
        link.href = item.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = item.title;

        const channel = document.createElement("div");
        channel.className = "rec-meta";
        channel.textContent = item.channel;

        const why = document.createElement("p");
        why.className = "rec-why";
        why.textContent = item.why;

        card.append(meta, link, channel, why);
        container.appendChild(card);
      }
    } catch (err) {
      console.warn("Failed to load lecture recommendations", err);
    }
  }

  async function loadAnalytics() {
    const [data] = await Promise.all([
      api("/api/analytics"),
      loadRecommendations(),
    ]);
    $("focus-banner").innerHTML = `<strong>Focus Recommendation:</strong> ${esc(data.focus_tip)}`;
    renderBarChart("chart-bugs", data.by_bug_category);
    renderBarChart("chart-topics", data.by_topic);
    renderBarChart("chart-langs", data.by_language);
  }

  // --- View & Subtab Switching ---
  function switchView(view) {
    state.activeView = view;
    document.querySelectorAll(".nav-tab").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
    $("view-coach").classList.toggle("hidden", view !== "coach");
    $("view-vault").classList.toggle("hidden", view !== "vault");
    $("view-analytics").classList.toggle("hidden", view !== "analytics");
    if (view === "coach" && editor) setTimeout(() => editor.resize(), 20);
    if (view === "vault") loadCards();
    if (view === "analytics") loadAnalytics();
  }

  function switchSubtab(tab) {
    const isCode = tab === "code";
    $("subtab-code").classList.toggle("active", isCode);
    $("subtab-problem").classList.toggle("active", !isCode);
    $("panel-code").classList.toggle("hidden", !isCode);
    $("panel-problem").classList.toggle("hidden", isCode);
    $("runner-drawer").classList.toggle("hidden", !isCode);
    document.querySelector(".editor-statusbar").classList.toggle("hidden", !isCode);
    updateGuide();
    if (isCode && editor) setTimeout(() => editor.resize(), 20);
  }

  function closeOpenModals() {
    if (!$("card-modal").classList.contains("hidden")) { $("card-modal").classList.add("hidden"); return true; }
    if (!$("diff-modal").classList.contains("hidden")) { $("diff-modal").classList.add("hidden"); return true; }
    if (!$("settings-modal").classList.contains("hidden")) { $("settings-modal").classList.add("hidden"); return true; }
    return false;
  }

  // --- Event Listeners ---
  window.addEventListener("beforeunload", (e) => {
    if (state.dirty) {
      e.preventDefault();
      e.returnValue = "";
    }
  });

  $("tab-login").addEventListener("click", () => { state.authMode = "login"; syncAuthModeUi(); });
  $("tab-register").addEventListener("click", () => { state.authMode = "register"; syncAuthModeUi(); });

  $("auth-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("auth-error").classList.add("hidden");
    const isReg = state.authMode === "register";
    const payload = {
      email: $("auth-email").value.trim(),
      password: $("auth-password").value,
      ...(isReg ? { username: $("auth-username").value.trim(), keep_demo: Boolean($("auth-keep-demo").checked && state.user?.is_demo) } : {}),
    };
    try {
      const data = await api(isReg ? "/api/auth/register" : "/api/auth/login", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      authChannel?.postMessage({ type: "login" });
      await enterApp(data.user, data.quota);
    } catch (err) {
      $("auth-error").textContent = err.message;
      $("auth-error").classList.remove("hidden");
    }
  });

  $("btn-demo-login").addEventListener("click", async () => {
    try {
      const data = await api("/api/auth/demo", { method: "POST" });
      authChannel?.postMessage({ type: "login" });
      await enterApp(data.user, data.quota);
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btn-logout").addEventListener("click", async () => {
    setDirty(false);
    wipeLocalSecrets();
    await api("/api/auth/logout", { method: "POST" }).catch(() => {});
    authChannel?.postMessage({ type: "logout" });
    window.location.reload();
  });

  document.querySelectorAll(".nav-tab").forEach((b) => b.addEventListener("click", () => switchView(b.dataset.view)));
  $("subtab-code").addEventListener("click", () => switchSubtab("code"));
  $("subtab-problem").addEventListener("click", () => switchSubtab("problem"));
  $("btn-next-to-code").addEventListener("click", () => switchSubtab("code"));

  $("btn-font-dec").addEventListener("click", () => { state.fontSize = Math.max(11, state.fontSize - 1); applyEditorPrefs(); });
  $("btn-font-inc").addEventListener("click", () => { state.fontSize = Math.min(22, state.fontSize + 1); applyEditorPrefs(); });
  $("btn-word-wrap").addEventListener("click", () => { state.wordWrap = !state.wordWrap; applyEditorPrefs(); });
  $("btn-copy-code").addEventListener("click", async () => {
    const code = getCode();
    if (!code.trim()) return toast("Editor is empty.", "err");
    try {
      await navigator.clipboard.writeText(code);
      toast("Code copied to clipboard");
    } catch (_) {
      toast("Clipboard permission denied", "err");
    }
  });
  $("btn-save-session").addEventListener("click", () => saveCurrentSession(false));

  $("template-picker").addEventListener("change", (e) => {
    const key = e.target.value;
    e.target.value = "";
    const tpl = STARTER_TEMPLATES[key];
    if (!tpl) return;
    if (getCode().trim() && !window.confirm("Replace current code in the editor with this starter template?")) return;
    $("inp-lang").value = tpl.lang;
    setEditorMode(tpl.lang);
    setCode(tpl.code);
    toast("Inserted starter template");
  });

  $("btn-view-first-diff").addEventListener("click", () => {
    $("diff-modal-pre").innerHTML = formatDiffHtml(makeDiffText(state.firstCode, getCode()));
    $("diff-modal").classList.remove("hidden");
  });
  $("btn-close-diff-modal").addEventListener("click", () => $("diff-modal").classList.add("hidden"));
  $("btn-close-diff-btn").addEventListener("click", () => $("diff-modal").classList.add("hidden"));
  $("btn-restore-first-code").addEventListener("click", () => {
    if (!state.firstCode) return;
    setCode(state.firstCode);
    $("diff-modal").classList.add("hidden");
    toast("Restored initial submission code");
  });

  $("btn-toggle-sidebar").addEventListener("click", () => {
    $("sidebar").classList.toggle("collapsed");
    if (editor) setTimeout(() => editor.resize(), 20);
  });
  $("sidebar-search").addEventListener("input", renderSessions);

  $("drill-picker").addEventListener("change", (e) => {
    if (e.target.value) {
      loadDrill(e.target.value);
      e.target.value = "";
    }
  });

  $("btn-new-session").addEventListener("click", () => { resetSession(true); switchView("coach"); switchSubtab("problem"); });
  $("inp-lang").addEventListener("change", (e) => { setEditorMode(e.target.value); setDirty(true); scheduleDraftSave(); });
  ["inp-title", "inp-verdict", "inp-constraints"].forEach((id) =>
    $(id).addEventListener("input", () => { setDirty(true); scheduleDraftSave(); })
  );
  $("code-fallback").addEventListener("input", onCodeChanged);
  $("inp-statement").addEventListener("input", () => {
    state.drillId = null;
    setDirty(true);
    updateStatementDot();
    updateCoachControls();
    scheduleDraftSave();
  });

  $("sessions-list").addEventListener("click", (e) => {
    const delBtn = e.target.closest("[data-del]");
    if (delBtn) {
      e.stopPropagation();
      const id = Number(delBtn.dataset.del);
      armDeleteConfirm(`sess:${id}`, async () => {
        await api(`/api/sessions/${id}`, { method: "DELETE" });
        if (state.sessionId === id) resetSession();
        loadSessions();
        toast("Session deleted");
      });
      return;
    }
    const item = e.target.closest(".session-item");
    if (!item) return;
    const unsent = getCode().trim() && getCode() !== state.lastSentCode;
    if (unsent && !window.confirm("Open this session? Unsaved code changes will be replaced.")) return;
    openSession(Number(item.dataset.id));
  });

  // Runner Drawer & Tabbed Cases
  $("btn-toggle-runner").addEventListener("click", () => {
    const body = $("runner-body");
    body.classList.toggle("hidden");
    $("btn-toggle-runner").textContent = body.classList.contains("hidden") ? "\u25b8 Test Suite" : "\u25be Test Suite";
    if (editor) setTimeout(() => editor.resize(), 20);
  });

  $("btn-expand-runner").addEventListener("click", () => {
    $("runner-body").classList.remove("hidden");
    $("runner-body").classList.toggle("expanded");
    if (editor) setTimeout(() => editor.resize(), 20);
  });

  $("btn-dup-case").addEventListener("click", () => {
    if (state.testCases.length >= 10) return toast("Maximum 10 test cases.", "err");
    const cur = state.testCases[state.activeCaseIdx] || { stdin: "", expected_output: "" };
    state.testCases.push({ stdin: cur.stdin, expected_output: cur.expected_output });
    state.activeCaseIdx = state.testCases.length - 1;
    setDirty(true);
    renderTestCases();
    scheduleDraftSave();
  });

  $("tc-tabs").addEventListener("click", (e) => {
    const add = e.target.closest("#btn-add-case-inline");
    if (add && state.testCases.length < 10) {
      state.testCases.push({ stdin: "", expected_output: "" });
      state.activeCaseIdx = state.testCases.length - 1;
      setDirty(true);
      renderTestCases();
      scheduleDraftSave();
      return;
    }
    const rm = e.target.closest(".tc-tab-rm");
    if (rm) {
      e.stopPropagation();
      const rmIdx = Number(rm.dataset.rm);
      state.testCases.splice(rmIdx, 1);
      if (state.activeCaseIdx >= state.testCases.length) state.activeCaseIdx = state.testCases.length - 1;
      setDirty(true);
      renderTestCases();
      scheduleDraftSave();
      return;
    }
    const tab = e.target.closest(".tc-tab");
    if (tab) {
      state.activeCaseIdx = Number(tab.dataset.case);
      renderTestCases();
    }
  });

  $("tc-editor-wrap").addEventListener("input", (e) => {
    const idx = Number(e.target.dataset.idx);
    if (Number.isNaN(idx)) return;
    if (e.target.classList.contains("tc-stdin")) state.testCases[idx].stdin = e.target.value;
    if (e.target.classList.contains("tc-exp")) state.testCases[idx].expected_output = e.target.value;
    setDirty(true);
    scheduleDraftSave();
  });

  $("btn-run-suite").addEventListener("click", () => runSuite(false));
  $("btn-run-one").addEventListener("click", () => runSuite(true));
  $("code-fallback").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      runSuite(false);
    }
  });
  $("btn-send-failure").addEventListener("click", sendFailureToCoach);
  $("btn-solved-save-card").addEventListener("click", () => $("btn-extract-card").click());
  $("btn-solved-manual-card").addEventListener("click", () => openManualCardModal(true));
  $("btn-manual-card-coach").addEventListener("click", () => openManualCardModal(true));

  // Interactive 4-Step Hint Ladder
  $("hint-stepper").addEventListener("click", (e) => {
    const pill = e.target.closest(".step-pill");
    if (!pill || state.streaming) return;
    const lvl = Number(pill.dataset.level);
    if (!isLevelUnlocked(lvl)) {
      toast(levelLockReason(lvl) || `Level ${lvl} is locked.`, "err");
      return;
    }
    state.selectedLevel = lvl;
    updateCoachControls();
  });

  $("btn-hint-action").addEventListener("click", async () => {
    if (state.streaming) return;
    const targetLevel = getNextActionLevel();
    if (!targetLevel) return;
    if (!isLevelUnlocked(targetLevel)) {
      toast(levelLockReason(targetLevel) || `Level ${targetLevel} is locked.`, "err");
      return;
    }
    const prevSelected = state.selectedLevel;
    state.selectedLevel = targetLevel;
    updateCoachControls();
    const prompt = LEVEL_PROMPTS[targetLevel](normalizeLang($("inp-lang").value), $("inp-verdict").value);
    const delivered = await sendChat(prompt, Boolean(state.drillId), targetLevel);
    if (!delivered && state.messages.length === 0) {
      state.selectedLevel = prevSelected;
      updateCoachControls();
    }
  });

  $("btn-stop-stream").addEventListener("click", () => { if (state.abortCtrl) state.abortCtrl.abort(); });

  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => sendChat(chip.dataset.prompt, false, state.selectedLevel));
  });

  $("chat-feed").addEventListener("click", async (e) => {
    const addTestBtn = e.target.closest(".code-add-test-btn");
    if (addTestBtn) {
      const text = addTestBtn.closest(".code-block")?.querySelector("pre code")?.textContent?.trim() || "";
      if (!text) return;
      if (state.testCases.length >= 10) return toast("Maximum 10 test cases.", "err");
      state.testCases.push({ stdin: text, expected_output: "" });
      state.activeCaseIdx = state.testCases.length - 1;
      setDirty(true);
      $("runner-body").classList.remove("hidden");
      renderTestCases();
      scheduleDraftSave();
      toast(`Added as Case ${state.testCases.length}`);
      return;
    }
    const copyBtn = e.target.closest(".code-copy-btn");
    if (!copyBtn) return;
    const codeText = copyBtn.closest(".code-block")?.querySelector("pre code")?.textContent || "";
    try {
      await navigator.clipboard.writeText(codeText);
      copyBtn.textContent = "Copied";
      setTimeout(() => { copyBtn.textContent = "Copy"; }, 1600);
    } catch (_) {
      toast("Clipboard permission denied", "err");
    }
  });

  $("chat-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = $("chat-input").value.trim();
    if (!text) return;
    $("chat-input").value = "";
    $("chat-input").style.height = "";
    sendChat(text, false, state.selectedLevel);
  });

  $("chat-input").addEventListener("input", (e) => {
    e.target.style.height = "auto";
    e.target.style.height = `${Math.min(110, e.target.scrollHeight)}px`;
  });

  $("chat-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      $("chat-form").requestSubmit();
    }
  });

  // Card Extraction & Modal
  $("btn-extract-card").addEventListener("click", async () => {
    const code = getCode();
    if (!code.trim()) return toast("Paste your C++ or Python code first.", "err");
    const btn = $("btn-extract-card");
    btn.disabled = true;
    btn.textContent = "Extracting...";
    try {
      const data = await api("/api/cards/extract", {
        method: "POST",
        body: JSON.stringify({
          problem_title: $("inp-title").value,
          problem_statement: $("inp-statement").value,
          language: normalizeLang($("inp-lang").value),
          verdict: $("inp-verdict").value,
          constraints: $("inp-constraints").value,
          code_snippet: code,
          session_id: state.sessionId,
        }),
      });
      if (data.quota) updateQuotaPill(data.quota);
      openCardModal(data.card || data, null);
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
      btn.textContent = "AI Save to Vault";
    }
  });

  $("btn-new-card").addEventListener("click", () => openManualCardModal(false));
  $("btn-close-card-modal").addEventListener("click", () => $("card-modal").classList.add("hidden"));
  $("btn-cancel-card").addEventListener("click", () => $("card-modal").classList.add("hidden"));

  $("card-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("card-edit-id").value;
    const cardPayload = {
      problem_title: $("card-title").value.trim() || "Untitled Problem",
      topic: $("card-topic").value,
      bug_category: $("card-bug").value,
      language: normalizeLang($("card-lang").value),
      buggy_snippet: $("card-buggy").value.trim(),
      fixed_snippet: $("card-fixed").value.trim(),
      killer_test_case: $("card-killer").value.trim(),
      one_line_rule: $("card-rule").value.trim(),
      complexity_note: $("card-complexity").value.trim(),
    };
    try {
      if (editId) {
        await api(`/api/cards/${editId}`, { method: "PUT", body: JSON.stringify(cardPayload) });
        toast("Card updated");
      } else {
        await api("/api/cards", {
          method: "POST",
          body: JSON.stringify({ card: cardPayload, due_today: $("card-due-today").checked }),
        });
        toast("Saved to Revision Vault");
      }
      $("card-modal").classList.add("hidden");
      await Promise.all([loadCards(), loadAnalytics()]);
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // Vault Filters, Exports & Keyboard Navigation
  ["filter-due", "filter-topic", "filter-bug"].forEach((id) => $(id).addEventListener("change", loadCards));
  $("filter-search").addEventListener("input", () => {
    clearTimeout(state.searchTimer);
    state.searchTimer = setTimeout(loadCards, 250);
  });

  $("btn-export-md").addEventListener("click", () => downloadExport("md"));
  $("btn-export-csv").addEventListener("click", () => downloadExport("csv"));
  $("btn-settings-export-md").addEventListener("click", () => downloadExport("md"));
  $("btn-settings-export-csv").addEventListener("click", () => downloadExport("csv"));

  $("vault-cards").addEventListener("click", (e) => {
    const cardEl = e.target.closest(".vcard");
    if (cardEl) {
      const cid = Number(cardEl.dataset.id);
      if (state.focusedCardId !== cid) {
        state.focusedCardId = cid;
        document.querySelectorAll(".vcard").forEach((n) => n.classList.toggle("focused", Number(n.dataset.id) === cid));
      }
    }

    const practice = e.target.closest(".vcard-practice");
    if (practice) {
      const c = state.cards.find((x) => x.id === Number(practice.dataset.id));
      if (c) practiceCardInIde(c);
      return;
    }
    const rev = e.target.closest(".vcard-reveal");
    if (rev) {
      state.revealedCardIds.add(Number(rev.dataset.id));
      renderVaultCards();
      return;
    }
    const rate = e.target.closest(".vcard-rate");
    if (rate) {
      rateCard(Number(rate.dataset.id), rate.dataset.rating, rate);
      return;
    }
    const edit = e.target.closest(".vcard-edit");
    if (edit) {
      const c = state.cards.find((x) => x.id === Number(edit.dataset.id));
      if (c) openCardModal(c, c.id);
      return;
    }
    const del = e.target.closest(".vcard-del");
    if (del) {
      const id = Number(del.dataset.id);
      armDeleteConfirm(`card:${id}`, async () => {
        await api(`/api/cards/${id}`, { method: "DELETE" });
        toast("Card deleted");
        await Promise.all([loadCards(), loadAnalytics()]);
      });
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (closeOpenModals()) {
        e.preventDefault();
        return;
      }
    }
    if (state.activeView !== "vault") return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) return;
    if (!$("card-modal").classList.contains("hidden")) return;
    if (!$("diff-modal").classList.contains("hidden")) return;
    if (!$("settings-modal").classList.contains("hidden")) return;
    if (!state.cards.length) return;

    const curIdx = Math.max(0, state.cards.findIndex((c) => c.id === state.focusedCardId));
    const activeCard = state.cards[curIdx];

    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const nextIdx = e.key === "ArrowDown"
        ? Math.min(state.cards.length - 1, curIdx + 1)
        : Math.max(0, curIdx - 1);
      state.focusedCardId = state.cards[nextIdx].id;
      renderVaultCards();
      document.querySelector(`.vcard[data-id="${state.focusedCardId}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    } else if (e.code === "Space" && !state.revealedCardIds.has(activeCard.id)) {
      e.preventDefault();
      state.revealedCardIds.add(activeCard.id);
      renderVaultCards();
    } else if (state.revealedCardIds.has(activeCard.id) && ["1", "2", "3"].includes(e.key)) {
      const rating = e.key === "1" ? "forgot" : e.key === "2" ? "shaky" : "solid";
      rateCard(activeCard.id, rating);
    }
  });

  // Settings Modal (BYOK & Account Deletion)
  $("btn-settings").addEventListener("click", () => {
    $("inp-byok").value = getByok();
    $("inp-del-pass").value = "";
    $("settings-modal").classList.remove("hidden");
  });
  $("btn-close-settings").addEventListener("click", () => $("settings-modal").classList.add("hidden"));
  $("btn-save-byok").addEventListener("click", () => {
    const val = $("inp-byok").value.trim();
    try {
      if (val) sessionStorage.setItem("hf_byok_gemini", val);
      else sessionStorage.removeItem("hf_byok_gemini");
    } catch (_) {}
    updateQuotaPill(state.quota);
    $("settings-modal").classList.add("hidden");
    toast(val ? "BYOK Gemini key active for this tab" : "BYOK key cleared");
  });
  $("btn-clear-byok").addEventListener("click", () => {
    try { sessionStorage.removeItem("hf_byok_gemini"); } catch (_) {}
    $("inp-byok").value = "";
    updateQuotaPill(state.quota);
    toast("BYOK key cleared");
  });
  $("btn-del-account").addEventListener("click", async () => {
    const password = $("inp-del-pass").value;
    if (!password) return toast("Enter your password first.", "err");
    if (!window.confirm("Permanently delete your account, sessions and cards?")) return;
    try {
      await api("/api/auth/delete", { method: "POST", body: JSON.stringify({ password }) });
      setDirty(false);
      wipeLocalSecrets();
      authChannel?.postMessage({ type: "logout" });
      window.location.reload();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // Problem Import
  const runImport = async () => {
    const url = $("inp-link").value.trim();
    if (!url) return toast("Paste a problem link first.", "err");
    if ($("inp-statement").value.trim() && !window.confirm("Replace the current title and statement?")) return;
    const before = state.sessionId;
    $("btn-import").disabled = true;
    try {
      const p = await api("/api/problems/import", { method: "POST", body: JSON.stringify({ url }) });
      if (state.sessionId !== before) return;
      state.drillId = null;
      state.runProof = "";
      state.ranSinceEdit = false;
      if (state.sessionId) {
        const savedCode = getCode();
        const savedLang = normalizeLang($("inp-lang").value);
        const savedVerdict = $("inp-verdict").value;
        resetSession();
        $("inp-lang").value = savedLang;
        setEditorMode(savedLang);
        $("inp-verdict").value = savedVerdict;
        setCode(savedCode, { silent: true });
        state.firstCode = savedCode;
      }
      $("inp-title").value = p.title;
      $("inp-statement").value = p.statement;
      $("inp-link").value = "";
      updateStatementDot();
      updateFirstDiffButton();
      if (p.tests?.length) {
        state.testCases = p.tests;
        state.activeCaseIdx = 0;
        state.lastSuiteResult = null;
        renderTestCases();
      }
      updateCoachControls();
      updateGuide();
      scheduleDraftSave();
      toast(p.truncated ? "Imported, but cut at 8,000 characters. Check the constraints." : "Problem imported. Check it before asking for hints.");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      $("btn-import").disabled = false;
    }
  };
  $("btn-import").addEventListener("click", runImport);
  $("inp-link").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); runImport(); } });

  bootstrap();
})();