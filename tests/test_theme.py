"""Light/dark theme: the colour targets (WCAG contrast) and the switch that applies the chosen theme."""
import ast
import itertools
import json
import os
import re
import shutil
import subprocess

import pytest
from conftest import ROOT

CLOCK = ROOT / "src" / "clock"
THEMES = ("light", "dark")
# Targets the colour scheme must meet (WCAG 2.x): the tests derive their thresholds from these, never from the chosen colours.
TEXT = 4.5          # body and muted text, links, the accent as text
GRAPHIC = 3.0       # borders, grid and hour lines, today/selected outlines, project colours on the card
DISTINCT = 1.15     # neighbouring cell fills
# per page: (template, the surfaces text and lines sit on, the cell fills, the exact set of theme variables)
PAGES = {
    "dashboard": ("dashboard_template.html", ("bg", "card", "work", "weekend", "empty"), ("work", "weekend", "empty"),
                  {"bg", "card", "ink", "muted", "line", "work", "weekend", "empty", "accent", "sel", "shade"}),
    "day": ("my_day_template.html", ("bg", "card", "night", "chip"), (),
            {"bg", "card", "ink", "muted", "line", "night", "chip", "accent", "bad", "shade"}),
}


def _template(name: str) -> str:
    return (CLOCK / name).read_text(encoding="utf-8")


def _declarations(block: str) -> dict[str, str]:
    return {m.group(1): m.group(2).strip() for m in re.finditer(r"--([\w-]+):\s*([^;]+);", block)}


def theme_blocks(template: str) -> dict[str, dict[str, str]]:
    """The three variable blocks of a page: the light values on :root, and the dark values twice
    (for an Auto choice on a dark system, and for an explicit Dark)."""
    text = _template(template)
    patterns = {
        "light": r':root \{\s*color-scheme: light;(.*?)\}',
        "dark-auto": (r'@media \(prefers-color-scheme: dark\) \{\s*'
                      r':root:not\(\[data-theme="light"\]\) \{\s*color-scheme: dark;(.*?)\}'),
        "dark-chosen": r':root\[data-theme="dark"\] \{\s*color-scheme: dark;(.*?)\}',
    }
    return {name: _declarations(re.search(pattern, text, re.S).group(1)) for name, pattern in patterns.items()}


def theme_vars(template: str) -> dict[str, dict[str, str]]:
    blocks = theme_blocks(template)
    return {"light": blocks["light"], "dark": blocks["dark-chosen"]}


def rgb(color: str) -> tuple[float, float, float]:
    assert re.fullmatch(r"#[0-9a-f]{6}", color), color
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def luminance(color: tuple[float, float, float]) -> float:
    lin = [c / 255 / 12.92 if c / 255 <= 0.03928 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in color]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def blend(fg: str, bg: str, opacity: float) -> tuple[float, float, float]:
    """`fg` painted at `opacity` over `bg`."""
    return tuple(f * opacity + b * (1 - opacity) for f, b in zip(rgb(fg), rgb(bg), strict=True))


def palette_colors() -> dict[str, list[str]]:
    """Every project colour a page can show: my_day.py's PALETTE, and each template's fallback COLORS."""
    src = (CLOCK / "my_day.py").read_text(encoding="utf-8")
    found = {"PALETTE in my_day.py": ast.literal_eval(re.search(r"^PALETTE = (\[.*?\])", src, re.S | re.M).group(1))}
    for name, *_ in PAGES.values():
        found[f"COLORS in {name}"] = ast.literal_eval(
            re.search(r"^const COLORS = (\[.*?\]);", _template(name), re.S | re.M).group(1))
    return found


# ---- colour targets
@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("page", PAGES)
def test_text_and_accent_are_readable_on_every_surface(page, theme):
    name, surfaces, *_ = PAGES[page]
    v = theme_vars(name)[theme]
    for text in ("ink", "muted", "accent"):
        for surface in surfaces:
            assert contrast(rgb(v[text]), rgb(v[surface])) >= TEXT, (text, surface)
    if "bad" in v:                                       # red text in the work-log table, on the card
        assert contrast(rgb(v["bad"]), rgb(v["card"])) >= TEXT


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("page", PAGES)
def test_grid_lines_and_outlines_are_visible_on_every_surface(page, theme):
    name, surfaces, fills, _ = PAGES[page]
    v = theme_vars(name)[theme]
    for surface in surfaces:
        assert contrast(rgb(v["line"]), rgb(v[surface])) >= GRAPHIC, ("line", surface)
    for outline in [o for o in ("accent", "sel") if o in v]:
        for surface in ("bg", "card", *fills):
            assert contrast(rgb(v[outline]), rgb(v[surface])) >= GRAPHIC, (outline, surface)


@pytest.mark.parametrize("theme", THEMES)
def test_working_weekend_and_empty_cells_differ(theme):
    _, _, fills, _ = PAGES["dashboard"]
    v = theme_vars(PAGES["dashboard"][0])[theme]
    for a, b in itertools.combinations(fills, 2):
        assert contrast(rgb(v[a]), rgb(v[b])) >= DISTINCT, (a, b)


@pytest.mark.parametrize("theme", THEMES)
def test_out_of_month_text_stays_readable_where_it_is_faded(theme):
    # `.cell.out:not(.has) > *` is faded; those cells show the page background, or the weekend fill
    rule = re.search(r"\.cell\.out:not\(\.has\) > \* \{ opacity: ([\d.]+); \}", _template("dashboard_template.html"))
    opacity = float(rule.group(1))
    v = theme_vars("dashboard_template.html")[theme]
    for text in ("ink", "muted"):
        for surface in ("bg", "weekend"):
            assert contrast(blend(v[text], v[surface], opacity), rgb(v[surface])) >= TEXT, (text, surface)


@pytest.mark.parametrize("page", PAGES)
def test_the_page_defines_exactly_its_theme_variables_and_the_dark_values_are_written_alike(page):
    name, *_, names = PAGES[page]
    blocks = theme_blocks(name)
    assert set(blocks["light"]) == set(blocks["dark-chosen"]) == names
    assert blocks["dark-auto"] == blocks["dark-chosen"]        # Auto on a dark system and an explicit Dark look the same
    assert (blocks["light"]["shade"], blocks["dark-chosen"]["shade"]) == ("1", "0")


# ---- the project colours' shade, run under node (the pages' own code)
def _node():
    if shutil.which("node") is None:
        if os.environ.get("CI"):
            pytest.fail("node is required in CI for the theme JS tests")
        pytest.skip("node is needed to run the pages' inline JavaScript")


def _boot_script(html: str) -> str:
    m = re.search(r'<script id="theme-boot">(.*?)</script>', html, re.S)
    assert m, "no theme-boot script in the page"
    return m.group(1)


_BOOT_STUBS = """
const listeners = [], ops = [], posted = [];
globalThis.document = { documentElement: { dataset: {} } };
globalThis.parent = { id: "calendar" };
globalThis.window = { id: "this page" };
globalThis.location = { hash: %(hash)s, protocol: "file:" };
globalThis.addEventListener = (type, fn) => listeners.push([type, fn]);
const stubStored = %(stored)s, stubDenied = %(denied)s;
globalThis.localStorage = {
  getItem: k => { if (stubDenied) throw new Error("denied"); return k === "theme" ? stubStored : null; },
  setItem: (k, v) => { if (stubDenied) throw new Error("denied"); ops.push(["set", k, v]); },
  removeItem: k => { if (stubDenied) throw new Error("denied"); ops.push(["remove", k]); },
};
"""


def _run_node(tmp_path, script: str, probe: str, stored=None, hash_="", denied=False):
    """Runs `script` against stub document/location/localStorage, then prints JSON of the expression `probe`."""
    stubs = _BOOT_STUBS % {"hash": json.dumps(hash_), "stored": json.dumps(stored), "denied": json.dumps(denied)}
    js = tmp_path / "run.js"
    js.write_text(stubs + script + f"\nconsole.log(JSON.stringify({probe}));", encoding="utf-8")
    run = subprocess.run(["node", str(js)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def _alphas(page: str, colors: list[str], tmp_path) -> dict[str, float]:
    boot = _boot_script(_template(PAGES[page][0]))
    return _run_node(tmp_path, boot, f"Object.fromEntries({json.dumps(colors)}.map(c => [c, shadeAlpha(c)]))")


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("page", PAGES)
def test_every_project_colour_holds_against_the_card_in_both_themes(page, theme, tmp_path):
    _node()
    v = theme_vars(PAGES[page][0])[theme]
    for source, colors in palette_colors().items():
        alphas = _alphas(page, colors, tmp_path)
        for color in colors:
            effective = tuple(c * (1 - alphas[color] * float(v["shade"])) for c in rgb(color))      # black layer over the colour
            assert contrast(effective, rgb(v["card"])) >= GRAPHIC, (source, color)


@pytest.mark.parametrize("page", PAGES)
def test_a_colour_is_darkened_only_as_far_as_the_light_card_needs(page, tmp_path):
    _node()
    card = rgb(theme_vars(PAGES[page][0])["light"]["card"])
    colors = [c for cs in palette_colors().values() for c in cs]
    alphas = _alphas(page, colors, tmp_path)
    assert any(contrast(rgb(c), card) >= GRAPHIC for c in colors) and any(contrast(rgb(c), card) < GRAPHIC for c in colors)
    for color in colors:
        if contrast(rgb(color), card) >= GRAPHIC:
            assert alphas[color] == 0, color                                     # already holds 3:1: untouched
        else:
            less = tuple(c * (1 - alphas[color] + 0.06) for c in rgb(color))      # a clearly lighter shade must fail
            assert 0 < alphas[color] < 1 and contrast(less, card) < GRAPHIC, color


def test_both_pages_shade_alike_and_use_the_light_card_colour(tmp_path):
    _node()
    colors = [c for cs in palette_colors().values() for c in cs]
    assert _alphas("dashboard", colors, tmp_path) == _alphas("day", colors, tmp_path)
    for name, *_ in PAGES.values():
        assert re.search(r'const LIGHT_CARD = "(#\w+)"', _template(name)).group(1) == theme_vars(name)["light"]["card"]


def test_an_unusable_colour_value_gets_no_shade(tmp_path):
    _node()
    assert _alphas("dashboard", ["red", "#abc", "not a colour"], tmp_path) == {"red": 0, "#abc": 0, "not a colour": 0}


def test_the_colour_helpers_agree_with_known_wcag_values():
    assert contrast(rgb("#000000"), rgb("#ffffff")) == pytest.approx(21.0)
    assert contrast(rgb("#777777"), rgb("#ffffff")) == pytest.approx(4.48, abs=0.01)
    assert blend("#000000", "#ffffff", 0.5) == (127.5, 127.5, 127.5)


# ---- the switch, run under node
@pytest.fixture
def pages(built_day):
    clock, day = built_day
    return {"dashboard": (clock / "index.html").read_text(encoding="utf-8"),
            "day": (clock / "days" / f"my-day-{day}.html").read_text(encoding="utf-8")}


@pytest.mark.parametrize("page", PAGES)
@pytest.mark.parametrize("stored", ["dark", "light"])
def test_a_stored_theme_is_applied_before_first_paint(page, stored, pages, tmp_path):
    _node()
    out = _run_node(tmp_path, _boot_script(pages[page]), "{ ...document.documentElement.dataset }", stored=stored)
    assert out == {"theme": stored}


@pytest.mark.parametrize("page", PAGES)
@pytest.mark.parametrize("stored", [None, "auto", "purple", "<b>"])
def test_auto_or_an_unknown_value_sets_no_attribute(page, stored, pages, tmp_path):
    _node()
    assert _run_node(tmp_path, _boot_script(pages[page]), "{ ...document.documentElement.dataset }", stored=stored) == {}


@pytest.mark.parametrize("page", PAGES)
def test_unreadable_storage_falls_back_to_auto(page, pages, tmp_path):
    _node()
    assert _run_node(tmp_path, _boot_script(pages[page]), "{ ...document.documentElement.dataset }", denied=True) == {}


@pytest.mark.parametrize(("hash_", "stored", "denied", "expected"), [
    ("#theme=dark", "light", False, {"theme": "dark"}),        # the calendar's choice wins over this page's storage
    ("#theme=auto", "dark", False, {}),
    ("#theme=bogus", "light", False, {"theme": "light"}),      # not a theme: storage decides
    ("", "dark", False, {"theme": "dark"}),                    # opened on its own
    ("#theme=dark", None, True, {"theme": "dark"}),            # storage blocked: the address still carries it
])
def test_the_day_page_takes_the_calendars_theme_from_its_address_first(hash_, stored, denied, expected, pages, tmp_path):
    _node()
    out = _run_node(tmp_path, _boot_script(pages["day"]), "{ ...document.documentElement.dataset }",
                    stored=stored, hash_=hash_, denied=denied)
    assert out == expected


def test_the_day_page_follows_a_message_from_the_calendar_only(pages, tmp_path):
    _node()
    send = """
const [, onMessage] = listeners.find(([t]) => t === "message");
onMessage({ source: { id: "stranger" }, data: { theme: "light" } });          // not the parent: ignored
onMessage({ source: parent, data: { theme: "bogus" } });                       // not a theme: ignored
onMessage({ source: parent, data: { theme: "light" } });
"""
    probe = "{ ...document.documentElement.dataset }"
    assert _run_node(tmp_path, _boot_script(pages["day"]) + send, probe, stored="dark") == {"theme": "light"}
    back_to_auto = send + 'onMessage({ source: parent, data: { theme: "auto" } });'
    assert _run_node(tmp_path, _boot_script(pages["day"]) + back_to_auto, probe, stored="dark") == {}


_CALENDAR_STUBS = """
const els = {};
const element = id => ({ id, style: {}, dataset: {}, hidden: false, textContent: "", innerHTML: "", title: "", src: "", href: "",
  listeners: {}, addEventListener(type, fn) { this.listeners[type] = fn; }, contentWindow: { postMessage: m => posted.push(m) } });
document.getElementById = id => (els[id] = els[id] || element(id));
document.querySelectorAll = () => [];
globalThis.history = { replaceState() {} };
location.hash = "#2026-03-10";
"""
_CALENDAR_SUMMARY = {"2026-03-10": {"day": 1, "all": 1, "built": "x", "projects": [["P", 1, 1]], "rows": []}}
_CALENDAR_PROBE = """
(() => {
  const btn = els.theme;
  const state = () => ({ label: btn.textContent.split(" ").pop(), theme: document.documentElement.dataset.theme || "auto",
                         posted: posted.length ? posted[posted.length - 1].theme : null });
  const out = { start: state(), src: els.day.src, steps: [] };
  for (let i = 0; i < 3; i++) { btn.onclick(); out.steps.push(state()); }
  els.day.listeners.load();
  out.afterLoad = posted[posted.length - 1];
  out.ops = ops;
  return out;
})()
"""


def _calendar(pages, tmp_path, stored=None, denied=False) -> dict:
    page = pages["dashboard"]
    script = page[page.rindex("<script>") + len("<script>"):page.rindex("</script>")]
    script, n = re.subn(r"const S = .*?;\r?\n", lambda _: f"const S = {json.dumps(_CALENDAR_SUMMARY)};\n", script, count=1)
    assert n == 1
    return _run_node(tmp_path, _boot_script(page) + _CALENDAR_STUBS + script, _CALENDAR_PROBE, stored=stored, denied=denied)


def test_the_switch_cycles_auto_light_dark_and_stores_applies_and_tells_the_day_page(pages, tmp_path):
    _node()
    out = _calendar(pages, tmp_path)
    assert out["start"] == {"label": "Auto", "theme": "auto", "posted": None}
    assert [s["label"] for s in out["steps"]] == ["Light", "Dark", "Auto"]
    assert [s["theme"] for s in out["steps"]] == ["light", "dark", "auto"]                 # data-theme follows the label
    assert [s["posted"] for s in out["steps"]] == ["light", "dark", "auto"]                # the iframe is told each time
    assert out["ops"] == [["set", "theme", "light"], ["set", "theme", "dark"], ["remove", "theme"]]
    assert out["afterLoad"] == {"theme": "auto"}                                           # and again after each day page load
    assert out["src"].endswith("#theme=auto")


def test_the_day_page_is_opened_with_the_stored_theme_in_its_address(pages, tmp_path):
    _node()
    out = _calendar(pages, tmp_path, stored="dark")
    assert out["start"]["label"] == "Dark" and out["src"] == "days/my-day-2026-03-10.html#theme=dark"
    assert [s["label"] for s in out["steps"]] == ["Auto", "Light", "Dark"]


def test_with_storage_blocked_the_label_the_theme_and_the_iframe_still_agree(pages, tmp_path):
    _node()
    out = _calendar(pages, tmp_path, denied=True)
    assert [(s["label"], s["theme"], s["posted"]) for s in out["steps"]] == [
        ("Light", "light", "light"), ("Dark", "dark", "dark"), ("Auto", "auto", "auto")]
    assert out["ops"] == []                                                                # nothing could be stored
