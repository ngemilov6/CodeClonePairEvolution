# Code clone pair evolution

Finds clone evolution patterns in the history of a Java repository.

1. [OmniCCG](https://doi.org/10.5281/zenodo.18344305), using its bundled NiCad 6.2, goes through the repository's commits and builds a **clone genealogy**: every clone class and how its copies changed from commit to commit.
2. A small Rascal project (`patterns/`) reads that genealogy and detects three patterns **per clone pair**: **late propagation**, **boiler-plating** and **divergence**.
3. The results are printed and written to an HTML page, which opens in your browser.

## Setup (once)

Install these first:

| Tool | Notes |
|---|---|
| `python3` (3.9 or newer), `gcc`, `make`, `unzip`, `curl`, `git` | from your package manager |
| Java (11 or newer) | for Rascal |
| OpenTxl 11.3.7 (`txl` on your `PATH`) | for NiCad: https://github.com/CordyJ/OpenTxl/releases/tag/v11.3.7 |

Then, in this folder:

```bash
./install.sh
```

This sets up everything else inside this folder. It's safe to run again.

- Downloads OmniCCG from Zenodo into `vendor/`. If you already have `OmniCCG-main.zip`, put it in `vendor/` first and it's used instead.
- Installs OmniCCG into a Python virtual environment, `.venv/`.
- Downloads `rascal-shell-stable.jar`.
- Builds OmniCCG's NiCad 6.2, with four small fixes so that it builds with GCC 15 and runs with OpenTxl 11. It stops with an error if `txl` is missing or NiCad's Java programs didn't build: without them NiCad fails at every commit, and every repository looks as if it had no clones.

## Run

```bash
./run.sh <repo-dir> [options]
```

Give the repository's top folder. It runs OmniCCG, then detects the patterns, prints them, and opens the report. You can also run it from inside the repository you want to analyse:

```bash
cd ~/code/dnsjava
../CodeClonePairEvoution/run.sh . --first 50
```

### Which commits

By default, every commit is analysed. The first one takes longest; after that, only files that changed are processed (about 0.2 seconds per commit on dnsjava's 220 files). To limit the commits:

| Option | Analyses |
|---|---|
| `--first N` | the oldest N commits |
| `--last N` | the newest N commits |
| `--fixed-leaps N` | every Nth commit |
| `--from-commit SHA` | the commits after SHA |
| `--main-line` | the checked-out branch's first-parent commits that change Java code |
| `--main-line --until DATE` | those before DATE (`YYYY-MM-DD`) |

Use `--main-line` for studies: otherwise OmniCCG lists the commits of all branches by date, so switching between parallel branches looks like code changing.

### What `clone_evo.py` changes in OmniCCG

The result is OmniCCG's, but some of its steps cost too much on large projects, so `clone_evo.py` replaces them with ones that give the same result: tests compare them with OmniCCG's own on random histories, and whole runs give byte-identical `ccg_data.xml`, `ccg_metrics.xml`, `code.tsv` and `commits.tsv`.

- NiCad runs once per file content, not on every file at every commit, and its programs all get the stack NiCad's scripts give them (`ulimit -s hard`).
- OmniCCG continues each clone class in the first lineage whose last version has a copy in the same file and method. It compared every class with every lineage, copy by copy: minutes per commit with hundreds of thousands of clone pairs. The lineages are indexed by file and method instead, and tried in the same order.
- A copy's method name and code, and the clone density in `ccg_metrics.xml`, are computed once per file content. OmniCCG computed them for every copy at every commit, from the whole file.
- OmniCCG copied all of the code at every commit; only the files git changed are copied again.

`--fixed-leaps`, `--from-commit` and `--main-line` choose the commits first, then `--first` or `--last` keeps part of that choice. For example, `--fixed-leaps 10 --last 50` gives the newest 50 of every 10th commit.

### Identifier renaming

NiCad compares code after replacing every identifier by the same name (`--rename blind`, the default), so that Type-2 clones are found. `--rename none` compares identifiers as written. Either way, functions of at least 6 lines that differ in at most 30% of their lines are clones, and whether a copy *changed* is decided on its original code.

### Where the results go

They go to `<repo-dir>/clone-results/`, or to `--out DIR`:

| File | Contents |
|---|---|
| `ccg_data.xml` | OmniCCG's clone genealogy, which the patterns are detected from |
| `lineages.xml` | the same with only each lineage's last version per commit, which is all the pattern detection uses (OmniCCG can record many versions of a lineage per commit: 93% of guava's) |
| `ccg_metrics.xml` | OmniCCG's metrics, such as clone density and how many lineages are still alive. Empty if OmniCCG ran out of memory computing them, which can happen with long histories; nothing else uses them |
| `pairs/<commit>.tsv` | NiCad's clone pairs at each analysed commit that have a copy in a clone class version of that commit in `ccg_data.xml`, the only ones the pattern detection looks up: both copies' file, start and end line and code hash, and their similarity in percent |
| `code.tsv` | each copy once per file and code hash: its Java tokens (without comments and whitespace) and its code |
| `commits.tsv` | the analysed commits: number (as in `ccg_data.xml`), commit, date, how many Java files it had and changed since the previous analysed commit (0 for the first) |
| `skipped.txt` | the commits NiCad failed on, if any; they don't count for any pair |
| `patterns.html` | the report |
| `pairs.csv` | one row per clone pair: its changes, patterns, the sequence of its patterns, how its history ends, and its outcome |
| `clone_commits.csv` | per analysed commit: how many followed clone pairs changed in it, together and separately |
| `periods.csv` | one row per period in which a pair showed a pattern: which, from which commit to which (number, hash, date), and how many changes make it |

Git will list `clone-results/` in the analysed repository as untracked. Add it to that repository's `.gitignore` if you don't want to see it.

### Rerun only the pattern detection

OmniCCG is the slow part, and its result is saved. To detect the patterns again on that result, for example after changing a rule in `patterns/src/`:

```bash
./run.sh <repo-dir> --patterns-only
./run.sh <repo-dir>/clone-results --patterns-only    # or give the results folder itself
./run.sh <repo-dir> --out DIR --patterns-only        # if the full run used --out
```

This takes a minute or so. A full run deletes the previous `ccg_data.xml`, `pairs/`, `code.tsv` and `commits.tsv` first, so `--patterns-only` never works on a result from an earlier run. Results from before tokens and `commits.tsv` were saved can't be used: run OmniCCG again.

## The patterns

OmniCCG groups cloned code into **clone classes**: sets of copies NiCad finds similar. It follows each class across commits as a **lineage**.

To see which copies changed between two versions, the copies are first matched:
1. Copies in the same file with the same code.
2. Copies with the same code whose file was renamed: the old path is gone, the new one is new, and only one copy fits.
3. The copies left in a file, in line order, if the file has as many left as before.

If a file has a different number of copies left on both sides, they can't be told apart: that file's remaining copies are followed as new ones. The other files' copies keep being followed.

When OmniCCG ends a lineage, for example because the files moved, a pair whose two copies have exactly the same code at the next analysed commit in another lineage is followed on there, if there is only one such pair (or only one with the same file names).

### What changed

A copy changed if its **tokens** changed: a change of layout or comments only doesn't count.

What changed is compared between the two copies, for late propagation and boiler-plating. An **edit** is the token pairs a copy gained and those it lost, each counted as often as it occurs. The names an edit adds stay as they are, because they are what the edit is about. Of the other names, those that only one of the copies has, and both methods' own names, are replaced by `$`, so that copies with different names (Type-2 clones) can still be compared.

One edit is **carried** by another if the other gained at least half of the token pairs the first gained, and lost at least half of those it lost (`SAME_EDIT` in `Code.rsc`). This was calibrated on dnsjava by reading every separate change whose other copy changed later: `experiments/calibration/dnsjava-propagation.csv`. There, real propagations score 0.5–1.0, and edits that weren't propagations 0.07 or less.

**Large commits** are the 1% of analysed commits that change the most Java files, and at least 10 (after Hindle, German and Holt, MSR 2008); none in histories of under 100 commits. A reformat, a package move or a rename of the whole project changes many pairs at once, which says little about how the clones are kept.

### Why pairs

NiCad first finds **clone pairs**, then joins overlapping pairs into classes. If A–B and B–C are clone pairs, A, B and C form one class, even when A and C differ by more than NiCad's threshold. So the patterns are detected per pair: two copies of a lineage, over the commits where both can be followed. OmniCCG keeps only the classes, so `clone_evo.py` saves NiCad's pairs in `pairs/`: at each commit, those of the copies of the class versions that `ccg_data.xml` gives that commit. Those are all a pair's history needs, while all of NiCad's pairs can be hundreds of thousands per commit (eclipselink), tens of gigabytes per repository. A pair is analysed if NiCad reported it at least once, and at each commit it is known whether NiCad reported it then.

Between two commits, a pair changed **together** (both copies), **separately** (one copy: an inconsistent change, counted only while the two were a clone pair before it), or not at all.

### Late propagation

One copy of a pair changes without the other, and the copy left behind is changed later. Until then the copies behave differently, which is how clones lead to bugs (Aversano et al., CSMR 2007; Thummalapenta et al., EMSE 2010; Barbour et al., ICSM 2011).

It's detected when a later change of the copy left behind carries the edit of the separate change (see [What changed](#what-changed)), alone or in a commit that changes both, and the first copy still has that edit then (it wasn't undone in between). The first such change is the **propagation**; it isn't a new change to be propagated itself. Each case also records whether the copies ended up identical (`converged`), whether they were a clone pair throughout (`stayedClone`), and the file left behind.

### Boiler-plating

Candidates for copies the language can't express once, kept in step by hand: Kapser and Godfrey's "boiler-plating due to language in-expressiveness" (WCRE 2006). Such copies are "closely located … in the same file or in the same subsystem", differ a little (for example only in a data type), and "will be expected to evolve very closely".

A **boiler-plating period** runs from the first to the last of a run of joint changes in which both copies got the same edit, in commits that aren't large. Within the run, one copy never changed alone, and the two were a clone pair in the same directory at every commit, from the one before its first change on. They aren't identical at its end.

### Divergence

A pair that stays a clone pair but evolves separately. This adapts independent evolution (Aversano et al., CSMR 2007; Bettenburg et al., WCRE 2009), which doesn't require the copies to stay clones. Other papers use "divergence" for copies that stop being clones (Kim et al., 2005; Barbour et al., 2013); those pairs are counted separately, as "stopped being clones".

A **divergence period** runs from the first to the last of a run of **independent** changes: separate changes that were never propagated and aren't a propagation themselves. It needs:
- At least two of them: `MIN_SEPARATE_CHANGES` in `Divergence.rsc`. The number is our choice: a single one may be a forgotten update. The count for at least one is printed too.
- The copies are a clone pair at every commit of the period, and aren't identical at its end.

Changes to both copies inside the period belong to it. A late propagation, or a commit where the two aren't a clone pair, ends the run.

### Pattern histories

A pair's history is split into **periods**, each showing one pattern, so that you can see when a pattern held and what came after it. A **late propagation period** runs from the separate change to its propagation; overlapping ones are merged. The others are described above. Where periods would overlap, late propagation comes first, then divergence, then boiler-plating. A period also records how many changes make it, and whether it's still **open**: it's the pair's last period and the pair is still followed at the last analysed commit (a late propagation has ended by definition).

A pair **has a pattern if it has a period of it**, so a pair can be boiler-plating for years and diverge later. `pairs.csv` gives the patterns in order (`sequence`, e.g. `boilerplate>late_propagation`) and how the history ends (`ending`): `alive` (still followed at the last commit), `class_ended` (OmniCCG's clone class ended), `copy_left` (one copy left the class, or couldn't be followed), `unseen` (NiCad stopped reporting both copies). `periods.csv` has every period.

The detection prints **how patterns change**: each period followed by the next, and the last one by the ending. It counts pairs, and distinct commits in a lineage, because one commit can move many pairs of one class at once.

### Outcomes

In `pairs.csv` each pair also has one outcome, the first that applies, so that the outcomes of all pairs add up to 100%: `not_followed` (seen in only one version), `late_propagation`, `divergence`, `boilerplate`, `stopped_being_clones`, `inconsistent_only`, `other` (one copy changed, but only while the two weren't a clone pair), `consistent_only`, `unchanged`. The patterns come first, so that a pair kept in step by hand isn't hidden by one stray separate change or by drifting apart later; then how the history ends, before `inconsistent_only`, because a separate change is usually what ends a clone pair (on 11 repositories, 1,006 of 1,077 pairs that stopped being clones had one). `inconsistent_only` is what is left of the separate changes: almost always a single one (96%), never propagated.

### Reading the report

The report has one section per pattern and one card per pair. Each line on a card is one of the two copies, followed across the commits where its clone class changed:
- A filled dot means the copy's code changed at that commit; a hollow dot means it didn't.
- For late propagation, an amber band runs from the commit where the copies diverged to the one where they caught up, and the copy left behind is dashed.
- For boiler-plating, green bands mark the commits where both copies got the same edit (outside large commits).
- For divergence, amber bands mark the independent changes: one copy changed, and the other never got that edit.
- The text under the title gives NiCad's similarity of the pair at the first and latest commit.

Hover over a dot for the file, lines and commit.

Below the chart is the code of both copies at one commit, starting at the pattern's first commit. Choose another with the buttons (those with a coloured edge are the pattern's) or by clicking the chart:
- **Changes in this commit** shows what each copy gained (+) and lost (−) since the previous version shown.
- **Differences between the copies** lines the two up and marks what differs (≠).

Indentation is ignored in both. A change of layout or comments only isn't marked as a change.

The last section, **Pattern histories**, shows every pair with a pattern as one line over the analysed commits, with the years above:
- Coloured blocks are its periods (orange: late propagation, blue: divergence, aqua: boiler-plating); the grey line is how long the pair was followed, and a short bar marks where its history ended before the last commit. The text below names the periods and the ending.
- Faint vertical lines are large commits.
- Two tables count how patterns change, and the most common sequences. Choose a row, or a button above the list, to show only those pairs.
- Choose a line to open the pair's chart and code; clicking a block opens it at that period's first commit.

If the code of all these pairs would make the page larger than 25 MB, it's left out of this section.

## Experiments

`experiments/` runs the tool on a sample of `repos_combined.json`:

```bash
python3 experiments/sample.py               # the draw order of every repository per size stratum (fixed seed)
.venv/bin/python experiments/run.py --plan  # clone the first ones, count the commits, estimate the time
.venv/bin/python experiments/run.py --jobs 15 --memory 8   # analyse until 309 succeeded; restart it to resume
.venv/bin/python experiments/run.py --target 3   # one per stratum, to try it out
.venv/bin/python experiments/run.py --part 1/2   # only half of them; --part 2/2 on a second machine
.venv/bin/python experiments/rq1.py         # RQ1: tables and figures in experiments/rq1/
.venv/bin/python experiments/paper_tables.py   # the paper's numbers and tables: paper/document/results.tex, tables.tex
```

**The sample.** The population studied is the 1,515 repositories of `repos_combined.json` (2,365, from the GitHub search) with at least 90% Java code (`new_filter.csv`, which also gives each one's Java percentage and size). It is split into three equally large strata (terciles) by number of commits in 2016–2019: 200–648, 650–1,557 and 1,559 or more, 505 repositories each. Each stratum has a random draw order (`order` in `sample.csv`) that keeps the one the experiment began with (terciles of all 2,365), so that its results count: repositories that were in the same stratum then keep that order, and the 41 that were in a neighbouring one are put in at random places. `run.py` analyses each stratum in that order until `--target` repositories (default 307, as Cochran's formula gives for 95% confidence and a 5% margin of error on 1,515 repositories, rounded up to 103 per stratum) have succeeded: the stratum's sample is the shortest prefix of its draw order with 103 successes. A repository that fails is thus replaced by the next one in the draw order, and the run waits for slow ones, so that the sample doesn't depend on which finish first. Replacing failures still favours repositories that the tool can analyse, mostly smaller ones: report how many were tried and failed per stratum (`run.py` prints it at the end, `runs.csv` has every repository). A repository that no longer exists, has no Java code before 2020 or can't be cloned is excluded; it isn't part of the population studied.

**Running.** Several repositories run at once, one process each (`--jobs N`, default 6): the largest needed ones first, so that the last don't run alone; as soon as one ends, the next starts. One repository's commits are analysed one after another, on one core. When a stratum's needed repositories are all running, `--extras` (default 2) more of it run ahead in draw order, so that a late failure finds its replacement running or done; one that finishes beyond the sample is an extra, and one still running when its stratum is complete is stopped. There is no limit on time or commits by default (`--hours`, `--max-commits`). Ctrl-C stops every job; restart `run.py` to resume: finished repositories aren't run again (`--again` does that), and `--retry` gives the failures of an earlier run one more try (only the pattern detection if only it failed, on `pairs/` shrunk to what it reads).

**Memory.** Each repository gets at most `--memory GB` (default 12), without swap, so that a job that needs more is stopped instead of slowing down the machine (systemd, `systemd-run --user`; without it there is no limit, and on a cluster the scheduler's applies). Java gets three quarters of it. A job short of memory keeps what it can: `clone_evo.py` stops before the next commit once it holds three quarters of it (`--stop-at-memory`) and keeps the commits analysed until then. If the job is still killed, or the pattern detection runs out of memory, the repository is analysed again on only its first commits (`--first`): one fewer than it got through, or half as many after the pattern detection, until it fits. Such a repository counts as succeeded, with part of its history.

**`runs.csv`** records what happened to each repository reached, as soon as it ends: its `order`; whether it is in the `sample` (`yes`, `extra`, `excluded`; `yes` already for the repositories a stratum still needs); its status (`done`, `no_clones`, `out_of_memory`, `timeout`, `failed`, `all_commits_skipped`, these with `patterns_` in front if the pattern detection had the problem, or why it was excluded); `analysed_commits` and, if that is not all, why it `stopped` (`memory`: clone_evo stopped itself; `patterns_memory`: rerun on fewer commits after the pattern detection ran out of memory); and `report` if only the report (`patterns.html`) failed, which for hundreds of thousands of pairs can run out of memory alone: the results (`pairs.csv`, `periods.csv`) were written whole before it, so the repository counts as done. `rq1.py` counts the succeeded repositories of the sample. Results and plans record the rule of which files are analysed (rule 2 leaves out test and generated code): `run.py` doesn't start while `results/` holds results of another rule; move those aside to keep them (`mv experiments/data/results experiments/data/results-rule1`, and `runs.csv`), or give `--again`. Plans of another rule are counted again from the same clones. Clones and results are in `experiments/data/`, which isn't in Git (`CLONE_EVO_DATA` puts them elsewhere, with `runs.csv` next to them).

`--patterns-again` runs only the pattern detection again on every repository of `runs.csv`'s sample that succeeded, the slowest first, on the genealogy it has, so on the same commits; for example after a change of a rule in `patterns/`. If it fails, for example out of memory, the earlier results are put back and `runs.csv` says so in `patterns_again`.

**The paper** counts exactly 307 repositories, as Cochran's formula gives: per stratum the shortest prefix of the draw order with 102 (small), 103 (medium) and 102 (large) successes (`COUNTED` in `experiments/paper_tables.py`); the run analysed up to 103 per stratum. The tables don't split by stratum. Each pair's outcome is computed again from its `pairs.csv` columns in `Outcome.rsc`'s order, so results from before that order give the same tables.

`--part K/N` splits the sample over N machines: each takes the repositories at positions K, K + N, ... of every stratum, so its replacements come from its own part; give each its share of `--target`. Each machine writes its own `runs.csv`; combine them afterwards.

## Limitations

- **What is analysed:** only `.java` files of the code itself. Test code is left out: files with "test" in their name (as OmniCCG does) and every file in a folder named as test code, that is with the word `test`, `tests` or `testing` in its name (`src/test`, `org.foo.tests`, `integration-tests`, `androidTest`; not `testng` or `attestation`). So is generated code: every file in a folder with the word `gen` or `generated` (`src-gen`, `xtend-gen`, `gen`, `generated-sources`), which some projects commit and which would otherwise give most of their clone pairs (sarl, elk: 99.9%). Generated files elsewhere, such as protobuf classes in a normal source folder, are not recognised. A commit counts only if it changes a file that is analysed. Only committed history counts. Without `--main-line` it walks every branch (`git log --all`). It works on a fresh clone, so your repository isn't changed.
- **No method names:** OmniCCG's output has none, so boiler-plating can't check the paper's "very similar names", and "same subsystem" is approximated by "same directory".
- **Copies that become identical:** when a late propagation makes the copy left behind identical to the other copy, OmniCCG records no change, so that case can't be detected.
- **Same edit:** judged from tokens, and calibrated on one project (dnsjava, 46 cases, labelled by reading them). A propagation made with different code, or one that copies less than half of an edit, is missed.
- **Several versions per commit:** OmniCCG sometimes records several versions of a lineage for one commit. The patterns use the last one per commit.
- **Old line numbers:** in a version where a copy's code didn't change, OmniCCG keeps the line numbers of its last change, even if the code has moved. Pairs are therefore matched by file and code hash, not lines, and the report uses NiCad's line numbers where they are unambiguous. In a lineage's last version, OmniCCG can also repeat copies whose code has since changed; a commit counts for a pair only if NiCad saw both copies there.
- **Pairs across lineages:** a pair is followed into another lineage only if both copies have exactly the same code at the next commit. If the code changed right where OmniCCG split or ended the class, the pair ends there.
- **Counting pairs:** a class of n copies has up to n(n−1)/2 pairs, and pairs of one class share copies, so they aren't independent.
- **Divergence:** a commit where both copies changed counts as changing together, even if each was edited differently. Only pairs within NiCad's threshold (30% difference) count as clone pairs, so only mild divergence is found. The separate changes of a recent divergence may still be caught up later.
- **Matching copies:** a copy that is renamed or moved and changed at once isn't followed. The report's tracks number the copies in each file by line order, so they can differ from the detection's matching when copies are added to or removed from a file.

## Layout

```
install.sh          setup
run.sh              OmniCCG, then the pattern detection, then the report
clone_evo.py        runs OmniCCG on a fresh clone of the repository; runs NiCad on changed files only; saves its pairs
patterns/           the Rascal project
  src/Patterns.rsc        entry point: runs the detections, prints them, writes the report
  src/Genealogy.rsc       reads lineages.xml (else ccg_data.xml); matches copies; writes patterns.html from report.html
  src/Pairs.rsc           reads pairs/; follows clone pairs, also across lineages
  src/Code.rsc            tokens and edits: what changed, and whether two edits are the same
  src/Commits.rsc         commits.tsv; large commits
  src/LatePropagation.rsc the late propagation rule
  src/Boilerplate.rsc     the boiler-plating rule
  src/Divergence.rsc      the divergence rule
  src/Periods.rsc         the periods of each pair, how patterns change; periods.csv
  src/Outcome.rsc         one outcome per pair; pairs.csv
  test/, test.sh          the tests of the pattern detection (test/Fixtures.rsc: small example histories)
  report.html             the report's template
  pom.xml                 Maven setup for the Rascal project
experiments/        sample.py: the draw order; run.py and schedule.py: running it until the target;
                    rq1.py: RQ1; paper_tables.py: the paper's numbers and tables; calibration/ of the "same edit" test
tests/              tests of clone_evo.py and experiments/
select_repos.py     selects candidate repositories with GitHub's GraphQL API
bruno_script.js     selects candidate repositories with GitHub's REST API (runs inside Bruno)
*.jsonl, repos_combined.json    the selected repositories
new_filter.csv      the population studied: the repositories with at least 90% Java code, with their Java percentage and size
```

To run the Rascal part by hand: `cd patterns && java -jar ../rascal-shell-stable.jar Patterns <results-folder>`.
