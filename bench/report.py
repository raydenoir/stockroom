"""Summarize paired trials, keeping each run as the unit of observation."""

import json
import sys
from pathlib import Path
from statistics import median

CASES = [(1, "hot"), (2, "hot"), (1, "spread"), (2, "spread")]


def compare(rows):
    if not rows or len({(r["rate"], r["seconds"]) for r in rows}) != 1:
        raise ValueError("use one fixed rate and duration")
    for row in rows:
        if (
            row["errors"]
            or row["violations"]
            or row["dropped"]
            or not (
                row["units"] == row["orders"] == row["total"] == row["distinct_keys"]
            )
        ):
            raise ValueError("invalid run: inspect errors, missed arrivals and stock")
    reps = {r["rep"] for r in rows}
    pairs = {(r["workers"], r["profile"], r["rep"], r["label"]): r for r in rows}
    expected = {
        (n, profile, rep, label)
        for n, profile in CASES
        for rep in reps
        for label in ("before", "after")
    }
    if len(pairs) != len(rows) or set(pairs) != expected:
        raise ValueError("missing or duplicate run")
    for n, profile in CASES:
        values = []
        for label in ("before", "after"):
            group = [pairs[n, profile, rep, label] for rep in sorted(reps)]
            values.append(
                {key: median(r[key] for r in group) for key in ("p50", "p95", "p99")}
            )
        yield n, profile, *values


def chart(results):
    scale = 385 / max(max(a["p50"], b["p50"]) for _, _, a, b in results)
    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="372" '
        'viewBox="0 0 800 372" font-family="Arial,sans-serif" fill="#ecf1f8">',
        '<rect width="800" height="372" rx="14" fill="#101722"/>',
        '<text x="28" y="40" font-weight="bold" font-size="21">'
        "Время создания заказа · p50, мс</text>",
        '<text x="545" y="39" fill="#91a2bc">● До</text>',
        '<text x="632" y="39" fill="#59d3ba">● После</text>',
    ]
    for i, (n, profile, before, after) in enumerate(results):
        y = 75 + i * 72
        title = "Один товар" if profile == "hot" else "32 товара"
        workers = "1 процесс" if n == 1 else "2 процесса"
        lines.extend(
            [
                f'<text x="28" y="{y + 14}" font-size="17">{title}</text>',
                f'<text x="28" y="{y + 36}" fill="#b9c9de">{workers}</text>',
            ]
        )
        for result, color, offset in [(before, "#91a2bc", 0), (after, "#59d3ba", 24)]:
            v = result["p50"]
            width = v * scale
            lines.append(
                f'<rect x="216" y="{y + offset}" width="{width:.1f}" '
                f'height="16" rx="3" fill="{color}"/>'
            )
            lines.append(
                f'<text x="{230 + width:.1f}" y="{y + offset + 14}">{v:.2f}</text>'
            )
    return "\n".join([*lines, "</svg>"]) + "\n"


if __name__ == "__main__":
    data = [
        json.loads(line) for line in Path(sys.argv[1]).read_text("utf8").splitlines()
    ]
    summary = list(compare(data))
    for workers, profile, before, after in summary:
        print(workers, profile, before, after)
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_bytes(chart(summary).encode())
