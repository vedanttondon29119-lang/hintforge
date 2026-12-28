from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

MAX_OUTPUT_CHARS = 8000


@dataclass
class RunResult:
    status: str  # "OK" | "Compile Error" | "Runtime Error" | "TLE" | "Unavailable"
    stdout: str
    stderr: str
    exit_code: int | None
    runtime_ms: int


def _truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n... [output truncated]"


def _to_str(data: str | bytes | None) -> str:
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return data


def _find_compiler(tool_name: str) -> str | None:
    found = shutil.which(tool_name)
    if found:
        return found

    if os.name == "nt":
        candidates = [
            Path(f"C:/msys64/ucrt64/bin/{tool_name}.exe"),
            Path(f"C:/msys64/mingw64/bin/{tool_name}.exe"),
        ]
        for path in candidates:
            if path.is_file():
                return str(path)

    return None


def _run_process(cmd: list[str], stdin_data: str, timeout_sec: float) -> RunResult:
    start = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            input=stdin_data,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        status = "OK" if proc.returncode == 0 else "Runtime Error"
        return RunResult(
            status=status,
            stdout=_truncate(proc.stdout),
            stderr=_truncate(proc.stderr),
            exit_code=proc.returncode,
            runtime_ms=elapsed_ms,
        )
    except subprocess.TimeoutExpired as exc:
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        return RunResult(
            status="TLE",
            stdout=_truncate(_to_str(exc.stdout)),
            stderr=_truncate(
                _to_str(exc.stderr) or f"Timed out after {timeout_sec:.1f}s (possible infinite loop)."
            ),
            exit_code=None,
            runtime_ms=elapsed_ms,
        )


def run_code(
    language: str,
    code: str,
    stdin_data: str = "",
    timeout_sec: float = 3.0,
) -> RunResult:
    if not code.strip():
        return RunResult(
            status="Compile Error",
            stdout="",
            stderr="No code provided.",
            exit_code=None,
            runtime_ms=0,
        )

    with tempfile.TemporaryDirectory(prefix="hintforge_") as tmp_dir:
        tmp = Path(tmp_dir)

        if language == "Python":
            src = tmp / "main.py"
            src.write_text(code, encoding="utf-8")
            return _run_process([sys.executable, str(src)], stdin_data, timeout_sec)

        if language in ("C++", "C"):
            compiler_name = "g++" if language == "C++" else "gcc"
            compiler = _find_compiler(compiler_name)
            if not compiler:
                return RunResult(
                    status="Unavailable",
                    stdout="",
                    stderr=f"{compiler_name} was not found on PATH. Install it (or add '{compiler_name}' to packages.txt on Streamlit Cloud).",
                    exit_code=None,
                    runtime_ms=0,
                )

            ext = ".cpp" if language == "C++" else ".c"
            src = tmp / f"main{ext}"
            exe = tmp / ("main.exe" if os.name == "nt" else "main")
            src.write_text(code, encoding="utf-8")

            compile_cmd = [compiler]
            if language == "C++":
                compile_cmd.append("-std=c++17")
            compile_cmd.extend(["-O2", str(src), "-o", str(exe)])

            try:
                comp = subprocess.run(
                    compile_cmd,
                    capture_output=True,
                    text=True,
                    timeout=10.0,
                )
            except subprocess.TimeoutExpired:
                return RunResult(
                    status="Compile Error",
                    stdout="",
                    stderr="Compilation timed out after 10.0s.",
                    exit_code=None,
                    runtime_ms=0,
                )

            if comp.returncode != 0:
                return RunResult(
                    status="Compile Error",
                    stdout=_truncate(comp.stdout),
                    stderr=_truncate(comp.stderr),
                    exit_code=comp.returncode,
                    runtime_ms=0,
                )

            return _run_process([str(exe)], stdin_data, timeout_sec)

        return RunResult(
            status="Unavailable",
            stdout="",
            stderr=f"Unsupported language: {language}",
            exit_code=None,
            runtime_ms=0,
        )