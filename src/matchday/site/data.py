"""Load committed result files into view models for the site.

Reads only files under evals/results/ and the club color table. Never touches data/ or runs/.
"""

from __future__ import annotations

import csv
import re
import tomllib
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from matchday.site.diff import word_diff
from matchday.verify.messages import plain_reasons

CLUB_COLORS_PATH = Path(__file__).parent / "club_colors.toml"
E4_FILE = "claims_e4.jsonl"
DEMO_FILE = "claims_demo.jsonl"
DEMO_EXPERIMENT = "demo"

FIXTURE_RE = re.compile(
    r"^(?P<home>.+) vs (?P<away>.+), (?P<m>\d{1,2})/(?P<d>\d{1,2})/(?P<y>\d{4}) "
    r"(?P<h>\d{1,2}):(?P<mi>\d{2}) (?P<ap>AM|PM) ET$"
)

STATUS = {
    "VERIFIED": ("verified", "Verified"),
    "FAILED": ("flagged", "Flagged"),
    "UNSUPPORTED": ("unsupported", "Unsupported"),
}
SECTION_LABELS = {
    "headline": "Headline",
    "form": "Form",
    "head_to_head": "Head to head",
    "players": "Players",
    "context": "Context",
}
CONDITION_LABELS = {
    "small_loopoff": "4B, loop off",
    "small_loopon": "4B, loop on",
    "large_loopoff": "9B, loop off",
    "large_loopon": "9B, loop on",
}
CONDITION_ORDER = list(CONDITION_LABELS)
DEFAULT_PRIMARY = ("small_loopon", 42)


# --- records as exported by evals/export_claims.py ---------------------------------------


class CitedFact(BaseModel):
    fact_id: str
    text: str


class Verification(BaseModel):
    status: str
    error_types: list[str]
    reason: str


class Claim(BaseModel):
    claim_id: str
    section: str
    text: str
    cited_facts: list[CitedFact]
    verification: Verification


class ClaimSnapshot(BaseModel):
    text: str
    cited_facts: list[CitedFact]


class Revision(BaseModel):
    round: int
    claim_id: str
    action: str
    before: ClaimSnapshot | None
    after: ClaimSnapshot | None
    status_before: str | None
    reason_before: str
    status_after: str | None
    duplicate_of: str | None


class TokenCount(BaseModel):
    node: str
    input_tokens: int
    output_tokens: int


class RunRecord(BaseModel):
    run_id: str
    model: str
    model_tag: str
    fixture_id: str
    fixture: str
    experiment: str
    seed: int
    loop: bool
    git_sha: str
    node_timings: dict[str, float]
    token_counts: list[TokenCount]
    claims: list[Claim]
    revisions: list[Revision]
    labels_stripped: list[int] | None = None

    @property
    def condition(self) -> str:
        return f"{self.model}_loop{'on' if self.loop else 'off'}"

    @property
    def is_demo(self) -> bool:
        return self.experiment == DEMO_EXPERIMENT


def load_runs(path: Path) -> list[RunRecord]:
    with path.open(encoding="utf-8") as f:
        return [RunRecord.model_validate_json(line) for line in f if line.strip()]


def load_demo_runs(results_dir: Path) -> list[RunRecord]:
    """Demo runs, if exported. Raises on a file that is not one demo run per fixture."""
    path = results_dir / DEMO_FILE
    if not path.exists():
        return []
    runs = load_runs(path)
    bad = [r.run_id for r in runs if not r.is_demo]
    if bad:
        raise ValueError(f"{DEMO_FILE} holds runs that are not tagged demo: {bad[:3]}")
    if len({r.fixture_id for r in runs}) != len(runs):
        raise ValueError(f"{DEMO_FILE} has more than one run for a fixture")
    return runs


# --- fixtures and teams -----------------------------------------------------------------


class Fixture(BaseModel):
    home: str
    away: str
    kickoff: datetime


def parse_fixture(s: str) -> Fixture:
    """Parse 'Home vs Away, M/D/YYYY H:MM PM ET'. Times in run records are New York time."""
    m = FIXTURE_RE.match(s)
    if not m:
        raise ValueError(f"cannot parse fixture string: {s!r}")
    hour = int(m["h"]) % 12 + (12 if m["ap"] == "PM" else 0)
    kickoff = datetime(int(m["y"]), int(m["m"]), int(m["d"]), hour, int(m["mi"]))
    return Fixture(home=m["home"], away=m["away"], kickoff=kickoff)


def match_sheet_time(dt: datetime) -> str:
    """'Wed 22 Apr · 7:30 PM ET'."""
    hour = dt.hour % 12 or 12
    ampm = "PM" if dt.hour >= 12 else "AM"
    return f"{dt:%a} {dt.day} {dt:%b} · {hour}:{dt:%M} {ampm} ET"


def load_club_colors(path: Path = CLUB_COLORS_PATH) -> dict[str, str]:
    with path.open("rb") as f:
        clubs = tomllib.load(f)["clubs"]
    bad = [k for k, v in clubs.items() if not re.fullmatch(r"#[0-9A-Fa-f]{6}", v)]
    if bad:
        raise ValueError(f"club_colors.toml: invalid color for {bad}")
    return clubs


def team_color(colors: dict[str, str], team: str) -> str:
    if team not in colors:
        raise KeyError(f"team {team!r} is missing from club_colors.toml")
    return colors[team]


# --- human review labels ----------------------------------------------------------------


def _csv(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


DEMO_REVIEW_FILE = "review_demo.csv"
MISS_LABELS = ("MISS", "MISS_MINOR")
HUMAN_LABEL_NAMES = {
    "MISS": "real error the checker missed (MISS)",
    "MISS_MINOR": "minor error the checker missed (MISS_MINOR)",
    "OK": "correct (OK)",
}


class Labels:
    """Human labels from the E4 review CSVs and from review_demo.csv.

    flag: label of a flagged claim (FP, TP, TP_MINOR). Matched by run and claim id, or else
    by exact claim text, as REPORT.md does for loop drops (each dropped claim "appears, word
    for word, as a flagged claim in a loop-off run").
    fix: label of a loop rewrite (OK, MISS, MISS_MINOR), by run and claim id.
    demo: label and note of a demo-run claim, by run and claim id. These come from a
    targeted check of claims likely to be wrong, not a random sample.
    """

    def __init__(self, results_dir: Path | None = None) -> None:
        self.flag_by_id: dict[tuple[str, str], str] = {}
        self.flag_by_text: dict[str, str] = {}
        self.fix_by_id: dict[tuple[str, str], str] = {}
        self.demo: dict[tuple[str, str], dict[str, str]] = {}
        if results_dir is None:
            return
        for r in _csv(results_dir / "review_e4_flagged.csv"):
            self.flag_by_id[(r["run_id"], r["claim_id"])] = r["human_label"]
            self.flag_by_text[r["original_text"]] = r["human_label"]
        for r in _csv(results_dir / "review_e4_fixed.csv"):
            self.fix_by_id[(r["run_id"], r["claim_id"])] = r["human_label"]
        for r in _csv(results_dir / DEMO_REVIEW_FILE):
            if r["human_label"] not in HUMAN_LABEL_NAMES:
                raise ValueError(f"{DEMO_REVIEW_FILE}: unknown label {r['human_label']!r}")
            self.demo[(r["run_id"], r["claim_id"])] = {
                "label": r["human_label"],
                "name": HUMAN_LABEL_NAMES[r["human_label"]],
                "note": r["claude_note"],
                "source": f"{DEMO_REVIEW_FILE}, run {r['run_id'][:8]}, claim {r['claim_id']}",
            }

    def flag(self, run_id: str, claim_id: str, text: str) -> tuple[str | None, str]:
        """(label, where it came from)."""
        if (run_id, claim_id) in self.flag_by_id:
            return self.flag_by_id[(run_id, claim_id)], "review_e4_flagged.csv, this claim"
        if text in self.flag_by_text:
            return (
                self.flag_by_text[text],
                "review_e4_flagged.csv, the same text flagged in a loop-off run",
            )
        return None, ""

    def fix(self, run_id: str, claim_id: str) -> str | None:
        return self.fix_by_id.get((run_id, claim_id))


# --- view models -----------------------------------------------------------------------


def _plain(reason: str | None) -> list[str]:
    return plain_reasons(reason) if reason else []


def _revision_view(v: Revision) -> dict[str, Any]:
    out: dict[str, Any] = {
        "round": v.round,
        "action": v.action,
        "status_before": v.status_before,
        "reason_before": v.reason_before,
        "plain_before": _plain(v.reason_before),
        "diff": None,
        "changed": False,
    }
    if v.action == "fix" and v.before and v.after:
        out["diff"] = word_diff(v.before.text, v.after.text)
        out["changed"] = v.before.text != v.after.text
    return out


def _claim_view(dom_id: str, c: Claim, revisions: list[Revision]) -> dict[str, Any]:
    key, label = STATUS[c.verification.status]
    revs = [_revision_view(v) for v in revisions]
    first = next((v.before.text for v in revisions if v.before is not None), c.text)
    return {
        "dom_id": dom_id,
        "claim_id": c.claim_id,
        "section": c.section,
        "section_label": SECTION_LABELS.get(c.section, c.section),
        "text": c.text,
        "status": key,
        "status_label": label,
        "reason": c.verification.reason,
        "plain": _plain(c.verification.reason),
        "cited_facts": [f.model_dump() for f in c.cited_facts],
        "revisions": revs,
        "revised": any(v["changed"] for v in revs),
        "first_text": first,
    }


def _dropped_view(dom_id: str, v: Revision) -> dict[str, Any]:
    assert v.before is not None
    return {
        "dom_id": dom_id,
        "claim_id": v.claim_id,
        "section": "",
        "section_label": "Section not recorded",
        "text": v.before.text,
        "status": "dropped",
        "status_label": "Dropped by loop",
        "reason": v.reason_before,
        "plain": _plain(v.reason_before),
        "cited_facts": [f.model_dump() for f in v.before.cited_facts],
        "revisions": [_revision_view(v)],
        "revised": False,
        "first_text": v.before.text,
    }


def run_view(r: RunRecord, prefix: str) -> dict[str, Any]:
    by_claim: dict[str, list[Revision]] = {}
    for v in r.revisions:
        by_claim.setdefault(v.claim_id, []).append(v)
    claims = [
        _claim_view(f"{prefix}c{i}", c, by_claim.get(c.claim_id, []))
        for i, c in enumerate(r.claims)
    ]
    final_ids = {c.claim_id for c in r.claims}
    dropped = [
        _dropped_view(f"{prefix}d{i}", v)
        for i, v in enumerate(r.revisions)
        if v.action == "drop" and v.before is not None and v.claim_id not in final_ids
    ]
    label = CONDITION_LABELS[r.condition]
    return {
        "dom_id": prefix,
        "run_id": r.run_id,
        "short_id": r.run_id[:8],
        "is_demo": r.is_demo,
        "condition": r.condition,
        "condition_label": label,
        "title": f"{'Demo run' if r.is_demo else 'E4'}: {label}, seed {r.seed}",
        "model_tag": r.model_tag,
        "loop": r.loop,
        "seed": r.seed,
        "git_sha": r.git_sha,
        "latency": sum(r.node_timings.values()),
        "tokens": sum(t.input_tokens + t.output_tokens for t in r.token_counts),
        "claims": claims,
        "dropped": dropped,
        "n_claims": len(claims),
        "n_flagged": sum(c["status"] == "flagged" for c in claims),
        "n_unsupported": sum(c["status"] == "unsupported" for c in claims),
    }


# --- "What to look for" -----------------------------------------------------------------

FLAG_SENTENCE = {
    "FP": "The checker wrongly flagged a correct claim",
    "TP": "The checker caught a real error",
    "TP_MINOR": "The checker caught scope the cited facts do not state",
}
FIX_SENTENCE = {
    "OK": "A reviewer labeled the rewrite correct.",
    "MISS_MINOR": "A reviewer found the rewrite still adds scope the facts do not state.",
    "MISS": "A reviewer found the rewrite still wrong.",
}
KIND_ORDER = ["revised", "dropped", "flagged", "unsupported"]
HUMAN_MISS_SENTENCE = {
    "MISS": "The checker passed this claim, but a person who checked it found a real error.",
    "MISS_MINOR": "The checker passed this claim, but a person who checked it found a minor error.",
}


def is_human_miss(c: dict[str, Any]) -> bool:
    h = c.get("human")
    return bool(h) and h["label"] in MISS_LABELS


def _kind(c: dict[str, Any]) -> str | None:
    if c["revised"]:
        return "revised"
    if c["status"] in ("dropped", "flagged", "unsupported"):
        return c["status"]
    return None


def describe(kind: str, flag_label: str | None, fix_label: str | None) -> str:
    """Plain description of a claim worth a look. Says no more than the labels support:
    without a human label it describes only what happened."""
    if kind == "revised":
        if flag_label == "FP":
            s = "The checker wrongly flagged a correct claim; the loop rewrote it anyway."
        elif flag_label:
            s = f"{FLAG_SENTENCE[flag_label]}; the loop rewrote the claim."
        else:
            s = "The checker flagged this; the loop rewrote it."
        if fix_label:
            s += " " + FIX_SENTENCE[fix_label]
        return s
    if kind == "dropped":
        if flag_label == "FP":
            return "The checker wrongly flagged a correct claim; the loop deleted it."
        if flag_label:
            return f"{FLAG_SENTENCE[flag_label]}; the loop deleted the claim."
        return "The checker flagged this; the loop deleted it."
    if kind == "flagged":
        if flag_label:
            return f"{FLAG_SENTENCE[flag_label]}."
        return "The checker flagged this claim. Compare it with the cited facts to judge."
    return "This claim cites no facts, so the checker could not confirm it."


def look_for(runs: list[dict[str, Any]], labels: Labels) -> dict[str, Any] | None:
    """The most interesting claim on a match page, by rule.

    A human-labeled miss in a demo run ranks first. Then kinds rank: loop rewrite, then
    drop, then flag, then unsupported. For each kind, runs are searched in page order
    (primary, which is the demo run when there is one, first) and the first match wins.
    """
    for r in runs:
        if not r.get("is_demo"):
            continue
        for c in r["claims"] + r["dropped"]:
            if is_human_miss(c):
                return {
                    "kind": "human_miss",
                    "dom_id": c["dom_id"],
                    "text": c["text"],
                    "before": None,
                    "run_title": r["title"],
                    "sentence": HUMAN_MISS_SENTENCE[c["human"]["label"]],
                    "flag_label": None,
                    "fix_label": None,
                    "label_source": "",
                    "human": c["human"],
                }
    for kind in KIND_ORDER:
        for r in runs:
            for c in r["claims"] + r["dropped"]:
                if _kind(c) != kind:
                    continue
                flag_label, source = labels.flag(r["run_id"], c["claim_id"], c["first_text"])
                fix_label = labels.fix(r["run_id"], c["claim_id"]) if kind == "revised" else None
                return {
                    "kind": kind,
                    "dom_id": c["dom_id"],
                    "text": c["text"],
                    "before": c["first_text"] if kind == "revised" else None,
                    "run_title": r["title"],
                    "sentence": describe(kind, flag_label, fix_label),
                    "flag_label": flag_label,
                    "fix_label": fix_label,
                    "label_source": source,
                    "human": None,
                }
    return None


# --- matches -----------------------------------------------------------------------------


def build_matches(
    e4_runs: list[RunRecord],
    demo_runs: list[RunRecord],
    colors: dict[str, str],
    labels: Labels,
) -> list[dict[str, Any]]:
    """One entry per fixture in kickoff order, with a primary run and comparison runs."""
    groups: dict[str, dict[str, list[RunRecord]]] = {}
    for r in e4_runs + demo_runs:
        g = groups.setdefault(r.fixture_id, {"e4": [], "demo": []})
        g["demo" if r.is_demo else "e4"].append(r)

    matches = []
    seen: set[tuple[str, str]] = set()
    for fid, g in groups.items():
        all_runs = g["demo"] + g["e4"]
        fx = parse_fixture(all_runs[0].fixture)
        if any(parse_fixture(x.fixture) != fx for x in all_runs):
            raise ValueError(f"fixture {fid}: run records disagree on the fixture string")
        e4 = sorted(g["e4"], key=lambda x: (CONDITION_ORDER.index(x.condition), x.seed))
        if g["demo"]:
            primary, others = g["demo"][0], e4
        else:
            pick = [x for x in e4 if (x.condition, x.seed) == DEFAULT_PRIMARY]
            primary = pick[0] if pick else e4[0]
            others = [x for x in e4 if x is not primary]
        pv = run_view(primary, "p")
        ov = [run_view(x, f"o{i}") for i, x in enumerate(others)]
        for rv in (pv, *ov):
            for c in rv["claims"] + rv["dropped"]:
                c["human"] = labels.demo.get((rv["run_id"], c["claim_id"]))
                if c["human"]:
                    seen.add((rv["run_id"], c["claim_id"]))
        matches.append(
            {
                "fixture_id": fid,
                "home": fx.home,
                "away": fx.away,
                "home_color": team_color(colors, fx.home),
                "away_color": team_color(colors, fx.away),
                "kickoff": fx.kickoff,
                "kickoff_label": match_sheet_time(fx.kickoff),
                "primary": pv,
                "others": ov,
                "look_for": look_for([pv, *ov], labels),
                "has_e4": bool(e4),
            }
        )
    unmatched = sorted(set(labels.demo) - seen)
    if unmatched:
        raise ValueError(f"{DEMO_REVIEW_FILE}: rows match no demo-run claim: {unmatched}")
    matches.sort(key=lambda m: m["kickoff"])
    return matches


def has_human_miss(m: dict[str, Any]) -> bool:
    p = m["primary"]
    return p["is_demo"] and any(is_human_miss(c) for c in p["claims"] + p["dropped"])


def page_index(m: dict[str, Any]) -> dict[str, Any]:
    """Small JSON index the match page script reads to filter claims."""
    runs = [m["primary"], *m["others"]]
    return {
        "conditions": [
            {"id": k, "label": v}
            for k, v in CONDITION_LABELS.items()
            if any(r["condition"] == k for r in runs)
        ],
        "runs": [{"id": r["dom_id"], "condition": r["condition"]} for r in runs],
        "claims": [
            {
                "id": c["dom_id"],
                "run": r["dom_id"],
                "s": c["status"],
                "sec": c["section"],
                "rev": c["revised"],
            }
            for r in runs
            for c in r["claims"] + r["dropped"]
        ],
    }
