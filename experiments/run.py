#!/usr/bin/env python3
"""Run the tool on the repositories in sample.csv.

    .venv/bin/python experiments/run.py --plan      only clone and count, and estimate the time
    .venv/bin/python experiments/run.py             analyse them, 6 at a time
    .venv/bin/python experiments/run.py --first 1   only the first 1 of each stratum
    .venv/bin/python experiments/run.py --only owner/name ...
    .venv/bin/python experiments/run.py --part 1/2  half of the sample, for one of two machines
    .venv/bin/python experiments/run.py --retry     also those that failed before, e.g. with more --memory;
                                                    if only the pattern detection failed, only it is run again

Analyses every main-line commit before 2020 that changes Java code. Results go to
experiments/data/results/<owner>__<name>/; experiments/runs.csv says what happened
to each repository. Finished repositories are not run again (--again does that),
so an interrupted run can simply be restarted.

A selected repository that no longer exists or has no Java code before 2020 is
replaced by the next reserve of its stratum. One that fails or takes too long is
not: that would favour small projects. Nor is one whose clone failed for another
reason, such as a dropped connection: run again to clone it.
"""
import argparse
import csv
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import clone_evo  # noqa: E402

UNTIL = "2020-01-01"
DATA = HERE / "data"
PATTERN_TIMEOUT = 2 * 3600
RUN_FIELDS = ["repo", "stratum", "role", "status", "head", "commits", "java_files", "first_commit_date", "last_commit_date",
              "skipped_commits", "omniccg_seconds", "patterns_seconds", "detail"]
# Never ask for a password (a deleted repository looks private), and skip large files.
GIT_ENV = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1"}


def folder(repo: str) -> str:
    """OmniCCG names its workspace after this folder, so the owner must be in it."""
    return repo.replace("/", "__")


def clone_failure(stderr: str) -> str:
    """Why git clone failed: "unavailable" if the repository is gone (GitHub then
    asks for a login, which is refused here), otherwise "network"."""
    gone = r"repository not found|not found$|could not read username|terminal prompts disabled|authentication failed|access .*blocked"
    return "unavailable" if re.search(gone, stderr, re.IGNORECASE | re.MULTILINE) else "network"


def clone(row) -> dict:
    """Clone a repository, once, and count what would be analysed. Kept in plan.json."""
    target = DATA / "repos" / folder(row["repo"])
    plan_file = DATA / "plans" / f"{folder(row['repo'])}.json"
    if plan_file.exists():
        return json.loads(plan_file.read_text())
    plan = {"repo": row["repo"], "stratum": row["stratum"], "role": row["role"], "status": "planned"}
    target.parent.mkdir(parents=True, exist_ok=True)
    for wait in (10, 30, None):  # a dropped connection is tried again, twice
        shutil.rmtree(target, ignore_errors=True)
        done = subprocess.run(["git", "clone", "--quiet", "--single-branch", "--no-tags", "--no-checkout",
                               row["url"] + ".git", str(target)], env=GIT_ENV, stdin=subprocess.DEVNULL,
                              stderr=subprocess.PIPE, text=True, errors="replace")
        failure = clone_failure(done.stderr) if done.returncode != 0 else None
        if failure != "network" or wait is None:
            break
        time.sleep(wait)
    if failure:  # not kept in plans/: tried again next time
        return {**plan, "status": "unavailable" if failure == "unavailable" else "clone_failed",
                "detail": " ".join(done.stderr.split())[-200:]}
    plan["head"] = clone_evo.git(target, "rev-parse", "HEAD").strip()
    commits = clone_evo.main_line_commits(target, UNTIL)
    plan["commits"] = len(commits)
    if commits:
        newest = commits[0].split()[0]
        files = clone_evo.git(target, "ls-tree", "-r", "--name-only", newest).splitlines()
        plan["java_files"] = sum(f.lower().endswith(".java") and "test" not in f.lower().rsplit("/", 1)[-1] for f in files)
        plan["first_commit_date"], plan["last_commit_date"] = commits[-1].split()[1], commits[0].split()[1]
    else:
        plan["status"] = "no_java_before_2020"
    plan_file.parent.mkdir(parents=True, exist_ok=True)
    plan_file.write_text(json.dumps(plan))
    return plan


def limited(command, seconds, log, **options) -> tuple:
    """Run a command, and kill it with all its children after some seconds."""
    start = time.monotonic()
    process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                               start_new_session=True, **options)
    try:
        code = process.wait(timeout=seconds)
    except BaseException as e:  # too slow, or we are being stopped ourselves
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        if not isinstance(e, subprocess.TimeoutExpired):
            raise
        code = "timeout"
    return code, round(time.monotonic() - start)


def memory_limited(command, gigabytes) -> list:
    """The command inside a memory limit of `gigabytes`, without swap: a job that
    needs more is killed instead of slowing the whole machine down. Uses
    systemd; without it the command runs unlimited (on a cluster, the
    scheduler's own limit applies)."""
    if not gigabytes or not shutil.which("systemd-run"):
        return command
    return ["systemd-run", "--user", "--scope", "--quiet", "-p", f"MemoryMax={gigabytes:g}G", "-p", "MemorySwapMax=0", *command]


def java_heap(gigabytes) -> str:
    """Java's maximum heap: three quarters of the limit, leaving room for the rest of the JVM."""
    megabytes = int(gigabytes * 1024 * 3 / 4)
    return f"-Xmx{megabytes // 1024}g" if megabytes % 1024 == 0 else f"-Xmx{megabytes}m"


def outcome(code, failure, log: Path = None) -> str:
    """A job's status from its exit code: killed by the memory limit, too slow, or
    `failure`. Java that runs out of its heap exits normally with an error, so
    for it the end of its log says."""
    if code in (-9, 137):
        return "out_of_memory"
    if code == "timeout":
        return "timeout"
    if log and "java.lang.OutOfMemoryError" in tail(log):
        return "out_of_memory"
    return failure


def tail(file: Path, size=1_000_000) -> str:
    """The end of a file, which may be too large to read whole."""
    if not file.exists():
        return ""
    with file.open("rb") as f:
        f.seek(max(file.stat().st_size - size, 0))
        return f.read().decode(errors="replace")


def lines(file: Path) -> int:
    return len(file.read_text(errors="replace").splitlines()) if file.exists() else 0


def omniccg_status(code, out: Path):
    """The status after OmniCCG, or None if the pattern detection should follow.
    A run in which NiCad failed at every commit found no clones because nothing
    was analysed (such as without TXL): that is a failure, not "no_clones"."""
    if code != 0:
        return outcome(code, "failed")
    analysed = max(lines(out / "commits.tsv") - 1, 0)
    if analysed and lines(out / "skipped.txt") >= analysed:
        return "all_commits_skipped"
    if not (out / "ccg_data.xml").exists():
        return "no_clones"
    return None


def patterns_only(repo) -> bool:
    """Whether only the pattern detection failed before, so that OmniCCG's saved
    genealogy can be used again instead of analysing the history again."""
    run = finished(repo)
    return bool(run) and run["status"].startswith("patterns_") and (DATA / "results" / folder(repo) / "ccg_data.xml").exists()


def analyse(plan, hours, memory, max_commits, only_patterns=False) -> dict:
    name = folder(plan["repo"])
    out = DATA / "results" / name
    workspace = Path(clone_evo.omniccg.core.__file__).parent / "cloned_repositories" / name
    if only_patterns:
        before = finished(plan["repo"])
        run = {**plan, "omniccg_seconds": before.get("omniccg_seconds")}
    else:
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True)
        run = dict(plan)
    with (out / "log.txt").open("a" if only_patterns else "w") as log:
        if only_patterns:
            code, status = 0, None
            print(f"\n=== pattern detection again, with {memory or 'unlimited'} GB", file=log, flush=True)
            # Results from before kept every version and every clone pair, too much to read
            clone_evo.last_versions_per_commit(out)
            clone_evo.shrink_pairs(out)
        else:
            code, run["omniccg_seconds"] = limited(memory_limited(
                [sys.executable, "-u", str(ROOT / "clone_evo.py"), str(DATA / "repos" / name), "--out", str(out),
                 "--main-line", "--until", UNTIL, "--rename", "blind", "--last", str(max_commits)], memory),
                hours * 3600, log, env=GIT_ENV)
            status = omniccg_status(code, out)
        if status:
            run["status"] = status
        else:
            log.flush()
            code, run["patterns_seconds"] = limited(memory_limited(
                ["java", java_heap(memory or 4), "-jar", str(ROOT / "rascal-shell-stable.jar"), "Patterns", str(out)], memory),
                PATTERN_TIMEOUT, log, cwd=ROOT / "patterns")
            ok = code == 0 and (out / "pairs.csv").exists() and (out / "patterns.html").exists()
            run["status"] = "done" if ok else "patterns_" + outcome(code, "failed", out / "log.txt")
    run["skipped_commits"] = lines(out / "skipped.txt")
    if run["status"] not in ("done", "no_clones"):
        run["detail"] = " ".join(tail(out / "log.txt").split())[-200:]
    shutil.rmtree(workspace, ignore_errors=True)
    (out / "run.json").write_text(json.dumps(run))
    return run


def finished(repo):
    file = DATA / "results" / folder(repo) / "run.json"
    return json.loads(file.read_text()) if file.exists() else None


def failed_before(repo) -> bool:
    run = finished(repo)
    return bool(run) and run["status"] not in ("done", "no_clones")


def choose(rows, first, pool) -> tuple:
    """The plans of the selected repositories, with replacements; of those replaced;
    and of those whose clone failed, which are not replaced."""
    chosen, replaced, failed = [], [], []
    for stratum in dict.fromkeys(r["stratum"] for r in rows):
        candidates = [r for r in rows if r["stratum"] == stratum]
        wanted = sum(r["role"] == "selected" for r in candidates)
        wanted = min(wanted, first) if first else wanted
        while wanted and candidates:
            batch, candidates = candidates[:wanted], candidates[wanted:]
            for plan in pool.map(clone, batch):
                {"planned": chosen, "clone_failed": failed}.get(plan["status"], replaced).append(plan)
                wanted -= plan["status"] in ("planned", "clone_failed")
    return chosen, replaced, failed


def part(rows, which: str) -> list:
    """Part K of N of the sample ("K/N"): the rows whose order in their stratum is
    K, K + N, K + 2N, ... Each part gets its share of every stratum, selected and
    reserves alike, so its replacements come from its own reserves."""
    k, n = (int(x) for x in which.split("/"))
    if not 1 <= k <= n:
        raise SystemExit(f"--part {which}: K must be between 1 and N")
    return [r for r in rows if (int(r["order"]) - 1) % n == k - 1]


def write_runs(runs) -> None:
    with (HERE / "runs.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=RUN_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(runs)


def show_plan(chosen, replaced, failed, jobs, max_commits) -> None:
    print(f"{'repository':45} {'stratum':8} {'commits':>8} {'files':>7} {'est. hours':>11}")
    hours = []
    for p in sorted(chosen, key=lambda p: -p["commits"] * p["java_files"]):
        # Rough: dnsjava took 0.19 s per commit with about 220 files at the end.
        hours.append(min(p["commits"], max_commits) * (0.1 + 0.0005 * p["java_files"]) / 3600)
        print(f"{p['repo'][:45]:45} {p['stratum']:8} {p['commits']:8} {p['java_files']:7} {hours[-1]:11.1f}")
    for p in replaced:
        print(f"{p['repo'][:45]:45} {p['stratum']:8} replaced: {p['status']} {p.get('detail', '')}")
    for p in failed:
        print(f"{p['repo'][:45]:45} {p['stratum']:8} NOT CLONED, run again: {p.get('detail', '')}")
    print(f"\n{len(chosen)} repositories, {sum(p['commits'] for p in chosen)} commits. Rough estimate: {sum(hours):.0f} hours of "
          f"work, at least {max(sum(hours) / jobs, max(hours, default=0)):.1f} hours with {jobs} at a time.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plan", action="store_true", help="only clone and count")
    parser.add_argument("--jobs", type=int, default=6, help="repositories at a time (default: 6)")
    parser.add_argument("--hours", type=float, default=24, help="time limit per repository (default: 24)")
    parser.add_argument("--memory", type=float, default=12, metavar="GB",
                        help="memory limit per repository, without swap (default: 12; 0: none)")
    parser.add_argument("--max-commits", type=int, default=3000, metavar="N",
                        help="analyse at most the newest N main-line commits before 2020 (default: 3000)")
    parser.add_argument("--first", type=int, help="only the first so many of each stratum")
    parser.add_argument("--only", nargs="+", metavar="OWNER/NAME", help="only these, of the sample's selection or reserves")
    parser.add_argument("--part", metavar="K/N", help="only part K of N of the sample, to split it over N machines")
    parser.add_argument("--again", action="store_true", help="also run finished repositories again")
    parser.add_argument("--retry", action="store_true",
                        help="also run again the repositories that failed (not done and not no_clones)")
    args = parser.parse_args()

    with (HERE / "sample.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    if args.part:
        rows = part(rows, args.part)
    with ThreadPoolExecutor(4) as pool:
        if args.only:
            plans = list(pool.map(clone, [r for r in rows if r["repo"] in args.only]))
            chosen = [p for p in plans if p["status"] == "planned"]
            failed = [p for p in plans if p["status"] == "clone_failed"]
            replaced = [p for p in plans if p["status"] not in ("planned", "clone_failed")]
        else:
            chosen, replaced, failed = choose(rows, args.first, pool)
    show_plan(chosen, replaced, failed, args.jobs, args.max_commits)
    if failed:
        print(f"\n{len(failed)} could not be cloned. Run this again to clone them; finished repositories are kept.")
    if args.plan:
        return 0

    runs = {p["repo"]: finished(p["repo"]) or {**p, "status": "not_run"} for p in chosen}
    todo = [p for p in chosen if args.again or not finished(p["repo"]) or args.retry and failed_before(p["repo"])]
    # The longest first, so that the last one doesn't run alone for hours.
    todo.sort(key=lambda p: -p["commits"] * p["java_files"])
    if args.only and (HERE / "runs.csv").exists():  # keep the other repositories' rows
        with (HERE / "runs.csv").open(newline="") as f:
            runs = {**{r["repo"]: r for r in csv.DictReader(f)}, **runs}
    runs.update({p["repo"]: p for p in replaced + failed})
    write_runs(runs.values())

    def one(plan):
        try:
            run = analyse(plan, args.hours, args.memory, args.max_commits,
                          only_patterns=args.retry and not args.again and patterns_only(plan["repo"]))
        except Exception as e:  # one repository must not stop the others
            run = {**plan, "status": "failed", "detail": repr(e)[:200]}
        print(f"{time.strftime('%H:%M')} {run['repo']}: {run['status']} ({run.get('omniccg_seconds', '?')} s)", flush=True)
        return run

    def record(run):
        runs[run["repo"]] = run
        write_runs(runs.values())
    run_in_parallel(todo, args.jobs, one, record)
    return 0


def run_in_parallel(plans, jobs: int, work, done) -> None:
    """work(plan) for every plan, `jobs` at a time: a slot that frees up takes the
    next plan at once. done(result) is called in this thread as each one ends.
    (Executor.map would hand them over in the order they started, so a short
    repository would wait for the longest ones started before it.)"""
    with ThreadPoolExecutor(jobs) as pool:
        for future in as_completed([pool.submit(work, plan) for plan in plans]):
            done(future.result())


if __name__ == "__main__":
    sys.exit(main())
