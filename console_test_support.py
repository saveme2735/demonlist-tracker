"""Run the native Windows console against isolated fixtures."""
import subprocess
from pathlib import Path

EXE = Path(__file__).resolve().parent / "build" / "demonlist-console.exe"


def run_console(path, *commands):
    if not EXE.is_file():
        raise RuntimeError("Run build-console.cmd before testing the console.")
    result = subprocess.run(
        [EXE, path], input="\n".join((*commands, "exit", "")),
        encoding="utf-8", capture_output=True, timeout=20,
    )
    if result.returncode:
        raise AssertionError(result.stderr or f"Console returned {result.returncode}")
    return result.stdout
