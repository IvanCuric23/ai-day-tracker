"""install.ps1 copies the program files of src\\clock, never local data that a dashboard built in the repo leaves there."""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def powershell():
    exe = shutil.which("powershell") or shutil.which("pwsh")
    if exe is None:
        if os.environ.get("CI"):
            pytest.fail("PowerShell is required in CI for the installer tests")
        pytest.skip("PowerShell not found")
    return exe


def test_install_copies_program_files_and_never_the_repos_local_data(powershell, tmp_path):
    # the copy line exactly as install.ps1 has it, run with $Repo and $Clock pointing at temporary folders
    line = next(ln for ln in (ROOT / "install.ps1").read_text(encoding="utf-8").splitlines()
                if re.match(r"\s*Copy-Item \(Join-Path \$Repo 'src\\clock\\\*'\)", ln))
    repo, clock = tmp_path / "repo", tmp_path / "clock"
    src = repo / "src" / "clock"
    (src / "days").mkdir(parents=True)
    (src / "__pycache__").mkdir()
    for name in ("my_day.py", "server.py", "dashboard_template.html", "my_day_template.html"):
        (src / name).write_text("program", encoding="utf-8")
    for name in ("index.html", "clock.log", "config.json"):                     # local, git-ignored files
        (src / name).write_text("repo data", encoding="utf-8")
    (src / "days" / "summary.json").write_text('{"repo": 1}', encoding="utf-8")
    (src / "days" / "colors.json").write_text('{"repo": 1}', encoding="utf-8")
    (src / "__pycache__" / "x.pyc").write_text("", encoding="utf-8")
    (clock / "days").mkdir(parents=True)                                        # the user's installed data
    (clock / "days" / "summary.json").write_text('{"user": 1}', encoding="utf-8")
    (clock / "days" / "colors.json").write_text('{"user": 1}', encoding="utf-8")
    (clock / "index.html").write_text("user page", encoding="utf-8")

    subprocess.run([powershell, "-NoProfile", "-Command", f"$Repo = '{repo}'; $Clock = '{clock}'; {line}"],
                   check=True, capture_output=True, text=True)

    assert sorted(p.name for p in clock.iterdir() if p.is_file()) == [
        "dashboard_template.html", "index.html", "my_day.py", "my_day_template.html", "server.py"]
    assert (clock / "index.html").read_text(encoding="utf-8") == "user page"
    assert (clock / "days" / "summary.json").read_text(encoding="utf-8") == '{"user": 1}'
    assert (clock / "days" / "colors.json").read_text(encoding="utf-8") == '{"user": 1}'
    assert sorted(p.name for p in (clock / "days").iterdir()) == ["colors.json", "summary.json"]
    assert not (clock / "__pycache__").exists()
    assert (clock / "my_day.py").read_text(encoding="utf-8") == "program"
