"""Static demo site: builds from committed files only, and shows what REPORT.md says."""

from __future__ import annotations

import ast
import csv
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
from matchday.site.data import (
    Labels,
    describe,
    load_club_colors,
    look_for,
    match_sheet_time,
    parse_fixture,
)
from matchday.site.diff import tokenize, word_diff
from matchday.site.palette import PALETTE, TEXT_PAIRS, contrast
from matchday.verify.messages import RULES, UnmappedReason, plain_reason, plain_reasons

REPO = Path(__file__).parent.parent
RESULTS = REPO / "evals" / "results"
TOP_PAGES = ["index.html", "explorer.html", "results.html"]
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


def _clone(dest: Path) -> Path:
    for rel in _tracked_files():
        f = dest / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, f)
    for absent in ("data", "runs", ".env"):
        assert not (dest / absent).exists(), f"{absent} must not be in a fresh clone"
    return dest


def _build_in(clone: Path) -> Path:
    """Build with the clone's own code, so nothing outside committed files is used."""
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


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _build_in(_clone(tmp_path_factory.mktemp("clone")))


def _read(site: Path, page: str) -> str:
    return (site / page).read_text(encoding="utf-8")


def _all_pages(site: Path) -> list[Path]:
    return sorted(site.rglob("*.html"))


def _e4_runs() -> list[dict]:
    with (RESULTS / "claims_e4.jsonl").open(encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def _demo_runs() -> list[dict]:
    path = RESULTS / "claims_demo.jsonl"
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def _no_scripts(page: str) -> str:
    return re.sub(r"<script.*?</script>", "", page, flags=re.S)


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

    def handle_endtag(self, tag: str) -> None:
        if tag not in self.VOID and self.stack:
            self.stack.pop()

    def handle_data(self, data: str) -> None:
        if not (self.stack and self.stack[-1]):
            self.parts.append(data)


def visible_text(page: str, skip_classes: frozenset[str] = frozenset()) -> str:
    p = _Text(set(skip_classes))
    p.feed(page)
    return " ".join(" ".join(p.parts).split())


NUM = re.compile(r"(?<![\w.])\d+(?:\.\d+)?%?")


# --- build -------------------------------------------------------------------------------


def test_build_writes_pages_and_bundled_assets(site: Path) -> None:
    for page in TOP_PAGES:
        assert (site / page).stat().st_size > 0
    fonts = {p.name for p in (site / "assets" / "fonts").iterdir()}
    woff2 = {"Inter-Regular.woff2", "SpaceGrotesk-Variable.woff2", "JetBrainsMono-Regular.woff2"}
    assert woff2 <= fonts
    assert {"OFL-Inter.txt", "OFL-SpaceGrotesk.txt", "OFL-JetBrainsMono.txt"} <= fonts
    assert (site / "assets" / "architecture.svg").exists()


def test_every_match_page_exists(site: Path) -> None:
    fixtures = {r["fixture_id"] for r in _e4_runs()}
    pages = {p.stem for p in (site / "matches").glob("*.html")}
    assert pages == fixtures
    explorer = _read(site, "explorer.html")
    for fid in fixtures:
        assert f'href="matches/{fid}.html"' in explorer


def test_output_is_self_contained(site: Path) -> None:
    """No external scripts, fonts, styles or trackers. The only links out go to the repo."""
    for f in site.rglob("*"):
        if f.suffix not in (".html", ".css", ".js"):
            continue
        text = f.read_text(encoding="utf-8")
        for url in re.findall(r"""https?://[^\s"'<>)]+""", text):
            assert url.startswith(settings.repo_url), f"{f.name}: external URL {url}"
        assert "@import" not in text
        assert not re.search(r"<script[^>]+src=\"(?!(\.\./)?assets/)", text), f.name


def test_every_page_has_footer(site: Path) -> None:
    pages = _all_pages(site)
    assert len(pages) == len(TOP_PAGES) + 20
    for page in pages:
        html = page.read_text(encoding="utf-8")
        assert FOOTER in visible_text(html), page.name
        assert f'href="{settings.repo_url}"' in html, page.name


def test_no_em_dashes(site: Path) -> None:
    for page in _all_pages(site):
        assert "—" not in page.read_text(encoding="utf-8"), page.name
    for f in (REPO / "src" / "matchday" / "site").rglob("*"):
        if f.suffix in (".html", ".js", ".css", ".py", ".toml"):
            assert "—" not in f.read_text(encoding="utf-8"), f


def test_heading_levels_do_not_skip(site: Path) -> None:
    for page in _all_pages(site):
        levels = [int(h) for h in re.findall(r"<h([1-6])\b", page.read_text(encoding="utf-8"))]
        assert levels and levels[0] == 1, page.name
        for prev, cur in zip(levels, levels[1:]):
            assert cur <= prev + 1, f"{page.name}: h{prev} then h{cur}"


LINK = re.compile(r"""(?:href|src|action)\s*=\s*["']([^"']*)["']|url\(\s*["']?([^"')]*)""")


def test_no_root_absolute_links(site: Path) -> None:
    """The site is served from /mls-matchday-desk/ on GitHub Pages, so links must be relative."""
    checked = 0
    for f in site.rglob("*"):
        if f.suffix not in (".html", ".css", ".js"):
            continue
        for m in LINK.finditer(f.read_text(encoding="utf-8")):
            url = m.group(1) if m.group(1) is not None else m.group(2)
            assert not url.startswith("/"), f"{f.relative_to(site)}: absolute link {url}"
            checked += 1
    assert checked > 0


def test_demo_run_intro_wording(site: Path) -> None:
    demo_fixtures = {
        json.loads(line)["fixture_id"]
        for line in (RESULTS / "claims_demo.jsonl").read_text().splitlines()
    }
    assert demo_fixtures
    for fid in demo_fixtures:
        text = visible_text((site / "matches" / f"{fid}.html").read_text(encoding="utf-8"))
        assert "A fresh run of the current code, with no human review during the run." in text


# --- match pages -------------------------------------------------------------------------


def test_every_claim_appears_on_some_page_without_js(site: Path) -> None:
    pages = [_no_scripts(p.read_text(encoding="utf-8")) for p in (site / "matches").glob("*.html")]
    allhtml = "\n".join(pages)
    runs = _e4_runs() + _demo_runs()
    claims = [c for r in runs for c in r["claims"]]
    drops = [v for r in runs for v in r["revisions"] if v["action"] == "drop"]
    assert allhtml.count('<li class="claim"') == len(claims) + len(drops)
    # Claim and run expanders start open, so facts are visible without JS.
    assert allhtml.count("<details open>") == len(claims) + len(drops)
    assert allhtml.count('<details class="run"') == len(runs)
    assert allhtml.count('<details class="run"') == allhtml.count('data-condition="')
    for c in claims:
        assert str(escape(c["text"])) in allhtml, c["text"]
        for f in c["cited_facts"]:
            assert str(escape(f["text"])) in allhtml, f["text"]
            assert f["fact_id"] in allhtml
    for p in pages:
        assert '<form class="filters" id="filters" hidden' in p


def test_match_page_index_matches_cards(site: Path) -> None:
    demo_fixtures = {r["fixture_id"] for r in _demo_runs()}
    for page in (site / "matches").glob("*.html"):
        html = page.read_text(encoding="utf-8")
        m = re.search(
            r'<script type="application/json" id="explorer-index">(.*?)</script>', html, re.S
        )
        assert m
        index = json.loads(m.group(1))
        for c in index["claims"]:
            assert f'id="{c["id"]}"' in html
        assert len(index["runs"]) == 8 + (page.stem in demo_fixtures)


def test_primary_run_is_4b_loop_on_seed_42_without_demo(site: Path) -> None:
    demo_fixtures = {r["fixture_id"] for r in _demo_runs()}
    for page in (site / "matches").glob("*.html"):
        html = page.read_text(encoding="utf-8")
        primary = html.split('id="primary-h"')[1].split('id="compare-h"')[0]
        if page.stem in demo_fixtures:
            assert "Demo run: 4B, loop on" in primary
        else:
            assert "E4: 4B, loop on, seed 42" in primary
        assert (
            'E4 runs predate citation-label stripping, so some 9B claims show labels like "F5"'
            in html
        )


def test_match_cards_show_primary_run_counts(site: Path) -> None:
    text = visible_text(_read(site, "explorer.html"))
    n_demo = len(_demo_runs())
    assert len(re.findall(r"\d+ claims · \d+ flagged \(4B, loop on\)", text)) == 20 - n_demo
    assert len(re.findall(r"\d+ claims · \d+ flagged \(demo, 4B, loop on\)", text)) == n_demo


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


# --- diff --------------------------------------------------------------------------------


def test_diff_splits_punctuation() -> None:
    assert [t.text for t in tokenize("won 2-1 at 7:30 PM, D.C. United's 11.1 xG.")] == [
        "won", "2-1", "at", "7:30", "PM", ",", "D.C", ".", "United's", "11.1", "xG", ".",
    ]  # fmt: skip
    segs = word_diff(
        "gone 7 matches without a win in the 2026 regular season.",
        "gone 7 matches without a win.",
    )
    assert [(s.op, s.text) for s in segs] == [
        ("same", "gone 7 matches without a win"),
        ("del", "in the 2026 regular season"),
        ("same", "."),
    ]
    assert segs[2].space_before is False
    assert [(s.op, s.text) for s in word_diff("same text", "same text")] == [("same", "same text")]


# --- plain checker messages -----------------------------------------------------------------


def _verifier_reason_prefixes() -> set[str]:
    """Literal starts of every reason string the verifier can write."""
    tree = ast.parse((REPO / "src" / "matchday" / "verify" / "verifier.py").read_text())

    def prefix(node: ast.AST) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.JoinedStr):
            first = node.values[0]
            if isinstance(first, ast.Constant):
                return first.value
        return None

    found: set[str] = set()
    for node in ast.walk(tree):
        # return False, "reason"
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Tuple):
            elts = node.value.elts
            if len(elts) == 2 and isinstance(elts[0], ast.Constant) and elts[0].value is False:
                p = prefix(elts[1])
                if p:
                    found.add(p)
        # reasons.append("...") / ctx_reasons.append(f"...")
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "append"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id.endswith("reasons")
        ):
            p = prefix(node.args[0])
            if p:
                found.add(p)
        # ClaimResult(reason="...")
        if isinstance(node, ast.keyword) and node.arg == "reason":
            p = prefix(node.value)
            if p:
                found.add(p)
    return found


def test_no_unmapped_checker_reasons() -> None:
    prefixes = _verifier_reason_prefixes()
    assert len(prefixes) >= 14, prefixes
    rule_prefixes = {r.prefix for r in RULES}
    missing = sorted(prefixes - rule_prefixes)
    assert not missing, f"verifier reasons with no plain-language rule: {missing}"
    stale = sorted(rule_prefixes - prefixes)
    assert not stale, f"rules for reasons the verifier no longer writes: {stale}"


def test_every_committed_reason_maps() -> None:
    reasons: set[str] = set()
    for f in RESULTS.glob("claims_*.jsonl"):
        for line in f.open(encoding="utf-8"):
            r = json.loads(line)
            reasons |= {c["verification"]["reason"] for c in r["claims"]}
            reasons |= {v["reason_before"] for v in r.get("revisions", [])}
    for f in RESULTS.glob("review_*.csv"):
        for row in csv.DictReader(f.open(encoding="utf-8", newline="")):
            reasons |= {row.get(k, "") for k in ("reasons", "reason_before", "reason_after")}
    reasons.discard("")
    assert reasons
    for r in reasons:
        assert plain_reasons(r), r


def test_plain_reason_examples() -> None:
    assert plain_reason("names not tied to fixture: ['New York']") == (
        "'New York' isn't a team or player in this match."
    )
    assert plain_reason("numbers not in cited facts: [6.0]") == (
        "6 doesn't appear in the cited facts."
    )
    assert plain_reason("numbers not in cited facts: [0.0, 20.0]") == (
        "0 and 20 don't appear in the cited facts."
    )
    # The joiner "; " also appears inside one reason.
    assert plain_reasons(
        "all-time is forbidden; data starts 2013; claim says 'home' but cited fact is for 'away'"
    ) == [
        'It says "all-time", but the data only goes back to 2013',
        "It says home, but the cited fact is an away record",
    ]
    with pytest.raises(UnmappedReason):
        plain_reasons("something new the verifier says")


# --- What to look for ----------------------------------------------------------------------


def test_look_for_wording_with_and_without_labels() -> None:
    labeled = describe("revised", "FP", "OK")
    assert labeled.startswith(
        "The checker wrongly flagged a correct claim; the loop rewrote it anyway."
    )
    unlabeled = describe("revised", None, None)
    assert unlabeled == "The checker flagged this; the loop rewrote it."
    for text in (unlabeled, describe("dropped", None, None), describe("flagged", None, None)):
        assert not re.search(r"\b(wrong|wrongly|error|correct|real)\b", text), text


def _claim(dom_id: str, text: str, status: str = "verified", revised: bool = False) -> dict:
    return {
        "dom_id": dom_id,
        "claim_id": dom_id.upper(),
        "text": text,
        "first_text": text,
        "status": status,
        "revised": revised,
    }


def test_look_for_rule_order_and_labels(tmp_path: Path) -> None:
    flagged_text = "The match kicks off in New York time."
    with (tmp_path / "review_e4_flagged.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["run_id", "claim_id", "original_text", "human_label"])
        w.writeheader()
        w.writerow(
            {"run_id": "other", "claim_id": "X", "original_text": flagged_text, "human_label": "FP"}
        )
    labels = Labels(tmp_path)
    primary = {
        "run_id": "p1",
        "title": "Primary",
        "claims": [_claim("c1", "Flagged one.", "flagged")],
        "dropped": [],
    }
    other = {
        "run_id": "o1",
        "title": "Other",
        "claims": [_claim("c2", "Rewritten.", revised=True)],
        "dropped": [_claim("d1", flagged_text, "dropped")],
    }
    lf = look_for([primary, other], labels)
    assert lf and lf["kind"] == "revised" and lf["dom_id"] == "c2"
    assert lf["flag_label"] is None
    assert lf["sentence"] == "The checker flagged this; the loop rewrote it."

    other["claims"] = []
    lf = look_for([primary, other], labels)
    assert lf["kind"] == "dropped" and lf["flag_label"] == "FP"
    assert lf["sentence"] == "The checker wrongly flagged a correct claim; the loop deleted it."

    other["dropped"] = []
    assert look_for([primary, other], labels)["kind"] == "flagged"
    primary["claims"] = [_claim("c1", "Fine.")]
    assert look_for([primary, other], labels) is None


def test_every_match_page_has_a_look_for_box(site: Path) -> None:
    for page in (site / "matches").glob("*.html"):
        html = page.read_text(encoding="utf-8")
        assert 'id="look-h"' in html, page.name
        m = re.search(r'class="look-link" data-open="([^"]+)"', html)
        if m:
            assert f'id="{m.group(1)}"' in html
        else:
            # Nothing to point to: then no claim on the page is anything but verified.
            assert "Every claim on this page passed the checker" in html
            assert not re.search(r'data-status="(flagged|unsupported|dropped)"', html)


# --- demo runs ---------------------------------------------------------------------------


def test_site_uses_demo_run_as_primary(tmp_path: Path) -> None:
    clone = _clone(tmp_path / "clone")
    demo_path = clone / "evals" / "results" / "claims_demo.jsonl"
    demo_fixtures = {json.loads(line)["fixture_id"] for line in demo_path.read_text().splitlines()}
    base = next(
        r
        for r in _e4_runs()
        if r["experiment"] == "e4_small_loopon_s42" and r["fixture_id"] not in demo_fixtures
    )
    demo = {**base, "run_id": "demo0000-run", "experiment": "demo", "labels_stripped": [0]}
    with demo_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(demo) + "\n")
    site = _build_in(clone)
    html = (site / "matches" / f"{base['fixture_id']}.html").read_text(encoding="utf-8")
    primary = html.split('id="primary-h"')[1].split('id="compare-h"')[0]
    assert "Demo run: 4B, loop on, seed 42" in primary
    compare = html.split('id="compare-h"')[1]
    assert compare.count('<details class="run"') == 8
    assert "(demo, 4B, loop on)" in visible_text((site / "explorer.html").read_text())


def _export_module():
    sys.path.insert(0, str(REPO))
    import evals.export_claims as ec

    return ec


def _run(fixture: str, sha: str, created: str, dirty: bool = False) -> dict:
    return {
        "run_id": f"{fixture}-{created}",
        "experiment": "demo",
        "fixture_id": fixture,
        "git_sha": sha,
        "created_at": created,
        "dirty": dirty,
    }


def test_demo_export_selection() -> None:
    ec = _export_module()
    runs, problems = ec.select_demo(
        [_run("A", "abc", "1"), _run("A", "abc", "2"), _run("B", "abc", "1")]
    )
    assert not problems
    assert sorted(r["run_id"] for r in runs) == ["A-2", "B-1"]

    _, problems = ec.select_demo([_run("A", "abc", "1"), _run("B", "def", "1")])
    assert any("more than one commit" in p for p in problems)
    _, problems = ec.select_demo([_run("A", "abc", "1", dirty=True)])
    assert any("dirty" in p for p in problems)
    _, problems = ec.select_demo([])
    assert problems


def test_demo_export_refuses_mixed_commits(tmp_path: Path) -> None:
    ec = _export_module()
    with pytest.raises(SystemExit):
        ec.export_demo([_run("A", "abc", "1"), _run("B", "def", "1")], tmp_path)
    assert not (tmp_path / "claims_demo.jsonl").exists()


def test_notes_cli_defaults_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    import matchday.agent.graph as graph
    from matchday import cli

    seen: dict = {}

    async def fake_run_notes(**kwargs):
        seen.update(kwargs)
        return {"error": "stop"}

    monkeypatch.setattr(graph, "run_notes", fake_run_notes)
    monkeypatch.setattr(cli.DataStore, "from_parquet", staticmethod(lambda _p: None))
    runner = CliRunner()
    runner.invoke(cli.app, ["notes", "FX1"])
    assert seen["experiment"] is None and seen["seed"] is None
    runner.invoke(cli.app, ["notes", "FX1", "--experiment", "demo", "--seed", "42"])
    assert seen["experiment"] == "demo" and seen["seed"] == 42


# --- results -----------------------------------------------------------------------------


def test_results_numbers_match_report(site: Path) -> None:
    report = (RESULTS / "REPORT.md").read_text(encoding="utf-8")
    report_nums = set(NUM.findall(report))
    page = _read(site, "results.html")
    # Axis ticks, provenance ids (run ids, file names) and checker messages are not results.
    text = visible_text(page, frozenset({"axis", "src", "reason"}))
    shown = set(NUM.findall(text))
    assert shown, "no numbers found on the results page"
    missing = sorted(shown - report_nums)
    assert not missing, f"numbers on results page not in REPORT.md: {missing}"

    for fig in ["87", "24.8%", "2345", "1879", "48.1%", "0 of 69", "0 of 365", "3.0% (8/267)"]:
        assert fig in report, fig
        assert fig in text, fig
    assert "We set the success test before running it. Too few real fixes happened" in text
    assert (
        "The checker confirms each name and number appears in the cited facts; it does not "
        "check that they are attached to the right team or stat."
    ) in text


def test_results_explains_itself(site: Path) -> None:
    html = _read(site, "results.html")
    assert html.count('<p class="why">') == 6
    text = visible_text(html)
    for term in [
        "Checker",
        "Loop",
        "Condition",
        "False flag",
        "Real error",
        "Planted error",
        "Held-out",
    ]:
        assert f"<dt>{term}</dt>" in html, term
    assert "1 real errors" not in text and "1 false flags" not in text
    assert "Unsupported additions" in text
    assert (
        "Austin lost 2 and drew 2 of those 4. The checker only confirms that 4 appears in a fact "
        "(4 away matches); it does not check what was counted."
    ) in text


def test_unsupported_additions_matches_report_wording() -> None:
    report = (RESULTS / "REPORT.md").read_text(encoding="utf-8")
    assert "| Unsupported additions |" in report
    assert "**Unsupported additions** (MISS_MINOR, TP_MINOR)" in report


def test_overview_headline_cards(site: Path) -> None:
    text = visible_text(_read(site, "index.html"))
    assert "87 to 8" in text
    assert "(0 of 69 team swaps, 0 of 365 number swaps)" in text
    assert "4B = 9B" in text and "For 24.8% more tokens." in text
    assert "Pregame notes for MLS matches" in text
    assert (
        "AI can draft sports notes in seconds, but one wrong stat in a club's notes is public "
        "and hard to take back. This project asks whether a small model on a laptop, with a "
        "code checker and a fix loop, can be as reliable as a model more than twice its size."
    ) in text
    assert text.index("hard to take back") < text.index("Assumed user")
    assert "Assumed user" in text and "assumption" in text
    assert "How to read this" in text
    assert re.search(r'href="matches/\w+\.html">Start here', _read(site, "index.html"))


def test_gallery_shows_human_labels(site: Path) -> None:
    text = visible_text(_read(site, "results.html"))
    for claim in [
        "Suárez has scored 2 goals in his last 5 appearances for D.C. United.",
        "lost all 4 of their away games",
        "Houston Dynamo FC has gone 0 wins in their last 5 matches",
    ]:
        assert claim in text
    assert "Both teams are currently winless in the 2026 regular season." in text
    assert "Source: human_label in review_demo.csv, run e05a2959, claim C02" in text
    assert text.count("Human label:") == 4


# --- human labels on demo runs -----------------------------------------------------------


def _demo_review_rows() -> list[dict[str, str]]:
    with (RESULTS / "review_demo.csv").open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _demo_fixture_ids() -> dict[str, str]:
    with (RESULTS / "claims_demo.jsonl").open(encoding="utf-8") as f:
        return {r["run_id"]: r["fixture_id"] for r in map(json.loads, f)}


def test_labeled_demo_claims_show_human_label(site: Path) -> None:
    rows = _demo_review_rows()
    assert len(rows) == 3
    fixtures = _demo_fixture_ids()
    names = {
        "MISS": "real error the checker missed (MISS)",
        "MISS_MINOR": "minor error the checker missed (MISS_MINOR)",
    }
    for r in rows:
        html = _read(site, f"matches/{fixtures[r['run_id']]}.html")
        primary = html.split('id="primary-h"')[1].split('id="compare-h"')[0]
        card = next(
            c for c in primary.split('<li class="claim"') if escape(r["original_text"]) in c
        )
        text = visible_text(card)
        assert f"Human review: {names[r['human_label']]}" in text
        assert r["claude_note"] in text
        assert f"review_demo.csv, run {r['run_id'][:8]}, claim {r['claim_id']}" in text
        # The labeled miss is what the page points to first.
        look = visible_text(html.split('id="look-h"')[1].split("</aside>")[0])
        assert r["original_text"] in look


def test_no_verifier_in_visible_text(site: Path) -> None:
    for page in sorted(site.rglob("*.html")):
        text = visible_text(page.read_text(encoding="utf-8"))
        # \b keeps file names like VERIFIER_BACKLOG.md out of the match.
        assert not re.search(r"\bverifiers?\b", text, re.I), page.name
        assert "inconclusive on truth" not in text, page.name
        ui = visible_text(
            page.read_text(encoding="utf-8"),
            frozenset({"claims", "facts", "claim-quote", "look-claim", "reason"}),
        )
        assert " allowed" not in ui, page.name


def test_missed_claims_show_missed_chip(site: Path) -> None:
    fixtures = _demo_fixture_ids()
    misses = [r for r in _demo_review_rows() if r["human_label"] in ("MISS", "MISS_MINOR")]
    assert misses
    for r in misses:
        html = _read(site, f"matches/{fixtures[r['run_id']]}.html")
        primary = html.split('id="primary-h"')[1].split('id="compare-h"')[0]
        card = next(
            c for c in primary.split('<li class="claim"') if escape(r["original_text"]) in c
        )
        assert '<span class="chip chip-missed">Missed by checker</span>' in card
        assert "Human review:" in visible_text(card)
    # Claims without a human miss label never get the chip.
    for page in (site / "matches").glob("*.html"):
        for card in page.read_text(encoding="utf-8").split('<li class="claim"')[1:]:
            if "chip-missed" in card:
                assert "Human review:" in visible_text(card), page.name


def test_legend_collapses_on_narrow_screens(site: Path) -> None:
    html = _read(site, f"matches/{settings.site_start_here}.html")
    assert '<details class="legend" id="legend" open>' in html
    assert '"(max-width: 720px)"' in (site / "assets" / "site.js").read_text(encoding="utf-8")


def test_human_label_legend(site: Path) -> None:
    text = visible_text(_read(site, f"matches/{settings.site_start_here}.html"))
    assert (
        "A person checked this claim after the run. Only a few demo claims were reviewed, "
        "chosen because they looked likely to be wrong."
    ) in text
    assert (
        "The checker does not judge what words like 'winless', 'bottom' or 'perfect' mean." in text
    )


def test_start_here_points_to_pinned_demo_match(site: Path) -> None:
    m = re.search(r'href="matches/(\w+)\.html">Start here', _read(site, "index.html"))
    assert m and m.group(1) == settings.site_start_here == "vzqoYzGJMa"
    html = _read(site, f"matches/{m.group(1)}.html")
    assert "Demo run: 4B, loop on" in html.split('id="primary-h"')[1]


def test_pinned_start_here_has_demo_run_and_human_miss() -> None:
    from matchday.site.build import start_here
    from matchday.site.data import (
        E4_FILE,
        build_matches,
        has_human_miss,
        load_demo_runs,
        load_runs,
    )

    matches = build_matches(
        load_runs(RESULTS / E4_FILE), load_demo_runs(RESULTS), load_club_colors(), Labels(RESULTS)
    )
    pinned = start_here(matches, settings.site_start_here)
    assert pinned["primary"]["is_demo"], "pinned Start here match has no demo run"
    assert has_human_miss(pinned), "pinned Start here match has no human-labeled miss"
    # Fallback rule without a pin: a demo match with a human-labeled miss.
    fallback = start_here(matches, "")
    assert fallback["primary"]["is_demo"] and has_human_miss(fallback)
    no_miss = next(m for m in matches if m["primary"]["is_demo"] and not has_human_miss(m))
    with pytest.raises(ValueError):
        start_here(matches, no_miss["fixture_id"])


def test_look_for_ranks_human_miss_first(tmp_path: Path) -> None:
    labels = Labels(tmp_path)
    miss = {**_claim("c2", "Perfect home record."), "human": {"label": "MISS", "note": "n"}}
    demo = {
        "run_id": "d1",
        "title": "Demo",
        "is_demo": True,
        "claims": [_claim("c1", "Rewritten.", revised=True), miss],
        "dropped": [],
    }
    lf = look_for([demo], labels)
    assert lf["kind"] == "human_miss" and lf["dom_id"] == "c2"
    miss["human"] = None
    assert look_for([demo], labels)["kind"] == "revised"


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
