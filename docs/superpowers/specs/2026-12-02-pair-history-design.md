# Clone pair histories: reliable changes, then patterns over time

## Why

We want to know **when and how the three patterns (late propagation, boiler-plating, divergence) change** in the history of a clone pair. Testing the first design against dnsjava (main line until 2020, 3,270 pairs) showed that the changes the patterns are built from are not reliable enough to show over time:

- Of 15 late propagations, reading the edits gave 3 real, 1 arguable, 2 reformatting only, 9 unrelated edits that happened to come next. The rule only checks *that* the other copy changed later, not *what* changed.
- 289 changes only touched whitespace or comments ("Format code", 2019, changes 173 pairs at once).
- 14 commits (rewrites, renaming, package moves, reformatting) hold about half of all joint changes; 128 of the 269 boiler-plating pairs only changed together in the 5 largest.
- Histories break where OmniCCG breaks a lineage (230 continue at the next commit with identical code), and one ambiguous file makes every copy of its lineage new.

So part 1 makes the changes reliable, using the code that is already saved, and part 2 builds the history on them. The user agreed to content-checked changes everywhere: history, `pairs.csv`, report and RQ1.

**Non-goals:** code clone mutation (needs the Type classifier); new RQ figures; changing NiCad's detection.

**Anti-goals:** a history that contradicts the pair's labels; changes detected from formatting; a late propagation whose catch-up is an unrelated edit.

## Approaches (chosen: A)

- **A. Periods from content-checked changes (chosen).** Every change is classified by what changed; periods and labels are both derived from those changes.
- B. The current rules per time window: arbitrary windows that cut patterns in half.
- C. Only raw change events: unreadable for thousands of pairs.

## Part 1: reliable changes

1. **Tokens.** `clone_evo.py` saves each copy's Java tokens in `code.tsv` (a JSON list, before the code): comments and whitespace removed, string and character literals kept whole.
2. **Cosmetic edits** don't count: a copy changed only if its tokens changed.
3. **Edit** of a copy between two versions: the token pairs (2-grams) added and those removed, each counted as often as it occurs. The names the edit adds stay as they are: they are what the edit is about. Of the other names, those that don't occur in both copies (before or after), and the two methods' own names, become `$`, so that Type-2 copies with different names can still be compared.
4. **carries(e1, e2):** the share of what e1 added that is also added by e2, and the share of what e1 removed that is also removed by e2; the smaller of the two (a part e1 doesn't have is left out). Undefined when e1 is empty. **Threshold 0.5**, calibrated on dnsjava by reading every case: the 4 clear propagations score 0.5–1.0, the 2 arguable ones 0.5 and 0.67, every clear non-propagation 0.07 or less (among them a typo fix in `TKEYRecord` whose other copy only removed the same line in a later cleanup: 0). Of 2,040 joint changes, 69 score below 0.5. The labelled cases are kept in `experiments/calibration/`.
5. **Late propagation:** a separate change (one copy changed while the two were clones) is *propagated* if a later change of the other copy, alone or together with the first, carries at least 0.5 of its edit, while the first copy still carries at least 0.5 of it (the edit wasn't undone). The first such change is the *propagation*. This replaces the timing rule.
6. **Independent change:** a separate change that is neither propagated nor itself a propagation. Divergence counts these.
7. **Same edit** in a joint change: each carries at least 0.5 of the other; both empty counts as the same.
8. **Large commits:** the 1% of analysed commits that change the most Java files (Hindle, German and Holt, MSR 2008: "the 1% commits that contained the largest number of files"), and at least 10 files; none in histories under 100 commits. `clone_evo.py` writes `commits.tsv`: number, commit, date, Java files, changed Java files (0 for the first analysed commit: there is nothing to compare it with). A joint change in a large commit is not evidence of boiler-plating.
9. **Joined histories:** when OmniCCG ends a lineage and, at the next analysed commit, a pair in another lineage has the same tokens for both copies (files may differ), the two histories are one pair. Only if that candidate is unique; ties are broken by equal file names, otherwise not joined.
10. **Copy matching:** a file whose copies can't be told apart makes only its own unmatched copies new, not the whole lineage's.
11. **run.py:** a clone that fails is retried; only "repository not found" leads to a reserve. Network failures are reported, and the next run tries again.

## Part 2: pattern histories

A pair's **versions** are those where NiCad saw both copies. Each version-to-version step is a joint change, a separate change (propagated, propagation or independent), a change while not clones, or nothing.

**Periods** are spans of versions, found in this order; a step belongs to the first period that claims it:

| Pattern | Span | Conditions |
|---|---|---|
| **Late propagation** | from the separate change to its propagation | overlapping ones are merged |
| **Divergence** | from the first to the last of a run of independent changes; joint changes inside are allowed; an LP period or a version where they aren't clones ends the run | at least 2 independent changes (`MIN_SEPARATE_CHANGES`), clones at every version of the span, not identical at its end |
| **Boiler-plating** | from the first to the last joint same-edit change outside large commits, in a run with no one-copy change and no version where they aren't clones | at least 1 such change, same directory and clones throughout, not identical at its end |

- **Open:** the last period of a pair still followed at the last analysed commit is marked open, unless it is a late propagation.
- **Ending** of a history: `alive` (still followed at the last commit), `class_ended` (OmniCCG's lineage ended, and no joined continuation), `copy_left` (a copy is no longer in the class, or couldn't be followed), `unseen` (NiCad stopped seeing both).
- **Labels:** a pair *has* a pattern if it has a period of it. The `outcome` precedence is unchanged.
- **Transitions:** each period to the next, and the last period to the ending, counted as pairs and as distinct (lineage, commit) events, since one commit moves many pairs of a class at once.

## Outputs

- `commits.tsv`, and a tokens column in `code.tsv`, from `clone_evo.py`.
- `pairs.csv` gains `pair`, `lineages`, `ending`, `sequence` (e.g. `boilerplate>late_propagation`) and counts: cosmetic, propagated, propagations, independent, joint same edit, joint in large commits.
- `periods.csv`: one row per period: pair, pattern, position, first/last version number, commit and date, number of changes, open.
- **Report:** a **Pattern histories** section:
  - a table of transitions (pairs, and lineage+commit events) and of the most common sequences; a row filters the list
  - filters by pattern and "more than one pattern"
  - one strip per pair with a period, on a shared commit axis with dates; large commits are faint vertical lines
  - clicking a period opens the code view at its first commit
  - colours validated for colour blindness, with every period also named in text

## Verification

- Rascal tests for each rule: cosmetic edit, propagation by content, unrelated next change, propagation at a later change, joint same or different edit, large commits, joined histories, ambiguous file, every period kind, precedence, open periods, transitions.
- dnsjava until 2020, rerun: every LP period matches an LP finding; labels equal "has period"; `sequence` matches `periods.csv`; periods don't overlap.
- The report in headless Chromium: no errors, filters work, a click opens the right commit.
