"""Static demo site: builds from committed files only, and shows what REPORT.md says."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

import pytest
from markupsafe import escape

from matchday.config import settings
from matchday.site.data import load_club_colors, match_sheet_time, parse_fixture
from matchday.site.diff import word_diff
from matchday.site.palette import PALETTE, TEXT_PAIRS, contrast

REPO = Path(__file__).parent.parent
PAGES = ["index.html", "explorer.html", "results.html"]
FOOTER = (
    "Independent portfolio project. Not affiliated with or endorsed by Major League Soccer. "
    "Data from American Soccer Analysis."
)


def _tracked_files() -> list[str]:
    """Files a fresh clone would have: tracked, plus new files not ignored (pre-commit)."""
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [line for line in out.splitlines() if (REPO / line).is_file()]


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build the site in a copy of the repo with only committed files, from that copy's code."""
    clone = tmp_path_factory.mktemp("clone")
    for rel in _tracked_files():
        dest = clone / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, dest)
    for absent in ("data", "runs", ".env"):
        assert not (clone / absent).exists(), f"{absent} must not be in a fresh clone"
    script = (
        "import sys; sys.path.insert(0, 'src');"
        "from pathlib import Path;"
        "import matchday;"
        "assert Path(matchday.__file__).resolve().is_relative_to(Path.cwd().resolve());"
        "from matchday.site.build import build_site;"
        "build_site(Path('.'), Path('site'))"
    )
    subprocess.run([sys.executable, "-c", script], cwd=clone, check=True)
    return clone / "site"


def _read(site: Path, page: str) -> str:
    return (site / page).read_text(encoding="utf-8")


class _Text(HTMLParser):
    """Visible text, skipping script and style and any element with a skipped class."""

    VOID = {"meta", "link", "img", "br", "hr", "input", "rect", "circle", "line", "path"}

    def __init__(self, skip_classes: set[str]) -> None:
        super().__init__()
        self.skip_classes = skip_classes
        self.stack: list[bool] = []
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.VOID:
            return
        classes = set((dict(attrs).get("class") or "").split())
        skip = tag in ("script", "style") or bool(classes & self.skip_classes)
        self.stack.append(skip or (bool(self.stack) and self.stack[-1]))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        pass

    def handle_endtag(self, tag: str) -> None:
        if tag not in self.VOID and self.stack:
            self.stack.pop()

    def handle_data(self, data: str) -> None:
        if not (self.stack and self.stack[-1]):
            self.parts.append(data)


def visible_text(page: str, skip_classes: set[str] = frozenset()) -> str:
    p = _Text(set(skip_classes))
    p.feed(page)
    return " ".join(p.parts)


NUM = re.compile(r"(?<![\w.])\d+(?:\.\d+)?%?")


# --- build -------------------------------------------------------------------------------


def test_build_writes_pages_and_bundled_assets(site: Path) -> None:
    for page in PAGES:
        assert (site / page).stat().st_size > 0
    fonts = {p.name for p in (site / "assets" / "fonts").iterdir()}
    woff2 = {"Inter-Regular.woff2", "SpaceGrotesk-Variable.woff2", "JetBrainsMono-Regular.woff2"}
    assert woff2 <= fonts
    assert {"OFL-Inter.txt", "OFL-SpaceGrotesk.txt", "OFL-JetBrainsMono.txt"} <= fonts
    assert (site / "assets" / "architecture.svg").exists()


def test_output_is_self_contained(site: Path) -> None:
    """No external scripts, fonts, styles or trackers. The only links out go to the repo."""
    for f in site.rglob("*"):
        if f.suffix not in (".html", ".css", ".js"):
            continue
        text = f.read_text(encoding="utf-8")
        for url in re.findall(r"""https?://[^\s"'<>)]+""", text):
            assert url.startswith(settings.repo_url), f"{f.name}: external URL {url}"
        assert "@import" not in text
        assert not re.search(r"<script[^>]+src=\"(?!assets/)", text), f.name


def test_every_page_has_footer(site: Path) -> None:
    for page in PAGES:
        text = " ".join(visible_text(_read(site, page)).split())
        assert FOOTER in text, page
        assert f'href="{settings.repo_url}"' in _read(site, page), page


def test_no_em_dashes(site: Path) -> None:
    for page in PAGES:
        assert "—" not in _read(site, page), page
    for f in (REPO / "src" / "matchday" / "site").rglob("*"):
        if f.suffix in (".html", ".js", ".css", ".py", ".toml"):
            assert "—" not in f.read_text(encoding="utf-8"), f


# --- explorer ----------------------------------------------------------------------------


def _e4_runs() -> list[dict]:
    with (REPO / "evals" / "results" / "claims_e4.jsonl").open(encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def test_explorer_renders_every_claim_without_js(site: Path) -> None:
    page = _read(site, "explorer.html")
    # Remove the script so only server-rendered HTML counts.
    page = re.sub(r"<script.*?</script>", "", page, flags=re.S)
    runs = _e4_runs()
    claims = [c for r in runs for c in r["claims"]]
    drops = [v for r in runs for v in r["revisions"] if v["action"] == "drop"]
    assert page.count('<li class="claim"') == len(claims) + len(drops)
    for c in claims:
        assert str(escape(c["text"])) in page, c["text"]
        for f in c["cited_facts"]:
            assert str(escape(f["text"])) in page, f["text"]
            assert f["fact_id"] in page
    # Claim and run expanders start open, so facts are visible without JS.
    assert page.count("<details open>") == len(claims) + len(drops)
    assert page.count('<details class="run"') == len(runs)
    assert '<form class="filters" id="filters" hidden' in page


def test_explorer_index_matches_cards(site: Path) -> None:
    page = _read(site, "explorer.html")
    m = re.search(r'<script type="application/json" id="explorer-index">(.*?)</script>', page, re.S)
    assert m
    index = json.loads(m.group(1))
    for c in index["claims"]:
        assert f'id="{c["id"]}"' in page
    assert len(index["runs"]) == 160


def test_every_parsed_team_has_a_club_color() -> None:
    colors = load_club_colors()
    teams = set()
    for r in _e4_runs():
        fx = parse_fixture(r["fixture"])
        teams |= {fx.home, fx.away}
    missing = sorted(teams - set(colors))
    assert not missing, f"teams missing from club_colors.toml: {missing}"


def test_kickoff_match_sheet_format() -> None:
    fx = parse_fixture("Toronto FC vs Philadelphia Union, 4/22/2026 7:30 PM ET")
    assert (fx.home, fx.away) == ("Toronto FC", "Philadelphia Union")
    assert match_sheet_time(fx.kickoff) == "Wed 22 Apr · 7:30 PM ET"
    assert match_sheet_time(datetime(2026, 3, 14, 12, 5)) == "Sat 14 Mar · 12:05 PM ET"
    with pytest.raises(ValueError):
        parse_fixture("Toronto FC v Philadelphia Union")


def test_word_diff() -> None:
    ops = word_diff("gone 7 matches without a win in 2026.", "gone 7 matches without a win.")
    assert ("del", "win in 2026.") in ops and ("ins", "win.") in ops
    assert word_diff("same text", "same text") == [("same", "same text")]


# --- results -----------------------------------------------------------------------------


def test_results_numbers_match_report(site: Path) -> None:
    report = (REPO / "evals" / "results" / "REPORT.md").read_text(encoding="utf-8")
    report_nums = set(NUM.findall(report))
    page = _read(site, "results.html")
    # Axis ticks, provenance ids (run ids, file names) and verifier reason strings
    # are not results.
    text = visible_text(page, {"axis", "src", "reason"})
    shown = set(NUM.findall(text))
    assert shown, "no numbers found on the results page"
    missing = sorted(shown - report_nums)
    assert not missing, f"numbers on results page not in REPORT.md: {missing}"

    # Headline figures appear on both.
    for fig in ["87", "24.8%", "2345", "1879", "48.1%", "0 of 69", "0 of 365", "3.0% (8/267)"]:
        assert fig in report, fig
        assert fig in " ".join(text.split()), fig
    assert "inconclusive on truth" in text


def test_overview_headline_cards(site: Path) -> None:
    text = " ".join(visible_text(_read(site, "index.html")).split())
    assert "87 to 8" in text
    assert "+24.8%" in text
    assert "0 of 69 team swaps and 0 of 365 number swaps" in text
    assert "Assumed user" in text and "assumption" in text


def test_gallery_shows_human_labels(site: Path) -> None:
    text = " ".join(visible_text(_read(site, "results.html")).split())
    for claim in [
        "Suárez has scored 2 goals in his last 5 appearances for D.C. United.",
        "lost all 4 of their away games",
        "Houston Dynamo FC has gone 0 wins in their last 5 matches",
    ]:
        assert claim in text
    assert text.count("Human label:") == 3


# --- palette -----------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["dark", "light"])
def test_palette_meets_wcag_aa(mode: str) -> None:
    p = PALETTE[mode]
    for fg, bg in TEXT_PAIRS:
        ratio = contrast(p[fg], p[bg])
        assert ratio >= 4.5, f"{mode}: {fg} {p[fg]} on {bg} {p[bg]} is {ratio:.2f}:1"


def test_theme_css_uses_palette(site: Path) -> None:
    css = (site / "assets" / "theme.css").read_text(encoding="utf-8")
    for mode in PALETTE:
        for k, v in PALETTE[mode].items():
            assert f"--{k}: {v};" in css
    assert "prefers-color-scheme: light" in css


def test_contrast_function() -> None:
    assert round(contrast("#000000", "#FFFFFF"), 1) == 21.0
    assert contrast("#777777", "#777777") == 1.0
