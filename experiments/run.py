#!/usr/bin/env python3
"""Run the tool on the repositories in sample.csv.

    .venv/bin/python experiments/run.py --plan       only clone and count the first ones, and estimate the time
    .venv/bin/python experiments/run.py              analyse until 309 have succeeded, 103 per stratum
    .venv/bin/python experiments/run.py --jobs 15 --memory 8 --retry
    .venv/bin/python experiments/run.py --target 3   one per stratum, to try it out
    .venv/bin/python experiments/run.py --only owner/name ...
    .venv/bin/python experiments/run.py --part 1/2   half of the sample, for one of two machines

Analyses every main-line commit before 2020 that changes Java code. Results go to
experiments/data/results/<owner>__<name>/; experiments/runs.csv says what happened
to each repository. Finished repositories are not run again (--again does that),
so an interrupted run can simply be restarted; --retry gives the failures of an
earlier run one more try (only the pattern detection, if only it failed).

Each stratum is analysed in its random draw order (sample.csv) until it has its
share of --target successes. Its sample is the shortest prefix of the draw order
with that many successes: a repository that fails is replaced by the next one,
and the run waits for slow ones, so that the sample doesn't depend on which
finish first. A few more (--extras) run ahead, so that a late failure finds its
replacement running or done; those beyond the sample are "extra". A repository
that no longer exists, has no Java code before 2020 or can't be cloned is
excluded. See schedule.py.

A job that runs short of memory keeps what it can: clone_evo.py stops before the
next commit and keeps the commits analysed until then; if the job is still
killed, or the pattern detection runs out of memory, it is run again on its
first commits (one fewer than it got through; half as many after the pattern
detection), until it fits. run.json says how many commits were analysed and why
it stopped.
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
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import clone_evo  # noqa: E402
import schedule  # noqa: E402

UNTIL = "2020-01-01"
DATA = Path(os.environ.get("CLONE_EVO_DATA") or HERE / "data")
RUNS = DATA.parent / "runs.csv"
PATTERN_TIMEOUT = None
STOP_AT = 0.75  # clone_evo.py stops above this share of its job's memory
RUN_FIELDS = ["repo", "stratum", "order", "role", "sample", "status", "analysed_commits", "stopped", "report", "head", "commits",
              "java_files", "first_commit_date", "last_commit_date", "skipped_commits", "omniccg_seconds",
              "patterns_seconds", "detail", "patterns_again", "patterns_seconds_before"]
# Never ask for a password (a deleted repository looks private), and skip large files.
GIT_ENV = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1"}
RUNNING = {}  # repository (or process id) -> its job's process now running
STOPPED = set()  # repositories whose job the run stops itself
LOCK = threading.Lock()


def folder(repo: str) -> str:
    """OmniCCG names its workspace after this folder, so the owner must be in it."""
    return repo.replace("/", "__")


def clone_failure(stderr: str) -> str:
    """Why git clone failed: "unavailable" if the repository is gone (GitHub then
    asks for a login, which is refused here), otherwise "network"."""
    gone = r"repository not found|not found$|could not read username|terminal prompts disabled|authentication failed|access .*blocked"
    return "unavailable" if re.search(gone, stderr, re.IGNORECASE | re.MULTILINE) else "network"


def cloned(target: Path) -> bool:
    """Whether target holds a whole clone, which can be counted again."""
    return (target / ".git").is_dir() and subprocess.run(
        ["git", "-C", str(target), "rev-parse", "--verify", "--quiet", "HEAD"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def clone(row) -> dict:
    """Clone a repository, once, and count what would be analysed. Kept in plan.json;
    a plan of another rule of which files are analysed is counted again, from the same clone."""
    target = DATA / "repos" / folder(row["repo"])
    plan_file = DATA / "plans" / f"{folder(row['repo'])}.json"
    if plan_file.exists():
        plan = json.loads(plan_file.read_text())
        if plan.get("rule") == clone_evo.RULE:
            return plan
    plan = {"repo": row["repo"], "stratum": row["stratum"], "role": row["role"], "status": "planned", "rule": clone_evo.RULE}
    target.parent.mkdir(parents=True, exist_ok=True)
    failure = None
    for wait_seconds in (10, 30, None):  # a dropped connection is tried again, twice
        if cloned(target):
            break
        shutil.rmtree(target, ignore_errors=True)
        done = subprocess.run(["git", "clone", "--quiet", "--single-branch", "--no-tags", "--no-checkout",
                               row["url"] + ".git", str(target)], env=GIT_ENV, stdin=subprocess.DEVNULL,
                              stderr=subprocess.PIPE, text=True, errors="replace")
        failure = clone_failure(done.stderr) if done.returncode != 0 else None
        if failure != "network" or wait_seconds is None:
            break
        time.sleep(wait_seconds)
    if failure:  # not kept in plans/: tried again next time
        return {**plan, "status": "unavailable" if failure == "unavailable" else "clone_failed",
                "detail": " ".join(done.stderr.split())[-200:]}
    plan["head"] = clone_evo.git(target, "rev-parse", "HEAD").strip()
    commits = clone_evo.main_line_commits(target, UNTIL)
    plan["commits"] = len(commits)
    if commits:
        newest = commits[0].split()[0]
        files = clone_evo.git(target, "ls-tree", "-r", "--name-only", newest).splitlines()
        plan["java_files"] = sum(map(clone_evo.analysed, files))
        plan["first_commit_date"], plan["last_commit_date"] = commits[-1].split()[1], commits[0].split()[1]
    else:
        plan["status"] = "no_java_before_2020"
    plan_file.parent.mkdir(parents=True, exist_ok=True)
    plan_file.write_text(json.dumps(plan))
    return plan


def limited(command, seconds, log, repo=None, **options) -> tuple:
    """Run a command, and kill it with all its children after some seconds
    (None: no limit), or when stop_jobs() stops its repository."""
    start = time.monotonic()
    with LOCK:
        if repo in STOPPED:
            return -9, 0
        process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                   start_new_session=True, **options)
        key = repo or process.pid
        RUNNING[key] = process
    try:
        code = process.wait(timeout=seconds)
    except BaseException as e:  # too slow, or we are being stopped ourselves
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        if not isinstance(e, subprocess.TimeoutExpired):
            raise
        code = "timeout"
    finally:
        with LOCK:
            RUNNING.pop(key, None)
    return code, round(time.monotonic() - start)


def stop_jobs(repos=None) -> None:
    """Kill the jobs of these repositories (all, if None), with all their processes,
    and start nothing more for them."""
    with LOCK:
        keys = list(RUNNING) if repos is None else list(repos)
        STOPPED.update(key for key in keys if isinstance(key, str))
        processes = [RUNNING[key] for key in keys if key in RUNNING]
    for process in processes:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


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
    if log and any(words in tail(log) for words in ("java.lang.OutOfMemoryError", 'Java("OutOfMemoryError"')):
        return "out_of_memory"  # in Java's words, or Rascal's when it ran out inside a library function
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


def analyse(plan, hours, memory, max_commits, only_patterns=False, first=None, reason="") -> dict:
    """One repository: OmniCCG (clone_evo.py), then the pattern detection, each a
    process within `memory` GB and `hours`. first: only the first N commits,
    because a run on more ran out of memory (`reason` says where); else at most
    the newest max_commits. Returns status "stopped", and leaves no run.json, if
    the run stopped the job itself."""
    repo, name = plan["repo"], folder(plan["repo"])
    out = DATA / "results" / name
    workspace = Path(clone_evo.omniccg.core.__file__).parent / "cloned_repositories" / name
    if only_patterns:
        before = finished(repo)
        run = {**plan, "omniccg_seconds": before.get("omniccg_seconds")}
        for stale in ("report", "detail"):  # of the earlier pattern detection
            run.pop(stale, None)
    else:
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True)
        run = dict(plan)
    with (out / "log.txt").open("a" if only_patterns else "w") as log:
        if only_patterns:
            status = None
            print(f"\n=== pattern detection again, with {memory or 'unlimited'} GB", file=log, flush=True)
            # Results from before kept every version and every clone pair, too much to read
            clone_evo.last_versions_per_commit(out)
            clone_evo.shrink_pairs(out)
        else:
            command = [sys.executable, "-u", str(ROOT / "clone_evo.py"), str(DATA / "repos" / name), "--out", str(out),
                       "--main-line", "--until", UNTIL, "--rename", "blind"]
            if first:
                command += ["--first", str(first)]
            elif max_commits:
                command += ["--last", str(max_commits)]
            if memory and shutil.which("systemd-run"):  # only a job of its own can watch its own memory
                command += ["--stop-at-memory", f"{memory * STOP_AT:g}"]
            code, run["omniccg_seconds"] = limited(memory_limited(command, memory), hours * 3600 if hours else None,
                                                   log, repo=repo, env=GIT_ENV)
            status = omniccg_status(code, out)
        if status:
            run["status"] = status
        else:
            for old in ("pairs.csv", "periods.csv", "patterns.html", "clone_commits.csv"):  # only what this run writes counts
                (out / old).unlink(missing_ok=True)
            log.flush()
            start = log.tell()
            code, run["patterns_seconds"] = limited(memory_limited(
                ["java", java_heap(memory or 4), "-jar", str(ROOT / "rascal-shell-stable.jar"), "Patterns", str(out)], memory),
                PATTERN_TIMEOUT, log, repo=repo, cwd=ROOT / "patterns")
            log.flush()
            if code == 0 and (out / "pairs.csv").exists() and (out / "patterns.html").exists():
                run["status"] = "done"
            elif results_written(out, start):  # only the report failed: the results stand
                run["status"], run["report"] = "done", "patterns_" + outcome(code, "failed", out / "log.txt")
            else:
                run["status"] = "patterns_" + outcome(code, "failed", out / "log.txt")
    shutil.rmtree(workspace, ignore_errors=True)
    with LOCK:
        stopped_by_run = repo in STOPPED
        STOPPED.discard(repo)
    if stopped_by_run:
        if not only_patterns:  # its partial results are of no use (OmniCCG's of an earlier run are kept)
            shutil.rmtree(out, ignore_errors=True)
        return {**plan, "status": "stopped"}
    run["analysed_commits"] = max(lines(out / "commits.tsv") - 1, 0)
    stopped = (out / "stopped.txt").read_text().split("\t", 1)[0] if (out / "stopped.txt").exists() else ""
    # Again only the pattern detection: the commits are those of before, and so is why they stopped.
    run["stopped"] = stopped or (reason if first else "") or (run.get("stopped") or "" if only_patterns else "")
    run["skipped_commits"] = lines(out / "skipped.txt")
    run["rule"] = clone_evo.RULE
    if run["status"] not in ("done", "no_clones"):
        run["detail"] = " ".join(tail(out / "log.txt").split())[-200:]
    (out / "run.json").write_text(json.dumps(run))
    return run


def results_written(out: Path, start: int) -> bool:
    """Whether the pattern detection wrote its results, pairs.csv and periods.csv,
    whole: it prints "Clone pairs:" (in out/log.txt after position `start`)
    right after writing them, and only then makes the report (patterns.html),
    which for hundreds of thousands of pairs can run out of memory alone."""
    if not ((out / "pairs.csv").exists() and (out / "periods.csv").exists()):
        return False
    with (out / "log.txt").open("rb") as log:
        log.seek(start)
        return b"\nClone pairs: " in b"\n" + log.read()


def classify(run: dict) -> tuple:
    """What a job's run means for its repository: success, failure, excluded,
    stopped (by the run itself), or rerun on the first N commits, with N."""
    status, analysed = run["status"], run.get("analysed_commits") or 0
    if status in ("unavailable", "no_java_before_2020", "clone_failed"):
        return "excluded", None
    if status == "stopped":
        return "stopped", None
    if status in ("done", "no_clones"):
        return ("success", None) if analysed else ("failure", None)
    if status == "out_of_memory" and analysed - 1 >= 1:  # killed inside a commit, maybe after its line was written
        return "rerun", analysed - 1
    if status == "patterns_out_of_memory" and analysed // 2 >= 1:
        return "rerun", analysed // 2
    return "failure", None


def rerun_reason(run: dict) -> str:
    return "patterns_memory" if run["status"].startswith("patterns_") else "memory"


def finished(repo):
    """The repository's run.json, if it has one of this rule of which files are analysed."""
    file = DATA / "results" / folder(repo) / "run.json"
    run = json.loads(file.read_text()) if file.exists() else None
    return run if run and run.get("rule") == clone_evo.RULE else None


def refuse_other_rules(again: bool) -> None:
    """Stop if results/ has results of another rule of which files are analysed:
    a run would analyse those repositories again over them. With `again`, it may."""
    other = [run.parent.name for run in (DATA / "results").glob("*/run.json")
             if json.loads(run.read_text()).get("rule") != clone_evo.RULE]
    if other and not again:
        raise SystemExit(f"{len(other)} results in {DATA / 'results'} are from another rule of which files are "
                         f"analysed (rule {clone_evo.RULE} leaves out test and generated code), such as {other[0]}. "
                         f"Move them aside to keep them (mv {DATA / 'results'} {DATA / 'results-rule1'}; "
                         f"also runs.csv), or use --again to analyse those repositories again over them.")


def failed_before(repo) -> bool:
    run = finished(repo)
    return bool(run) and run["status"] not in ("done", "no_clones")


def part(rows, which: str) -> list:
    """Part K of N of the sample ("K/N"): the rows whose order in their stratum is
    K, K + N, K + 2N, ... Each part gets its share of every stratum, selected and
    reserves alike, so its replacements come from its own reserves."""
    k, n = (int(x) for x in which.split("/"))
    if not 1 <= k <= n:
        raise SystemExit(f"--part {which}: K must be between 1 and N")
    return [r for r in rows if (int(r["order"]) - 1) % n == k - 1]


def members(stratum: list, target: int) -> list:
    """The stratum's sample once known, else what it needs so far (the sample will include it)."""
    known = schedule.sample(stratum, target)
    return known if known is not None else schedule.needed(stratum, target)


def summary(strata: dict, target: int) -> list:
    """Per stratum: the size of its sample, how many of it succeeded and failed,
    how many repositories were excluded, and how many finished beyond the sample."""
    result = []
    for name, stratum in strata.items():
        sample = members(stratum, target)
        inside = {id(x) for x in sample}
        result.append({"stratum": name, "sample": len(sample),
                       "succeeded": sum(x.state == "success" for x in sample),
                       "failed": sum(x.state == "failure" for x in sample),
                       "excluded": sum(x.state == "excluded" for x in stratum),
                       "extras": sum(x.state in ("success", "failure") and id(x) not in inside for x in stratum)})
    return result


def write_runs(strata: dict, target: int, runs: dict) -> None:
    """runs.csv: every repository reached, with whether it is in the sample."""
    rows = []
    for stratum in strata.values():
        inside = {id(x) for x in members(stratum, target)}
        for x in stratum:
            if x.repo in runs:
                sample = ("excluded" if x.state == "excluded" else "yes" if id(x) in inside
                          else "extra" if x.state in ("success", "failure") else "")
                rows.append({**runs[x.repo], "repo": x.repo, "stratum": x.stratum, "order": x.order, "sample": sample})
    RUNS.parent.mkdir(parents=True, exist_ok=True)
    with RUNS.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=RUN_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def candidates(rows, args) -> tuple:
    """The strata in draw order as schedule.Candidates, the target per stratum,
    what earlier runs left (repo -> run), and the reruns and retries they call
    for (repo -> (first commits, reason, pattern detection only))."""
    strata, runs, pending = {}, {}, {}
    for row in sorted(rows, key=lambda r: int(r["order"])):
        strata.setdefault(row["stratum"], []).append(schedule.Candidate(row["repo"], row["stratum"], int(row["order"])))
    target = -(-args.target // len(strata)) if strata else 0
    for x in (x for stratum in strata.values() for x in stratum):
        run = None if args.again else finished(x.repo)
        if run is None:
            continue
        runs[x.repo] = run
        kind, n = classify(run)
        if kind == "rerun":
            pending[x.repo] = (n, rerun_reason(run), False)
        elif kind == "failure" and args.retry:
            pending[x.repo] = (None, "", patterns_only(x.repo))
        elif kind != "stopped":
            x.state = kind
    return strata, target, runs, pending


def plan_needed(strata: dict, target: int, extras: int, by_repo: dict, runs: dict, plans: dict, pool) -> None:
    """Clone and count what the walk needs next (schedule.to_plan), until it needs no more."""
    while todo := schedule.to_plan(strata, target, extras):
        for x, plan in zip(todo, pool.map(lambda x: clone(by_repo[x.repo]), todo)):
            x.planned, plans[x.repo] = True, plan
            if x.state != "new":  # finished before: its result stands
                continue
            if plan["status"] == "planned":
                x.size = plan["commits"] * plan["java_files"]
                runs.setdefault(x.repo, {**plan, "status": "not_run"})
            else:
                x.state, runs[x.repo] = "excluded", plan


def run_experiment(rows, args) -> dict:
    """Analyse the sample in draw order until every stratum has its successes; returns repo -> run."""
    strata, target, runs, pending = candidates(rows, args)
    by_repo, plans, futures, stopping = {r["repo"]: r for r in rows}, {}, {}, set()

    def job(x, first, reason, only):
        try:
            result = analyse(plans[x.repo], args.hours, args.memory, args.max_commits,
                             only_patterns=only, first=first, reason=reason)
        except Exception as e:  # one repository must not stop the others
            result = {**plans[x.repo], "status": "failed", "detail": repr(e)[:200]}
        partial = f", first {first} commits after running out of memory" if first else ""
        print(f"{time.strftime('%H:%M')} {x.repo}: {result['status']}{partial} ({result.get('omniccg_seconds', '?')} s)",
              flush=True)
        return result

    with ThreadPoolExecutor(4) as planner, ThreadPoolExecutor(max(args.jobs, 1)) as pool:
        try:
            while True:
                plan_needed(strata, target, args.extras, by_repo, runs, plans, planner)
                stop = [x.repo for x in schedule.to_stop(strata, target) if x.repo not in stopping]
                if stop:
                    stopping.update(stop)
                    stop_jobs(stop)
                for x in schedule.to_start(strata, target, args.extras, args.jobs - len(futures)):
                    first, reason, only = pending.pop(x.repo, (None, "", False))
                    x.state = "running"
                    futures[pool.submit(job, x, first, reason, only)] = x
                write_runs(strata, target, runs)
                if not futures:
                    break
                done, _ = wait(futures, return_when=FIRST_COMPLETED)
                for future in done:
                    x = futures.pop(future)
                    result = future.result()
                    kind, n = classify(result)
                    x.state = "new" if kind in ("rerun", "stopped") else kind
                    if kind == "rerun":
                        pending[x.repo] = (n, rerun_reason(result), False)
                    if kind != "stopped":
                        runs[x.repo] = result
        except KeyboardInterrupt:
            stop_jobs()
            raise
    write_runs(strata, target, runs)
    print(f"\n{'stratum':8} {'sample':>7} {'succeeded':>10} {'failed':>7} {'excluded':>9} {'extras':>7}")
    for s in summary(strata, target):
        print(f"{s['stratum']:8} {s['sample']:7} {s['succeeded']:10} {s['failed']:7} {s['excluded']:9} {s['extras']:7}")
    return runs


def show_plan(plans, excluded, jobs, max_commits) -> None:
    print(f"{'repository':45} {'stratum':8} {'commits':>8} {'files':>7} {'est. hours':>11}")
    hours = []
    for p in sorted(plans, key=lambda p: -p["commits"] * p["java_files"]):
        # Rough: dnsjava took 0.19 s per commit with about 220 files at the end.
        hours.append(min(p["commits"], max_commits or p["commits"]) * (0.1 + 0.0005 * p["java_files"]) / 3600)
        print(f"{p['repo'][:45]:45} {p['stratum']:8} {p['commits']:8} {p['java_files']:7} {hours[-1]:11.1f}")
    for p in excluded:
        print(f"{p['repo'][:45]:45} {p['stratum']:8} excluded: {p['status']} {p.get('detail', '')}")
    print(f"\n{len(plans)} repositories, {sum(p['commits'] for p in plans)} commits. Rough estimate: {sum(hours):.0f} hours of "
          f"work, at least {max(sum(hours) / jobs, max(hours, default=0)):.1f} hours with {jobs} at a time.")


def plan_only(rows, args) -> int:
    """Clone and count the repositories the run would start with, and estimate the time."""
    strata, target, runs, _ = candidates(rows, args)
    plans = {}
    with ThreadPoolExecutor(4) as planner:
        plan_needed(strata, target, args.extras, {r["repo"]: r for r in rows}, runs, plans, planner)
    reached = [x for stratum in strata.values() for x in stratum if x.repo in plans]
    show_plan([plans[x.repo] for x in reached if x.state == "new"], [plans[x.repo] for x in reached if x.state == "excluded"],
              args.jobs, args.max_commits)
    return 0


def run_only(rows, args) -> int:
    """Only the repositories named, without a target or replacements."""
    with ThreadPoolExecutor(4) as pool:
        plans = list(pool.map(clone, [r for r in rows if r["repo"] in args.only]))
    todo = [p for p in plans if p["status"] == "planned" and (args.again or not finished(p["repo"])
                                                              or args.retry and failed_before(p["repo"]))]
    previous = {}
    if RUNS.exists():
        with RUNS.open(newline="") as f:
            previous = {r["repo"]: r for r in csv.DictReader(f)}
    runs = {**previous, **{p["repo"]: finished(p["repo"]) or p for p in plans}}

    def one(plan):
        try:
            run = analyse(plan, args.hours, args.memory, args.max_commits,
                          only_patterns=args.retry and not args.again and patterns_only(plan["repo"]))
        except Exception as e:
            run = {**plan, "status": "failed", "detail": repr(e)[:200]}
        print(f"{time.strftime('%H:%M')} {run['repo']}: {run['status']} ({run.get('omniccg_seconds', '?')} s)", flush=True)
        return run

    def record(run):
        runs[run["repo"]] = run
        with RUNS.open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=RUN_FIELDS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(runs.values())
    try:
        run_in_parallel(todo, args.jobs, one, record)
    except KeyboardInterrupt:
        stop_jobs()
        raise
    return 0


KEPT = ("run.json", "pairs.csv", "periods.csv", "patterns.html")


def detect_again(run_row: dict, memory, hours) -> dict:
    """The pattern detection again on a repository that succeeded, on the
    genealogy it has (so on the same commits), for example after a change of a
    rule in patterns/. If that fails, the earlier results are put back, so that a
    success stays one: the run then says "patterns_again" and why it failed."""
    repo = run_row["repo"]
    out = DATA / "results" / folder(repo)
    before = finished(repo)
    saved = out / "before-again"
    shutil.rmtree(saved, ignore_errors=True)
    saved.mkdir()
    for name in KEPT:
        if (out / name).exists():
            shutil.copy2(out / name, saved / name)
    try:
        result = analyse({**before, "patterns_seconds_before": before.get("patterns_seconds")}, hours, memory, None,
                         only_patterns=True)
    except Exception as e:
        result = {"status": "failed: " + repr(e)[:200]}
    if result["status"] == "done" and not result.get("report"):
        shutil.rmtree(saved)
        return result
    failed = result["status"] if result["status"] != "done" else result["report"]
    for name in KEPT:
        if (saved / name).exists():
            shutil.copy2(saved / name, out / name)
    (out / "clone_commits.csv").unlink(missing_ok=True)
    shutil.rmtree(saved)
    restored = {**before, "patterns_again": failed}
    (out / "run.json").write_text(json.dumps(restored))
    return restored


def patterns_again(args) -> int:
    """--patterns-again: the pattern detection again on every repository of the
    sample (and the extras) that succeeded, by runs.csv, the slowest first."""
    with RUNS.open(newline="") as f:
        previous = list(csv.DictReader(f))
    todo = [r for r in previous if r["sample"] in ("yes", "extra") and r["status"] in ("done", "no_clones")
            and finished(r["repo"]) and (DATA / "results" / folder(r["repo"]) / "ccg_data.xml").exists()]
    if args.only:
        todo = [r for r in todo if r["repo"] in args.only]
    todo.sort(key=lambda r: -float(r["patterns_seconds"] or 0))
    print(f"Pattern detection again on {len(todo)} repositories, {args.jobs} at a time", flush=True)
    rows = {r["repo"]: r for r in previous}

    def one(row):
        try:
            result = detect_again(row, args.memory, args.hours)
        except Exception as e:  # one repository must not stop the others
            result = {**row, "patterns_again": "failed: " + repr(e)[:200]}
        print(f"{time.strftime('%H:%M')} {row['repo']}: {result.get('patterns_again') or result['status']} "
              f"({result.get('patterns_seconds', '?')} s)", flush=True)
        return result

    def record(result):
        rows[result["repo"]] = {**rows[result["repo"]], **{k: v for k, v in result.items() if k in RUN_FIELDS}}
        with RUNS.open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=RUN_FIELDS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows.values())
    try:
        run_in_parallel(todo, args.jobs, one, record)
    except KeyboardInterrupt:
        stop_jobs()
        raise
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plan", action="store_true", help="only clone and count the first ones, and estimate the time")
    parser.add_argument("--jobs", type=int, default=6, help="repositories at a time (default: 6)")
    parser.add_argument("--hours", type=float, help="time limit per repository (default: none)")
    parser.add_argument("--memory", type=float, default=12, metavar="GB",
                        help="memory limit per repository, without swap (default: 12; 0: none)")
    parser.add_argument("--max-commits", type=int, metavar="N",
                        help="analyse at most the newest N main-line commits before 2020 (default: all)")
    parser.add_argument("--target", type=int, default=307,
                        help="successful repositories to reach, as evenly over the strata as they divide, rounded up (default: 307, so 103 per stratum)")
    parser.add_argument("--extras", type=int, default=2,
                        help="repositories per stratum run ahead of need, in draw order (default: 2)")
    parser.add_argument("--only", nargs="+", metavar="OWNER/NAME", help="only these, without a target or replacements")
    parser.add_argument("--part", metavar="K/N", help="only part K of N of the sample, to split it over N machines")
    parser.add_argument("--again", action="store_true", help="also run finished repositories again")
    parser.add_argument("--retry", action="store_true",
                        help="give the repositories that failed in an earlier run one more try")
    parser.add_argument("--patterns-again", action="store_true",
                        help="only the pattern detection again, on every repository of runs.csv's sample that succeeded "
                             "(with --only: of those, only these); keeps the earlier results if it fails")
    args = parser.parse_args()

    with (HERE / "sample.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    if args.part:
        rows = part(rows, args.part)
    if args.plan:
        return plan_only(rows, args)
    refuse_other_rules(args.again)
    if args.patterns_again:
        return patterns_again(args)
    if args.only:
        return run_only(rows, args)
    run_experiment(rows, args)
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
