# Clone pair histories Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make change detection content-based (part 1), then derive pattern periods, transitions and a history view from it (part 2).

**Architecture:** `clone_evo.py` saves tokens per copy and per-commit file counts. Rascal (`patterns/src`) classifies each step of a pair history by content, finds late propagation, divergence and boiler-plating as periods, and writes `pairs.csv`, `periods.csv` and the report. Part 1 keeps today's whole-history rules on the new changes; part 2 replaces them by "has a period".

**Tech Stack:** Python 3 (stdlib, OmniCCG), Rascal (`rascal-shell-stable.jar`), static HTML/JS report.

**Spec:** `docs/superpowers/specs/2026-12-02-pair-history-design.md`

## Global Constraints

- 2-grams, identifiers blinded to `$` unless in both copies (minus both method names); `SAME_EDIT = 0.5`; `MIN_SEPARATE_CHANGES = 2`.
- Large commits: top 1% by changed Java files, at least 10 files, none under 100 commits.
- No NiCad rerun needed for the logic; old results without the tokens column or `commits.tsv` are refused with "run OmniCCG again".
- Commit only when the user asks (user rule): no commit steps.
- Tests: `patterns/test.sh` (Rascal), `.venv/bin/python -m unittest discover -s tests` (Python).

## Review Focus

- A copy whose code is missing from `code.tsv`: treat the change by hash, never crash.
- A separate change whose edit is empty after blinding (only the copy's own names changed): never propagated, still independent.
- A pair joined across a lineage break whose copies swapped order (A↔B): versions must be aligned.
- Projects under 100 commits: no large commits, no division by zero.
- File paths with tabs or quotes in `code.tsv` / CSV: quoting must survive.

---

### Task 1: Tokens and commit counts in `clone_evo.py`

**Files:** Modify `clone_evo.py`; Create `tests/test_clone_evo.py`.

**Interfaces:** Produces `code.tsv` lines `file \t hash \t tokens-json \t code-json`, and `commits.tsv` with header `nr commit date java_files changed_java_files` (tab separated).

- [ ] Test `tokens('int a = 1; // x\n/* y */ s = "a // b";')` == `["int","a","=","1",";","s","=","\"a // b\"",";"]`; `tokens("x  =\n 1;") == tokens("x = 1;")`.
- [ ] Implement `tokens(code: str) -> list[str]` (regex alternation: strings, chars, comments, identifiers, numbers, other; comments dropped).
- [ ] Write tokens column in `store_code`; write `commits.tsv` rows from `detect` (nr and date from OmniCCG's history file; changed = paths whose content digest differs from the previous analysed commit, plus removed paths).
- [ ] Run the tests; rerun dnsjava's newest 300 commits and check `pairs/` is unchanged.

### Task 2: Cloning in `experiments/run.py`

**Files:** Modify `experiments/run.py`; Test in `tests/test_clone_evo.py`.

- [ ] Test `clone_failure("remote: Repository not found.") == "unavailable"` and `clone_failure("fatal: early EOF") == "network"`.
- [ ] Implement `clone_failure(stderr: str) -> str`; retry `git clone` 3 times (10 s, 30 s); `unavailable` → replaced, `network` → status `clone_failed`, counted as wanted, not replaced, listed in the plan.

### Task 3: `Code.rsc` and `Commits.rsc`

**Files:** Create `patterns/src/Code.rsc`, `patterns/src/Commits.rsc`, `patterns/test/CodeTest.rsc`; Modify `patterns/test.sh` (run all `*Test.rsc`).

**Interfaces:**
- `alias Edit = tuple[set[list[str]] added, set[list[str]] removed]`
- `map[tuple[str file, str hash], list[str]] readTokens(loc results, set[tuple[str, str]] wanted)`
- `set[str] vocabulary(list[list[str]] x, list[list[str]] y)`, `Edit edit(list[str] before, list[str] after, set[str] vocabulary)`, `real carries(Edit e1, Edit e2)` (−1.0 when e1 is empty)
- `bool carriesEdit(list[str] x0, list[str] x1, list[str] y0, list[str] y1)`, `bool sameEdit(list[str] a0, list[str] a1, list[str] b0, list[str] b1)`
- `data CommitInfo = commitInfo(int nr, str commit, str date, int javaFiles, int changedFiles)`; `list[CommitInfo] readCommits(loc results)`; `set[str] largeCommits(list[CommitInfo] commits)`

- [ ] Tests: renamed-copy propagation (`x = 1 ;` → `x = 1 ; log ( ) ;` carried by `y = 1 ;` → `y = 1 ; log ( ) ;`); unrelated edit < 0.5; empty edit → −1.0; method name hidden (`void f (` → `public void f (` same as `void g (` → `public void g (` even when the other copy calls `f`); `largeCommits` of 99 commits = {}; of 200 commits with counts 1..200 = the two largest; minimum 10 files.

### Task 4: Copy matching keeps unambiguous files

**Files:** Modify `patterns/src/Genealogy.rsc` (`followCopies`); `patterns/test/GenealogyTest.rsc`.

- [ ] Test: file X ambiguous (2 copies → 3), file Y unchanged: Y's copy keeps its key; the transition is still `NotComparable`.
- [ ] Use `m.pairs` whether or not the matching is ambiguous.

### Task 5: Content-based pair histories, joining, ending

**Files:** Modify `patterns/src/Pairs.rsc`, `patterns/test/PairsTest.rsc`.

**Interfaces:**
- `data PairVersion = pairVersion(int index, Version version, Copy a, Copy b, bool clone, int similarity, list[str] tokensA, list[str] tokensB)`
- `data PairHistory = pairHistory(str keyA, str keyB, list[PairVersion] versions, int last, list[int] lineages, int lastNr, str ending)` (`ending` is `""` when the pair reaches its lineage's last version)
- `list[PairHistory] pairHistories(int number, Lineage lineage, Detected detected, map[tuple[str,str], list[str]] tokens)`
- `list[PairHistory] joinBreaks(list[PairHistory] histories, list[int] nrs)`; `str ending(PairHistory h, int maxNr)`; `int cosmeticChanges(PairHistory h)`
- `changedA/changedB` compare tokens (hash when tokens are missing).

- [ ] Tests: cosmetic change is not a change; joined across a break with moved files and swapped copies; not joined when two candidates have different file names... and joined when only one has the same names; ending `copy_left` / `alive` / `class_ended`.

### Task 6: Content-based late propagation, divergence, boiler-plating

**Files:** Modify `patterns/src/LatePropagation.rsc`, `Divergence.rsc`, `Boilerplate.rsc`, `patterns/test/PairsTest.rsc`.

**Interfaces:** `int propagationOf(PairHistory h, int s)` (step or −1); `bool isPropagation(PairHistory h, int t)`; `list[Finding] latePropagation(PairHistory h)` (unchanged `Finding`); `list[int] independentSteps(PairHistory h)`; `list[int] evidenceSteps(PairHistory h, set[str] large)`; `bool isBoilerplate(PairHistory h, set[str] large)`.

- [ ] Tests: unrelated next change is not LP; propagation at the second later change is LP; propagation inside a joint change is LP; a propagation doesn't start a divergence; joint change in a large commit is no boiler-plating evidence; different edits are no evidence.

### Task 7: Wiring, `pairs.csv`, report data, dnsjava (end of part 1)

**Files:** Modify `patterns/src/Patterns.rsc`, `Outcome.rsc`, `patterns/report.html` (data only), `README.md`; Create `experiments/calibration/dnsjava-propagation.csv`.

- [ ] `Patterns` reads tokens, commits, joins breaks; refuses old results; prints cosmetic, large and joined counts.
- [ ] `pairs.csv` new columns (spec, Outputs); boiler-plating `together` = evidence steps; divergence `separate` = independent steps.
- [ ] Rerun dnsjava until 2020; check the 15 old LPs against the calibration file.

### Task 8: Periods, labels, transitions, `periods.csv` (part 2)

**Files:** Create `patterns/src/Periods.rsc`, `patterns/test/PeriodsTest.rsc`; Modify `Outcome.rsc`, `Patterns.rsc`.

**Interfaces:** `data Period = period(str pattern, int from, int to, int changes, bool open)` (version indices); `list[Period] periods(PairHistory h, set[str] large, bool alive, int minimumSeparate)`; `str sequence(list[Period] ps)`; `alias PatternChange = tuple[str from, str to, int lineage, str commit]`; `list[PatternChange] patternChanges(int lineage, PairHistory h, list[Period] ps, str ending)`.

- [ ] Tests: each pattern's period and span; precedence LP > divergence > boiler-plating; merge of overlapping LPs; joint change inside a divergence; not-clones version ends a run; open last period; sequence string; transitions include the ending.
- [ ] Labels in `pairs.csv` = has a period; `sequence`, `ending`; `periods.csv`.

### Task 9: Pattern histories in the report

**Files:** Modify `patterns/report.html`, `patterns/src/Patterns.rsc` (history data), `README.md`.

- [ ] Section with transition table, sequence table, filters, strips on a shared axis (lazy rendering), large commits, click opens the pair's code view; colours validated with the dataviz validator.
- [ ] Headless Chromium on dnsjava: no console errors; filters change the list; a click opens the expected commit.
