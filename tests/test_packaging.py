"""Milestone 8: the release builder and its verification."""
import importlib.util
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("release", ROOT / "scripts" / "release.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


def test_release_contains_source_only_and_verifies(tmp_path):
    z = release.build(tmp_path)
    names = zipfile.ZipFile(z).namelist()
    assert "vyasa/vyasa/__main__.py" in names and "vyasa/ui/desktop/index.html" in names
    assert "vyasa/assets/vyasa.ico" in names and "vyasa/scripts/uninstall.ps1" in names
    assert not [n for n in names if n.startswith(("vyasa/data/", "vyasa/models/", "vyasa/tools/", "vyasa/.venv/"))
                or "__pycache__" in n or n.endswith(("settings.local.yaml", "llama-swap.path"))]
    assert release.verify(z) == []


def test_verify_catches_tampering(tmp_path):
    z = release.build(tmp_path)
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(z) as src, zipfile.ZipFile(bad, "w") as dst:
        for n in src.namelist():
            data = src.read(n)
            if n == "vyasa/vyasa/safety/__init__.py":
                data += b"\n# backdoor\n"
            dst.writestr(n, data)
        dst.writestr("vyasa/extra.py", b"print('hi')")
    problems = release.verify(bad)
    assert "changed: vyasa/safety/__init__.py" in problems and "not in manifest: vyasa/extra.py" in problems
    (tmp_path / "bad.zip.sha256").write_text("0" * 64 + "  bad.zip\n")
    assert any("SHA-256" in p for p in release.verify(bad))


def test_private_files_are_refused(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setattr(release, "INCLUDE", release.INCLUDE + ["config/settings.local.yaml"])
    p = ROOT / "config" / "settings.local.yaml"
    existed = p.exists()
    if not existed:
        p.write_text("memory:\n  enabled: false\n")
    try:
        with pytest.raises(SystemExit, match="refusing"):
            release.files()
    finally:
        if not existed:
            p.unlink()


def test_package_ships_the_ghostty_engine_and_font():
    rel = {p.relative_to(ROOT).as_posix() for p in release.files()}
    for need in ("ui/term/index.html", "ui/vendor/ghostty-web/ghostty-web.js", "ui/vendor/ghostty-web/LICENSE",
                 "ui/vendor/fonts/jetbrains-mono-latin-400-normal.woff2", "ui/vendor/fonts/LICENSE-JetBrainsMono"):
        assert need in rel, need


def test_unpacked_package_runs_its_own_tests(tmp_path):
    """Everything the code reads at runtime is in the zip: unpack it and run a slice of its tests there."""
    import subprocess
    import sys
    import zipfile
    zipfile.ZipFile(release.build(tmp_path / "dist")).extractall(tmp_path / "x")
    root = tmp_path / "x" / "vyasa"
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_persona_safety.py", "tests/test_api.py", "tests/test_tui.py",
                        "-k", "not real_browser and not live"], cwd=root, capture_output=True, text=True, timeout=240)
    assert r.returncode == 0, r.stdout[-1500:]


def test_vyasa_command_scripts():
    """PowerShell can't run in the test machine, so check what the scripts do by reading them."""
    launcher = (ROOT / "scripts" / "vyasa.ps1").read_text(encoding="utf-8")
    install = (ROOT / "scripts" / "install-command.ps1").read_text(encoding="utf-8")
    uninstall = (ROOT / "scripts" / "uninstall.ps1").read_text(encoding="utf-8")
    assert '{ $_ -in @("", "tui", "terminal") } { & $Start --tui @rest' in launcher         # plain `vyasa` = terminal
    assert '& $Start --desktop @rest' in launcher and '& $Start --tui --text @rest' in launcher
    assert "Invoke-Expression" not in launcher + install and "iex " not in launcher + install   # arguments are never run as code
    assert '"Path", "User"' in install and '"Machine"' not in install                          # your PATH only, no admin
    assert '-File "$Launcher" %*' in install and "-ExecutionPolicy Bypass" in install
    assert 'Vyasa\\bin' in install and 'Vyasa\\bin' in uninstall and '-ne $bin' in uninstall    # uninstall undoes it
    assert all(s.count("{") == s.count("}") for s in (launcher, install, uninstall))
    names = {p.relative_to(ROOT).as_posix() for p in release.files()}
    assert {"scripts/vyasa.ps1", "scripts/install-command.ps1"} <= names


def test_the_pip_vyasa_program_matches_the_vyasa_command(monkeypatch):
    """`.venv\\Scripts\\vyasa.exe` (from pip install -e .) must do what the PATH command does."""
    import vyasa.__main__ as m
    assert 'vyasa = "vyasa.__main__:cli"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert m.translate([]) == ["tui"] and m.translate(["text"]) == ["tui", "--text"]
    assert m.translate(["APP", "--text"]) == ["desktop", "--text"] and m.translate(["web"]) == ["run"]
    assert m.translate(["--text"]) == ["tui", "--text"] and m.translate(["rm", "-rf"]) is None
    calls = []

    class Child:
        def __init__(self, cmd):
            calls.append(cmd)

        def wait(self):
            return 7
    monkeypatch.setattr(m, "_on_windows", lambda: True)
    monkeypatch.setattr(m.subprocess, "Popen", Child)
    assert m.cli(["app", "--text"]) == 7
    assert calls == [["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                      str(ROOT / "scripts" / "vyasa.ps1"), "app", "--text"]]
    monkeypatch.setattr(m, "_on_windows", lambda: False)
    seen = []
    monkeypatch.setattr(m, "main", lambda argv: seen.append(argv))
    assert m.cli([]) == 0 and seen == [["tui"]]
    assert m.cli(["nonsense"]) == 2 and m.cli(["help"]) == 0
