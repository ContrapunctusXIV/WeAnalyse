"""Build and package the Windows x64 portable WeAnalyse release."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
APP_DIR = DIST / "WeAnalyse"


def run(command: list[str], cwd: Path = ROOT) -> None:
    print("+", subprocess.list2cmdline(command), flush=True)
    subprocess.run(command, cwd=cwd, check=True)


def copy_licenses() -> None:
    target = APP_DIR / "licenses"
    target.mkdir(parents=True, exist_ok=True)
    notices = ["WeAnalyse third-party package versions", ""]
    for distribution in sorted(importlib.metadata.distributions(), key=lambda item: (item.name or "").lower()):
        name = distribution.name
        if not name:
            continue
        notices.append(f"{name}=={distribution.version}")
        candidates = []
        for item in distribution.files or []:
            upper = item.name.upper()
            if upper.startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE")):
                candidates.append(item)
        for relative in candidates:
            source = Path(distribution.locate_file(relative))
            if not source.is_file():
                continue
            destination = target / name / source.name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
    (APP_DIR / "THIRD_PARTY_NOTICES.txt").write_text("\n".join(notices) + "\n", encoding="utf-8")
    for source_name, destination_name in (("LICENSE", "LICENSE-Python.txt"),):
        source = Path(sys.base_prefix) / source_name
        if source.is_file():
            shutil.copy2(source, target / destination_name)


def smoke_test() -> None:
    executable = APP_DIR / "WeAnalyse.exe"
    run([str(executable), "--version"])
    for name in ("reader.html", "reader.css", "reader.js"):
        resource = APP_DIR / "_internal" / "weanalyse" / "web" / name
        if not resource.is_file() or resource.stat().st_size == 0:
            raise RuntimeError(f"Frozen IM reader resource is missing: {resource}")
    smoke = DIST / "smoke"
    if smoke.exists():
        shutil.rmtree(smoke)
    smoke.mkdir(parents=True)
    run([str(executable), "demo", "--seed", "7", "--out", str(smoke / "data"),
         "--report", str(smoke / "report.html"), "--quiet"])
    report = smoke / "report.html"
    if not report.is_file() or report.stat().st_size < 1_000_000:
        raise RuntimeError("Frozen demo report was not generated correctly")


def make_zip(version: str) -> tuple[Path, str]:
    archive = DIST / f"WeAnalyse-{version}-windows-x64.zip"
    if archive.exists():
        archive.unlink()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        for path in sorted(APP_DIR.rglob("*")):
            if path.is_file():
                bundle.write(path, Path("WeAnalyse") / path.relative_to(APP_DIR))
    with archive.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    (DIST / f"{archive.name}.sha256").write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    return archive, digest


def make_source_zip(version: str) -> tuple[Path, str]:
    archive = DIST / f"WeAnalyse-{version}-source.zip"
    if archive.exists():
        archive.unlink()
    roots = ("src", "tests", "docs", "scripts", "packaging", ".github")
    files = [ROOT / name for name in ("README.md", "LICENSE", "CHANGELOG.md", "pyproject.toml",
             "run.bat", "ui.bat", ".gitignore", ".gitattributes")]
    for root_name in roots:
        files.extend(path for path in (ROOT / root_name).rglob("*") if path.is_file())
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        for path in sorted(set(files)):
            relative = path.relative_to(ROOT)
            if any(part in {"__pycache__", ".pytest_cache", ".ruff_cache", "dist", "build"} for part in relative.parts):
                continue
            if any(part.endswith(".egg-info") for part in relative.parts):
                continue
            if path.suffix in {".pyc", ".pyo", ".log"}:
                continue
            bundle.write(path, Path("WeAnalyse-source") / relative)
    with archive.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    (DIST / f"{archive.name}.sha256").write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    return archive, digest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-smoke", action="store_true", help="Skip the frozen executable demo smoke test")
    parser.add_argument("--skip-zip", action="store_true", help="Build dist/WeAnalyse without creating the ZIP")
    args = parser.parse_args()
    if os.name != "nt":
        raise SystemExit("Windows portable release must be built on Windows x64.")
    try:
        import PyInstaller  # noqa: F401
    except ImportError as exc:
        raise SystemExit("Install build dependencies first: python -m pip install -r packaging/requirements-release.txt") from exc
    from weanalyse import __version__

    for path in (ROOT / "build", APP_DIR, ROOT / "packaging" / "build", ROOT / "packaging" / "dist"):
        if path.exists():
            shutil.rmtree(path)
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
         "--distpath", str(DIST), "--workpath", str(ROOT / "build"), "WeAnalyse.spec"], ROOT / "packaging")
    for relative in ("README.md", "LICENSE", "docs/data-sources.md", "docs/third-party.md", "packaging/START_HERE.txt"):
        source = ROOT / relative
        destination = APP_DIR / ("START_HERE.txt" if relative == "packaging/START_HERE.txt" else Path(relative).name)
        shutil.copy2(source, destination)
    copy_licenses()
    source_archive, source_digest = make_source_zip(__version__)
    (APP_DIR / "SOURCE.txt").write_text(
        "Upstream: https://github.com/ContrapunctusXIV/WeAnalyse\n"
        f"Corresponding source snapshot: {source_archive.name}\n"
        f"Source SHA-256: {source_digest}\n"
        "The source archive contains the application, tests, documentation and build scripts;\n"
        "it intentionally excludes outputs, chat records, caches, logs and local secrets.\n",
        encoding="utf-8",
    )
    if not args.skip_smoke:
        smoke_test()
    build_info = {
        "version": __version__,
        "platform": "windows-x64",
        "python": sys.version,
        "pyinstaller": importlib.metadata.version("pyinstaller"),
        "wechatauto_replica": importlib.metadata.version("wechatauto-replica"),
        "datasette": importlib.metadata.version("datasette"),
        "built_at": datetime.now(timezone.utc).isoformat(),
        "portable": True,
        "code_signed": False,
        "source_archive": source_archive.name,
        "source_sha256": source_digest,
        "source_snapshot": "working tree" if not os.environ.get("GITHUB_SHA") else os.environ["GITHUB_SHA"],
    }
    (APP_DIR / "build-info.json").write_text(json.dumps(build_info, ensure_ascii=False, indent=2), encoding="utf-8")
    if not args.skip_zip:
        archive, digest = make_zip(__version__)
        build_info["archive"] = archive.name
        build_info["sha256"] = digest
        (APP_DIR / "build-info.json").write_text(json.dumps(build_info, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Release: {archive}\nSHA-256: {digest}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
