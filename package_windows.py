"""Build the Windows x64 portable ZIP. No local databases or user configuration are included."""
import hashlib
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"
BUILD = OUT / "portable-build"
PACKAGE = OUT / "DemonlistTracker-Windows-x64.zip"
FILES = ("console.cmd", "download.cmd", "sync.cmd", "demonlist.py", "api_http.py",
         "sources.py", "update_cache.py", "adapters.py", "database.py", "sync.py", "schema.sql", "README.md")


def dependency(url, expected):
    archive = OUT / "deps" / url.rsplit("/", 1)[1]
    archive.parent.mkdir(parents=True, exist_ok=True)
    if archive.exists():
        contents = archive.read_bytes()
    else:
        with urllib.request.urlopen(url, timeout=90) as response:
            contents = response.read()
    if hashlib.sha256(contents).hexdigest() != expected:
        raise RuntimeError(f"Invalid SHA-256 for {archive.name}")
    if not archive.exists():
        archive.write_bytes(contents)
    return archive


def build():
    runtime = dependency(
        "https://www.python.org/ftp/python/3.13.12/python-3.13.12-embed-amd64.zip",
        "76f238f606250c87c6beac75dccd35ee99070a13490555936abb6cb64ecce3d0")
    sqlite = dependency(
        "https://www.sqlite.org/2026/sqlite-amalgamation-3510300.zip",
        "acb1e6f5d832484bf6d32b681e858c38add8b2acdfd42ac5df24b8afb46552b4")
    with zipfile.ZipFile(sqlite) as archive:
        archive.extractall(sqlite.parent)
    subprocess.run(["cmake", "-S", ROOT, "-B", BUILD, "-A", "x64",
                    f"-DSQLITE_AMALGAMATION:PATH={sqlite.with_suffix('')}"], check=True)
    subprocess.run(["cmake", "--build", BUILD, "--config", "Release"], check=True)
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        output = Path(temp) / PACKAGE.name
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
            for name in FILES:
                bundle.write(ROOT / name, f"DemonlistTracker/{name}")
            for name in ("demonlist-console.exe", "demonlist-http.dll"):
                bundle.write(BUILD / name, f"DemonlistTracker/build/{name}")
            with zipfile.ZipFile(runtime) as python:
                for name in python.namelist():
                    contents = python.read(name)
                    if name == "python313._pth":
                        # Isolated mode ignores PATH and PYTHONPATH. Allow only our app and stdlib.
                        contents = b"python313.zip\r\n.\r\n..\r\n"
                    bundle.writestr(f"DemonlistTracker/runtime/{name}", contents)
        output.replace(PACKAGE)
    print(PACKAGE)
    print("SHA-256", hashlib.sha256(PACKAGE.read_bytes()).hexdigest())


if __name__ == "__main__":
    build()
