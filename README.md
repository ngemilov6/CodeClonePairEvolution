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
- Builds OmniCCG's NiCad 6.2, with four small fixes so that it builds with GCC 15 and runs with OpenTxl 11.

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

By default, every commit is analysed. That takes about 2–3 seconds per commit, so for a first try, limit the commits:

| Option | Analyses |
|---|---|
| `--first N` | the oldest N commits |
| `--last N` | the newest N commits |
| `--fixed-leaps N` | every Nth commit |
| `--from-commit SHA` | the commits after SHA |

`--fixed-leaps` and `--from-commit` choose the commits first, then `--first` or `--last` keeps part of that choice. For example, `--fixed-leaps 10 --last 50` gives the newest 50 of every 10th commit.

### Where the results go

They go to `<repo-dir>/clone-results/`, or to `--out DIR`:

| File | Contents |
|---|---|
| `ccg_data.xml` | OmniCCG's clone genealogy, which the patterns are detected from |
| `ccg_metrics.xml` | OmniCCG's metrics, such as clone density and how many lineages are still alive |
| `pairs/<commit>.tsv` | NiCad's clone pairs at each analysed commit: both copies' file, start and end line and code hash, and their similarity in percent |
| `code.tsv` | the code of the copies, once per file and code hash, for the report |
| `patterns.html` | the report |

Git will list `clone-results/` in the analysed repository as untracked. Add it to that repository's `.gitignore` if you don't want to see it.

### Rerun only the pattern detection

OmniCCG is the slow part, and its result is saved. To detect the patterns again on that result, for example after changing a rule in `patterns/src/`:

```bash
./run.sh <repo-dir> --patterns-only
./run.sh <repo-dir>/clone-results --patterns-only    # or give the results folder itself
./run.sh <repo-dir> --out DIR --patterns-only        # if the full run used --out
```

This takes a few seconds. A full run deletes the previous `ccg_data.xml`, `pairs/` and `code.tsv` first, so `--patterns-only` never works on a result from an earlier run. Results from before `pairs/` was saved can't be used: run OmniCCG again.

## The patterns

OmniCCG groups cloned code into **clone classes**: sets of copies NiCad finds similar. It follows each class across commits as a **lineage**. Each of its copies has a hash of its code, so a copy whose hash changes has changed.

To see which copies changed between two versions, the copies are first matched:
1. Copies in the same file with the same code.
2. Copies with the same code whose file was renamed: the old path is gone, the new one is new, and only one copy fits.
3. The copies left in a file, in line order, if the file has as many left as before.

If a file has a different number of copies left on both sides, they can't be told apart, and the copies after that step are followed as new ones.

### Why pairs

NiCad first finds **clone pairs**, then joins overlapping pairs into classes. If A–B and B–C are clone pairs, A, B and C form one class, even when A and C differ by more than NiCad's threshold. So the patterns are detected per pair: two copies of a lineage, over the commits where both can be followed. OmniCCG keeps only the classes, so `clone_evo.py` saves NiCad's pairs of every commit in `pairs/`. A pair is analysed if NiCad reported it at least once, and at each commit it is known whether NiCad reported it then.

Between two commits, a pair changed **together** (both copies), **separately** (one copy: an inconsistent change, counted only while the two are a clone pair), or not at all.

### Late propagation

One copy of a pair changes without the other, and the copy left behind is changed later. Until then the copies behave differently, which is how clones lead to bugs (Aversano et al., CSMR 2007; Thummalapenta et al., EMSE 2010; Barbour et al., ICSM 2011).

It's detected when, after a separate change, the first change to the copy left behind leaves the other copy with the code it got, and the two are a clone pair again then. They may stop being a clone pair in between. Each case also records whether the copies ended up identical (`converged`), whether they stayed a clone pair throughout (`stayedClone`), and the file left behind.

### Boiler-plating

Candidates for copies the language can't express once, kept in step by hand: Kapser and Godfrey's "boiler-plating due to language in-expressiveness" (WCRE 2006). Such copies are "closely located … in the same file or in the same subsystem", differ a little (for example only in a data type), and "will be expected to evolve very closely".

It's detected when, at every commit, the two copies are a clone pair in the same directory; they changed together at least once and never separately; and they aren't identical at the latest commit.

### Divergence

A pair that stays a clone pair but evolves separately. This adapts independent evolution (Aversano et al., CSMR 2007; Bettenburg et al., WCRE 2009), which doesn't require the copies to stay clones. Other papers use "divergence" for copies that stop being clones (Kim et al., 2005; Barbour et al., 2013); those pairs are counted separately, as "stopped being clones".

It's detected when all of these hold:
- At least two separate changes: `MIN_SEPARATE_CHANGES` in `Divergence.rsc`. The number is our choice: a single one may be a forgotten update. The count for at least one is printed too.
- No late propagation.
- Both copies are still followed at the latest commit, are a clone pair there, and aren't identical.

### Reading the report

The report has one section per pattern and one card per pair. Each line on a card is one of the two copies, followed across the commits where its clone class changed:
- A filled dot means the copy's code changed at that commit; a hollow dot means it didn't.
- For late propagation, an amber band runs from the commit where the copies diverged to the one where they caught up, and the copy left behind is dashed.
- For boiler-plating, green bands mark the commits where both copies changed together.
- For divergence, amber bands mark the commits where one copy changed without the other.
- The text under the title gives NiCad's similarity of the pair at the first and latest commit.

Hover over a dot for the file, lines and commit.

Below the chart is the code of both copies at one commit, starting at the pattern's first commit. Choose another with the buttons (those with a coloured edge are the pattern's) or by clicking the chart:
- **Changes in this commit** shows what each copy gained (+) and lost (−) since the previous version shown.
- **Differences between the copies** lines the two up and marks what differs (≠).

Indentation is ignored in both. Results from before `code.tsv` was saved have no code to show.

## Limitations

- **What OmniCCG analyses:** only `.java` files. It skips files with "test" in their name, and only committed history counts. It walks every branch (`git log --all`), and it works on a fresh clone, so your repository isn't changed.
- **No method names:** OmniCCG's output has none, so boiler-plating can't check the paper's "very similar names", and "same subsystem" is approximated by "same directory".
- **Copies that become identical:** when a late propagation makes the copy left behind identical to the other copy, OmniCCG records no change, so that case can't be detected.
- **Unproven catch-up:** the genealogy has no code, so it can't be checked that the late change was the *same* change.
- **Several versions per commit:** OmniCCG sometimes records several versions of a lineage for one commit. The patterns use the last one per commit.
- **Old line numbers:** in a version where a copy's code didn't change, OmniCCG keeps the line numbers of its last change, even if the code has moved. Pairs are therefore matched by file and code hash, not lines, and the report uses NiCad's line numbers where they are unambiguous. In a lineage's last version, OmniCCG can also repeat copies whose code has since changed; a commit counts for a pair only if NiCad saw both copies there.
- **Pairs within a lineage:** pairs are taken from one lineage. If OmniCCG splits a class into two lineages, a pair across the split ends there.
- **Counting pairs:** a class of n copies has up to n(n−1)/2 pairs, and pairs of one class share copies, so they aren't independent.
- **Divergence:** a commit where both copies changed counts as changing together, even if each was edited differently. Only pairs within NiCad's threshold (30% difference) count as clone pairs, so only mild divergence is found. The separate changes of a recent divergence may still be caught up later.
- **Matching copies:** a copy that is renamed or moved and changed at once isn't followed. The report's tracks number the copies in each file by line order, so they can differ from the detection's matching when copies are added to or removed from a file.

## Layout

```
install.sh          setup
run.sh              OmniCCG, then the pattern detection, then the report
clone_evo.py        runs OmniCCG on a fresh clone of the repository (--first/--last, --out); saves NiCad's pairs
patterns/           the Rascal project
  src/Patterns.rsc        entry point: runs the detections, prints them, writes the report
  src/Genealogy.rsc       reads ccg_data.xml; matches copies; writes patterns.html from report.html
  src/Pairs.rsc           reads pairs/; follows clone pairs
  src/LatePropagation.rsc the late propagation rule
  src/Boilerplate.rsc     the boiler-plating rule
  src/Divergence.rsc      the divergence rule
  report.html             the report's template
  pom.xml                 Maven setup for the Rascal project
select_repos.py     selects candidate repositories with GitHub's GraphQL API
bruno_script.js     selects candidate repositories with GitHub's REST API (runs inside Bruno)
*.jsonl, repos_combined.json    the selected repositories
```

To run the Rascal part by hand: `cd patterns && java -jar ../rascal-shell-stable.jar Patterns <results-folder>`.
