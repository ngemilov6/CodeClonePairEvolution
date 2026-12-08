#!/usr/bin/env python3
"""Draw a stratified random sample of repositories from repos_combined.json.

    python3 experiments/sample.py      writes experiments/sample.csv

The list is split into three equally large strata by the number of commits it
gives for each repository (its field commits_2017_2019, which counts from 2016).
Each stratum gets a random draw order over all of its repositories (order).
run.py analyses them in that order until PER_STRATUM have succeeded; the first
PER_STRATUM are "selected", the rest "reserve".

The order begins with the first draw the experiment started with (FIRST_SAMPLE
repositories as evenly over the strata as they divide, the first strata one
more, and as many reserves), so that it stays as it was; the rest of each
stratum follows in a random order of its own. The same SEED always gives the
same order.
"""
import csv
import json
import random
from pathlib import Path

SEED = 2026
FIRST_SAMPLE = 100
PER_STRATUM = 100
STRATA = ["small", "medium", "large"]
HERE = Path(__file__).resolve().parent


def strata(repos):
    """The repositories in equally large groups, by number of commits."""
    ordered = sorted(repos, key=lambda r: (r["commits_2017_2019"], r["full_name"].lower()))
    n = len(ordered)
    return {name: ordered[i * n // len(STRATA):(i + 1) * n // len(STRATA)] for i, name in enumerate(STRATA)}


def draw(repos):
    """Every repository, by stratum, in its stratum's draw order."""
    chooser = random.Random(SEED)
    rows = []
    for n, (name, group) in enumerate(strata(repos).items()):
        size = FIRST_SAMPLE // len(STRATA) + (n < FIRST_SAMPLE % len(STRATA))
        first = chooser.sample(group, 2 * size)
        drawn = {repo["full_name"] for repo in first}
        rest = [repo for repo in group if repo["full_name"] not in drawn]
        for i, repo in enumerate(first + random.Random(f"{SEED}-{name}").sample(rest, len(rest))):
            rows.append({"repo": repo["full_name"], "url": repo["html_url"], "stratum": name,
                         "role": "selected" if i < PER_STRATUM else "reserve", "order": i + 1,
                         "created": repo["year"], "listed_commits_2016_2019": repo["commits_2017_2019"]})
    return rows


def main():
    by_year = json.loads((HERE.parent / "repos_combined.json").read_text())
    rows = draw([repo for repos in by_year.values() for repo in repos])
    with (HERE / "sample.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} repositories in experiments/sample.csv, {PER_STRATUM} per stratum selected")


if __name__ == "__main__":
    main()
