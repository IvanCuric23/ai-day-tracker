"""Light/dark theme: the colour targets (WCAG contrast) and the switch that applies the stored choice."""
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
# per page: (template, the surfaces text and lines sit on, the cell fills)
PAGES = {
    "dashboard": ("dashboard_template.html", ("bg", "card", "work", "weekend", "empty"), ("work", "weekend", "empty")),
    "day": ("my_day_template.html", ("bg", "card", "night", "chip"), ()),
}


def _template(name: str) -> str:
    return (CLOCK / name).read_text(encoding="utf-8")


def _split_args(text: str) -> list[str]:
    """Splits on the top-level commas of a light-dark(...) argument list (rgb(...) has none, but nest anyway)."""
    parts, depth, cur = [], 0, ""
    for ch in text:
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            parts.append(cur.strip())
            cur = ""
        else:
            cur += ch
    return parts + [cur.strip()]


def theme_vars(template: str) -> dict[str, dict[str, str]]:
    """{'light': {name: value}, 'dark': {...}} from the template's `--name: light-dark(light, dark)` declarations."""
    out = {"light": {}, "dark": {}}
    for m in re.finditer(r"--([\w-]+):\s*light-dark\(", _template(template)):
        text, depth, i = _template(template), 1, m.end()
        while depth:
            depth += (text[i] == "(") - (text[i] == ")")
            i += 1
        light, dark = _split_args(text[m.end():i - 1])
        out["light"][m.group(1)], out["dark"][m.group(1)] = light, dark
    return out


def rgb(color: str) -> tuple[float, float, float]:
    assert re.fullmatch(r"#[0-9a-f]{6}", color), color
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def luminance(color: tuple[float, float, float]) -> float:
    lin = [c / 255 / 12.92 if c / 255 <= 0.03928 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in color]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def shaded(color: str, shade: str) -> tuple[float, float, float]:
    """The project colour with the theme's `--shade` (an `rgb(r g b / alpha)` layer) painted over it."""
    m = re.fullmatch(r"rgb\((\d+) (\d+) (\d+) / ([\d.]+)\)", shade)
    assert m, shade
    over, alpha = [int(x) for x in m.groups()[:3]], float(m.group(4))
    return tuple(c * (1 - alpha) + o * alpha for c, o in zip(rgb(color), over))


def palette_colors() -> dict[str, list[str]]:
    """Every project colour a page can show: my_day.py's PALETTE, and each template's fallback COLORS."""
    src = (CLOCK / "my_day.py").read_text(encoding="utf-8")
    found = {"PALETTE in my_day.py": ast.literal_eval(re.search(r"^PALETTE = (\[.*?\])", src, re.S | re.M).group(1))}
    for page, (name, _, _) in PAGES.items():
        found[f"COLORS in {name}"] = ast.literal_eval(re.search(r"^const COLORS = (\[.*?\]);", _template(name), re.S | re.M).group(1))
    return found


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("page", PAGES)
def test_text_and_accent_are_readable_on_every_surface(page, theme):
    name, surfaces, _ = PAGES[page]
    v = theme_vars(name)[theme]
    for text in ("ink", "muted", "accent"):
        for surface in surfaces:
            assert contrast(rgb(v[text]), rgb(v[surface])) >= TEXT, (text, surface)
    if "bad" in v:                                       # red text in the work-log table, on the card
        assert contrast(rgb(v["bad"]), rgb(v["card"])) >= TEXT


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("page", PAGES)
def test_grid_lines_and_outlines_are_visible_on_every_surface(page, theme):
    name, surfaces, fills = PAGES[page]
    v = theme_vars(name)[theme]
    for surface in surfaces:
        assert contrast(rgb(v["line"]), rgb(v[surface])) >= GRAPHIC, ("line", surface)
    for outline in [o for o in ("accent", "sel") if o in v]:
        for surface in ("bg", "card", *fills):
            assert contrast(rgb(v[outline]), rgb(v[surface])) >= GRAPHIC, (outline, surface)


@pytest.mark.parametrize("theme", THEMES)
def test_working_weekend_and_empty_cells_differ(theme):
    name, _, fills = PAGES["dashboard"]
    v = theme_vars(name)[theme]
    for a, b in itertools.combinations(fills, 2):
        assert contrast(rgb(v[a]), rgb(v[b])) >= DISTINCT, (a, b)


@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("page", PAGES)
def test_every_project_colour_holds_against_the_card(page, theme):
    name = PAGES[page][0]
    v = theme_vars(name)[theme]
    for source, colors in palette_colors().items():
        for color in colors:
            assert contrast(shaded(color, v["shade"]), rgb(v["card"])) >= GRAPHIC, (source, color)


def test_the_colour_helpers_agree_with_known_wcag_values():
    assert contrast(rgb("#000000"), rgb("#ffffff")) == pytest.approx(21.0)
    assert contrast(rgb("#777777"), rgb("#ffffff")) == pytest.approx(4.48, abs=0.01)
    assert shaded("#ffffff", "rgb(0 0 0 / .5)") == (127.5, 127.5, 127.5)


def test_both_pages_define_the_same_variables_names_for_both_themes():
    for name, _, _ in PAGES.values():
        v = theme_vars(name)
        assert v["light"].keys() == v["dark"].keys() and len(v["light"]) >= 9


# ---- the switch, run under node
def _node():
    if shutil.which("node") is None:
        if os.environ.get("CI"):
            pytest.fail("node is required in CI for the theme JS tests")
        pytest.skip("node is needed to run the pages' inline JavaScript")


def _boot_script(html: str) -> str:
    m = re.search(r'<script id="theme-boot">(.*?)</script>', html, re.S)
    assert m, "no theme-boot script in the page"
    return m.group(1)


def _run_boot(script: str, stored, tmp_path, after: str = "") -> dict:
    """Runs a page's theme-boot script with a stub document/localStorage; returns {theme, handlers}."""
    stub = f"""
const listeners = [];
globalThis.document = {{ documentElement: {{ dataset: {{}} }} }};
globalThis.parent = {{ id: "calendar" }};
globalThis.window = {{ id: "day page" }};
globalThis.addEventListener = (type, fn) => listeners.push([type, fn]);
globalThis.localStorage = {{ getItem: k => k === "theme" ? {json.dumps(stored)} : null }};
"""
    probe = f"{after}\nconsole.log(JSON.stringify({{ ds: {{ ...document.documentElement.dataset }} }}));"
    js = tmp_path / "boot.js"
    js.write_text(stub + script + probe, encoding="utf-8")
    run = subprocess.run(["node", str(js)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)["ds"]


@pytest.fixture
def pages(built_day):
    clock, day = built_day
    return {"dashboard": (clock / "index.html").read_text(encoding="utf-8"),
            "day": (clock / "days" / f"my-day-{day}.html").read_text(encoding="utf-8")}


@pytest.mark.parametrize("page", PAGES)
@pytest.mark.parametrize("stored", ["dark", "light"])
def test_a_stored_theme_is_applied_before_first_paint(page, stored, pages, tmp_path):
    _node()
    assert _run_boot(_boot_script(pages[page]), stored, tmp_path) == {"theme": stored}


@pytest.mark.parametrize("page", PAGES)
@pytest.mark.parametrize("stored", [None, "auto", "purple", "<b>"])
def test_auto_or_an_unknown_value_sets_no_attribute(page, stored, pages, tmp_path):
    _node()
    assert _run_boot(_boot_script(pages[page]), stored, tmp_path) == {}


@pytest.mark.parametrize("page", PAGES)
def test_unreadable_storage_falls_back_to_auto(page, pages, tmp_path):
    _node()
    script = _boot_script(pages[page])
    stub = ('globalThis.document = { documentElement: { dataset: {} } };'
            'globalThis.addEventListener = () => {};'
            'globalThis.localStorage = { getItem() { throw new Error("denied"); } };')
    js = tmp_path / "denied.js"
    js.write_text(stub + script + "\nconsole.log(JSON.stringify({ ...document.documentElement.dataset }));", encoding="utf-8")
    run = subprocess.run(["node", str(js)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == {}


def test_the_day_page_follows_a_message_from_the_calendar_only(pages, tmp_path):
    _node()
    send = """
const [, onMessage] = listeners.find(([t]) => t === "message");
onMessage({ source: { id: "stranger" }, data: { theme: "light" } });          // not the parent: ignored
onMessage({ source: parent, data: { theme: "bogus" } });                       // not a theme: ignored
onMessage({ source: parent, data: { theme: "light" } });
"""
    assert _run_boot(_boot_script(pages["day"]), "dark", tmp_path, send) == {"theme": "light"}
    back_to_auto = send + 'onMessage({ source: parent, data: { theme: "auto" } });'
    assert _run_boot(_boot_script(pages["day"]), "dark", tmp_path, back_to_auto) == {}


def test_the_calendar_has_a_switch_that_stores_applies_and_tells_the_day_page(pages):
    page = pages["dashboard"]
    assert 'id="theme"' in page
    assert 'localStorage.setItem("theme"' in page and 'postMessage({ theme: t }' in page
    assert 'addEventListener("load", () => tellDay(themeStored()))' in page      # again after each day page load
