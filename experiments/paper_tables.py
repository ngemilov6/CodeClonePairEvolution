#!/usr/bin/env python3
"""The paper's numbers and tables, from the results of a run.

    .venv/bin/python experiments/paper_tables.py [EXPERIMENT] [--out DIR]

EXPERIMENT holds runs.csv, sample.csv and data/results/<repo>/ with run.json,
pairs.csv, periods.csv, commits.tsv and, from the pattern detection that writes
it, clone_commits.csv (default: experiments/). Writes, in DIR (default:
paper/document/), results.tex: one \\newcommand per number the text cites,
which the paper's preamble inputs, and tables.tex: the tables, which its
results section inputs. Every number is
computed here; what the results don't have yet (clone types, clone_commits.csv)
shows as a dash, with a comment.

The repositories counted are the sample: per stratum, the first COUNTED[stratum]
successes in the draw order of runs.csv; the tables don't split by stratum.
Each pair's outcome is computed again from its pairs.csv columns, in the order
of patterns/src/Outcome.rsc, so that results from before that order give the
same table as those after. Shares are given pooled (all pairs together) and as
the median and quartiles over the repositories with at least rq1.MIN_PAIRS
pairs followed, because a few repositories have most of the pairs.
"""
import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import rq1  # noqa: E402
from intermediate import TYPES, day  # noqa: E402

STRATA = ["small", "medium", "large"]
PATTERNS = {"late_propagation": "Late propagation", "divergence": "Divergence", "boilerplate": "Boiler-plating"}
SUCCESS = ("done", "no_clones")
# How a pair's history ends (pairs.csv's ending), short enough for a column.
ENDINGS = {"copy_left": "A copy left the clone class", "class_ended": "The clone class ended",
           "alive": "Still followed at the end", "unseen": "NiCad lost both copies"}
DASH = "--"
csv.field_size_limit(sys.maxsize)


def outcome(p: dict) -> str:
    """The pair's outcome, as patterns/src/Outcome.rsc's outcomeOf gives it, from its pairs.csv row."""
    if int(p["versions"]) < 2:
        return "not_followed"
    for name, column in (("late_propagation", "late_propagation"), ("divergence", "divergence"),
                         ("boilerplate", "boilerplate"), ("stopped_being_clones", "stopped_being_clones")):
        if p[column] == "1":
            return name
    if int(p["separate_changes"]) > 0:
        return "inconsistent_only"
    if int(p["separate_unseen"]) > 0:
        return "other"
    return "consistent_only" if int(p["together_changes"]) > 0 else "unchanged"


def rows_of(file: Path, delimiter=",") -> list:
    if not file.exists():
        return []
    with file.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter=delimiter))


def mid(values) -> tuple:
    """Median, first and third quartile, or Nones without values."""
    if not values:
        return None, None, None
    q1, median, q3 = rq1.quartiles(sorted(values))
    return median, q1, q3


class Repo:
    """What the tables need of one repository, from one pass over its files."""

    def __init__(self, run: dict, folder: Path):
        self.name, self.stratum = run["repo"], run["stratum"]
        self.run = json.loads((folder / "run.json").read_text())
        commits = rows_of(folder / "commits.tsv", "\t")
        self.analysed = len(commits)
        self.years = (day(commits[-1]["date"]) - day(commits[0]["date"])).days / 365.25 if commits else 0
        self.java_files = int(commits[-1]["java_files"]) if commits else 0
        self.cut_short = bool(self.run.get("stopped"))
        changed = rows_of(folder / "clone_commits.csv")
        self.clone_commits = sum(int(c["pairs_changed"]) > 0 for c in changed) if changed else None
        self.separate_commits = sum(int(c["pairs_changed_separately"]) > 0 for c in changed) if changed else None
        self.pairs_seen = 0
        self.outcomes = Counter()
        self.single_inconsistent = 0  # inconsistent_only pairs with exactly one separate change
        self.patterns = Counter()
        self.endings = Counter()
        self.lengths = []  # analysed commits from first to last version, per pair followed
        self.lineages = set()
        self.types = Counter()  # type_first -> pairs followed
        self.type_moves = Counter()  # (type_first, type_last) -> pairs
        self.type_patterns = defaultdict(Counter)  # type -> pattern -> pairs
        self.has_types = True
        self.type_of = {}
        nr_index = {int(c["nr"]): i for i, c in enumerate(commits)}
        for p in rows_of(folder / "pairs.csv"):
            self.pairs_seen += 1
            o = outcome(p)
            if o == "not_followed":
                continue
            self.outcomes[o] += 1
            self.single_inconsistent += o == "inconsistent_only" and p["separate_changes"] == "1"
            self.endings[p["ending"]] += 1
            self.lineages.add(p["lineage"])
            first, last = nr_index.get(int(p["first_nr"])), nr_index.get(int(p["last_nr"]))
            if first is not None and last is not None:
                self.lengths.append(last - first)
            for pattern in PATTERNS:
                self.patterns[pattern] += p[pattern] == "1"
            if "type_first" not in p:
                self.has_types = False
                continue
            t = p["type_first"]
            self.type_of[p["pair"]] = t
            self.types[t] += 1
            self.type_moves[t, p["type_last"]] += 1
            for pattern in PATTERNS:
                self.type_patterns[t][pattern] += p[pattern] == "1"
        self.followed = sum(self.outcomes.values())
        self.periods = rows_of(folder / "periods.csv")
        self.nr_index = nr_index


# The repositories counted per stratum: 307 in all, as Cochran's formula gives for
# 1,515 repositories (95% confidence, 5% margin of error). 307 does not divide by
# three; the remainder went to the medium stratum (the authors' choice). The run
# itself analysed up to 103 per stratum (run.py rounds up).
COUNTED = {"small": 102, "medium": 103, "large": 102}


def draw(runs: list) -> dict:
    """Per stratum, the repositories of its sample: the shortest prefix of its draw
    order (among those reached and not excluded) with COUNTED[stratum] successes."""
    prefixes = {}
    for s in STRATA:
        order = sorted((r for r in runs if r["stratum"] == s and r["sample"] in ("yes", "extra")),
                       key=lambda r: int(r["order"]))
        prefix, successes = [], 0
        for r in order:
            if successes == COUNTED[s]:
                break
            prefix.append(r)
            successes += r["status"] in SUCCESS
        if successes < COUNTED[s]:
            raise SystemExit(f"{s}: only {successes} of {COUNTED[s]} successes in runs.csv")
        prefixes[s] = prefix
    return prefixes


def load(experiment: Path) -> tuple:
    runs = rows_of(experiment / "runs.csv")
    results = experiment / "data" / "results"
    prefixes = draw(runs)
    repos = [Repo(r, results / r["repo"].replace("/", "__")) for s in STRATA for r in prefixes[s] if r["status"] in SUCCESS]
    return runs, prefixes, repos


# Formatting

def n(x) -> str:
    return DASH if x is None else f"{x:,}"


def pct(x, digits=1) -> str:
    return DASH if x is None else f"{x:.{digits}f}"


def iqr(values, digits=1) -> str:
    median, q1, q3 = mid(values)
    return DASH if median is None else f"{median:,.{digits}f} ({q1:,.{digits}f}--{q3:,.{digits}f})"


def tex(text: str) -> str:
    for a, b in (("\\", "\\textbackslash{}"), ("&", "\\&"), ("%", "\\%"), ("_", "\\_"), ("#", "\\#"), ("$", "\\$")):
        text = text.replace(a, b)
    return text


def macro(name: str, value) -> str:
    return f"\\newcommand{{\\{name}}}{{{value}}}"


def table(label: str, caption: str, columns: str, header: list, rows: list, wide=False, note="") -> str:
    env = "table*" if wide else "table"
    lines = [f"\\begin{{{env}}}[t]", "\\centering", "\\footnotesize", f"\\caption{{{caption}}}", f"\\label{{{label}}}",
             f"\\begin{{tabular}}{{{columns}}}", "\\hline", " & ".join(header) + " \\\\", "\\hline"]
    lines += [" & ".join(str(c) for c in row) + " \\\\" for row in rows]
    lines += ["\\hline", "\\end{tabular}"]
    if note:
        lines += [f"\\\\[2pt]\\parbox{{\\linewidth}}{{\\scriptsize {note}}}"]
    lines += [f"\\end{{{env}}}", ""]
    return "\n".join(lines)


def counted(repos, followed=lambda r: r.followed) -> list:
    return [r for r in repos if followed(r) >= rq1.MIN_PAIRS]


# The tables

def sample_numbers(runs, prefixes, repos, sample_rows) -> tuple:
    """The sample: numbers for the experimental setup, per stratum and in all (no table)."""
    macros = []
    for s in STRATA:
        word = s.capitalize()
        listed = [int(r["listed_commits_2016_2019"]) for r in sample_rows if r["stratum"] == s]
        macros += [macro(f"nPopulation{word}", n(len(listed))),
                   macro(f"minCommits{word}", n(min(listed)) if listed else DASH),
                   macro(f"maxCommits{word}", n(max(listed)) if listed else DASH),
                   macro(f"nRepos{word}", n(sum(r.stratum == s for r in repos))),
                   macro(f"nTried{word}", n(len(prefixes[s]))),
                   macro(f"nFailed{word}", n(sum(r["status"] not in SUCCESS for r in prefixes[s])))]
    tried = [r for s in STRATA for r in prefixes[s]]
    failed = [r for r in tried if r["status"] not in SUCCESS]
    counted_names = {r["repo"] for r in tried}
    beyond = [r for r in runs if r["status"] in SUCCESS and r["sample"] in ("yes", "extra") and r["repo"] not in counted_names]
    macros += [macro("nPopulation", n(len(sample_rows))), macro("nRepos", n(len(repos))),
               macro("nTried", n(len(tried))), macro("nFailed", n(len(failed))),
               macro("nFailedPatterns", n(sum(r["status"].startswith("patterns_") for r in failed))),
               macro("nBeyond", n(len(beyond))),
               macro("nCommits", n(sum(r.analysed for r in repos))), macro("nCutShort", n(sum(r.cut_short for r in repos))),
               macro("medianCommits", n(round(mid([r.analysed for r in repos])[0] or 0))),
               macro("medianYears", pct(mid([r.years for r in repos])[0])),
               macro("medianJavaFiles", n(round(mid([r.java_files for r in repos])[0] or 0)))]
    note = (f"% Failed in the sample: {', '.join(r['repo'] + ' (' + r['status'] + ')' for r in failed)}\n"
            f"% Succeeded beyond the sample, not counted: {', '.join(r['repo'] for r in beyond)}")
    return note, macros


def types_table(repos) -> tuple:
    """Table tab:types (RQ1.1): pairs followed by their clone type when NiCad first reports them (pairs.csv's
    type_first), and the share of each type's pairs with each type when it last does (type_last)."""
    if not all(r.has_types for r in repos):
        missing = sum(not r.has_types for r in repos)
        note = f"% TODO rerun: {missing} of {len(repos)} results have no clone types (run.py --patterns-again)"
        rows = [[TYPES[t], DASH, DASH, DASH, DASH, DASH, DASH] for t in ("1", "2", "3")]
        return note + "\n" + types_tex(rows), [macro(f"pctType{w}", DASH) for w in ("One", "Two", "Three")]
    total = Counter()
    moves = Counter()
    for r in repos:
        total.update(r.types)
        moves.update(r.type_moves)
    present = [t for t in ("1", "2", "3", "0") if total[t]]
    rows, macros = [], []
    for t in present:
        shares = [100 * r.types[t] / r.followed for r in counted(repos)]
        to = [pct(100 * moves[t, u] / total[t]) for u in ("1", "2", "3")]
        rows.append([TYPES[t], n(total[t]), pct(100 * total[t] / sum(total.values())), iqr(shares), *to])
    for t, word in (("1", "One"), ("2", "Two"), ("3", "Three")):
        macros.append(macro(f"pctType{word}", pct(100 * total[t] / sum(total.values())) if total else DASH))
    return types_tex(rows), macros


def types_tex(rows) -> str:
    return table("tab:types", "RQ1.1: clone pairs by their type when NiCad first reports them: pairs, pooled share (\\%), "
                 "median share over repositories (quartiles), and the share (\\%) of each type's pairs with each type "
                 "when NiCad last reports them.",
                 "lrrrrrr", ["Type", "Pairs", "\\%", "Median (IQR)", "$\\to$1", "$\\to$2", "$\\to$3"], rows, wide=True)


def commits_table(repos) -> tuple:
    """Table tab:commits (RQ1.2): per repository, the analysed commits (commits.tsv), those that change at least
    one clone pair followed, and those with a separate change (clone_commits.csv)."""
    every = [r for r in repos if r.analysed]
    if any(r.clone_commits is None for r in repos):
        missing = sum(r.clone_commits is None for r in repos)
        note = f"% TODO rerun: {missing} of {len(repos)} results have no clone_commits.csv (run.py --patterns-again)"
        rows = [["Analysed commits", iqr([r.analysed for r in every], 0)], ["Change a clone pair", DASH],
                ["\\quad share (\\%)", DASH], ["Separate change (\\%)", DASH]]
        return note + "\n" + commits_tex(rows), [macro("pctCloneCommits", DASH), macro("pctSeparateCommits", DASH)]
    rows = [["Analysed commits", iqr([r.analysed for r in every], 0)],
            ["Change a clone pair", iqr([r.clone_commits for r in every], 0)],
            ["\\quad share (\\%)", iqr([100 * r.clone_commits / r.analysed for r in every])],
            ["Separate change (\\%)", iqr([100 * r.separate_commits / r.analysed for r in every])]]
    return commits_tex(rows), [
        macro("pctCloneCommits", pct(mid([100 * r.clone_commits / r.analysed for r in every])[0])),
        macro("pctSeparateCommits", pct(mid([100 * r.separate_commits / r.analysed for r in every])[0]))]


def commits_tex(rows) -> str:
    return table("tab:commits", "RQ1.2: commits per repository, median (quartiles): the commits analysed, those that change "
                 "at least one clone pair followed and their share, and the share with a separate change to a pair.",
                 "lr", ["Per repository", "Median (IQR)"], rows)


def lineages_table(repos) -> tuple:
    """Table tab:lineages (RQ1.3): clone pairs, the pairs followed, their lineages, how long a pair is followed,
    and how many are still followed at the last analysed commit; in all and per repository."""
    seen = sum(r.pairs_seen for r in repos)
    followed = sum(r.followed for r in repos)
    lengths = [x for r in repos for x in r.lengths]
    alive = sum(r.endings["alive"] for r in repos)
    rows = [["Pairs reported by NiCad", n(seen), iqr([r.pairs_seen for r in repos], 0)],
            ["Pairs followed", n(followed), iqr([r.followed for r in repos], 0)],
            ["Lineages of these pairs", n(sum(len(r.lineages) for r in repos)), iqr([len(r.lineages) for r in repos], 0)],
            ["History length (commits)", iqr(lengths, 0), iqr([mid(r.lengths)[0] for r in repos if r.lengths], 0)],
            ["Still followed at end (\\%)", pct(100 * alive / followed if followed else None),
             iqr([100 * r.endings["alive"] / r.followed for r in counted(repos)])]]
    macros = [macro("nPairsSeen", n(seen)), macro("nPairs", n(followed)), macro("nNotFollowed", n(seen - followed)),
              macro("pctNotFollowed", pct(100 * (seen - followed) / seen if seen else None)),
              macro("nLineages", n(sum(len(r.lineages) for r in repos))),
              macro("medianPairLength", n(round(mid(lengths)[0] or 0))),
              macro("medianPairsPerRepo", n(round(mid([r.followed for r in repos])[0] or 0))),
              macro("pctAlive", pct(100 * alive / followed if followed else None))]
    text = table("tab:lineages", "RQ1.3: clone pairs and their histories, in all and per repository (median and quartiles). "
                 "The length of a pair's history is counted in analysed commits from its first to its last version: over all "
                 "pairs in the first column, and the median per repository in the second.",
                 "lrr", ["", "All", "Per repository"], rows)
    return text, macros


def endings_table(repos) -> tuple:
    """Table tab:endings (RQ1.3): how the history of a pair followed ends (pairs.csv's ending)."""
    followed = sum(r.followed for r in repos)
    endings = Counter()
    for r in repos:
        endings.update(r.endings)
    rows = [[tex(label), n(endings[e]), pct(100 * endings[e] / followed if followed else None),
             iqr([100 * r.endings[e] / r.followed for r in counted(repos)])]
            for e, label in sorted(ENDINGS.items(), key=lambda x: -endings[x[0]])]
    text = table("tab:endings", "RQ1.3: how the history of a pair followed ends: pairs, pooled share (\\%), and median "
                 "share over repositories (quartiles).", "lrrr", ["Ending", "Pairs", "\\%", "Median (IQR)"], rows)
    return text, []


def patterns_table(repos) -> tuple:
    """Table tab:patterns (RQ2): the pairs that show each pattern (at least one period of it), in all, per
    repository, and per clone type."""
    followed = sum(r.followed for r in repos)
    rows, macros = [], []
    typed = all(r.has_types for r in repos)
    by_type = Counter()
    pattern_type = Counter()
    for r in repos:
        if typed:
            by_type.update(r.types)
            for t, c in r.type_patterns.items():
                for p, k in c.items():
                    pattern_type[p, t] += k
    for p, label in PATTERNS.items():
        pairs = sum(r.patterns[p] for r in repos)
        shares = [100 * r.patterns[p] / r.followed for r in counted(repos)]
        per_type = [pct(100 * pattern_type[p, t] / by_type[t]) if typed and by_type[t] else DASH for t in ("1", "2", "3")]
        rows.append([label, n(pairs), pct(100 * pairs / followed, 2), iqr(shares, 2),
                     n(sum(r.patterns[p] > 0 for r in repos)), *per_type])
        key = {"late_propagation": "LP", "divergence": "Div", "boilerplate": "BP"}[p]
        macros += [macro(f"n{key}", n(pairs)), macro(f"pct{key}", pct(100 * pairs / followed, 2)),
                   macro(f"median{key}", pct(mid(shares)[0], 2)), macro(f"repos{key}", n(sum(r.patterns[p] > 0 for r in repos)))]
    text = table("tab:patterns", "RQ2: clone pairs followed that show each pattern (have at least one period of it): pairs, "
                 "pooled share (\\%), median share over repositories (quartiles), repositories with at least one, and "
                 "the pooled share (\\%) within each clone type. A pair can show several patterns.",
                 "lrrrrrrr", ["Pattern", "Pairs", "\\%", "Median (IQR)", "Repos", "T1", "T2", "T3"], rows, wide=True,
                 note="" if typed else "Clone types: after the rerun of the pattern detection.")
    if not typed:
        text = "% TODO rerun: the per-type columns need the clone types\n" + text
    return text, macros


def outcomes_table(repos) -> tuple:
    """Table tab:outcomes (RQ2): the one outcome of each pair followed, in the order of Outcome.rsc (outcome())."""
    followed = sum(r.followed for r in repos)
    total = Counter()
    for r in repos:
        total.update(r.outcomes)
    rows, macros = [], []
    for o, label in rq1.OUTCOMES.items():
        shares = [100 * r.outcomes[o] / r.followed for r in counted(repos)]
        rows.append([label, n(total[o]), pct(100 * total[o] / followed if followed else None), iqr(shares)])
        macros.append(macro("pctOutcome" + "".join(w.capitalize() for w in o.split("_")),
                            pct(100 * total[o] / followed if followed else None)))
    inconsistent = total["inconsistent_only"]
    macros.append(macro("pctInconsistentSingle",
                        pct(100 * sum(r.single_inconsistent for r in repos) / inconsistent if inconsistent else None)))
    text = table("tab:outcomes", "RQ2: the one outcome of each clone pair followed, the first that applies in this "
                 "order: pairs, pooled share (\\%), and median share over repositories (quartiles).",
                 "lrrr", ["Outcome", "Pairs", "\\%", "Median (IQR)"], rows)
    return text, macros


class Periods:
    """The pattern periods of the repositories (periods.csv), for the RQ3 tables: per pattern their lengths in
    analysed commits and days, changes and open ones; per pair the sequence of its periods; and the transitions
    from one period to the next, with the analysed commits between them."""

    def __init__(self, repos):
        self.commits, self.days, self.changes = defaultdict(list), defaultdict(list), defaultdict(list)
        self.open, self.count = Counter(), Counter()
        self.transitions, self.gaps = Counter(), defaultdict(list)
        self.sequences, self.with_pattern, self.several = Counter(), 0, 0
        for r in repos:
            per_pair = defaultdict(list)
            for p in r.periods:
                pattern = p["pattern"]
                self.count[pattern] += 1
                a, b = r.nr_index.get(int(p["from_nr"])), r.nr_index.get(int(p["to_nr"]))
                if a is not None and b is not None:
                    self.commits[pattern].append(b - a)
                self.days[pattern].append((day(p["to_date"]) - day(p["from_date"])).days)
                self.changes[pattern].append(int(p["changes"]))
                self.open[pattern] += p["open"] == "1"
                per_pair[p["pair"]].append(p)
            for ps in per_pair.values():
                ps.sort(key=lambda p: int(p["position"]))
                self.with_pattern += 1
                self.several += len(ps) > 1
                self.sequences[" $\\to$ ".join(PATTERNS[p["pattern"]] for p in ps)] += 1
                for x, y in zip(ps, ps[1:]):
                    self.transitions[x["pattern"], y["pattern"]] += 1
                    a, b = r.nr_index.get(int(x["to_nr"])), r.nr_index.get(int(y["from_nr"]))
                    if a is not None and b is not None:
                        self.gaps[x["pattern"], y["pattern"]].append(b - a)


def periods_table(periods: Periods) -> tuple:
    """Table tab:periods (RQ3): per pattern, its periods and their length in analysed commits and in days."""
    pp = periods
    rows = [[PATTERNS[p], n(pp.count[p]), iqr(pp.commits[p], 0), iqr(pp.days[p], 0), iqr(pp.changes[p], 0),
             pct(100 * pp.open[p] / pp.count[p] if pp.count[p] else None)] for p in PATTERNS]
    text = table("tab:periods", "RQ3: pattern periods: how many, and their median (quartiles) length in analysed commits and "
                 "in days, the changes that make them, and the share (\\%) still open at the last analysed commit.",
                 "lrrrrr", ["Pattern", "Periods", "Commits", "Days", "Changes", "Open"], rows, wide=True)
    one = sum(c == 1 for c in pp.changes["boilerplate"])
    macros = [macro("pctBPOneEdit", pct(100 * one / pp.count["boilerplate"] if pp.count["boilerplate"] else None)),
              macro("medianBPCommits", n(round(mid(pp.commits["boilerplate"])[0] or 0))),
              macro("medianDivCommits", n(round(mid(pp.commits["divergence"])[0] or 0))),
              macro("medianDivDays", n(round(mid(pp.days["divergence"])[0] or 0))),
              macro("pctDivOpen", pct(100 * pp.open["divergence"] / pp.count["divergence"] if pp.count["divergence"] else None)),
              macro("medianLPDays", n(round(mid(pp.days["late_propagation"])[0] or 0))),
              macro("medianLPCommits", n(round(mid(pp.commits["late_propagation"])[0] or 0)))]
    return text, macros


def transitions_table(periods: Periods) -> tuple:
    """Table tab:transitions (RQ3): one pattern period followed by another in the same pair, and the gap between."""
    pp = periods
    total = sum(pp.transitions.values())
    rows = [[PATTERNS[a], PATTERNS[b], n(k), pct(100 * k / total if total else None), iqr(pp.gaps[a, b], 0)]
            for (a, b), k in pp.transitions.most_common()]
    text = table("tab:transitions", "RQ3: one pattern period followed by another in the same pair: how often, the share "
                 "(\\%) of all such transitions, and the analysed commits between the two periods (median, quartiles).",
                 "llrrr", ["From", "To", "Times", "\\%", "Gap"], rows)
    macros = [macro("nWithPattern", n(pp.with_pattern)), macro("nSeveralPeriods", n(pp.several)),
              macro("pctSeveralPeriods", pct(100 * pp.several / pp.with_pattern if pp.with_pattern else None)),
              macro("nTransitions", n(total))]
    return text, macros


def sequences_table(periods: Periods) -> tuple:
    """Table tab:sequences (RQ3): the most common sequences of pattern periods in a pair."""
    pp = periods
    rows = [[s, n(k), pct(100 * k / pp.with_pattern if pp.with_pattern else None)] for s, k in pp.sequences.most_common(8)]
    text = table("tab:sequences", "RQ3: the most common sequences of pattern periods in a pair, and their share (\\%) of "
                 "the pairs with a pattern.", "lrr", ["Sequence", "Pairs", "\\%"], rows)
    return text, []


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("experiment", type=Path, nargs="?", default=HERE)
    parser.add_argument("--out", type=Path, default=HERE.parent / "paper" / "document")
    args = parser.parse_args()
    runs, prefixes, repos = load(args.experiment)
    sample_rows = rows_of(args.experiment / "sample.csv")
    parts, macros = [], []
    periods = Periods(repos)
    # One function per table, in the order of the paper; sample_numbers gives the setup's numbers only.
    for text, m in (sample_numbers(runs, prefixes, repos, sample_rows),
                    types_table(repos), commits_table(repos), lineages_table(repos), endings_table(repos),
                    patterns_table(repos), outcomes_table(repos),
                    periods_table(periods), transitions_table(periods), sequences_table(periods)):
        parts.append(text)
        macros += m
    header = ["% Written by experiments/paper_tables.py: do not edit; run it again instead.",
              f"% From the {len(repos)} repositories of the sample (COUNTED: {COUNTED})."]
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "results.tex").write_text("\n".join(header + macros) + "\n", encoding="utf-8")
    (args.out / "tables.tex").write_text("\n".join(header + parts), encoding="utf-8")
    print(f"{args.out}: {len(macros)} numbers, {sum(p.count('begin{table') for p in parts)} tables, {len(repos)} repositories")


if __name__ == "__main__":
    main()
