#!/usr/bin/env python3
"""Draw a stratified random sample of repositories from repos_combined.json.

    python3 experiments/sample.py      writes experiments/sample.csv

The list is split into three equally large strata by the number of commits it
gives for each repository (its field commits_2017_2019, which counts from 2016).
SAMPLE_SIZE repositories are drawn at random, as evenly over the strata as they
divide (the first strata get one more), then as many reserves per stratum.
The same SEED always gives the same sample.
"""
import csv
import json
import random
from pathlib import Path

SEED = 2026
SAMPLE_SIZE = 100
STRATA = ["small", "medium", "large"]
HERE = Path(__file__).resolve().parent


def strata(repos):
    """The repositories in equally large groups, by number of commits."""
    ordered = sorted(repos, key=lambda r: (r["commits_2017_2019"], r["full_name"].lower()))
    n = len(ordered)
    return {name: ordered[i * n // len(STRATA):(i + 1) * n // len(STRATA)] for i, name in enumerate(STRATA)}


def draw(repos):
    chooser = random.Random(SEED)
    rows = []
    for n, (name, group) in enumerate(strata(repos).items()):
        size = SAMPLE_SIZE // len(STRATA) + (n < SAMPLE_SIZE % len(STRATA))
        for i, repo in enumerate(chooser.sample(group, 2 * size)):
            rows.append({"repo": repo["full_name"], "url": repo["html_url"], "stratum": name,
                         "role": "selected" if i < size else "reserve", "order": i + 1,
                         "created": repo["year"], "listed_commits_2016_2019": repo["commits_2017_2019"]})
    return rows


def main():
    by_year = json.loads((HERE.parent / "repos_combined.json").read_text())
    rows = draw([repo for repos in by_year.values() for repo in repos])
    with (HERE / "sample.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    print(f"{sum(r['role'] == 'selected' for r in rows)} repositories (and as many reserves) in experiments/sample.csv")


if __name__ == "__main__":
    main()
