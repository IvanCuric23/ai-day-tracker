import json
import os
import re
import shutil
import subprocess
from datetime import datetime

import pytest
from conftest import DAY, PROMPTS, run_my_day


def test_builds_day_page_and_data(built_day):
    clock, day = built_day
    assert (clock / "days" / f"my-day-{day}.html").is_file()
    assert (clock / "index.html").is_file()
    data = json.loads((clock / "days" / f"{day}.json").read_text(encoding="utf-8"))
    assert [p["name"] for p in data["projects"]] == ["demo-proj"]
    assert data["union"]["all"] == 300                                 # two prompts 5 minutes apart
    assert [x[2] for x in data["projects"][0]["prompts"]] == list(PROMPTS)
    assert data["projects"][0]["rows"][0]["ticket"] == "ABC-123"


def test_summary_lists_the_day(built_day):
    clock, day = built_day
    summary = json.loads((clock / "days" / "summary.json").read_text(encoding="utf-8"))
    assert list(summary) == [DAY]
    assert summary[day]["projects"][0][0] == "demo-proj"


def test_unreadable_summary_is_logged_and_rebuilt(built_day, tmp_path):
    clock = tmp_path / "clock"
    shutil.copytree(built_day[0], clock, ignore=shutil.ignore_patterns("days", "index.html", "clock.log"))
    (clock / "days").mkdir()
    (clock / "days" / "summary.json").write_text("{ not json", encoding="utf-8")
    result = run_my_day(clock)
    assert result.returncode == 0, result.stderr
    assert "cannot read" in (clock / "clock.log").read_text(encoding="utf-8")
    assert list(json.loads((clock / "days" / "summary.json").read_text(encoding="utf-8"))) == [DAY]


def test_build_survives_an_unopenable_log_file(built_day, tmp_path):
    clock = tmp_path / "clock"
    shutil.copytree(built_day[0], clock, ignore=shutil.ignore_patterns("days", "index.html", "clock.log"))
    (clock / "clock.log").mkdir()                                      # opening a folder as the log file raises OSError
    result = run_my_day(clock)
    assert result.returncode == 0, result.stderr
    assert (clock / "days" / f"{DAY}.json").is_file()


def projects_built(clock):
    return [p["name"] for p in json.loads((clock / "days" / f"{DAY}.json").read_text(encoding="utf-8"))["projects"]]


def test_unreadable_history_sources_are_skipped(fresh_clock):
    home = fresh_clock.parent
    (home / ".copilot").mkdir()
    (home / ".copilot" / "session-store.db").write_text("this is not a sqlite database", encoding="utf-8")
    workspace = home / "AppData" / "Code" / "User" / "workspaceStorage" / "w"
    (workspace / "chatSessions").mkdir(parents=True)
    (workspace / "workspace.json").write_text("{ not json", encoding="utf-8")
    chat = workspace / "chatSessions" / "c.jsonl"
    chat.write_text(json.dumps({"kind": 0, "v": {"requests": [{"timestamp": "abc", "message": {"text": "x"}}]}}), encoding="utf-8")
    stamp = datetime.fromisoformat(f"{DAY}T12:00:00").timestamp()
    os.utime(chat, (stamp, stamp))
    result = run_my_day(fresh_clock)
    assert result.returncode == 0, result.stderr
    assert projects_built(fresh_clock) == ["demo-proj"]
    assert "skipping the Copilot session store" in (fresh_clock / "clock.log").read_text(encoding="utf-8")


def test_json_lines_that_are_not_objects_are_skipped(fresh_clock):
    session = fresh_clock.parent / ".claude" / "projects" / "p" / "s.jsonl"
    first, _, last = session.read_text(encoding="utf-8").splitlines()
    session.write_text("\n".join([first, "[]", "123", '"x"', last]), encoding="utf-8")
    stamp = datetime.fromisoformat(f"{DAY}T12:00:00").timestamp()
    os.utime(session, (stamp, stamp))
    result = run_my_day(fresh_clock)
    assert result.returncode == 0, result.stderr
    data = json.loads((fresh_clock / "days" / f"{DAY}.json").read_text(encoding="utf-8"))
    assert [x[2] for x in data["projects"][0]["prompts"]] == list(PROMPTS)


def add_vscode_chat(home, name, workspace, requests):
    """One VS Code chat session file (touched on DAY) under workspaceStorage/<name>, with its workspace.json."""
    folder = home / "AppData" / "Code" / "User" / "workspaceStorage" / name
    (folder / "chatSessions").mkdir(parents=True)
    (folder / "workspace.json").write_text(json.dumps(workspace), encoding="utf-8")
    chat = folder / "chatSessions" / "c.jsonl"
    chat.write_text(json.dumps({"kind": 0, "v": {"requests": requests}}), encoding="utf-8")
    stamp = datetime.fromisoformat(f"{DAY}T12:00:00").timestamp()
    os.utime(chat, (stamp, stamp))


def test_malformed_vscode_entries_are_skipped_and_valid_ones_kept(fresh_clock):
    def millis(hhmm):
        return int(datetime.fromisoformat(f"{DAY}T{hhmm}:00").timestamp() * 1000)

    home = fresh_clock.parent
    add_vscode_chat(home, "w1", {"folder": "file:///C:/VS/vs-proj"},
                    [{"timestamp": millis("11:00"), "message": {"text": "vs prompt"}},
                     {"timestamp": millis("11:05"), "message": ["not", "an", "object"]}])
    add_vscode_chat(home, "w2", {"folder": 5}, [{"timestamp": millis("12:00"), "message": {"text": "no folder"}}])
    result = run_my_day(fresh_clock)
    assert result.returncode == 0, result.stderr
    data = json.loads((fresh_clock / "days" / f"{DAY}.json").read_text(encoding="utf-8"))
    prompts = {p["name"]: [x[2] for x in p["prompts"]] for p in data["projects"]}
    assert prompts["vs-proj"] == ["vs prompt"]
    assert prompts["Other (no project folder)"] == ["no folder"]
    assert prompts["demo-proj"] == list(PROMPTS)


def test_clock_lines_are_read_from_the_clock_file_variable(fresh_clock):
    log = fresh_clock.parent / "clock.jsonl"                    # where conftest points CLOCK_FILE, not ~/.claude/clock
    log.write_text(json.dumps({"time": f"{DAY}T10:00:00", "event": "start", "tool": "Claude", "session": "s1234567",
                               "project": "demo-proj"}) + "\n", encoding="utf-8")
    result = run_my_day(fresh_clock)
    assert result.returncode == 0, result.stderr
    day = json.loads((fresh_clock / "days" / f"{DAY}.json").read_text(encoding="utf-8"))
    assert [(c["tool"], c["session"], c["start"]) for c in day["clock"]] == [("Claude", "s1234567", "10:00")]


def test_dashboard_shows_the_installed_version_when_version_file_exists(fresh_clock):
    (fresh_clock / "VERSION").write_text("1.2.3\n", encoding="utf-8")
    assert run_my_day(fresh_clock).returncode == 0
    assert '<span id="verno">v1.2.3</span>' in (fresh_clock / "index.html").read_text(encoding="utf-8")


def test_dashboard_has_the_update_button_and_api_url_when_version_file_exists(fresh_clock):
    (fresh_clock / "VERSION").write_text("1.2.3\n", encoding="utf-8")
    assert run_my_day(fresh_clock).returncode == 0
    page = (fresh_clock / "index.html").read_text(encoding="utf-8")
    assert 'id="updbtn"' in page and "Check for update" in page
    assert "https://api.github.com/repos/IvanCuric23/ai-day-tracker/releases/latest" in page
    assert "<!--VERSION-->" not in page and "<!--/VERSION-->" not in page


def test_dashboard_builds_without_a_version_file_and_shows_no_version(fresh_clock):
    assert not (fresh_clock / "VERSION").exists()
    assert run_my_day(fresh_clock).returncode == 0
    page = (fresh_clock / "index.html").read_text(encoding="utf-8")
    assert 'class="ver"' not in page and "<!--VERSION-->" not in page and "<!--/VERSION-->" not in page
    assert 'id="updbtn"' not in page and "Check for update" not in page and "api.github.com" not in page


def test_dashboard_escapes_the_version_text(fresh_clock):
    (fresh_clock / "VERSION").write_text("<b>&", encoding="utf-8")
    assert run_my_day(fresh_clock).returncode == 0
    page = (fresh_clock / "index.html").read_text(encoding="utf-8")
    assert '<span id="verno">v&lt;b&gt;&amp;</span>' in page
    assert '<span id="verno">v<b>&' not in page


# Fixture: Dec 2025 (plus 12-02 and 12-03, see below) for project "Proj" (hours: day mode / all mode).
# The month crosses into ISO week 1 of 2026.
#  12-01  projects 1.0 / 1.2, rows 0.9 / 1.1 -> remainder 0.1 shown as "other"
#  12-29  projects 1.0 / 1.0, one ticket that needs escaping, no remainder
#  12-30  projects 0.7 / 0.7, rows 0.72 / 0.72 -> rows exceed the total (rounding): no negative remainder
_PROJECT_FIXTURE = {
    "2025-12-01": {"day": 1.0, "all": 1.2, "built": "x", "projects": [["Proj", 1.0, 1.2]],
                   "rows": [["Proj", "ABC-1", 0.5, 0.6], ["Proj", "", 0.4, 0.5]]},
    "2025-12-29": {"day": 1.0, "all": 1.0, "built": "x", "projects": [["Proj", 1.0, 1.0]],
                   "rows": [["Proj", '<b>"q"', 1.0, 1.0]]},
    "2025-12-30": {"day": 0.7, "all": 0.7, "built": "x", "projects": [["Proj", 0.7, 0.7]],
                   "rows": [["Proj", "constructor", 0.52, 0.52], ["Proj", "123", 0.2, 0.2]]},
    # no Proj hours: must get no Days column
    "2025-12-02": {"day": 1.0, "all": 1.0, "built": "x", "projects": [["Other", 1.0, 1.0]],
                   "rows": [["Other", "X-1", 1.0, 1.0]]},
    # 0.01 h is at the table's own threshold: counted in the totals, but no Days column
    "2025-12-03": {"day": 0.01, "all": 0.01, "built": "x", "projects": [["Proj", 0.01, 0.01]],
                   "rows": [["Proj", "ABC-1", 0.01, 0.01]]},
}
_NODE_STUBS = """
const el = new Proxy(function () {}, { get: () => el, set: () => true, apply: () => el });
globalThis.document = { getElementById: () => el, querySelectorAll: () => [], documentElement: { dataset: {} } };
globalThis.localStorage = { getItem: () => null };
globalThis.location = { hash: "", protocol: "file:" };
globalThis.history = { replaceState() {} };
"""
_NODE_PROBE = """
;const out = {};
for (const [md, view] of [["day", "weeks"], ["day", "days"], ["all", "weeks"], ["all", "days"]]) {
  const pm = projectModel("Proj", 2025, 11, md, view), t = ticketTable("Ticket", pm.cols, pm.list, pm.totals, pm.all);
  out[md + "-" + view] = { all: t.all, cols: pm.cols.map(c => c.label), rows: t.rows.map(r => [r.label, r.t]), html: t.html };
}
console.log(JSON.stringify(out));
"""


@pytest.fixture
def project_tables(fresh_clock, tmp_path):
    """Runs the built dashboard's project-table code under node against _PROJECT_FIXTURE; returns its output."""
    if shutil.which("node") is None:
        if os.environ.get("CI"):
            pytest.fail("node is required in CI for the dashboard JS tests")
        pytest.skip("node is needed to run the dashboard's inline JavaScript")
    assert run_my_day(fresh_clock).returncode == 0
    page = (fresh_clock / "index.html").read_text(encoding="utf-8")
    script = page[page.rindex("<script>") + len("<script>"):page.rindex("</script>")]
    script, n = re.subn(r"const S = .*?;\r?\n", lambda _: f"const S = {json.dumps(_PROJECT_FIXTURE)};\n", script, count=1)
    assert n == 1
    js = tmp_path / "probe.js"
    boot = re.search(r'<script id="theme-boot">(.*?)</script>', page, re.S).group(1)       # defines themeStored, used by render()
    js.write_text(_NODE_STUBS + boot + script + _NODE_PROBE, encoding="utf-8")
    run = subprocess.run(["node", str(js)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def test_project_table_total_equals_the_legend_chip_and_shows_the_remainder_row(project_tables):
    # chip = sum of S[day].projects: 1.0 + 1.0 + 0.7 + 0.01 = 2.71 (day mode), 1.2 + 1.0 + 0.7 + 0.01 = 2.91 (all mode)
    assert project_tables["day-weeks"]["all"] == pytest.approx(2.71)
    assert project_tables["day-days"]["all"] == pytest.approx(2.71)         # hidden 12-03 (no column) still counts
    assert project_tables["all-weeks"]["all"] == pytest.approx(2.91)
    assert project_tables["all-days"]["all"] == pytest.approx(2.91)
    rows = dict((re.sub("<[^>]+>", "", label), t) for label, t in project_tables["day-weeks"]["rows"])
    assert rows["other (not split by ticket)"] == pytest.approx(0.1)        # only 12-01 has a positive remainder
    assert list(rows)[-1] == "other (not split by ticket)"                  # and it stays at the bottom
    assert [k for k in rows if "other" in k] == ["other (not split by ticket)"]   # 12-30 rounding adds no negative row


def test_project_table_escapes_tickets_names_no_ticket_and_keeps_prototype_names(project_tables):
    html = project_tables["day-weeks"]["html"]
    assert "&lt;b&gt;&quot;q&quot;" in html and '<b>"q"' not in html
    assert '<span class="tk">no ticket</span>' in html
    assert '<span class="tk">#123</span>' in html
    assert '<span class="tk">constructor</span>' in html                    # a ticket named like an Object property


def test_project_table_labels_the_week_across_the_year_boundary_and_days_with_hours(project_tables):
    assert project_tables["day-weeks"]["cols"] == ["Week 49", "Week 1"]      # Mon 29 Dec 2025 belongs to ISO week 1
    assert project_tables["day-days"]["cols"] == ["Mon 01.", "Mon 29.", "Tue 30."]


def test_project_table_row_total_counts_hidden_days_in_the_days_view(project_tables):
    # ABC-1 has 0.5 h on 12-01 and 0.01 h on 12-03, a day without a Days column: its Total still includes both
    for mode, expected in (("day", 0.51), ("all", 0.61)):
        totals = {view: dict((re.sub("<[^>]+>", "", label), t) for label, t in project_tables[f"{mode}-{view}"]["rows"])["ABC-1"]
                  for view in ("weeks", "days")}
        assert totals["days"] == pytest.approx(totals["weeks"]) == pytest.approx(expected)
