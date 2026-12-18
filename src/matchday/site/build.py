"""Static demo site generator.

Reads only committed files: evals/results/ and docs/architecture.svg, plus the templates,
fonts and club colors in this package. Writes a self-contained site with no external
scripts, fonts or trackers.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from matchday.site import charts
from matchday.site.data import (
    SECTION_LABELS,
    explorer_matches,
    filter_index,
    load_club_colors,
    load_runs,
)
from matchday.site.palette import DIAGRAM_CARD_BG, css_vars
from matchday.site.results import build_results

PKG = Path(__file__).parent
TEMPLATES = PKG / "templates"
STATIC = PKG / "static"
MARKER = ".matchday-site"

NAV = [
    {"id": "overview", "label": "Overview", "href": "index.html"},
    {"id": "explorer", "label": "Match explorer", "href": "explorer.html"},
    {"id": "results", "label": "Results", "href": "results.html"},
]
PAGES = ["index.html", "explorer.html", "results.html"]


def make_env() -> Environment:
    """Jinja environment shared by the static site and the review page."""
    return Environment(
        loader=FileSystemLoader(TEMPLATES),
        autoescape=select_autoescape(["html"]),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )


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


def build_site(root: Path, out: Path) -> list[Path]:
    """Build the site from the repo at `root` into `out`. Returns the page paths."""
    root, out = root.resolve(), out.resolve()
    results_dir = root / "evals" / "results"
    runs = load_runs(results_dir / "claims_e4.jsonl")
    matches = explorer_matches(runs, load_club_colors())
    r = build_results(root)
    conds = {c["id"]: c for c in r["e4"]["conditions"]}
    muts = {m["op"]: m for m in r["mutation"]}
    total_claims = sum(len(x.claims) for x in runs)

    env = make_env()
    common = {
        "nav": NAV,
        "repo_url": _repo_url(),
        "asset_prefix": "",
        "r": r,
        "rv": r["review"],
        "small_on": conds["small_loopon"],
        "large_off": conds["large_loopoff"],
        "team_swap": muts["TEAM_SWAP"],
        "number_swap": muts["NUMBER_SWAP"],
        "cond_labels": charts.COND_LABELS,
        "total_claims": total_claims,
    }
    pages = {
        "index.html": (
            "overview.html",
            {
                "page_id": "overview",
                "page_title": "Verified pregame notes",
                "description": "Pregame notes drafted by a local model, every claim checked "
                "in code against the stat it cites.",
            },
        ),
        "explorer.html": (
            "explorer.html",
            {
                "page_id": "explorer",
                "page_title": "Match explorer",
                "description": "Every claim from the E4 experiment with its checker status "
                "and cited facts.",
                "matches": matches,
                "sections": [(k, v) for k, v in SECTION_LABELS.items()],
                "index_json": _json_for_script(filter_index(matches)),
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

    _prepare_out(out)
    _copy_assets(root, out)
    written = []
    for filename, (template, ctx) in pages.items():
        html = env.get_template(template).render(**common, **ctx)
        path = out / filename
        path.write_text(html, encoding="utf-8")
        written.append(path)
    return written


def _repo_url() -> str:
    from matchday.config import settings

    return settings.repo_url
