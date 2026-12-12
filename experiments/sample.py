#!/usr/bin/env python3
"""Draw a stratified random sample of repositories from repos_combined.json.

    python3 experiments/sample.py      writes experiments/sample.csv

The population studied is the repositories of FILTERED: the 1,515 of the 2,365
in repos_combined.json (from the GitHub search) with at least 90% Java code.
It is split into three equally large strata (terciles) by the number of commits
repos_combined.json gives for each repository (its field commits_2017_2019,
which counts from 2016): 200-648, 650-1,557 and 1,559 or more. Each stratum
gets a random draw order (order). run.py analyses them in that order until
PER_STRATUM have succeeded; the first PER_STRATUM are "selected", the rest
"reserve".

The draw order keeps the one the experiment began with, so that its results
count: that one split all 2,365 into terciles (old_draw), and began with the
first draw of FIRST_SAMPLE repositories, as evenly over the strata as they
divide, the first strata one more, and as many reserves; the rest of each
stratum followed in a random order of its own. A stratum's repositories that
were in the same stratum then keep that order; the few that were in another
(a neighbouring one: their commits are near a boundary) are put in at random
places, in a random order. That gives a random order of the stratum again,
because a random order with others put in at random places is one. The same
SEED always gives the same order.
"""
import csv
import json
import random
from pathlib import Path

SEED = 2026
FIRST_SAMPLE = 100
PER_STRATUM = 103  # 309 repositories: Cochran, 95% confidence, ±5%, 1,515 repositories, needs 307
STRATA = ["small", "medium", "large"]
HERE = Path(__file__).resolve().parent
FILTERED = HERE.parent / "new_filter.csv"  # the repositories with at least 90% Java code


def strata(repos):
    """The repositories in equally large groups, by number of commits."""
    ordered = sorted(repos, key=lambda r: (r["commits_2017_2019"], r["full_name"].lower()))
    n = len(ordered)
    return {name: ordered[i * n // len(STRATA):(i + 1) * n // len(STRATA)] for i, name in enumerate(STRATA)}


def studied():
    """The names (lower case) of the repositories in the population studied."""
    with FILTERED.open(encoding="utf-8-sig", newline="") as f:
        return {row["Repository Name"].lower() for row in csv.DictReader(f)}


def old_draw(repos):
    """The draw order the experiment began with: stratum -> its repositories in order,
    with the strata terciles of all of repos."""
    chooser = random.Random(SEED)
    result = {}
    for n, (name, group) in enumerate(strata(repos).items()):
        size = FIRST_SAMPLE // len(STRATA) + (n < FIRST_SAMPLE % len(STRATA))
        first = chooser.sample(group, 2 * size)
        drawn = {repo["full_name"] for repo in first}
        rest = [repo for repo in group if repo["full_name"] not in drawn]
        result[name] = first + random.Random(f"{SEED}-{name}").sample(rest, len(rest))
    return result


def draw(repos):
    """Every repository of the population studied, by stratum, in its stratum's draw order."""
    kept = studied()
    population = [repo for repo in repos if repo["full_name"].lower() in kept]
    before = old_draw(repos)
    rows = []
    for name, group in strata(population).items():
        members = {repo["full_name"] for repo in group}
        order = [repo for repo in before[name] if repo["full_name"] in members]
        stayed = {repo["full_name"] for repo in order}
        moved = sorted((repo for repo in group if repo["full_name"] not in stayed), key=lambda r: r["full_name"].lower())
        placer = random.Random(f"{SEED}-{name}-moved")
        placer.shuffle(moved)
        for repo in moved:
            order.insert(placer.randint(0, len(order)), repo)
        for i, repo in enumerate(order):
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
