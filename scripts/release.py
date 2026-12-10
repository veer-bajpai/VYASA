"""Builds a release zip with a manifest of SHA-256 checksums, and verifies one.

    python scripts/release.py build              -> dist/vyasa-<version>.zip and its .sha256
    python scripts/release.py verify <zip>       -> checks every file against the manifest

Only source files go in: never data/ (your memories, notes, audit log), models/, tools/,
the virtual environment, caches, or machine-specific config (settings.local.yaml, the
llama-swap paths). A release that contains any of them is refused.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INCLUDE = ["vyasa/**/*.py", "vyasa/**/*.yaml", "ui/**/*.html", "ui/**/*.js", "ui/**/*.css", "ui/design-reference/*.png", "ui/vendor/**/*", "config/settings.yaml",
           "config/aliases.yaml", "config/allowlists.yaml", "config/llama-swap.example.yaml", "scripts/*.ps1",
           "scripts/*.py", "tests/**/*.py", "docs/*.md", "assets/*", "README.md", "NOTICE.md", "requirements.txt",
           "pyproject.toml", ".gitignore"]
FORBIDDEN = ["data/*", "models/*", "tools/*", ".venv/*", "*/__pycache__/*", "*.pyc", "config/settings.local.yaml",
             "config/llama-swap.yaml", "config/llama-swap.path", "*.env", ".env", "*.key", "*.pem"]


def version() -> str:
    for line in (ROOT / "vyasa" / "__init__.py").read_text(encoding="utf-8").splitlines():
        if line.startswith("__version__"):
            return line.split("=")[1].strip().strip('"')
    raise SystemExit("no __version__")


def files() -> list[Path]:
    out: set[Path] = set()
    for pattern in INCLUDE:
        out.update(p for p in ROOT.glob(pattern) if p.is_file())
    rel = sorted(p.relative_to(ROOT).as_posix() for p in out)
    bad = [r for r in rel if any(fnmatch.fnmatch(r, f) for f in FORBIDDEN)]
    if bad:
        raise SystemExit(f"refusing to package private or generated files: {bad[:5]}")
    return [ROOT / r for r in rel]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build(dist: Path = ROOT / "dist") -> Path:
    ver = version()
    dist.mkdir(exist_ok=True)
    out = dist / f"vyasa-{ver}.zip"
    manifest = {"name": "vyasa", "version": ver, "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "files": {}}
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for p in files():
            rel = p.relative_to(ROOT).as_posix()
            data = p.read_bytes()
            manifest["files"][rel] = sha256(data)
            z.writestr(f"vyasa/{rel}", data)
        z.writestr("vyasa/MANIFEST.json", json.dumps(manifest, indent=1, sort_keys=True))
    digest = sha256(out.read_bytes())
    (dist / f"vyasa-{ver}.zip.sha256").write_text(f"{digest}  {out.name}\n", encoding="utf-8")
    print(f"{out}  {len(manifest['files'])} files  sha256 {digest}")
    return out


def verify(zip_path: Path) -> list[str]:
    """Problems found; empty means every file matches the manifest and nothing extra is present."""
    problems: list[str] = []
    side = zip_path.with_name(zip_path.name + ".sha256")
    if side.exists():
        want = side.read_text(encoding="utf-8").split()[0]
        if sha256(zip_path.read_bytes()) != want:
            problems.append("the zip's SHA-256 doesn't match its .sha256 file")
    with zipfile.ZipFile(zip_path) as z:
        names = set(z.namelist())
        if "vyasa/MANIFEST.json" not in names:
            return problems + ["no MANIFEST.json"]
        m = json.loads(z.read("vyasa/MANIFEST.json"))
        for rel, digest in m["files"].items():
            name = f"vyasa/{rel}"
            if name not in names:
                problems.append(f"missing: {rel}")
            elif sha256(z.read(name)) != digest:
                problems.append(f"changed: {rel}")
        extra = sorted(n for n in names - {f"vyasa/{r}" for r in m["files"]} - {"vyasa/MANIFEST.json"} if not n.endswith("/"))
        problems += [f"not in manifest: {n}" for n in extra]
    return problems


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "build":
        build()
    elif len(sys.argv) == 3 and sys.argv[1] == "verify":
        issues = verify(Path(sys.argv[2]))
        print("OK: every file matches the manifest." if not issues else "\n".join(issues))
        sys.exit(1 if issues else 0)
    else:
        print(__doc__)
        sys.exit(2)
