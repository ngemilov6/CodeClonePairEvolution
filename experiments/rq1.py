#!/usr/bin/env python3
"""RQ1: which evolution patterns occur among clone pairs, and how common are they?

    .venv/bin/python experiments/rq1.py [--results DIR] [--out DIR]

Reads pairs.csv of every finished repository of the sample (runs.csv) in
experiments/data/results/ and writes
to experiments/rq1/:
    rq1.csv                 per outcome: pairs, pooled share, median and quartiles over repositories
    rq1_repositories.csv    per repository: its pairs per outcome
    rq1_prevalence.pdf/png  figure 1: the share of each outcome, one dot per repository
    rq1_repositories.pdf/png  figure 2: the outcomes of each repository

Each pair has one outcome (patterns/src/Outcome.rsc). Pairs seen in only one
version ("not_followed") are counted but are not part of the shares.
"""
import argparse
import csv
import json
import random
import statistics
from collections import Counter
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

HERE = Path(__file__).resolve().parent
# In the order Outcome.rsc gives them.
OUTCOMES = {"late_propagation": "Late propagation", "divergence": "Divergence", "boilerplate": "Boiler-plating",
            "stopped_being_clones": "Stopped being clones", "inconsistent_only": "Inconsistent change only",
            "other": "Other", "consistent_only": "Changed together only", "unchanged": "Unchanged"}
MIN_PAIRS = 10  # a repository with fewer pairs gives no meaningful percentages
BLUE, INK, MUTED, GRID = "#257de0", "#191919", "#666666", "#e7e7e7"
RAMP = LinearSegmentedColormap.from_list("blue", ["#ffffff", "#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e"])


def in_sample(runs: Path):
    """The repositories of the sample that succeeded (run.py's runs.csv), or None
    for a runs.csv from before it said which are in the sample: then all count."""
    if not runs.exists():
        return None
    with runs.open(newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows or "sample" not in rows[0]:
        return None
    return {r["repo"] for r in rows if r["sample"] == "yes" and r["status"] == "done"}


def read(results: Path, sample) -> dict:
    """Per finished repository (of `sample`, unless None), the number of pairs per outcome."""
    counts = {}
    for file in sorted(results.glob("*/pairs.csv")):
        run = file.parent / "run.json"
        if not run.exists() or json.loads(run.read_text())["status"] != "done":
            continue  # a run that failed or is still going
        repo = json.loads(run.read_text())["repo"]
        if sample is not None and repo not in sample:
            continue  # an extra: analysed beyond the sample
        with file.open(newline="") as f:
            count = Counter(row["outcome"] for row in csv.DictReader(f))
        unknown = set(count) - set(OUTCOMES) - {"not_followed"}
        if unknown:
            raise SystemExit(f"{file}: unknown outcomes {unknown}")
        counts[repo] = count
    return counts


def followed(count) -> int:
    return sum(count[o] for o in OUTCOMES)


def share(count, outcome) -> float:
    return 100 * count[outcome] / followed(count)


def quartiles(values) -> tuple:
    if len(values) < 2:
        return (values * 3)[:3] if values else (0, 0, 0)
    return tuple(statistics.quantiles(values, n=4, method="inclusive"))


def summarise(counts) -> list:
    large = [c for c in counts.values() if followed(c) >= MIN_PAIRS]
    total = sum(followed(c) for c in counts.values())
    rows = []
    for outcome in OUTCOMES:
        pairs = sum(c[outcome] for c in counts.values())
        q1, median, q3 = quartiles([share(c, outcome) for c in large])
        rows.append({"outcome": outcome, "pairs": pairs, "pooled_percent": round(100 * pairs / total, 2) if total else 0,
                     "median_percent": round(median, 2), "q1_percent": round(q1, 2), "q3_percent": round(q3, 2),
                     "repositories_with_it": sum(c[outcome] > 0 for c in counts.values()), "repositories": len(counts)})
    return rows


def write(path: Path, rows) -> None:
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def shown(rows) -> list:
    """Every outcome, but "other" only if it occurs."""
    return [r for r in rows if r["outcome"] != "other" or r["pairs"]]


def save(figure, path: Path) -> None:
    for ending in ("pdf", "png"):
        figure.savefig(path.with_suffix(f".{ending}"), dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(figure)


def prevalence(counts, rows, path: Path) -> None:
    rows = shown(rows)
    figure, axes = plt.subplots(figsize=(8.6, 0.55 * len(rows) + 1.3))
    jitter = random.Random(1)
    for y, row in enumerate(rows):
        for count in counts.values():
            if not followed(count):
                continue
            enough = followed(count) >= MIN_PAIRS
            axes.plot(share(count, row["outcome"]), y + jitter.uniform(-0.22, 0.22), "o", markersize=5.5, alpha=0.6,
                      markerfacecolor=BLUE if enough else "none", markeredgecolor="white" if enough else BLUE,
                      markeredgewidth=0.5 if enough else 1, clip_on=False, zorder=3)
        axes.plot([row["median_percent"]] * 2, [y - 0.36, y + 0.36], color=INK, linewidth=2, zorder=4, clip_on=False)
        for x, text in ((1.11, f"{row['repositories_with_it']}/{row['repositories']}"), (1.25, f"{row['pairs']:,}")):
            axes.text(x, y, text, transform=axes.get_yaxis_transform(), ha="right", va="center", color=INK, fontsize=9)
    for x, text in ((1.11, "repos"), (1.25, "pairs")):
        axes.text(x, -0.75, text, transform=axes.get_yaxis_transform(), ha="right", va="center", color=MUTED, fontsize=9)
    # Most patterns are rare: a square-root axis keeps small shares apart, and shows 0.
    axes.set_xscale("function", functions=(lambda v: abs(v) ** 0.5, lambda v: v ** 2))
    axes.set_xlim(0, 100)
    axes.set_xticks([0, 1, 5, 10, 25, 50, 100], ["0%", "1%", "5%", "10%", "25%", "50%", "100%"])
    axes.set_yticks(range(len(rows)), [OUTCOMES[r["outcome"]] for r in rows])
    axes.set_ylim(len(rows) - 0.5, -0.5)
    axes.set_xlabel("Share of the repository's clone pairs (square-root scale)", color=MUTED, fontsize=9)
    style(axes)
    axes.grid(axis="x", color=GRID, linewidth=0.8)
    small = sum(0 < followed(c) < MIN_PAIRS for c in counts.values())
    note = "One dot per repository; black line: median." + (f" Hollow: under {MIN_PAIRS} pairs, not in the median." if small else "")
    figure.text(0.5, -0.04, note, ha="center", color=MUTED, fontsize=9)
    save(figure, path)


def per_repository(counts, rows, path: Path) -> None:
    rows = shown(rows)
    ordered = sorted((r for r in counts if followed(counts[r])), key=lambda r: -followed(counts[r]))
    table = [[share(counts[repo], row["outcome"]) for row in rows] for repo in ordered]
    figure, axes = plt.subplots(figsize=(1.05 * len(rows) + 2, 0.3 * len(ordered) + 1.2))
    image = axes.imshow(table, cmap=RAMP, norm=matplotlib.colors.PowerNorm(0.5, 0, 100), aspect="auto")
    for y, line in enumerate(table):
        for x, value in enumerate(line):
            text = "" if value == 0 else "<0.1" if value < 0.1 else f"{value:.1f}" if value < 10 else f"{value:.0f}"
            axes.text(x, y, text, ha="center", va="center", fontsize=7.5, color="white" if value > 40 else INK)
    axes.set_xticks(range(len(rows)), [OUTCOMES[r["outcome"]].replace(" ", "\n", 1) for r in rows])
    axes.xaxis.tick_top()
    axes.set_yticks(range(len(ordered)), [f"{repo}  ({followed(counts[repo]):,})" for repo in ordered])
    axes.set_xticks([x - 0.5 for x in range(1, len(rows))], minor=True)
    axes.set_yticks([y - 0.5 for y in range(1, len(ordered))], minor=True)
    axes.grid(which="minor", color="white", linewidth=2)
    style(axes)
    axes.tick_params(which="minor", length=0)
    bar = figure.colorbar(image, ax=axes, ticks=[0, 1, 5, 10, 25, 50, 100], fraction=0.03, pad=0.02)
    bar.ax.set_yticklabels(["0%", "1%", "5%", "10%", "25%", "50%", "100%"], fontsize=8, color=MUTED)
    bar.outline.set_visible(False)
    figure.text(0.5, 0.06 if len(ordered) > 15 else -0.04, "Share (%) of the repository's clone pairs; number of pairs in brackets. Blank: none.",
                ha="center", color=MUTED, fontsize=9)
    save(figure, path)


def style(axes) -> None:
    for spine in axes.spines.values():
        spine.set_visible(False)
    axes.tick_params(length=0, labelsize=9, labelcolor=INK)
    axes.set_axisbelow(True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--results", type=Path, default=HERE / "data" / "results")
    parser.add_argument("--out", type=Path, default=HERE / "rq1")
    args = parser.parse_args()
    counts = read(args.results, in_sample(args.results.parent.parent / "runs.csv"))
    if not sum(followed(c) for c in counts.values()):
        raise SystemExit(f"No finished repositories with clone pairs in {args.results}")
    args.out.mkdir(parents=True, exist_ok=True)
    rows = summarise(counts)
    write(args.out / "rq1.csv", rows)
    write(args.out / "rq1_repositories.csv",
          [{"repository": repo, "followed_pairs": followed(c), "not_followed": c["not_followed"], **{o: c[o] for o in OUTCOMES}}
           for repo, c in counts.items()])
    prevalence(counts, rows, args.out / "rq1_prevalence")
    per_repository(counts, rows, args.out / "rq1_repositories")
    print(f"{len(counts)} repositories, {sum(r['pairs'] for r in rows)} clone pairs followed, "
          f"{sum(c['not_followed'] for c in counts.values())} seen in only one version\n")
    print(f"{'outcome':26}{'pairs':>8}{'pooled':>9}{'median':>9}{'repos':>8}")
    for r in rows:
        print(f"{OUTCOMES[r['outcome']]:26}{r['pairs']:8}{r['pooled_percent']:8.1f}%{r['median_percent']:8.1f}%"
              f"{r['repositories_with_it']:5}/{r['repositories']}")


if __name__ == "__main__":
    main()
