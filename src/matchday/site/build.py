"""Static demo site generator.

Reads only committed files: evals/results/ and docs/architecture.svg, plus the templates,
fonts and club colors in this package. Writes a self-contained site with no external
scripts, fonts or trackers.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from matchday.site import charts
from matchday.site.data import (
    E4_FILE,
    SECTION_LABELS,
    Labels,
    build_matches,
    has_human_miss,
    load_club_colors,
    load_demo_runs,
    load_runs,
    page_index,
)
from matchday.site.palette import DIAGRAM_CARD_BG, css_vars
from matchday.site.results import build_results
from matchday.verify.messages import plain_reasons

PKG = Path(__file__).parent
TEMPLATES = PKG / "templates"
STATIC = PKG / "static"
MARKER = ".matchday-site"

NAV = [
    {"id": "overview", "label": "Overview", "href": "index.html"},
    {"id": "explorer", "label": "Match explorer", "href": "explorer.html"},
    {"id": "results", "label": "Results", "href": "results.html"},
]


def make_env() -> Environment:
    """Jinja environment shared by the static site and the review page."""
    env = Environment(
        loader=FileSystemLoader(TEMPLATES),
        autoescape=select_autoescape(["html"]),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["plain"] = plain_reasons
    return env


def theme_css() -> str:
    return (
        "/* Generated from matchday/site/palette.py. Dark is the default. */\n"
        f":root {{\n{css_vars('dark')}\n  --diagram-card: {DIAGRAM_CARD_BG};\n}}\n"
        "@media (prefers-color-scheme: light) {\n"
        f':root:not([data-theme="dark"]) {{\n{css_vars("light")}\n}}\n}}\n'
        f':root[data-theme="light"] {{\n{css_vars("light")}\n}}\n'
    )


def _prepare_out(out: Path) -> None:
    """Empty a previous build. Refuse to touch a non-empty folder this tool did not write."""
    if out.exists():
        if any(out.iterdir()) and not (out / MARKER).exists():
            raise FileExistsError(f"{out} is not empty and was not written by matchday site build")
        shutil.rmtree(out)
    (out / "assets" / "fonts").mkdir(parents=True)
    (out / "matches").mkdir()
    (out / MARKER).write_text("Written by `matchday site build`. Safe to delete.\n")


def _copy_assets(root: Path, out: Path) -> None:
    assets = out / "assets"
    for name in ("site.css", "site.js"):
        shutil.copy2(STATIC / name, assets / name)
    for f in sorted((STATIC / "fonts").iterdir()):
        if f.suffix in (".woff2", ".txt"):
            shutil.copy2(f, assets / "fonts" / f.name)
    shutil.copy2(root / "docs" / "architecture.svg", assets / "architecture.svg")
    (assets / "theme.css").write_text(theme_css(), encoding="utf-8")


def _json_for_script(data: object) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def start_here(matches: list[dict[str, Any]], pin: str = "") -> dict[str, Any]:
    """The pinned match, which must have a demo run with a human-labeled miss.

    Without a pin, by rule in kickoff order: the first demo match with a human-labeled miss,
    else the first demo match, else the first match whose main run has a loop rewrite, else
    the first match.
    """
    if pin:
        m = next((x for x in matches if x["fixture_id"] == pin), None)
        if m is None:
            raise ValueError(f"site_start_here {pin!r} is not a match on the site")
        if not has_human_miss(m):
            raise ValueError(f"site_start_here {pin!r} has no demo run with a human-labeled miss")
        return m
    demo = [m for m in matches if m["primary"]["is_demo"]]
    for m in demo:
        if has_human_miss(m):
            return m
    if demo:
        return demo[0]
    for m in matches:
        if any(c["revised"] for c in m["primary"]["claims"]):
            return m
    return matches[0]


def build_site(root: Path, out: Path) -> list[Path]:
    """Build the site from the repo at `root` into `out`. Returns the page paths."""
    from matchday.config import settings

    root, out = root.resolve(), out.resolve()
    results_dir = root / "evals" / "results"
    e4_runs = load_runs(results_dir / E4_FILE)
    demo_runs = load_demo_runs(results_dir)
    matches = build_matches(e4_runs, demo_runs, load_club_colors(), Labels(results_dir))
    r = build_results(root)
    conds = {c["id"]: c for c in r["e4"]["conditions"]}
    muts = {m["op"]: m for m in r["mutation"]}

    env = make_env()
    common = {
        "nav": NAV,
        "repo_url": settings.repo_url,
        "asset_prefix": "",
        "r": r,
        "rv": r["review"],
        "small_on": conds["small_loopon"],
        "large_off": conds["large_loopoff"],
        "team_swap": muts["TEAM_SWAP"],
        "number_swap": muts["NUMBER_SWAP"],
        "cond_labels": charts.COND_LABELS,
        "matches_count": len(matches),
        "n_demo": len(demo_runs),
    }
    pages: dict[str, tuple[str, dict[str, Any]]] = {
        "index.html": (
            "overview.html",
            {
                "page_id": "overview",
                "page_title": "Verified pregame notes",
                "description": "Pregame notes drafted by a local model, every claim checked "
                "in code against the stat it cites.",
                "start_here": start_here(matches, settings.site_start_here),
            },
        ),
        "explorer.html": (
            "explorer.html",
            {
                "page_id": "explorer",
                "page_title": "Match explorer",
                "description": "Every match with its drafted notes and checker results.",
                "matches": matches,
            },
        ),
        "results.html": (
            "results.html",
            {
                "page_id": "results",
                "page_title": "Results",
                "description": "Verifier and model experiment results, with blind spots.",
                "charts": {
                    "verifier": charts.verifier_flags(r["review"]),
                    "mutation": charts.mutation_recall(r["mutation"]),
                    "e4": charts.e4_error_rate(r["e4"]["conditions"]),
                    "loop": charts.loop_before_after(r["e4"]["loop"]),
                    "tokens": charts.tokens_per_note(r["e4"]["conditions"]),
                },
            },
        ),
    }
    for m in matches:
        pages[f"matches/{m['fixture_id']}.html"] = (
            "match.html",
            {
                "page_id": "match",
                "page_title": f"{m['home']} vs {m['away']}",
                "description": f"Drafted notes and checker results for {m['home']} vs {m['away']}.",
                "asset_prefix": "../",
                "m": m,
                "sections": list(SECTION_LABELS.items()),
                "index_json": _json_for_script(page_index(m)),
            },
        )

    _prepare_out(out)
    _copy_assets(root, out)
    written = []
    for filename, (template, ctx) in pages.items():
        html = env.get_template(template).render(**{**common, **ctx})
        path = out / filename
        path.write_text(html, encoding="utf-8")
        written.append(path)
    return written
