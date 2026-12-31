import ctypes
from dataclasses import asdict, dataclass
import logging
import os
from pathlib import Path
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import httpx

import sandbox
import wrapper

if os.name != "nt":
    import resource

MAX_OUTPUT_CHARS = 20000  # must exceed the 16,000-char expected_output limit
MAX_FILE_BYTES = 128 * 1024  # 128 KB hard cap on stdout/stderr files
MAX_SUITE_CASES = 10
MAX_SUITE_WALL_SECONDS = 60.0  # includes compile time; small free hosts compile slowly
MAX_COMPILE_FILE_BYTES = 32 * 1024 * 1024  # assembler temp files and binaries are far bigger than program output
IS_PROD = os.getenv("ENV", "dev").strip().lower() == "production"
RUNNER_API_URL = os.getenv("RUNNER_API_URL", "").strip()  # Optional Piston API endpoint
ALLOW_PROD_PYTHON = os.getenv("ALLOW_PROD_PYTHON", "").strip() == "1"
PCH_DIR = Path("/opt/pch")  # precompiled bits/stdc++.h (C++20 -DLOCAL), built by Dockerfile


def _hide_process_secrets() -> None:
    """Block same-user child processes from reading /proc/<this pid>/environ (API keys, DB URL)."""
    if sys.platform.startswith("linux"):
        PR_SET_DUMPABLE = 4
        if ctypes.CDLL(None, use_errno=True).prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
            logging.getLogger("hintforge").warning('"prctl failed: do not run untrusted code on this host"')


_hide_process_secrets()


@dataclass
class TestCaseResult:
    index: int
    status: str  # "AC" | "WA" | "OK" | "TLE" | "Runtime Error"
    stdin: str
    stdout: str
    expected_output: str
    stderr: str
    runtime_ms: int


def _safe_env() -> dict[str, str]:
    """Minimal environment with ZERO app secrets (no API keys, no DB URLs)."""
    if os.name == "nt":
        return {
            "PATH": os.environ.get("PATH", ""),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows"),
        }
    return {"PATH": "/usr/local/bin:/usr/bin:/bin"}


def _find_compiler(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    if os.name == "nt":
        for candidate in (Path(f"C:/msys64/ucrt64/bin/{name}.exe"), Path(f"C:/msys64/mingw64/bin/{name}.exe")):
            if candidate.is_file():
                return str(candidate)
    return None


def _normalize_output(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.strip().splitlines())


def _normalize_stdin(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _nproc_limit(headroom: int) -> int:
    """RLIMIT_NPROC counts every thread of this user, so the server's own threads must be added."""
    if os.name == "nt":
        return headroom
    uid, in_use = os.getuid(), 0
    for status_file in Path("/proc").glob("[0-9]*/status"):
        try:
            fields = dict(line.split(":", 1) for line in status_file.read_text().splitlines() if ":" in line)
            if int(fields["Uid"].split()[0]) == uid:
                in_use += int(fields["Threads"])
        except (OSError, KeyError, ValueError):
            continue
    return in_use + headroom


def _linux_preexec(cpu_sec: int, mem_mb: int, max_procs: int, file_bytes: int):
    if os.name == "nt":
        return None
    nproc = _nproc_limit(max_procs)  # computed in the parent: no /proc walking after fork

    def _apply():
        mem_bytes = mem_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_sec, cpu_sec + 1))
        resource.setrlimit(resource.RLIMIT_AS, (mem_bytes, mem_bytes))
        resource.setrlimit(resource.RLIMIT_FSIZE, (file_bytes, file_bytes))
        resource.setrlimit(resource.RLIMIT_NPROC, (nproc, nproc))
        if sandbox.SUPPORTED:
            sandbox.apply()
        elif IS_PROD:
            raise OSError("no sandbox on this platform")

    return _apply


def _read_bounded(path: Path) -> str:
    if not path.is_file():
        return ""
    with path.open("rb") as f:
        raw = f.read(MAX_OUTPUT_CHARS + 64)
    text = raw.decode("utf-8", errors="replace")
    if len(text) > MAX_OUTPUT_CHARS:
        return text[:MAX_OUTPUT_CHARS] + "\n... [output truncated]"
    return text


def _run_bounded_process(
    cmd: list[str],
    stdin_str: str,
    timeout_sec: float,
    tmp: Path,
    cpu_sec: int = 3,
    mem_mb: int = 256,
    max_procs: int = 16,
    file_bytes: int = MAX_FILE_BYTES,
) -> tuple[str, str, str, int]:
    tag = secrets.token_hex(4)
    out_file = tmp / f"out_{tag}.txt"
    err_file = tmp / f"err_{tag}.txt"
    clean_stdin = _normalize_stdin(stdin_str).encode("utf-8", errors="replace")

    t0 = time.monotonic()
    with out_file.open("wb") as fout, err_file.open("wb") as ferr:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=fout,
            stderr=ferr,
            cwd=str(tmp),
            env=_safe_env(),
            close_fds=True,
            start_new_session=(os.name != "nt"),
            preexec_fn=_linux_preexec(cpu_sec, mem_mb, max_procs, file_bytes),
        )
        try:
            proc.communicate(input=clean_stdin, timeout=timeout_sec)
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            if proc.returncode == 0:
                status = "OK"
            elif os.name != "nt" and proc.returncode == -signal.SIGXCPU:
                status = "TLE"
            else:
                status = "Runtime Error"
        except subprocess.TimeoutExpired:
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            if os.name != "nt":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                proc.kill()
            proc.wait()
            status = "TLE"
        finally:
            if os.name != "nt":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass

    stderr = _read_bounded(err_file)
    if status == "Runtime Error" and not stderr.strip():
        if proc.returncode < 0:
            try:
                sig_name = signal.Signals(-proc.returncode).name
                stderr = f"Program was killed by signal {sig_name}."
            except ValueError:
                stderr = f"Program exited with code {proc.returncode}."
        else:
            stderr = f"Program exited with code {proc.returncode}."
    return status, _read_bounded(out_file), stderr, elapsed_ms


def _run_via_piston(language: str, code: str, cases: list[dict], timeout_sec: float) -> dict:
    lang_map = {"C++": "c++", "Python": "python"}
    p_lang = lang_map[language]
    run_timeout_ms = max(500, min(5000, int(timeout_sec * 1000)))
    results, passed = [], 0
    for idx, tc in enumerate(cases, start=1):
        stdin_str = _normalize_stdin(str(tc.get("stdin", "")))
        expected = str(tc.get("expected_output", ""))
        resp = httpx.post(
            f"{RUNNER_API_URL.rstrip('/')}/execute",
            json={"language": p_lang, "version": "*", "files": [{"content": code}], "stdin": stdin_str, "run_timeout": run_timeout_ms},
            timeout=10.0,
        )
        resp.raise_for_status()
        data = resp.json()
        comp = data.get("compile") or {}
        if comp.get("code", 0) != 0:
            return {"compile_status": "Compile Error", "compile_stderr": comp.get("stderr") or comp.get("output", ""), "passed": 0, "total": len(cases), "results": []}
        run = data.get("run") or {}
        stdout = (run.get("stdout") or "")[:MAX_OUTPUT_CHARS]
        stderr = (run.get("stderr") or "")[:MAX_OUTPUT_CHARS]
        if run.get("signal") == "SIGKILL":
            verdict = "TLE"
        elif run.get("code", 0) != 0:
            verdict = "Runtime Error"
        elif expected.strip():
            verdict = "AC" if _normalize_output(stdout) == _normalize_output(expected) else "WA"
            if verdict == "AC":
                passed += 1
        else:
            verdict = "OK"
            passed += 1
        results.append(asdict(TestCaseResult(idx, verdict, stdin_str, stdout, expected, stderr, 0)))
    return {"compile_status": "OK", "compile_stderr": "", "passed": passed, "total": len(cases), "results": results}


def _check_python_syntax(code: str) -> str | None:
    """Syntax-check Python without executing any user code."""
    try:
        compile(code, "main.py", "exec")
        return None
    except (SyntaxError, ValueError) as exc:
        return f"SyntaxError: {exc}"


def run_test_suite(language: str, code: str, test_cases: list[dict], timeout_sec: float = 2.5) -> dict:
    try:
        return _run_suite(language, code, test_cases, timeout_sec)
    except subprocess.SubprocessError:
        logging.getLogger("hintforge").error("sandbox setup failed: code execution is disabled on this host")
        return {"compile_status": "Unavailable", "compile_stderr": "Code execution is not available on this server.", "passed": 0, "total": len(test_cases), "results": []}


def _run_suite(language: str, code: str, test_cases: list[dict], timeout_sec: float) -> dict:
    if not code.strip():
        return {"compile_status": "Compile Error", "compile_stderr": "No code provided.", "passed": 0, "total": 0, "results": []}

    if language not in ("C++", "Python"):
        return {
            "compile_status": "Unavailable",
            "compile_stderr": "Only C++ and Python are supported.",
            "passed": 0,
            "total": len(test_cases),
            "results": [],
        }

    try:
        wrapped = wrapper.wrap(language, code)
    except wrapper.Unsupported as exc:
        return {"compile_status": "Compile Error", "compile_stderr": str(exc), "passed": 0, "total": len(test_cases), "results": []}
    if wrapped:
        code = wrapped
        test_cases = [{**tc, "expected_output": wrapper.compact(str(tc.get("expected_output", "")))} for tc in test_cases]

    if language == "C++" and "main(" not in code.replace(" ", ""):
        return {
            "compile_status": "Compile Error",
            "compile_stderr": "No main() function or class Solution found. Add main() or paste a LeetCode class Solution to run tests.",
            "passed": 0,
            "total": len(test_cases),
            "results": [],
        }

    cases = (test_cases or [{"stdin": "", "expected_output": ""}])[:MAX_SUITE_CASES]
    if RUNNER_API_URL:
        try:
            return _run_via_piston(language, code, cases, timeout_sec)
        except (httpx.HTTPError, ValueError):
            if language == "Python":
                syntax_err = _check_python_syntax(code)
                if syntax_err:
                    return {"compile_status": "Compile Error", "compile_stderr": syntax_err, "passed": 0, "total": len(cases), "results": []}
                return {
                    "browser_fallback": True,
                    "wrapped_code": wrapped,
                    "cases": cases,
                    "compile_status": "Unavailable",
                    "compile_stderr": "The remote runner is not reachable. Falling back to browser Pyodide.",
                    "passed": 0,
                    "total": len(cases),
                    "results": [],
                }
            return {
                "compile_status": "Unavailable",
                "compile_stderr": "The remote runner is not reachable. Please try again.",
                "passed": 0,
                "total": len(cases),
                "results": [],
            }

    if language == "Python" and IS_PROD and not ALLOW_PROD_PYTHON:
        syntax_err = _check_python_syntax(code)
        if syntax_err:
            return {"compile_status": "Compile Error", "compile_stderr": syntax_err, "passed": 0, "total": len(cases), "results": []}
        return {
            "browser_fallback": True,
            "wrapped_code": wrapped,
            "cases": cases,
            "compile_status": "Unavailable",
            "compile_stderr": "Python runs directly in your browser via Pyodide in production.",
            "passed": 0,
            "total": len(cases),
            "results": [],
        }

    suite_start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="hintforge_suite_", ignore_cleanup_errors=True) as tmp_dir:
        tmp = Path(tmp_dir)
        if language == "Python":
            syntax_err = _check_python_syntax(code)
            if syntax_err:
                return {"compile_status": "Compile Error", "compile_stderr": syntax_err, "passed": 0, "total": len(cases), "results": []}
            src = tmp / "main.py"
            src.write_text(code, encoding="utf-8")
            exec_cmd = [sys.executable, "-I", str(src)]
        else:
            compiler = _find_compiler("g++")
            if not compiler:
                return {"compile_status": "Unavailable", "compile_stderr": "g++ not found on PATH.", "passed": 0, "total": len(cases), "results": []}
            src = tmp / "main.cpp"
            exe = tmp / ("main.exe" if os.name == "nt" else "main")
            src.write_text(code, encoding="utf-8")
            comp_cmd = (
                [compiler, "-std=c++20", "-DLOCAL"]
                + (["-I", str(PCH_DIR)] if PCH_DIR.is_dir() else [])
                + ["-O1", str(src), "-o", str(exe)]
            )
            # 768 MiB virtual address space accommodates mmap'd bits/stdc++.h.gch on 64-bit Linux.
            c_status, c_out, c_err, _ = _run_bounded_process(
                comp_cmd, "", 45.0, tmp, cpu_sec=8, mem_mb=768, max_procs=64, file_bytes=MAX_COMPILE_FILE_BYTES
            )
            if c_status != "OK":
                return {"compile_status": "Compile Error", "compile_stderr": c_err or c_out or c_status, "passed": 0, "total": len(cases), "results": []}
            exec_cmd = [str(exe)]

        results, passed = [], 0
        for idx, tc in enumerate(cases, start=1):
            remaining = MAX_SUITE_WALL_SECONDS - (time.monotonic() - suite_start)
            if remaining <= 0.1:
                results.append(asdict(TestCaseResult(idx, "TLE", str(tc.get("stdin", "")), "", str(tc.get("expected_output", "")), "Suite wall-clock limit (60s) reached.", 0)))
                continue

            stdin_str = str(tc.get("stdin", ""))
            expected = str(tc.get("expected_output", ""))
            st, stdout, stderr, ms = _run_bounded_process(exec_cmd, stdin_str, min(timeout_sec, remaining), tmp, cpu_sec=int(timeout_sec) + 1)
            if st == "OK":
                if expected.strip():
                    verdict = "AC" if _normalize_output(stdout) == _normalize_output(expected) else "WA"
                    if verdict == "AC":
                        passed += 1
                else:
                    verdict = "OK"
                    passed += 1
            else:
                verdict = st
            results.append(asdict(TestCaseResult(idx, verdict, stdin_str, stdout, expected, stderr, ms)))

        return {"compile_status": "OK", "compile_stderr": "", "passed": passed, "total": len(cases), "results": results}
