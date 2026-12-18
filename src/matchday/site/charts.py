"""SVG charts rendered at build time.

Colors come from CSS classes (c-accent, c-text, c-muted), so charts follow the theme.
Status colors are never used here. Axis ticks carry class="axis"; every value a reader
needs is also printed as text next to its mark and in the data table under the chart.
"""

from __future__ import annotations

from html import escape
from typing import Any

W = 680
LABEL_W = 190
VALUE_W = 180
ROW_H = 34
TOP = 34


def _plot_w() -> int:
    return W - LABEL_W - VALUE_W


def plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _svg(chart_id: str, title: str, desc: str, height: int, body: list[str]) -> str:
    return (
        f'<svg class="chart" viewBox="0 0 {W} {height}" role="img" '
        f'aria-labelledby="{chart_id}-t {chart_id}-d" preserveAspectRatio="xMinYMin meet">'
        f'<title id="{chart_id}-t">{escape(title)}</title>'
        f'<desc id="{chart_id}-d">{escape(desc)}</desc>' + "".join(body) + "</svg>"
    )


def _label(y: float, text: str, strong: bool = False) -> str:
    cls = "lbl strong" if strong else "lbl"
    return f'<text class="{cls}" x="0" y="{y}" dominant-baseline="middle">{escape(text)}</text>'


def _value(y: float, text: str, strong: bool = False) -> str:
    cls = "val strong" if strong else "val"
    x = LABEL_W + _plot_w() + 10
    return f'<text class="{cls}" x="{x}" y="{y}" dominant-baseline="middle">{escape(text)}</text>'


def _axis(xs: list[tuple[float, str]], y0: int, y1: int) -> list[str]:
    out = ['<g class="axis" aria-hidden="true">']
    for x, t in xs:
        out.append(f'<line class="grid" x1="{x}" x2="{x}" y1="{y0}" y2="{y1}"/>')
        out.append(f'<text x="{x}" y="{y0 - 10}" text-anchor="middle">{escape(t)}</text>')
    out.append("</g>")
    return out


def _legend(items: list[tuple[str, str]], y: int = 12) -> list[str]:
    out = ['<g class="legend">']
    x = LABEL_W
    for cls, text in items:
        out.append(f'<rect class="{cls}" x="{x}" y="{y - 6}" width="12" height="12" rx="2"/>')
        out.append(
            f'<text class="lbl" x="{x + 18}" y="{y}" dominant-baseline="middle">'
            f"{escape(text)}</text>"
        )
        x += 30 + 8 * len(text)
    out.append("</g>")
    return out


def verifier_flags(review: dict[str, dict[str, int]]) -> str:
    rows = [
        ("v1, dev", review["v1_dev"]),
        ("v2, dev", review["v2_dev"]),
        ("v2, held-out", review["v2_heldout"]),
    ]
    vmax = max(r["flags"] for _, r in rows)
    scale = _plot_w() / vmax
    top = TOP + 22
    h = top + ROW_H * len(rows) + 6
    body = _legend(
        [
            ("c-accent", "False flags"),
            ("c-text", "Real errors"),
            ("c-muted", "Unsupported additions"),
        ]
    )
    for i, (name, r) in enumerate(rows):
        y = top + i * ROW_H
        body.append(_label(y + 10, f"{name} ({r['claims']} claims)"))
        x = LABEL_W
        for cls, key in (("c-accent", "false"), ("c-text", "real"), ("c-muted", "minor")):
            w = r[key] * scale
            if w > 0:
                body.append(
                    f'<rect class="{cls}" x="{x:.1f}" y="{y}" width="{w:.1f}" height="20"/>'
                )
            x += w
        body.append(_value(y + 10, f"{plural(r['flags'], 'flag')}, {r['false']} false"))
    desc = "; ".join(
        f"{n}: {plural(r['flags'], 'flag')}, {plural(r['false'], 'false flag')}, "
        f"{plural(r['real'], 'real error')}, {plural(r['minor'], 'unsupported addition')}"
        for n, r in rows
    )
    return _svg("chart-verifier", "Verifier flags by type, v1 and v2", desc, h, body)


def mutation_recall(rows: list[dict[str, Any]]) -> str:
    pw = _plot_w()
    top = TOP + 4
    h = top + ROW_H * len(rows)
    body = _axis(
        [(LABEL_W + pw * p, f"{int(p * 100)}%") for p in (0, 0.5, 1)], top, h - ROW_H // 2 + 12
    )
    for i, r in enumerate(rows):
        y = top + i * ROW_H
        blind = r["caught"] == 0
        body.append(_label(y + 10, r["op"], strong=blind))
        if blind:
            body.append(f'<rect class="zero" x="{LABEL_W}" y="{y}" width="3" height="20" rx="1"/>')
        else:
            body.append(
                f'<rect class="c-accent" x="{LABEL_W}" y="{y}" '
                f'width="{pw * r["recall"]:.1f}" height="20"/>'
            )
        body.append(
            _value(y + 10, f"{r['recall_label']} ({r['caught']} of {r['n']})", strong=blind)
        )
    desc = "; ".join(f"{r['op']}: {r['caught']} of {r['n']} caught" for r in rows)
    return _svg("chart-mutation", "Injected errors caught, by mutation operator", desc, h, body)


COND_LABELS = {
    "small_loopoff": "4B, loop off",
    "small_loopon": "4B, loop on",
    "large_loopoff": "9B, loop off",
    "large_loopon": "9B, loop on",
}


def _marker(seed: int, x: float, y: float) -> str:
    # Seeds sit slightly above and below the line so equal values stay visible.
    if seed == 42:
        return f'<circle class="pt s42" cx="{x:.1f}" cy="{y - 5}" r="5"/>'
    return f'<rect class="pt s43" x="{x - 4.5:.1f}" y="{y + 0.5}" width="9" height="9"/>'


def e4_error_rate(conds: list[dict[str, Any]]) -> str:
    pw = _plot_w()
    xmax = 0.035
    top = TOP + 22
    h = top + ROW_H * len(conds)
    ticks = [(LABEL_W + pw * t / xmax, f"{t * 100:.0f}%") for t in (0, 0.01, 0.02, 0.03)]
    body = _axis(ticks, top, h - 4)
    body.append(
        f'<g class="legend"><circle class="pt s42" cx="{LABEL_W + 6}" cy="12" r="6"/>'
        f'<text class="lbl" x="{LABEL_W + 18}" y="12" dominant-baseline="middle">Seed 42</text>'
        f'<rect class="pt s43" x="{LABEL_W + 101}" y="7" width="10" height="10"/>'
        f'<text class="lbl" x="{LABEL_W + 118}" y="12" dominant-baseline="middle">Seed 43</text>'
        "</g>"
    )
    for i, c in enumerate(conds):
        y = top + i * ROW_H + 10
        body.append(_label(y, COND_LABELS[c["id"]], strong=c["id"] == "small_loopon"))
        body.append(f'<line class="track" x1="{LABEL_W}" x2="{LABEL_W + pw}" y1="{y}" y2="{y}"/>')
        for rpt in c["repeats"]:
            body.append(_marker(rpt["seed"], LABEL_W + pw * rpt["err"] / xmax, y))
        body.append(_value(y, ", ".join(r["err_label"] for r in c["repeats"])))
    desc = "; ".join(
        f"{COND_LABELS[c['id']]}: "
        + ", ".join(f"seed {r['seed']} {r['err_label']}" for r in c["repeats"])
        for c in conds
    )
    return _svg("chart-e4", "Checker error rate per condition, both repeats", desc, h, body)


def loop_before_after(rows: list[dict[str, Any]]) -> str:
    pw = _plot_w()
    xmax = 0.035
    top = TOP + 22
    h = top + ROW_H * len(rows)
    ticks = [(LABEL_W + pw * t / xmax, f"{t * 100:.0f}%") for t in (0, 0.01, 0.02, 0.03)]
    body = _axis(ticks, top, h - 4)
    body.append(
        f'<g class="legend"><circle class="pt hollow" cx="{LABEL_W + 6}" cy="12" r="5"/>'
        f'<text class="lbl" x="{LABEL_W + 18}" y="12" dominant-baseline="middle">Draft</text>'
        f'<circle class="pt c-accent" cx="{LABEL_W + 86}" cy="12" r="5"/>'
        f'<text class="lbl" x="{LABEL_W + 98}" y="12" dominant-baseline="middle">'
        "After the loop</text></g>"
    )
    for i, r in enumerate(rows):
        y = top + i * ROW_H + 10
        xb, xa = LABEL_W + pw * r["before"] / xmax, LABEL_W + pw * r["after"] / xmax
        body.append(_label(y, f"{COND_LABELS[r['condition']]}, s{r['seed']}"))
        body.append(f'<line class="link" x1="{xb:.1f}" x2="{xa:.1f}" y1="{y}" y2="{y}"/>')
        body.append(f'<circle class="pt hollow" cx="{xb:.1f}" cy="{y}" r="5"/>')
        body.append(f'<circle class="pt c-accent" cx="{xa:.1f}" cy="{y}" r="3.5"/>')
        before = r["before_label"].split(" ")[0]
        after = r["after_label"].split(" ")[0]
        body.append(_value(y, f"{before} to {after}"))
    desc = "; ".join(
        f"{COND_LABELS[r['condition']]} seed {r['seed']}: draft {r['before_label']}, "
        f"after the loop {r['after_label']}"
        for r in rows
    )
    return _svg("chart-loop", "Checker error rate before and after the loop", desc, h, body)


def tokens_per_note(conds: list[dict[str, Any]]) -> str:
    vmax = max(c["tokens_total"] for c in conds)
    scale = _plot_w() / vmax
    top = TOP + 22
    h = top + ROW_H * len(conds)
    body = _legend([("c-muted", "Plan"), ("c-accent", "Draft"), ("c-text", "Revise")])
    for i, c in enumerate(conds):
        y = top + i * ROW_H
        body.append(_label(y + 10, COND_LABELS[c["id"]], strong=c["id"] == "small_loopon"))
        x = LABEL_W
        for cls, st in (("c-muted", "plan"), ("c-accent", "draft"), ("c-text", "revise")):
            w = c["stage_tokens"][st] * scale
            if w > 0:
                body.append(
                    f'<rect class="{cls}" x="{x:.1f}" y="{y}" width="{w:.1f}" height="20"/>'
                )
            x += w
        body.append(_value(y + 10, c["tokens_total_label"]))
    desc = "; ".join(f"{COND_LABELS[c['id']]}: {c['tokens_total_label']} tokens" for c in conds)
    return _svg("chart-tokens", "Total tokens per note, by stage", desc, h, body)
