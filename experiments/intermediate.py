#!/usr/bin/env python3
"""Intermediate results: the tables behind the results page, from a snapshot of a run.

    .venv/bin/python experiments/intermediate.py SNAPSHOT [--paused OWNER/NAME ...]

SNAPSHOT holds runs.csv and data/results/<repo>/ with run.json, pairs.csv,
periods.csv and commits.tsv (the small files of a run; pairs/ and the
genealogy are not needed). Writes SNAPSHOT/dashboard/<table>.json, each
{rows, meta}: meta says where the numbers come from, with this script's code
and rq1.py's, whose counting of outcomes it reuses.
"""
import argparse
import csv
import datetime
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import rq1  # noqa: E402

TARGET = 103  # successes per stratum (run.py: --target 307 over three strata, rounded up)
STRATA = ["small", "medium", "large"]
EXCLUDED = {"no_java_before_2020", "unavailable", "clone_failed"}
PATTERNS = {"late_propagation": "Late propagation", "divergence": "Divergence (at least 2 independent changes)",
            "divergence_once": "Divergence (at least 1 independent change)", "boilerplate": "Boiler-plating",
            "stopped_being_clones": "Stopped being clones"}
ENDINGS = {"copy_left": "A copy left the clone class", "class_ended": "The clone class ended",
           "alive": "Still followed at the last commit", "unseen": "NiCad no longer reported both copies"}
DELAYS = [("Same day", 0, 0), ("1 to 7 days", 1, 7), ("8 to 30 days", 8, 30), ("1 to 6 months", 31, 182),
          ("6 to 12 months", 183, 365), ("1 to 2 years", 366, 730), ("Over 2 years", 731, None)]


def rows_of(file: Path) -> list:
    with file.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def commits_of(folder: Path) -> list:
    file = folder / "commits.tsv"
    if not file.exists():
        return []
    with file.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def day(text: str) -> datetime.date:
    return datetime.date.fromisoformat(text)


def median_and_quartiles(values) -> tuple:
    """The median and quartiles, or Nones without values."""
    if not values:
        return None, None, None
    q1, median, q3 = rq1.quartiles(sorted(values))
    return round(median, 1), round(q1, 1), round(q3, 1)


def status(snapshot: Path, runs: list, paused: set) -> tuple:
    """Per stratum: what has happened to the repositories reached, and the commits analysed."""
    results = snapshot / "data" / "results"
    per = {s: Counter() for s in STRATA}
    analysed, planned = Counter(), Counter()
    running, paused_now = 0, 0
    for run in runs:
        stratum, folder = run["stratum"], results / run["repo"].replace("/", "__")
        if run["status"] in EXCLUDED:
            per[stratum]["excluded"] += 1
            continue
        planned[stratum] += int(run["commits"] or 0)
        analysed[stratum] += len(commits_of(folder))
        finished = folder / "run.json"
        if finished.exists():
            state = json.loads(finished.read_text())["status"]
            per[stratum]["done" if state == "done" else "to_retry"] += 1
        elif folder.is_dir():
            per[stratum]["running"] += 1
            running += 1
            paused_now += run["repo"] in paused
        else:
            per[stratum]["not_started"] += 1
    rows = [{"stratum": s, "target": TARGET, "done": per[s]["done"], "still_needed": max(TARGET - per[s]["done"], 0),
             "running": per[s]["running"], "to_retry": per[s]["to_retry"], "not_started": per[s]["not_started"],
             "excluded": per[s]["excluded"], "commits_analysed": analysed[s], "commits_planned": planned[s]}
            for s in STRATA]
    return rows, running, paused_now


def repositories(results: Path, sample) -> list:
    """The finished repositories of the sample, one row each."""
    rows = []
    for file in sorted(results.glob("*/run.json")):
        run = json.loads(file.read_text())
        if run["status"] != "done" or (sample is not None and run["repo"] not in sample):
            continue
        pairs = rows_of(file.parent / "pairs.csv")
        commits = commits_of(file.parent)
        followed = [p for p in pairs if p["outcome"] != "not_followed"]
        stop = {"memory": "stopped at 6 GB", "patterns_memory": "rerun on fewer commits"}.get(run.get("stopped") or "", "")
        rows.append({"repo": run["repo"], "stratum": run["stratum"],
                     "first": commits[0]["date"], "last": commits[-1]["date"],
                     "years": round((day(commits[-1]["date"]) - day(commits[0]["date"])).days / 365.25, 1),
                     "analysed_commits": run["analysed_commits"], "planned_commits": run["commits"], "stopped": stop,
                     "java_files": int(commits[-1]["java_files"]), "pairs_followed": len(followed),
                     "pairs_seen_once": len(pairs) - len(followed),
                     "lineages": len({p["lineage"] for p in followed}),
                     "hours": round(((run.get("omniccg_seconds") or 0) + (run.get("patterns_seconds") or 0)) / 3600, 1)})
    return sorted(rows, key=lambda r: -r["pairs_followed"])


def outcomes(counts) -> tuple:
    summary = [{**r, "label": rq1.OUTCOMES[r["outcome"]]} for r in rq1.summarise(counts)]
    for r in summary:
        for key in ("pooled_percent", "median_percent", "q1_percent", "q3_percent"):
            r[key] = round(r[key], 1)
    shares = [{"repo": repo, "outcome": o, "label": rq1.OUTCOMES[o], "pairs": c[o],
               "share": round(rq1.share(c, o), 2), "followed": rq1.followed(c)}
              for repo, c in counts.items() for o in rq1.OUTCOMES if rq1.followed(c)]
    return summary, shares


def patterns(results: Path, repos: list) -> tuple:
    """A pair can show several patterns: per pattern, the pairs with it (of the pairs followed)."""
    with_it, followed, periods = defaultdict(Counter), Counter(), Counter()
    for repo in repos:
        folder = results / repo["repo"].replace("/", "__")
        for p in rows_of(folder / "pairs.csv"):
            if p["outcome"] == "not_followed":
                continue
            followed[repo["repo"]] += 1
            for pattern in PATTERNS:
                with_it[repo["repo"]][pattern] += p[pattern] == "1"
        for period in rows_of(folder / "periods.csv"):
            periods[period["pattern"]] += 1
    summary = []
    for pattern, label in PATTERNS.items():
        pairs = sum(with_it[r][pattern] for r in followed)
        per_repo = [100 * with_it[r][pattern] / followed[r] for r in followed if followed[r] >= rq1.MIN_PAIRS]
        median, q1, q3 = median_and_quartiles(per_repo)
        summary.append({"pattern": pattern, "label": label, "pairs": pairs,
                        "pooled_percent": round(100 * pairs / sum(followed.values()), 1),
                        "median_percent": median, "q1_percent": q1, "q3_percent": q3,
                        "repositories_with_it": sum(with_it[r][pattern] > 0 for r in followed),
                        "repositories": len(followed), "periods": periods.get(pattern)})
    # One row per repository: the share (%) of its followed pairs that show each pattern
    shares = [{"repo": r, "followed": followed[r], **{p: round(100 * with_it[r][p] / followed[r], 2) for p in PATTERNS}}
              for r in sorted(followed, key=lambda r: -followed[r])]
    return summary, shares


def periods(results: Path, repos: list) -> tuple:
    """How long pattern periods last, and how long a late propagation took."""
    lengths, changes, open_, steps = defaultdict(list), defaultdict(list), Counter(), defaultdict(list)
    for repo in repos:
        for p in rows_of(results / repo["repo"].replace("/", "__") / "periods.csv"):
            lengths[p["pattern"]].append((day(p["to_date"]) - day(p["from_date"])).days)
            steps[p["pattern"]].append(int(p["to_nr"]) - int(p["from_nr"]))
            changes[p["pattern"]].append(int(p["changes"]))
            open_[p["pattern"]] += p["open"] == "1"
    summary = []
    for pattern in ("late_propagation", "divergence", "boilerplate"):
        days, q1, q3 = median_and_quartiles(lengths[pattern])
        summary.append({"pattern": pattern, "label": PATTERNS[pattern].split(" (")[0], "periods": len(lengths[pattern]),
                        "median_days": days, "q1_days": q1, "q3_days": q3,
                        "median_commits": median_and_quartiles(steps[pattern])[0],
                        "median_changes": median_and_quartiles(changes[pattern])[0],
                        "open_percent": round(100 * open_[pattern] / len(lengths[pattern]), 1) if lengths[pattern] else 0})
    late = lengths["late_propagation"]
    delays = []
    for order, (label, low, high) in enumerate(DELAYS):
        n = sum(low <= d and (high is None or d <= high) for d in late)
        delays.append({"order": order, "delay": label, "periods": n, "share": round(100 * n / len(late), 1) if late else 0})
    return summary, delays


def endings_and_sequences(results: Path, repos: list) -> tuple:
    ended, followed, sequences, with_pattern = Counter(), 0, Counter(), 0
    per_repo = defaultdict(Counter)
    for repo in repos:
        for p in rows_of(results / repo["repo"].replace("/", "__") / "pairs.csv"):
            if p["outcome"] == "not_followed":
                continue
            followed += 1
            ended[p["ending"]] += 1
            per_repo[repo["repo"]][p["ending"]] += 1
            if p["sequence"]:
                with_pattern += 1
                sequences[p["sequence"]] += 1
    endings = []
    for ending, label in ENDINGS.items():
        shares = [100 * c[ending] / sum(c.values()) for c in per_repo.values() if sum(c.values()) >= rq1.MIN_PAIRS]
        endings.append({"ending": ending, "label": label, "pairs": ended[ending],
                        "pooled_percent": round(100 * ended[ending] / followed, 1),
                        "median_percent": median_and_quartiles(shares)[0]})
    endings.sort(key=lambda r: -r["pairs"])
    names = {"late_propagation": "late propagation", "divergence": "divergence", "boilerplate": "boiler-plating"}
    several = [(s, n) for s, n in sequences.most_common() if ">" in s][:10]
    rows = [{"sequence": s, "label": " → ".join(names.get(part, part) for part in s.split(">")), "pairs": n,
             "percent_of_pairs_with_a_pattern": round(100 * n / with_pattern, 1)} for s, n in several]
    return endings, rows, with_pattern


TYPES = {"1": "Type 1", "2": "Type 2", "3": "Type 3", "0": "Unknown"}


def types(results: Path, repos: list) -> dict:
    """Tables by clone type: a pair's type when NiCad first reports it (pairs.csv's
    type_first; 0 when its tokens were unknown). No tables if pairs.csv has no types.
    Within a type, the median counts the repositories with at least rq1.MIN_PAIRS
    pairs of that type."""
    per = defaultdict(lambda: defaultdict(list))  # repo -> type -> its pairs followed
    type_of, periods_of = {}, []
    for repo in repos:
        folder = results / repo["repo"].replace("/", "__")
        pairs = rows_of(folder / "pairs.csv")
        if not pairs or "type_first" not in pairs[0]:
            return {}
        for p in pairs:
            if p["outcome"] != "not_followed":
                per[repo["repo"]][p["type_first"]].append(p)
                type_of[repo["repo"], p["pair"]] = p["type_first"]
        periods_of += [(type_of.get((repo["repo"], q["pair"])), q) for q in rows_of(folder / "periods.csv")]
    present = [t for t in TYPES if any(per[r][t] for r in per)]
    total = {t: sum(len(per[r][t]) for r in per) for t in present}
    counted = {t: [r for r in per if len(per[r][t]) >= rq1.MIN_PAIRS] for t in present}

    def share(t, keep):
        """Pooled and median share (%) of type t's pairs for which keep(pair) holds."""
        pooled = round(100 * sum(keep(p) for r in per for p in per[r][t]) / total[t], 1) if total[t] else 0
        median, q1, q3 = median_and_quartiles([100 * sum(map(keep, per[r][t])) / len(per[r][t]) for r in counted[t]])
        return pooled, median, q1, q3

    rows = []
    for t in present:
        shares = [100 * len(per[r][t]) / sum(map(len, per[r].values())) for r in per if sum(map(len, per[r].values())) >= rq1.MIN_PAIRS]
        median, q1, q3 = median_and_quartiles(shares)
        rows.append({"type": t, "label": TYPES[t], "pairs": total[t], "pooled_percent": round(100 * total[t] / sum(total.values()), 1),
                     "median_percent": median, "q1_percent": q1, "q3_percent": q3,
                     "repositories_with_it": sum(bool(per[r][t]) for r in per), "repositories_counted": len(counted[t])})
    transitions = [{"type": t, "label": TYPES[t], "pairs": total[t],
                    **{f"to_{u}": round(100 * sum(p["type_last"] == u for r in per for p in per[r][t]) / total[t], 1) for u in present}}
                   for t in present]
    outcomes = [{"outcome": o, "label": rq1.OUTCOMES[o],
                 **{f"{name}_{t}": value for t in present for name, value in zip(("pooled", "median", "q1", "q3"),
                                                                                   share(t, lambda p: p["outcome"] == o))}}
                for o in rq1.OUTCOMES]
    patterns = [{"pattern": k, "label": label,
                 **{f"{name}_{t}": value for t in present for name, value in zip(("pooled", "median", "q1", "q3"),
                                                                                   share(t, lambda p: p[k] == "1"))}}
                for k, label in PATTERNS.items()]
    lengths = []
    for pattern in ("late_propagation", "divergence", "boilerplate"):
        for t in present:
            days = [(day(q["to_date"]) - day(q["from_date"])).days for u, q in periods_of if u == t and q["pattern"] == pattern]
            median, q1, q3 = median_and_quartiles(days)
            lengths.append({"pattern": pattern, "label": PATTERNS[pattern].split(" (")[0], "type": t, "periods": len(days),
                            "median_days": median, "q1_days": q1, "q3_days": q3})
    return {"types": rows, "type_transitions": transitions, "type_outcomes": outcomes, "type_patterns": patterns,
            "type_periods": lengths}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--paused", nargs="*", default=[], metavar="OWNER/NAME", help="running jobs that are paused (frozen)")
    parser.add_argument("--taken", required=True, help="when the snapshot was taken, ISO with an offset")
    args = parser.parse_args()
    results, runs = args.snapshot / "data" / "results", rows_of(args.snapshot / "runs.csv")
    sample = rq1.in_sample(args.snapshot / "runs.csv")
    counts = rq1.read(results, sample)

    strata, running, paused = status(args.snapshot, runs, set(args.paused))
    repos = repositories(results, sample)
    outcome_rows, outcome_shares = outcomes(counts)
    pattern_rows, pattern_shares = patterns(results, repos)
    period_rows, delays = periods(results, repos)
    endings, sequences, with_pattern = endings_and_sequences(results, repos)
    followed = sum(r["pairs_followed"] for r in repos)
    headline = [{"snapshot": args.taken, "repos_done": sum(s["done"] for s in strata), "repos_needed": TARGET * len(STRATA),
                 "commits_analysed": sum(s["commits_analysed"] for s in strata),
                 "commits_planned": sum(s["commits_planned"] for s in strata),
                 "commits_percent": round(100 * sum(s["commits_analysed"] for s in strata) / sum(s["commits_planned"] for s in strata), 1),
                 "pairs_followed": followed, "pairs_seen_once": sum(r["pairs_seen_once"] for r in repos),
                 "pairs_with_a_pattern": with_pattern, "jobs_running": running, "jobs_paused": paused}]

    code = [{"label": name, "value": (HERE / name).read_text(encoding="utf-8"), "type": "code", "lang": "python"}
            for name in ("intermediate.py", "rq1.py")]
    source = {"label": "Input", "value": "runs.csv and data/results/<repo>/ (run.json, pairs.csv, periods.csv, commits.tsv) "
                                         f"of the run on xd1, copied {args.taken}"}
    out = args.snapshot / "dashboard"
    out.mkdir(exist_ok=True)
    tables = {"headline": headline, "strata": strata, "repos": repos, "outcomes": outcome_rows,
              "outcome_shares": outcome_shares, "patterns": pattern_rows, "pattern_shares": pattern_shares,
              "periods": period_rows, "late_delay": delays, "endings": endings, "sequences": sequences,
              **types(results, repos)}
    for name, rows in tables.items():
        (out / f"{name}.json").write_text(json.dumps({"rows": rows, "meta": [source, *code]}, ensure_ascii=False, allow_nan=False))
        print(f"{name}: {len(rows)} rows")


if __name__ == "__main__":
    main()
