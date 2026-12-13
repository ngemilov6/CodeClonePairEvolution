"""Tests of the helpers in clone_evo.py and experiments/run.py.

    .venv/bin/python -m unittest discover -s tests
"""
import argparse
import csv
import json
import os
import random
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))

import clone_evo  # noqa: E402
import run  # noqa: E402
import sample  # noqa: E402
import schedule  # noqa: E402
from unittest import mock  # noqa: E402

core = clone_evo.omniccg.core
WORKSPACE = "/w/cloned_repositories/r"  # an OmniCCG workspace: its checkout is repo/, its copy dataset/production/


def context(**paths):
    """An OmniCCG context with these paths."""
    ctx = core.Context(settings=core.Settings(), paths=core.Paths(), state=core.State())
    for name, value in paths.items():
        setattr(ctx.paths, name, str(value))
    return ctx


def clone_classes(spec, workspace=WORKSPACE):
    """OmniCCG's clone classes from [[file, start, end, method, code hash], ...] per class, as
    parseCloneClassFile makes them: the file is NiCad's, in OmniCCG's copy of the code."""
    classes = []
    for fragments in spec:
        cc = core.CloneClass()
        for file, start, end, method, code in fragments:
            f = core.CloneFragment(f"{workspace}/dataset/production/{file}", start, end, method)
            f.function_hash = code
            cc.fragments.append(f)
        classes.append(cc)
    return classes


def shape(classes):
    return [[(f.file, f.ls, f.le, f.function_name, f.function_hash) for f in cc.fragments] for cc in classes]


def lineages_shape(lineages):
    return [[(v.nr, v.hash, v.evolution_pattern, v.change_pattern, shape([v.cloneclass])) for v in l.versions]
            for l in lineages]


class Sample(unittest.TestCase):
    """The draw order covers the population studied, in terciles, and keeps the draw the experiment began with."""

    def repos(self):
        by_year = json.loads((ROOT / "repos_combined.json").read_text())
        return [r for repos in by_year.values() for r in repos]

    def test_the_first_draw_is_kept(self):
        chooser = random.Random(sample.SEED)
        rows = sample.draw(self.repos())
        stratum = {r["repo"]: r["stratum"] for r in rows}
        for n, (name, group) in enumerate(sample.strata(self.repos()).items()):  # the strata of all 2,365
            size = 100 // 3 + (n < 100 % 3)
            first = [r["full_name"] for r in chooser.sample(group, 2 * size) if stratum.get(r["full_name"]) == name]
            stayed = {r["full_name"] for r in group}
            order = [r["repo"] for r in sorted(rows, key=lambda r: r["order"]) if r["stratum"] == name]
            self.assertEqual([x for x in order if x in stayed][:len(first)], first)  # first among those that stayed

    def test_repositories_that_stay_in_their_stratum_keep_their_order(self):
        before = sample.old_draw(self.repos())
        rows = sample.draw(self.repos())
        for name in sample.STRATA:
            order = [r["repo"] for r in sorted(rows, key=lambda r: r["order"]) if r["stratum"] == name]
            old = [r["full_name"] for r in before[name]]
            self.assertEqual([x for x in order if x in set(old)], [x for x in old if x in set(order)])

    def test_every_repository_of_the_population_once_in_order(self):
        rows = sample.draw(self.repos())
        self.assertEqual(len(self.repos()), 2365)
        self.assertEqual(len(rows), 1515)
        self.assertEqual({r["repo"].lower() for r in rows}, sample.studied())
        commits = {}
        for stratum in ("small", "medium", "large"):
            mine = [r for r in rows if r["stratum"] == stratum]
            self.assertEqual(len(mine), 505)
            self.assertEqual(sorted(r["order"] for r in mine), list(range(1, 506)))
            self.assertEqual(sum(r["role"] == "selected" for r in mine), 103)
            commits[stratum] = [r["listed_commits_2016_2019"] for r in mine]
        self.assertLessEqual(max(commits["small"]), min(commits["medium"]))
        self.assertLessEqual(max(commits["medium"]), min(commits["large"]))

    def test_the_same_seed_gives_the_same_order(self):
        self.assertEqual(sample.draw(self.repos()), sample.draw(self.repos()))


class AnalysedFiles(unittest.TestCase):
    """Only .java files of the code itself: not test code, not generated code."""

    def test_which_files(self):
        for path, expected in (("src/main/java/a/A.java", True),
                               ("A.JAVA", True),
                               ("src/main/java/a/ATest.java", False),  # "test" in its name, as before
                               ("src/test/java/a/Helper.java", False),
                               ("foundation/eclipselink.core.test/src/a/Model.java", False),
                               ("bundles/org.x.tests/src/A.java", False),
                               ("integration-tests/A.java", False),
                               ("src/testFixtures/java/A.java", False),
                               ("app/src/androidTest/java/A.java", False),
                               ("processor/src/test/fixtures/expected/A.java", False),
                               ("plugins/x.ui/src-gen/a/A.java", False),
                               ("xtend-gen/A.java", False),
                               ("src/gen/A.java", False),
                               ("target/generated-sources/A.java", False),
                               ("src/main/java/org/testng/A.java", True),
                               ("src/main/java/org/testcontainers/A.java", True),
                               ("src/main/java/a/attestation/A.java", True),
                               ("src/main/java/a/codegen/A.java", True),
                               ("src/main/java/a/A.kt", False)):
            self.assertEqual(clone_evo.analysed(path), expected, path)


def git_repo(d):
    """A function running git in a new repository at d, as a user named t."""
    def git(*args, **options):
        return subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                              check=True, capture_output=True, text=True, **options).stdout
    git("init", "-q")
    return git


def commit(git, repo, files: dict, message, when="2019-06-01T12:00:00"):
    for path, text in files.items():
        (Path(repo) / path).parent.mkdir(parents=True, exist_ok=True)
        (Path(repo) / path).write_text(text)
    git("add", "-A")
    git("commit", "-q", "-m", message, env={**os.environ, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when})


class MainLineCommits(unittest.TestCase):
    def test_commits_that_change_only_test_or_generated_code_are_left_out(self):
        with tempfile.TemporaryDirectory() as d:
            git = git_repo(d)
            commit(git, d, {"src/A.java": "class A {}"}, "code")
            commit(git, d, {"src/test/Helper.java": "class H {}"}, "test")
            commit(git, d, {"x/src-gen/G.java": "class G {}"}, "generated")
            commit(git, d, {"src/A.java": "class A { int x; }"}, "code again")
            commit(git, d, {"src/org/testng/T.java": "class T {}"}, "testng")
            subjects = [git("log", "-1", "--format=%s", line.split()[0]).strip()
                        for line in clone_evo.main_line_commits(d, None)]
        self.assertEqual(subjects, ["testng", "code again", "code"])

    def test_a_commit_that_moves_code_out_of_the_analysis_counts(self):
        """It removes analysed code, also when git would pair the two paths as a rename."""
        with tempfile.TemporaryDirectory() as d:
            git = git_repo(d)
            body = "class A {\n" + "".join(f"  int f{i}() {{ return {i}; }}\n" for i in range(20)) + "}\n"
            commit(git, d, {"src/A.java": body, "src/B.java": body.replace("class A", "class B")}, "code")
            (Path(d) / "src" / "test").mkdir()
            git("mv", "src/A.java", "src/test/A.java")
            git("commit", "-q", "-m", "into the tests")
            git("mv", "src/B.java", "src/B.kt")
            git("commit", "-q", "-m", "to Kotlin")
            subjects = [git("log", "-1", "--format=%s", line.split()[0]).strip()
                        for line in clone_evo.main_line_commits(d, None)]
        self.assertEqual(subjects, ["to Kotlin", "into the tests", "code"])


class Tokens(unittest.TestCase):
    def test_comments_and_whitespace_are_left_out(self):
        self.assertEqual(clone_evo.tokens('int a = 1; // x\n/* y */ s = "a // b";'),
                         ["int", "a", "=", "1", ";", "s", "=", '"a // b"', ";"])

    def test_layout_does_not_matter(self):
        self.assertEqual(clone_evo.tokens("x  =\n 1;"), clone_evo.tokens("x = 1;"))

    def test_literals_stay_whole(self):
        self.assertEqual(clone_evo.tokens("c = '\\'' + \"a \\\" b\";"), ["c", "=", "'\\''", "+", '"a \\" b"', ";"])

    def test_numbers_and_operators(self):
        self.assertEqual(clone_evo.tokens("x>=0xFFFFL&&y!=1.5e3"), ["x", ">", "=", "0xFFFFL", "&", "&", "y", "!", "=", "1.5e3"])


class History(unittest.TestCase):
    def test_numbers_count_from_the_oldest_commit(self):
        history = "c3 2020-01-03 newest\nb2 2020-01-02\n\na1 2020-01-01 oldest"
        self.assertEqual(clone_evo.history_numbers(history),
                         {"a1": (1, "2020-01-01"), "b2": (2, "2020-01-02"), "c3": (3, "2020-01-03")})

    def test_changed_files_counts_changed_added_and_removed(self):
        self.assertEqual(clone_evo.changed_files({"a": 1, "b": 2, "d": 5}, {"a": 1, "b": 3, "c": 4}), 3)
        self.assertEqual(clone_evo.changed_files({}, {"a": 1}), 1)


class ChangedFiles(unittest.TestCase):
    def commit(self, functions, folder):
        functions.next_commit()
        functions.record_rest(folder)
        return functions.changed()

    def test_the_first_commit_changes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            folder, functions = Path(d), clone_evo.Functions(Path(d), "none")
            (folder / "A.java").write_text("class A {}")
            (folder / "notes.txt").write_text("not Java")
            self.assertEqual(self.commit(functions, folder), 0)
            (folder / "B.java").write_text("class B {}")
            self.assertEqual(self.commit(functions, folder), 1)

    def test_a_commit_that_failed_halfway_still_knows_every_file(self):
        with tempfile.TemporaryDirectory() as d:
            folder, functions = Path(d), clone_evo.Functions(Path(d), "none")
            for name in ("A", "B", "C"):
                (folder / f"{name}.java").write_text(f"class {name} {{}}")
            self.commit(functions, folder)
            functions.next_commit()
            functions.digest(folder / "A.java")  # NiCad failed after the first file
            functions.record_rest(folder)
            self.assertEqual(len(functions.digests), 3)
            self.assertEqual(self.commit(functions, folder), 0)


class Cloning(unittest.TestCase):
    def test_a_missing_repository_is_unavailable(self):
        self.assertEqual(run.clone_failure("remote: Repository not found.\nfatal: repository 'https://github.com/a/b.git/' not found"), "unavailable")
        self.assertEqual(run.clone_failure("fatal: could not read Username for 'https://github.com': terminal prompts disabled"), "unavailable")

    def test_a_dropped_connection_is_a_network_failure(self):
        self.assertEqual(run.clone_failure("error: RPC failed; curl 56 Connection reset by peer\nfatal: early EOF"), "network")

class RQ1Sample(unittest.TestCase):
    """RQ1 counts the repositories of the sample: not the extras, nor the failures."""

    def test_the_sample_is_the_successes_marked_yes(self):
        import rq1
        with tempfile.TemporaryDirectory() as d:
            runs = Path(d) / "runs.csv"
            runs.write_text("repo,status,sample\na/1,done,yes\na/2,done,extra\na/3,failed,yes\nb/1,done,yes\n")
            self.assertEqual(rq1.in_sample(runs), {"a/1", "b/1"})
            runs.write_text("repo,status\na/1,done\na/2,failed\n")  # from before the sample column: no choice
            self.assertIsNone(rq1.in_sample(runs))
            self.assertIsNone(rq1.in_sample(Path(d) / "none.csv"))

    def test_only_the_sample_is_read(self):
        import rq1
        with tempfile.TemporaryDirectory() as d:
            for repo in ("a/1", "a/2"):
                out = Path(d) / run.folder(repo)
                out.mkdir()
                (out / "run.json").write_text(json.dumps({"repo": repo, "status": "done"}))
                (out / "pairs.csv").write_text("outcome\nunchanged\nboilerplate\n")
            self.assertEqual(set(rq1.read(Path(d), {"a/1"})), {"a/1"})
            self.assertEqual(set(rq1.read(Path(d), None)), {"a/1", "a/2"})


class Classify(unittest.TestCase):
    """What a job's outcome means for its repository."""

    def test_outcomes(self):
        for run_, meaning in (({"status": "done", "analysed_commits": 10}, ("success", None)),
                              ({"status": "no_clones", "analysed_commits": 3}, ("success", None)),
                              ({"status": "no_clones", "analysed_commits": 0}, ("failure", None)),  # stopped before any commit
                              ({"status": "out_of_memory", "analysed_commits": 10}, ("rerun", 9)),
                              ({"status": "out_of_memory", "analysed_commits": 1}, ("failure", None)),
                              ({"status": "patterns_out_of_memory", "analysed_commits": 10}, ("rerun", 5)),
                              ({"status": "patterns_out_of_memory", "analysed_commits": 1}, ("failure", None)),
                              ({"status": "unavailable"}, ("excluded", None)),
                              ({"status": "no_java_before_2020"}, ("excluded", None)),
                              ({"status": "clone_failed"}, ("excluded", None)),
                              ({"status": "stopped"}, ("stopped", None)),
                              ({"status": "failed", "analysed_commits": 4}, ("failure", None)),
                              ({"status": "patterns_failed", "analysed_commits": 4}, ("failure", None))):
            self.assertEqual(run.classify(run_), meaning, run_)


class Experiment(unittest.TestCase):
    """run.py analyses repositories in draw order until each stratum has its successes."""

    def rows(self, strata=("a", "b"), count=4):
        return [{"repo": f"{s}/{o}", "url": "", "stratum": s, "role": "selected" if o <= 2 else "reserve", "order": str(o)}
                for s in strata for o in range(1, count + 1)]

    def args(self, **changes):
        return mock.Mock(**{"target": 4, "extras": 1, "jobs": 2, "hours": None, "memory": 0, "max_commits": None,
                            "retry": False, "again": False, **changes})

    def experiment(self, rows, args, analyse, clone=None):
        """Run it with fake cloning and analysis in a scratch data folder; the rows of runs.csv by repository."""
        def fake_clone(row):
            return {"repo": row["repo"], "stratum": row["stratum"], "role": row["role"], "status": "planned",
                    "commits": 10, "java_files": int(row["order"])}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(run, "DATA", Path(d) / "data"), \
                mock.patch.object(run, "RUNS", Path(d) / "runs.csv"), mock.patch.object(run, "clone", clone or fake_clone), \
                mock.patch.object(run, "analyse", analyse), mock.patch("builtins.print"):
            self.prepare(Path(d) / "data")
            run.run_experiment(rows, args)
            with (Path(d) / "runs.csv").open() as f:
                return {r["repo"]: r for r in run.csv.DictReader(f)}

    def prepare(self, data):  # finished results from before, if a test sets them
        for repo, result in getattr(self, "before", {}).items():
            (data / "results" / run.folder(repo)).mkdir(parents=True)
            (data / "results" / run.folder(repo) / "run.json").write_text(json.dumps(result))

    def test_the_summary_counts_per_stratum(self):
        s = [cand(1, "success"), cand(2, "failure"), cand(3, "excluded"), cand(4, "success"), cand(5, "success")]
        self.assertEqual(run.summary({"s": s}, 2),
                         [{"stratum": "s", "sample": 3, "succeeded": 2, "failed": 1, "excluded": 1, "extras": 1}])

    def test_failures_are_replaced_in_draw_order(self):
        def analyse(plan, *args, **options):
            return {**plan, "status": "failed" if plan["repo"] == "a/2" else "done", "analysed_commits": 10}
        rows = self.experiment(self.rows(), self.args(), analyse)
        self.assertEqual({r for r, row in rows.items() if row["sample"] == "yes"}, {"a/1", "a/2", "a/3", "b/1", "b/2"})
        self.assertTrue(all(row["sample"] == "extra" for r, row in rows.items() if row["sample"] != "yes" and row["status"] == "done"))

    def test_unavailable_and_unclonable_repositories_are_excluded(self):
        def clone(row):
            status = {"a/1": "unavailable", "a/2": "clone_failed"}.get(row["repo"], "planned")
            return {"repo": row["repo"], "stratum": row["stratum"], "role": row["role"], "status": status, "commits": 10, "java_files": 1}
        rows = self.experiment(self.rows(("a",)), self.args(target=1, extras=0),
                               lambda plan, *a, **o: {**plan, "status": "done", "analysed_commits": 10}, clone)
        self.assertEqual({r: row["sample"] for r, row in rows.items() if row["sample"]}, {"a/1": "excluded", "a/2": "excluded", "a/3": "yes"})

    def test_a_pattern_memory_failure_reruns_on_half_the_commits(self):
        calls = []

        def analyse(plan, hours, memory, max_commits, only_patterns=False, first=None, reason=""):
            calls.append((plan["repo"], first, reason))
            if plan["repo"] == "a/1" and first is None:
                return {**plan, "status": "patterns_out_of_memory", "analysed_commits": 10}
            return {**plan, "status": "done", "analysed_commits": first or 10, "stopped": reason}
        rows = self.experiment(self.rows(), self.args(target=2, extras=0), analyse)
        self.assertEqual([c for c in calls if c[0] == "a/1"], [("a/1", None, ""), ("a/1", 5, "patterns_memory")])
        self.assertEqual((rows["a/1"]["sample"], rows["a/1"]["stopped"], rows["a/1"]["analysed_commits"]), ("yes", "patterns_memory", "5"))

    def test_a_restart_runs_nothing_finished_again(self):
        self.before = {"a/1": {"repo": "a/1", "status": "done", "analysed_commits": 10, "rule": clone_evo.RULE},
                       "a/2": {"repo": "a/2", "status": "done", "analysed_commits": 10, "rule": clone_evo.RULE}}
        calls = []

        def analyse(plan, *args, **options):
            calls.append(plan["repo"])
            return {**plan, "status": "done", "analysed_commits": 10}
        self.experiment(self.rows(), self.args(extras=0), analyse)
        self.assertEqual(sorted(calls), ["b/1", "b/2"])

    def test_an_extra_stopped_by_the_run_is_not_a_failure(self):
        import threading
        stop = threading.Event()

        def analyse(plan, *args, **options):
            if plan["repo"] == "a/2":  # an extra, still running when its stratum completes
                stop.wait(5)
                return {**plan, "status": "stopped"}
            time.sleep(0.2)
            return {**plan, "status": "done", "analysed_commits": 10}
        stopped = []

        def stop_jobs(repos=None):
            stopped.extend(repos or [])
            stop.set()
        with mock.patch.object(run, "stop_jobs", stop_jobs):
            rows = self.experiment(self.rows(("a",), 3), self.args(target=1, extras=1), analyse)
        self.assertEqual(stopped, ["a/2"])
        self.assertEqual(rows["a/1"]["sample"], "yes")
        self.assertNotIn(rows["a/2"]["status"], ("failed", "failure"))
        self.assertNotEqual(rows["a/2"]["sample"], "yes")


class Analyse(unittest.TestCase):
    """One job: OmniCCG, then the pattern detection, as processes of their own."""

    def analyse(self, d, first=None, reason="", stop=False):
        commands = []

        def limited(command, seconds, log, repo=None, **options):
            commands.append(command)
            out = Path(d) / "results" / "a__b"
            if "clone_evo.py" in " ".join(map(str, command)):
                (out / "commits.tsv").write_text("nr\tcommit\n" + "".join(f"{i}\tc{i}\n" for i in range(first or 10)))
                (out / "ccg_data.xml").write_text("<lineages></lineages>")
                return (-9, 1) if stop else (0, 1)
            (out / "pairs.csv").write_text("x")
            (out / "patterns.html").write_text("x")
            return 0, 1
        with mock.patch.object(run, "DATA", Path(d)), mock.patch.object(run, "limited", limited):
            if stop:
                run.STOPPED.add("a/b")
            try:
                return run.analyse({"repo": "a/b"}, None, 8, None, first=first, reason=reason), commands
            finally:
                run.STOPPED.discard("a/b")

    def test_a_rerun_on_the_first_commits_says_why(self):
        with tempfile.TemporaryDirectory() as d:
            result, commands = self.analyse(d, first=5, reason="patterns_memory")
            self.assertEqual((result["status"], result["analysed_commits"], result["stopped"]), ("done", 5, "patterns_memory"))
            self.assertIn("--first", commands[0])
            self.assertEqual(commands[0][commands[0].index("--first") + 1], "5")
            self.assertEqual(commands[0][commands[0].index("--stop-at-memory") + 1], "6")  # 75% of 8 GB
            self.assertEqual(json.loads((Path(d) / "results" / "a__b" / "run.json").read_text())["rule"], clone_evo.RULE)

    def test_a_job_stopped_by_the_run_leaves_no_result(self):
        with tempfile.TemporaryDirectory() as d:
            result, _ = self.analyse(d, stop=True)
            self.assertEqual(result["status"], "stopped")
            self.assertFalse((Path(d) / "results" / "a__b").exists())  # not even its partial results

    def patterns(self, d, write_results, before=False):
        """analyse() whose pattern detection runs out of memory, after writing its results or not."""
        out = Path(d) / "results" / "a__b"

        def limited(command, seconds, log, repo=None, **options):
            if "clone_evo.py" in " ".join(map(str, command)):
                if before:  # results of an earlier attempt, which must not count
                    (out / "pairs.csv").write_text("old")
                    (out / "periods.csv").write_text("old")
                (out / "commits.tsv").write_text("nr\tcommit\n1\tc1\n")
                (out / "ccg_data.xml").write_text("<lineages></lineages>")
                return 0, 1
            if write_results:
                (out / "pairs.csv").write_text("pair\n1\n")
                (out / "periods.csv").write_text("pair\n1\n")
                log.write("Clone pairs: 1 in 1 clone lineages\n")
            log.write('Exception in thread "main" java.lang.OutOfMemoryError: Java heap space\n')
            log.flush()
            return 1, 1
        with mock.patch.object(run, "DATA", Path(d)), mock.patch.object(run, "limited", limited):
            return run.analyse({"repo": "a/b"}, None, 8, None)

    def test_only_the_report_failed_the_results_count(self):
        with tempfile.TemporaryDirectory() as d:
            result = self.patterns(d, write_results=True)
        self.assertEqual((result["status"], result["report"]), ("done", "patterns_out_of_memory"))

    def test_results_of_an_earlier_attempt_do_not_count(self):
        with tempfile.TemporaryDirectory() as d:
            result = self.patterns(d, write_results=False, before=True)
            self.assertEqual(result["status"], "patterns_out_of_memory")
            self.assertFalse((Path(d) / "results" / "a__b" / "pairs.csv").exists())

    def test_without_a_job_of_its_own_clone_evo_does_not_watch_memory(self):
        # without systemd the job is in its user's cgroup, whose memory says nothing about the job
        with tempfile.TemporaryDirectory() as d, mock.patch.object(run.shutil, "which", lambda name: None):
            _, commands = self.analyse(d)
        self.assertNotIn("--stop-at-memory", commands[0])


class Limits(unittest.TestCase):
    def test_stop_jobs_kills_registered_process_groups(self):
        import threading
        result = []
        with tempfile.TemporaryFile() as log:
            job = threading.Thread(target=lambda: result.append(run.limited(["sleep", "60"], None, log)))
            job.start()
            for _ in range(100):  # until it has started
                if run.RUNNING:
                    break
                time.sleep(0.05)
            run.stop_jobs()
            job.join(10)
        self.assertFalse(job.is_alive())
        self.assertEqual(result[0][0], -9)

    def test_a_job_runs_inside_a_memory_limit(self):
        with mock.patch.object(run.shutil, "which", lambda name: "/usr/bin/systemd-run"):
            self.assertEqual(run.memory_limited(["java", "-jar", "x.jar"], 8),
                             ["systemd-run", "--user", "--scope", "--quiet", "-p", "MemoryMax=8G", "-p", "MemorySwapMax=0",
                              "java", "-jar", "x.jar"])

    def test_without_systemd_the_job_runs_unlimited(self):
        with mock.patch.object(run.shutil, "which", lambda name: None):
            self.assertEqual(run.memory_limited(["java"], 8), ["java"])

    def test_java_gets_three_quarters_of_the_limit(self):
        self.assertEqual(run.java_heap(8), "-Xmx6g")
        self.assertEqual(run.java_heap(1), "-Xmx768m")

    def test_a_killed_job_ran_out_of_memory(self):
        self.assertEqual(run.outcome(-9, "failed"), "out_of_memory")
        self.assertEqual(run.outcome(137, "failed"), "out_of_memory")
        self.assertEqual(run.outcome("timeout", "failed"), "timeout")
        self.assertEqual(run.outcome(1, "failed"), "failed")

    def test_java_out_of_heap_ran_out_of_memory(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "log.txt"
            log.write_text("rascal\njava.lang.OutOfMemoryError: Java heap space\n")
            self.assertEqual(run.outcome(1, "failed", log), "out_of_memory")
            log.write_text("rascal\nsome other error\n")
            self.assertEqual(run.outcome(1, "failed", log), "failed")

    def test_java_out_of_heap_inside_a_rascal_function_ran_out_of_memory(self):
        """Rascal reports it as its own exception (alkacon/opencms-core on xd1)."""
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "log.txt"
            log.write_text('Exception in thread "main" org.rascalmpl.exceptions.Throw: |std:///String.rsc|:582,0: '
                           'Java("OutOfMemoryError","Java heap space")\n\tat org.rascalmpl.exceptions.Throw.<init>(Throw.java:51)\n')
            self.assertEqual(run.outcome(1, "failed", log), "out_of_memory")


class AfterOmniCCG(unittest.TestCase):
    def results(self, d, commits, skipped, genealogy):
        out = Path(d)
        (out / "commits.tsv").write_text("nr\tcommit\n" + "".join(f"{i}\tc{i}\n" for i in range(commits)))
        if skipped:
            (out / "skipped.txt").write_text("".join(f"c{i}\terror\n" for i in range(skipped)))
        if genealogy:
            (out / "ccg_data.xml").write_text("<lineages></lineages>")
        return out

    def test_a_genealogy_goes_on_to_the_patterns(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(run.omniccg_status(0, self.results(d, 10, 2, True)))

    def test_no_genealogy_means_no_clones(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run.omniccg_status(0, self.results(d, 10, 2, False)), "no_clones")

    def test_every_commit_skipped_is_a_failure(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run.omniccg_status(0, self.results(d, 10, 10, False)), "all_commits_skipped")

    def test_a_failed_omniccg_is_a_failure(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run.omniccg_status(1, self.results(d, 10, 0, False)), "failed")


def cand(order, state, size=0, planned=True, stratum="s"):
    return schedule.Candidate(f"{stratum}/{order}", stratum, order, state, size, planned)


def orders(candidates):
    return [x.order for x in candidates]


class DrawOrder(unittest.TestCase):
    """Per stratum, the sample is the shortest prefix of the draw order with `target` successes."""

    def test_needed_is_the_prefix_whose_successes_and_unfinished_reach_the_target(self):
        s = [cand(1, "success"), cand(2, "failure"), cand(3, "new"), cand(4, "excluded"), cand(5, "new"), cand(6, "new")]
        self.assertEqual(orders(schedule.needed(s, 2)), [1, 2, 3])
        self.assertEqual(orders(schedule.needed(s, 3)), [1, 2, 3, 5])

    def test_the_sample_is_known_when_all_of_it_finished(self):
        s = [cand(1, "success"), cand(2, "failure"), cand(3, "success"), cand(4, "new")]
        self.assertEqual(orders(schedule.sample(s, 2)), [1, 2, 3])
        s[1].state = "running"
        self.assertIsNone(schedule.sample(s, 2))

    def test_a_stratum_with_too_few_repositories_ends_with_what_it_has(self):
        s = [cand(1, "success"), cand(2, "excluded"), cand(3, "failure")]
        self.assertEqual(orders(schedule.sample(s, 5)), [1, 3])
        self.assertTrue(schedule.complete({"s": s}, 5))

    def test_extras_are_the_next_ones_that_did_not_fail(self):
        s = [cand(1, "running"), cand(2, "failure"), cand(3, "excluded"), cand(4, "success"), cand(5, "new"), cand(6, "new")]
        self.assertEqual(orders(schedule.extras(s, 1, 2)), [4, 5])

    def test_needed_ones_start_largest_first_over_all_strata(self):
        strata = {"a": [cand(1, "new", 10, stratum="a"), cand(2, "new", 30, stratum="a"), cand(3, "new", 99, stratum="a")],
                  "b": [cand(1, "new", 20, stratum="b"), cand(2, "new", 5, stratum="b")]}
        self.assertEqual([x.repo for x in schedule.to_start(strata, 2, 1, 3)], ["a/2", "b/1", "a/1"])  # no extra yet
        self.assertEqual([x.repo for x in schedule.to_start(strata, 2, 1, 9)], ["a/2", "b/1", "a/1", "b/2", "a/3"])

    def test_extras_start_in_draw_order_up_to_their_count(self):
        s = [cand(1, "running"), cand(2, "new", 1), cand(3, "new", 99), cand(4, "new")]
        self.assertEqual(orders(schedule.to_start({"s": s}, 1, 2, 5)), [2, 3])
        s[1].state = "running"
        self.assertEqual(orders(schedule.to_start({"s": s}, 1, 2, 5)), [3])

    def test_unplanned_ones_are_planned_before_they_start(self):
        s = [cand(1, "new", planned=False), cand(2, "new", planned=False), cand(3, "new", planned=False)]
        self.assertEqual(orders(schedule.to_plan({"s": s}, 1, 1)), [1, 2])
        self.assertEqual(schedule.to_start({"s": s}, 1, 1, 5), [])

    def test_a_complete_stratum_starts_nothing_and_stops_its_extras(self):
        s = [cand(1, "success"), cand(2, "running"), cand(3, "new")]
        self.assertEqual(schedule.to_start({"s": s}, 1, 2, 5), [])
        self.assertEqual(orders(schedule.to_stop({"s": s}, 1)), [2])

    def test_the_run_is_complete_when_every_stratum_is(self):
        a, b = [cand(1, "success", stratum="a")], [cand(1, "running", stratum="b")]
        self.assertFalse(schedule.complete({"a": a, "b": b}, 1))
        b[0].state = "success"
        self.assertTrue(schedule.complete({"a": a, "b": b}, 1))


class Scheduling(unittest.TestCase):
    """Repositories run `jobs` at a time: a slot that frees up takes the next one
    at once, and each is recorded as it ends, not after those started before it."""

    def test_a_free_slot_starts_the_next_repository_while_a_long_one_runs(self):
        import threading
        third_started = threading.Event()

        def work(plan):
            if plan == "long":
                return "long" if third_started.wait(5) else "long, but the third waited for it"
            if plan == "third":
                third_started.set()
            return plan
        ended = []
        run.run_in_parallel(["long", "short", "third"], 2, work, ended.append)
        self.assertIn("long", ended)

    def test_each_repository_is_recorded_as_it_ends(self):
        import threading
        short_recorded = threading.Event()
        ended = []

        def work(plan):
            if plan == "long":  # submitted first, ends last
                short_recorded.wait(5)
            return plan

        def record(result):
            ended.append(result)
            if result == "short":
                short_recorded.set()
        run.run_in_parallel(["long", "short"], 2, work, record)
        self.assertEqual(ended, ["short", "long"])


class Retry(unittest.TestCase):
    def test_only_failures_are_retried(self):
        for status, retried in (("done", False), ("no_clones", False), ("failed", True),
                                ("patterns_out_of_memory", True), ("timeout", True)):
            with mock.patch.object(run, "finished", lambda repo: {"status": status}):
                self.assertEqual(run.failed_before("a/b"), retried, status)
        with mock.patch.object(run, "finished", lambda repo: None):
            self.assertFalse(run.failed_before("a/b"))


class RetryPatterns(unittest.TestCase):
    def test_only_the_patterns_run_again_if_only_they_failed(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(run, "DATA", Path(d)):
            out = Path(d) / "results" / "a__b"
            out.mkdir(parents=True)
            (out / "ccg_data.xml").write_text("<lineages></lineages>")
            for status, again in (("patterns_out_of_memory", True), ("patterns_failed", True),
                                  ("out_of_memory", False), ("done", False)):
                (out / "run.json").write_text(run.json.dumps({"status": status, "rule": clone_evo.RULE}))
                self.assertEqual(run.patterns_only("a/b"), again, status)
            (out / "ccg_data.xml").unlink()
            (out / "run.json").write_text(run.json.dumps({"status": "patterns_failed", "rule": clone_evo.RULE}))
            self.assertFalse(run.patterns_only("a/b"))

    def test_patterns_again_keep_the_genealogy_and_the_log(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(run, "DATA", Path(d)):
            out = Path(d) / "results" / "a__b"
            (out / "pairs").mkdir(parents=True)
            (out / "pairs" / "c1.tsv").write_text("A.java\t1\t5\t1\tB.java\t1\t5\t2\t90\n")  # of no version: not looked up
            (out / "ccg_data.xml").write_text("<lineages></lineages>")
            (out / "log.txt").write_text("OmniCCG's log\n")
            (out / "run.json").write_text(run.json.dumps({"status": "patterns_failed", "omniccg_seconds": 99, "rule": clone_evo.RULE}))

            def patterns(command, seconds, log, **options):
                (out / "pairs.csv").write_text("x")
                (out / "patterns.html").write_text("x")
                return 0, 5

            with mock.patch.object(run, "limited", patterns):
                result = run.analyse({"repo": "a/b"}, 1, 8, 100, only_patterns=True)
            self.assertEqual(result["status"], "done")
            self.assertEqual(result["omniccg_seconds"], 99)
            self.assertTrue((out / "ccg_data.xml").exists())
            self.assertTrue((out / "log.txt").read_text().startswith("OmniCCG's log"))
            self.assertEqual((out / "pairs" / "c1.tsv").read_text(), "")  # only the pairs looked up are kept


class PatternsAgain(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = Path(self.dir.name)
        self.patches = [mock.patch.object(run, "DATA", d / "data"), mock.patch.object(run, "RUNS", d / "runs.csv"),
                        mock.patch("builtins.print")]
        for p in self.patches:
            p.start()
        self.out = d / "data" / "results" / "a__b"
        (self.out / "pairs").mkdir(parents=True)
        (self.out / "ccg_data.xml").write_text("<lineages></lineages>")
        (self.out / "pairs.csv").write_text("old pairs")
        (self.out / "log.txt").write_text("")
        (self.out / "run.json").write_text(run.json.dumps({"repo": "a/b", "status": "done", "analysed_commits": 7,
                                                          "stopped": "patterns_memory", "patterns_seconds": 40,
                                                          "omniccg_seconds": 99, "rule": clone_evo.RULE}))
        row = {f: "" for f in run.RUN_FIELDS}
        with (d / "runs.csv").open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=run.RUN_FIELDS)
            writer.writeheader()
            writer.writerow({**row, "repo": "a/b", "stratum": "small", "order": "3", "sample": "yes", "status": "done",
                             "patterns_seconds": "40"})
            writer.writerow({**row, "repo": "c/d", "stratum": "small", "order": "4", "sample": "yes", "status": "failed"})

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.dir.cleanup()

    def again(self, patterns):
        (self.out / "commits.tsv").write_text("nr\n" + "".join(f"{i}\n" for i in range(7)))
        with mock.patch.object(run, "limited", patterns):
            run.patterns_again(argparse.Namespace(jobs=1, memory=6, hours=None, only=None))
        with run.RUNS.open(newline="") as f:
            return {r["repo"]: r for r in csv.DictReader(f)}

    def test_new_results_keep_the_commits_and_why_they_stopped(self):
        def patterns(command, seconds, log, **options):
            (self.out / "pairs.csv").write_text("new pairs")
            (self.out / "patterns.html").write_text("x")
            return 0, 5
        rows = self.again(patterns)
        self.assertEqual((self.out / "pairs.csv").read_text(), "new pairs")
        self.assertEqual((rows["a/b"]["status"], rows["a/b"]["stopped"], rows["a/b"]["analysed_commits"]),
                         ("done", "patterns_memory", "7"))
        self.assertEqual((rows["a/b"]["patterns_seconds"], rows["a/b"]["patterns_seconds_before"]), ("5", "40"))
        self.assertEqual((rows["a/b"]["sample"], rows["a/b"]["order"]), ("yes", "3"))
        self.assertEqual(rows["c/d"]["status"], "failed")  # only successes run again
        self.assertFalse((self.out / "before-again").exists())

    def test_a_failure_puts_the_earlier_results_back(self):
        def patterns(command, seconds, log, **options):
            return -9, 5  # killed for its memory
        rows = self.again(patterns)
        self.assertEqual((self.out / "pairs.csv").read_text(), "old pairs")
        self.assertEqual((rows["a/b"]["status"], rows["a/b"]["patterns_again"]), ("done", "patterns_out_of_memory"))
        self.assertEqual(run.json.loads((self.out / "run.json").read_text())["patterns_seconds"], 40)

class PaperTables(unittest.TestCase):
    def test_the_sample_is_the_shortest_prefix_with_the_successes_counted(self):
        import paper_tables
        runs = [{"repo": f"{s}/{i}", "stratum": s, "order": str(i), "sample": "yes" if i < 5 else "extra",
                 "status": "failed" if i == 2 else "done"} for s in paper_tables.STRATA for i in range(1, 8)]
        runs.append({"repo": "small/x", "stratum": "small", "order": "0", "sample": "excluded", "status": "unavailable"})
        with mock.patch.object(paper_tables, "COUNTED", {"small": 2, "medium": 3, "large": 4}):
            prefixes = paper_tables.draw(runs)
        self.assertEqual([r["order"] for r in prefixes["small"]], ["1", "2", "3"])  # the failure is replaced
        self.assertEqual([r["order"] for r in prefixes["large"]], ["1", "2", "3", "4", "5"])  # an extra fills the sample
        with mock.patch.object(paper_tables, "COUNTED", {"small": 9, "medium": 1, "large": 1}), \
                self.assertRaises(SystemExit):
            paper_tables.draw(runs)

    def test_307_repositories(self):
        import paper_tables
        self.assertEqual(sum(paper_tables.COUNTED.values()), 307)

    def test_outcome_in_the_order_of_outcome_rsc(self):
        import paper_tables
        base = {"versions": "3", "late_propagation": "0", "divergence": "0", "boilerplate": "0", "stopped_being_clones": "0",
                "separate_changes": "0", "separate_unseen": "0", "together_changes": "0"}
        self.assertEqual(paper_tables.outcome({**base, "versions": "1", "late_propagation": "1"}), "not_followed")
        self.assertEqual(paper_tables.outcome({**base, "boilerplate": "1", "stopped_being_clones": "1", "separate_changes": "1"}),
                         "boilerplate")
        self.assertEqual(paper_tables.outcome({**base, "stopped_being_clones": "1", "separate_changes": "2"}),
                         "stopped_being_clones")
        self.assertEqual(paper_tables.outcome({**base, "separate_changes": "1", "separate_unseen": "1"}), "inconsistent_only")
        self.assertEqual(paper_tables.outcome({**base, "separate_unseen": "1", "together_changes": "1"}), "other")
        self.assertEqual(paper_tables.outcome({**base, "together_changes": "1"}), "consistent_only")
        self.assertEqual(paper_tables.outcome(base), "unchanged")

def some_lineages():
    """Three lineages, as OmniCCG makes them, with several versions per commit."""
    lineages = []
    for nrs in ([1, 1, 2], [3], [2, 2, 2, 5, 5, 6]):
        lineage = core.Lineage()
        for i, nr in enumerate(nrs):
            lineage.versions.append(core.CloneVersion(clone_classes([[["A.java", 1, 5, "f", i], ["B.java", 1, 5, "f", nr]]])[0],
                                                      f"c{nr}", nr, "Same", "Consistent"))
        lineages.append(lineage)
    return lineages


class EndOfARun(unittest.TestCase):
    """clone_evo.py writes the end of a run itself, piece by piece: OmniCCG builds
    the whole genealogy as one text and parses it again (guava ran out of memory there)."""
    DENSITY = [(1, 12.5, 3.25), (2, 0.1, 1 / 3), (6, 0, 0)]

    def test_the_genealogy_is_omniccgs_file(self):
        with tempfile.TemporaryDirectory() as d:
            clone_evo.write_genealogy(some_lineages(), Path(d) / "ours.xml")
            core.WriteLineageFile(None, some_lineages(), str(Path(d) / "theirs.xml"))
            self.assertEqual((Path(d) / "ours.xml").read_bytes(), (Path(d) / "theirs.xml").read_bytes())

    def test_the_metrics_are_omniccgs(self):
        from omniccg.metrics import generate_detailed_report
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            clone_evo.write_genealogy(some_lineages(), out / "ccg_data.xml")
            clone_evo.write_metrics(out, 6, self.DENSITY)
            self.assertEqual((out / "ccg_metrics.xml").read_text(encoding="utf-8"),
                             generate_detailed_report((out / "ccg_data.xml").read_text(encoding="utf-8"), 6, self.DENSITY))
            self.assertEqual(sorted(p.name for p in out.iterdir()), ["ccg_data.xml", "ccg_metrics.xml"])

    def test_failed_metrics_leave_an_empty_report(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("builtins.print"):
            clone_evo.write_metrics(Path(d), 6, self.DENSITY)  # no ccg_data.xml to read
            self.assertEqual((Path(d) / "ccg_metrics.xml").read_text(), "<metrics></metrics>")

    def test_the_report_takes_at_most_the_memory_the_job_has_left(self):
        """Else the kernel kills it for the job's memory, and systemd ends the whole job with it."""
        with tempfile.TemporaryDirectory() as d, mock.patch("builtins.print") as printed, \
                mock.patch.object(clone_evo, "memory_left", return_value=clone_evo.HEADROOM + 2**20):
            out = Path(d)
            clone_evo.write_genealogy(some_lineages(), out / "ccg_data.xml")
            clone_evo.write_metrics(out, 6, self.DENSITY)
            self.assertEqual((out / "ccg_metrics.xml").read_text(), "<metrics></metrics>")
            self.assertIn("MemoryError", printed.call_args.args[0])

    def genealogy(self, d, lineages):
        history = Path(d) / "githistory.txt"
        history.write_text("c6 2019-01-06\nc5 2019-01-05\n\nc3 2019-01-03\nc2 2019-01-02\nc1 2019-01-01")
        state = core.State(p_lin_data=lineages, p_dens_data=list(self.DENSITY))
        return mock.Mock(state=state, history=str(history))

    def test_finish_writes_what_omniccg_and_the_pattern_detection_need(self):
        from omniccg.metrics import generate_detailed_report
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "out"
            self.assertTrue(clone_evo.finish(out, self.genealogy(d, some_lineages()), None))
            core.WriteLineageFile(None, some_lineages(), str(Path(d) / "theirs.xml"))
            self.assertEqual((out / "ccg_data.xml").read_bytes(), (Path(d) / "theirs.xml").read_bytes())
            self.assertEqual((out / "ccg_metrics.xml").read_text(encoding="utf-8"),  # 5 commits in the history
                             generate_detailed_report((Path(d) / "theirs.xml").read_text(encoding="utf-8"), 5, self.DENSITY))
            self.assertTrue((out / "lineages.xml").exists())

    def test_without_lineages_there_is_no_genealogy(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "out"
            self.assertFalse(clone_evo.finish(out, self.genealogy(d, []), None))
            self.assertFalse((out / "ccg_data.xml").exists())


class MemoryLimit(unittest.TestCase):
    """clone_evo stops before its job's memory limit, so that the commits analysed until then still give a result."""

    def test_the_jobs_anonymous_memory_is_read_from_its_cgroup(self):
        with tempfile.TemporaryDirectory() as d:
            proc, cgroups = Path(d) / "proc", Path(d) / "cgroup"
            (proc / "self").mkdir(parents=True)
            (proc / "self" / "cgroup").write_text("0::/user.slice/run-p1.scope\n")
            (cgroups / "user.slice" / "run-p1.scope").mkdir(parents=True)
            (cgroups / "user.slice" / "run-p1.scope" / "memory.stat").write_text("anon 12345\nfile 999999\n")
            self.assertEqual(clone_evo.memory_in_use(proc, cgroups), 12345)

    def test_without_a_cgroup_its_own_memory(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertGreater(clone_evo.memory_in_use(Path(d), Path(d)), 10 * 2**20)  # this Python holds more than 10 MB

    def test_the_memory_the_job_has_left(self):
        with tempfile.TemporaryDirectory() as d:
            proc, cgroups = Path(d) / "proc", Path(d) / "cgroup"
            (proc / "self").mkdir(parents=True)
            (proc / "self" / "cgroup").write_text("0::/user.slice/run-p1.scope\n")
            job = cgroups / "user.slice" / "run-p1.scope"
            job.mkdir(parents=True)
            (job / "memory.stat").write_text(f"anon {6 * 2**30}\nfile 999999\n")
            (job / "memory.max").write_text(f"{8 * 2**30}\n")
            self.assertEqual(clone_evo.memory_left(proc, cgroups), 2 * 2**30)
            (job / "memory.max").write_text("max\n")
            self.assertIsNone(clone_evo.memory_left(proc, cgroups))  # no limit
            self.assertIsNone(clone_evo.memory_left(Path(d), Path(d)))  # no cgroup

    def test_above_the_limit_the_analysis_stops(self):
        with self.assertRaises(clone_evo.StopAnalysis) as stop:
            clone_evo.check_memory(100, 7, "abc", used=lambda: 101)
        self.assertEqual((stop.exception.nr, stop.exception.commit, stop.exception.used, stop.exception.limit),
                         (7, "abc", 101, 100))
        clone_evo.check_memory(100, 7, "abc", used=lambda: 100)  # not above it: on
        clone_evo.check_memory(None, 7, "abc", used=lambda: 10**12)  # no limit


class RememberedByContent(unittest.TestCase):
    """OmniCCG asks for a copy's method by its file in its copy of the code
    (dataset/production/), and for its code by its file in the checkout it
    copied (repo/): both have the same content."""

    def workspace(self, d):
        checkout, production = Path(d) / "repo", Path(d) / "dataset" / "production"
        for folder in (checkout, production):
            folder.mkdir(parents=True)
        functions = clone_evo.Functions(Path(d), "none")
        functions.place(production, checkout)
        return checkout, production, functions

    def commit(self, functions, checkout, production, content):
        for folder in (checkout, production):
            (folder / "A.java").write_text(content)
        functions.next_commit()
        functions.record_rest(production)

    def test_a_copy_is_computed_once_by_either_path(self):
        with tempfile.TemporaryDirectory() as d:
            checkout, production, functions = self.workspace(d)
            computed = []
            code = clone_evo.Remembered(lambda file, start, end: computed.append(file) or "code", functions)
            self.commit(functions, checkout, production, "class A {}")
            self.assertEqual(code(str(production / "A.java"), 1, 1), "code")
            self.assertEqual(code(str(checkout / "A.java"), 1, 1), "code")
            self.assertEqual(len(computed), 1)

    def test_only_the_files_of_this_commit_and_the_one_before_are_remembered(self):
        with tempfile.TemporaryDirectory() as d:
            checkout, production, functions = self.workspace(d)
            computed = []
            code = clone_evo.Remembered(lambda file, start, end: computed.append(file) or "code", functions)
            for content, times in (("class A {}", 1), ("class A {}", 1), ("class B {}", 2), ("class A {}", 3)):
                self.commit(functions, checkout, production, content)
                code(str(checkout / "A.java"), 1, 1)
                self.assertEqual(len(computed), times, content)

    def test_a_file_that_is_not_a_java_file_of_this_commit_is_computed_every_time(self):
        with tempfile.TemporaryDirectory() as d:
            checkout, production, functions = self.workspace(d)
            computed = []
            code = clone_evo.Remembered(lambda file: computed.append(file) or 1, functions)
            self.commit(functions, checkout, production, "class A {}")
            code(str(checkout / "B.java"))
            code(str(checkout / "B.java"))
            self.assertEqual(len(computed), 2)


class MethodNamesAsOmniCCG(unittest.TestCase):
    """OmniCCG's method name of a copy, with each file parsed once instead of once per copy."""
    JAVA = """package p;
// a comment with a brace {
@Deprecated
public class A {
    /* block { comment } */
    public A() { super(); }

    @Override
    public int f(int x)
        throws Exception {
        if (x > 0) {
            return g(x, new int[] {1});
        }
        return 0; // }
    }

    private static <T> java.util.List<T> h(T t) {
        Runnable r = () -> { t.toString(); };
        return null;
    }
    abstract void declared();
    void k() {
        class Inner {
            void inner() {
                int y = 2;
            }
        }
    }
}
interface I { default void d() { } }
"""

    def test_the_same_method_names_as_omniccg(self):
        rng = random.Random(3)
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "A.java"
            file.write_text(self.JAVA)
            functions = clone_evo.Functions(Path(d), "none")
            functions.place(Path(d), Path(d) / "repo")
            functions.next_commit()
            functions.digest(file)
            names = clone_evo.MethodNames(functions)
            lines = len(self.JAVA.splitlines())
            ranges = [(s, e) for s in range(-1, lines + 3) for e in range(s - 2, lines + 3)]
            for start, end in ranges + [(rng.randint(-5, 80), rng.randint(-5, 80)) for _ in range(300)]:
                self.assertEqual(names(str(file), start, end),
                                 clone_evo.omniccg.get_method_name.get_enclosing_java_method(str(file), start, end), (start, end))


class Spawning(unittest.TestCase):
    """Python code run in a new process before its program (preexec_fn) makes
    Python copy its whole memory to start it: with a large genealogy that costs
    more than NiCad itself."""

    def test_nicad_starts_without_python_code_in_its_process(self):
        with mock.patch.object(clone_evo.subprocess, "run") as started:
            started.return_value.stdout = b"<source/>"
            self.assertEqual(clone_evo.Functions.run(["extract.x", "A.java"], ""), "<source/>")
        self.assertNotIn("preexec_fn", started.call_args.kwargs)

    def test_the_stack_limit_is_raised_once_for_every_program_of_nicad(self):
        with mock.patch.object(clone_evo.resource, "getrlimit", lambda which: (8, 99)), \
                mock.patch.object(clone_evo.resource, "setrlimit") as limit:
            clone_evo.deep_stack()
        limit.assert_called_once_with(clone_evo.resource.RLIMIT_STACK, (99, 99))


def evolving_classes(seed, commits=40):
    """Random clone classes at each commit, changing a little from commit to
    commit, with few files, methods and code hashes so that classes share them."""
    rng = random.Random(seed)

    def fragment():
        start = rng.randint(1, 40)
        return [rng.choice("ABC") + ".java", start, start + rng.randint(1, 9), rng.choice(["f", "g", None]), rng.randint(1, 4)]

    world, history = [], []
    for _ in range(commits):
        for cc in world:
            for f in cc:
                if rng.random() < 0.1:
                    f[4] = rng.randint(1, 4)  # its code changed
                if rng.random() < 0.05:
                    f[1], f[2] = f[1] + 1, f[2] + 1  # it moved
            if rng.random() < 0.1:
                cc.append(fragment())
            if len(cc) > 1 and rng.random() < 0.1:
                cc.pop(rng.randrange(len(cc)))
        if world and rng.random() < 0.2:
            world.pop(rng.randrange(len(world)))
        if rng.random() < 0.4:
            world.insert(rng.randrange(len(world) + 1), [fragment() for _ in range(rng.randint(1, 3))])
        history.append([] if rng.random() < 0.05 else [[list(f) for f in cc] for cc in world])
    return history


class GenealogyAsOmniCCG(unittest.TestCase):
    """The genealogy is OmniCCG's, found without comparing every class with every lineage."""

    def omniccg(self, history):
        ctx, density = context(clone_detector_xml="result.xml"), []
        with mock.patch.object(core, "parseCloneClassFile") as parse, mock.patch("builtins.print"), \
                mock.patch.object(core, "RunDensityAnalysis", lambda ctx, nr, classes: density.append(shape(classes))):
            for nr, spec in enumerate(history, start=1):
                parse.return_value = clone_classes(spec)
                core.RunGenealogyAnalysis(ctx, nr, f"c{nr}")
        return lineages_shape(ctx.state.p_lin_data), density

    def ours(self, history, doubles):
        ctx, density = context(clone_detector_xml="result.xml"), []
        check = clone_evo.check_double_match
        with tempfile.TemporaryDirectory() as d:
            genealogy = clone_evo.Genealogy(Path(d), clone_evo.Functions(Path(d), "none"))
            genealogy.density = lambda ctx, nr, classes, parsed: density.append(shape(classes))
            with mock.patch.object(core, "parseCloneClassFile") as parse, mock.patch("builtins.print"), \
                    mock.patch.object(clone_evo, "check_double_match", lambda *a: doubles.append(check(*a)) or doubles[-1]):
                for nr, spec in enumerate(history, start=1):
                    parse.return_value = clone_classes(spec)
                    genealogy(ctx, nr, f"c{nr}")
        return lineages_shape(ctx.state.p_lin_data), density

    def test_the_same_lineages_as_omniccg(self):
        doubles = []
        for seed in range(60):
            history = evolving_classes(seed)
            self.assertEqual(self.ours(history, doubles), self.omniccg(history), f"seed {seed}")
        # OmniCCG's rare ways were taken: a lineage already continued at the commit matched again
        self.assertIn(1, doubles)
        self.assertIn(2, doubles)

    def test_patterns_as_omniccg(self):
        rng = random.Random(1)
        for _ in range(500):
            before, now = (clone_classes([[["A.java", 1, 2, "f", rng.randint(1, 4)] for _ in range(rng.randint(0, 4))]])[0]
                           for _ in range(2))
            self.assertEqual(clone_evo.pattern(before, now), core.GetPattern(core.CloneVersion(before), core.CloneVersion(now)))

    def test_double_matches_as_omniccg(self):
        rng = random.Random(2)

        def clone_class():
            return clone_classes([[[rng.choice("AB") + ".java", rng.randint(1, 3), 9, "f", rng.randint(1, 3)]
                                   for _ in range(rng.randint(0, 3))]])[0]
        for _ in range(500):
            original, first, second = clone_class(), clone_class(), clone_class()
            self.assertEqual(clone_evo.check_double_match(original, first, second),
                             core.CheckDoubleMatch(original, first, second))


class LastVersionsPerCommit(unittest.TestCase):
    """The pattern detection follows a lineage by its last version per commit
    (perCommit in Genealogy.rsc): lineages.xml has only those, as OmniCCG wrote them."""

    def version(self, nr, code):
        return (f'\t<version nr="{nr}" hash="c{nr}" evolution="Same" change="Same">\n\t\t<class nclones="1">\n'
                f'\t\t\t<source file="{WORKSPACE}/repo/A.java" startline="1" endline="5" hash="{code}"></source>\n'
                '\t\t</class>\n\t</version>\n')

    def lineage(self, *versions):
        return "<lineage>\n" + "".join(self.version(nr, code) for nr, code in versions) + "</lineage>\n"

    def test_only_the_last_version_of_each_commit_is_kept(self):
        genealogy = "<lineages>\n" + self.lineage((1, 10), (2, 20), (2, 21), (2, 22), (3, 30)) + self.lineage((2, 40), (2, 41)) + "</lineages>\n"
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out / "ccg_data.xml").write_text(genealogy)
            clone_evo.last_versions_per_commit(out)
            self.assertEqual((out / "lineages.xml").read_text(),
                             "<lineages>\n" + self.lineage((1, 10), (2, 22), (3, 30)) + self.lineage((2, 41)) + "</lineages>\n")
            self.assertEqual((out / "ccg_data.xml").read_text(), genealogy)  # OmniCCG's own stays as it is

    def test_as_omniccg_writes_its_genealogy(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            core.WriteLineageFile(None, some_lineages(), str(out / "ccg_data.xml"))
            clone_evo.last_versions_per_commit(out)
            kept = [[(v.get("nr"), v.find("class/source").get("hash")) for v in lineage]
                    for lineage in clone_evo.ET.parse(out / "lineages.xml").getroot()]
        self.assertEqual(kept, [[("1", "1"), ("2", "2")], [("3", "0")], [("2", "2"), ("5", "4"), ("6", "5")]])


class DensityAsOmniCCG(unittest.TestCase):
    """OmniCCG's density of clones, without reading every file at every commit."""
    JAVA = "class {0} {{\n  void f() {{\n    int x = 1;\n  }}\n{1}\n  int g(int y) {{ return y; }}\n}}\n"

    def test_the_same_density_as_omniccg(self):
        with tempfile.TemporaryDirectory() as d:
            workspace = Path(d) / "cloned_repositories" / "r"
            checkout, production = workspace / "repo", workspace / "dataset" / "production"
            (workspace / "result.xml").parent.mkdir(parents=True)
            (workspace / "result.xml").write_text("<clones></clones>")
            theirs, ours = (context(clone_detector_xml=workspace / "result.xml", prod_data_dir=production) for _ in range(2))
            functions = clone_evo.Functions(Path(d), "none")
            density = clone_evo.Density(functions)
            parsed = [[["A.java", 2, 4, "f", 1], ["sub/B.java", 2, 4, "f", 1]], [["A.java", 6, 6, "g", 2], ["sub/B.java", 7, 7, "g", 2]]]
            given_back = [[["sub/D.java", 2, 9, "f", 3], ["A.java", 2, 4, "f", 1]]]  # added to the classes by the genealogy
            for nr, extra in enumerate(("", "  void h() {}\n  void i() {}", ""), start=1):
                for folder in (checkout, production):
                    (folder / "sub").mkdir(parents=True, exist_ok=True)
                    (folder / "A.java").write_text(self.JAVA.format("A", ""))
                    (folder / "sub" / "B.java").write_text(self.JAVA.format("B", extra))
                    (folder / "sub" / "D.java").write_text(self.JAVA.format("D", "  void j() {}"))
                    (folder / "C.JAVA").write_text("class C {}\n\n")  # copied by OmniCCG, though not .java
                functions.place(production, checkout)
                functions.next_commit()
                for file in functions.list(production):
                    functions.digest(file)
                with mock.patch.object(core, "parseCloneClassFile", lambda ctx, xml: clone_classes(parsed, str(workspace))), \
                        mock.patch("builtins.print"):
                    core.RunDensityAnalysis(theirs, nr, clone_classes(parsed + given_back, str(workspace)))
                density(ours, nr, clone_classes(parsed + given_back, str(workspace)), clone_classes(parsed, str(workspace)))
            self.assertEqual(ours.state.p_dens_data, theirs.state.p_dens_data)
            self.assertNotEqual(theirs.state.p_dens_data[0], theirs.state.p_dens_data[1])  # the counts changed


class SourceCopyAsOmniCCG(unittest.TestCase):
    """OmniCCG's copy of the code is the same at every commit, though only what git changed is copied again."""

    def git(self, repo, *args):
        return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                              check=True, capture_output=True, text=True).stdout

    def tree(self, folder):
        folder = Path(folder)
        return {str(p.relative_to(folder)): None if p.is_dir() else p.read_bytes() for p in folder.rglob("*")}

    def test_the_same_files_as_omniccg_at_every_commit(self):
        with tempfile.TemporaryDirectory() as d:
            repo, commits = Path(d) / "origin", []
            repo.mkdir()
            self.git(repo, "init", "-q")

            def commit(changes):
                for path, content in changes.items():
                    file = repo / path
                    if content is None:
                        file.unlink()
                        if file.parent != repo and not any(file.parent.iterdir()):
                            file.parent.rmdir()
                        continue
                    file.parent.mkdir(parents=True, exist_ok=True)
                    if content.startswith("->"):
                        file.symlink_to(content[2:])
                    else:
                        file.write_text(content)
                self.git(repo, "add", "-A")
                self.git(repo, "commit", "-q", "--allow-empty", "-m", "c")
                commits.append(self.git(repo, "rev-parse", "HEAD").strip())

            commit({"notes.txt": "no Java yet"})
            commit({"A.java": "class A {}", "src/B.java": "class B {}", "src/BTest.java": "class BTest {}",
                    "src/sub/C.java": "class C {}"})
            commit({"A.java": "class Z {}", "src/B.java": None, "src/D.java": "class D {}", "L.java": "->A.java"})
            commit({"A.java": "class Y {}", "src/sub/C.java": None, "src/sub2/C.java": "class C {}", "E.JAVA": "class E {}",
                    "X.java": "class X {}"})
            commit({"X.java": None, "X.java/Y.java": "class Y {}"})
            commit({"X.java/Y.java": None, "X.java": "class X2 {}"})
            commit({"A.java": None, "L.java": None, "src/D.java": None, "src/sub2/C.java": None, "E.JAVA": None, "X.java": None})
            commit({"A.java": "class A {}"})

            checkout = Path(d) / "repo"
            subprocess.run(["git", "clone", "-q", str(repo), str(checkout)], check=True)
            theirs, ours = (context(repo_dir=checkout, data_dir=Path(d) / w / "dataset", prod_data_dir=Path(d) / w / "dataset" / "production",
                                    res_dir=Path(d) / w / "final_result", clone_detector_dir=Path(d) / w / "aggregated_results")
                            for w in ("theirs", "ours"))
            (Path(ours.paths.prod_data_dir) / "old").mkdir(parents=True)
            (Path(ours.paths.prod_data_dir) / "old" / "Old.java").write_text("left by an earlier run")
            copy = clone_evo.SourceCopy()
            for c in commits:
                self.git(checkout, "checkout", "-q", "-f", c)
                with mock.patch("builtins.print"):
                    self.assertEqual(copy(ours), core.PrepareSourceCode(theirs), c)
                self.assertEqual(self.tree(ours.paths.prod_data_dir), self.tree(theirs.paths.prod_data_dir), c)


class LinksKept(unittest.TestCase):
    """OmniCCG's copy of the clone keeps symbolic links as links, also ones that lead nowhere."""

    def test_a_link_that_leads_nowhere_does_not_stop_the_copy(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(core, "SetupRepo", core.SetupRepo):
            source = Path(d) / "source"
            (source / "src").mkdir(parents=True)
            (source / "src" / "A.java").write_text("class A {}")
            os.symlink("../../../native/B.h", source / "src" / "B.h")  # to another repository, as in Android
            os.symlink("A.java", source / "src" / "C.java")
            ctx = context(repo_dir=Path(d) / "workspace" / "repo")
            ctx.settings.local_path = str(source)
            clone_evo.keep_links()
            core.SetupRepo(ctx)
            copy = Path(d) / "workspace" / "repo" / "src"
            self.assertEqual(os.readlink(copy / "B.h"), "../../../native/B.h")
            self.assertEqual(os.readlink(copy / "C.java"), "A.java")
            self.assertEqual((copy / "A.java").read_text(), "class A {}")


class SourceCopyLeavesOut(unittest.TestCase):
    def test_test_and_generated_code_is_not_copied(self):
        with tempfile.TemporaryDirectory() as d:
            origin, checkout = Path(d) / "origin", Path(d) / "repo"
            origin.mkdir()
            git = git_repo(origin)
            commit(git, origin, {"src/A.java": "class A {}", "src/test/B.java": "class B {}", "x/src-gen/G.java": "class G {}"}, "c")
            subprocess.run(["git", "clone", "-q", str(origin), str(checkout)], check=True)
            ctx = context(repo_dir=checkout, data_dir=Path(d) / "dataset", prod_data_dir=Path(d) / "dataset" / "production",
                          res_dir=Path(d) / "final_result", clone_detector_dir=Path(d) / "aggregated_results")
            with mock.patch("builtins.print"):
                self.assertTrue(clone_evo.SourceCopy()(ctx))
            copied = sorted(str(p.relative_to(ctx.paths.prod_data_dir)) for p in Path(ctx.paths.prod_data_dir).rglob("*.java"))
        self.assertEqual(copied, ["src/A.java"])


class Rule(unittest.TestCase):
    """Results and plans made with another rule of which files are analysed are not used."""

    def test_results_of_another_rule_are_not_reused(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(run, "DATA", Path(d)):
            out = Path(d) / "results" / "a__b"
            out.mkdir(parents=True)
            (out / "run.json").write_text(json.dumps({"repo": "a/b", "status": "done"}))
            self.assertIsNone(run.finished("a/b"))
            (out / "run.json").write_text(json.dumps({"repo": "a/b", "status": "done", "rule": clone_evo.RULE}))
            self.assertEqual(run.finished("a/b")["status"], "done")

    def test_a_run_does_not_start_among_results_of_another_rule(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(run, "DATA", Path(d)):
            (Path(d) / "results" / "a__b").mkdir(parents=True)
            (Path(d) / "results" / "a__b" / "run.json").write_text(json.dumps({"repo": "a/b", "status": "done"}))
            with self.assertRaises(SystemExit):
                run.refuse_other_rules(again=False)
            run.refuse_other_rules(again=True)  # --again analyses them again

    def test_a_plan_of_another_rule_is_made_again_from_the_same_clone(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(run, "DATA", Path(d) / "data"):
            origin = Path(d) / "origin.git"
            origin.mkdir()
            git = git_repo(origin)
            commit(git, origin, {"src/A.java": "class A {}", "src/B.java": "class B {}", "src/test/C.java": "class C {}"}, "c")
            row = {"repo": "a/b", "url": str(Path(d) / "origin"), "stratum": "s", "role": "selected"}
            plan = run.clone(row)
            self.assertEqual((plan["status"], plan["java_files"], plan["rule"]), ("planned", 2, clone_evo.RULE))
            marker = Path(d) / "data" / "repos" / "a__b" / ".git" / "kept"
            marker.write_text("this clone")
            plan_file = Path(d) / "data" / "plans" / "a__b.json"
            plan_file.write_text(json.dumps({**plan, "rule": 1, "java_files": 3}))
            again = run.clone(row)
            self.assertEqual((again["java_files"], again["rule"]), (2, clone_evo.RULE))
            self.assertTrue(marker.exists())  # counted again from the same clone, not cloned again


class PairsKept(unittest.TestCase):
    """The clone pairs of a commit are kept if they have a copy in a version of
    the genealogy that has that commit: the pattern detection looks up no others.
    A version can only move on to a later commit, so that is known at the next commit."""

    def pairs(self, d_hash):
        return [((("A.java", "1"), ("B.java", "2")), "A.java\t1\t5\t1\tB.java\t1\t5\t2\t90"),
                ((("C.java", "3"), ("D.java", d_hash)), f"C.java\t1\t5\t3\tD.java\t1\t5\t{d_hash}\t80"),
                ((("E.java", "5"), ("F.java", "6")), "E.java\t1\t5\t5\tF.java\t1\t5\t6\t70")]

    def test_pairs_of_copies_whose_version_moved_on_are_left_out(self):
        unchanged = [["A.java", 1, 5, "f", 1], ["B.java", 1, 5, "f", 2]]
        changing = [["C.java", 1, 5, "g", 3], ["D.java", 1, 5, "g", 4]]
        changed = [["C.java", 1, 5, "g", 3], ["D.java", 1, 5, "g", 9]]
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d) / "pairs"
            folder.mkdir()
            genealogy = clone_evo.Genealogy(folder, clone_evo.Functions(Path(d), "none"))
            genealogy.density = lambda *args: None
            ctx = context(clone_detector_xml="result.xml")
            with mock.patch.object(core, "parseCloneClassFile") as parse, mock.patch("builtins.print"):
                for nr, (spec, d_hash) in enumerate((([unchanged, changing], "4"), ([unchanged, changing], "4"),
                                                     ([unchanged, changed], "9")), start=1):
                    genealogy.found(f"c{nr}", self.pairs(d_hash))
                    parse.return_value = clone_classes(spec)
                    genealogy(ctx, nr, f"c{nr}")
            self.assertFalse((folder / "c3.tsv").exists())  # not known yet: its versions can still move on
            genealogy.write_pairs()
            lines = {c: (folder / f"{c}.tsv").read_text().splitlines() for c in ("c1", "c2", "c3")}
        a_b, c_d, _ = (line for _, line in self.pairs("4"))
        # c1: both classes were new; c2: the unchanged class's version moved on to c3; c3: the last commit
        self.assertEqual(lines, {"c1": [a_b, c_d], "c2": [c_d], "c3": [a_b, self.pairs("9")[1][1]]})

    def test_older_results_keep_only_the_pairs_of_the_versions_copies(self):
        genealogy = ('<lineages>\n<lineage>\n'
                     f'\t<version nr="1" hash="c1" evolution="None" change="None">\n\t\t<class nclones="2">\n'
                     f'\t\t\t<source file="{WORKSPACE}/repo/A.java" startline="1" endline="5" hash="1"></source>\n'
                     f'\t\t\t<source file="{WORKSPACE}/repo/B.java" startline="1" endline="5" hash="2"></source>\n'
                     '\t\t</class>\n\t</version>\n</lineage>\n</lineages>\n')
        a_b, c_d, e_f = (line for _, line in self.pairs("4"))
        a_e = "A.java\t1\t5\t1\tE.java\t1\t5\t5\t60"
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            (out / "pairs").mkdir()
            (out / "ccg_data.xml").write_text(genealogy)
            (out / "pairs" / "c1.tsv").write_text("\n".join([a_b, c_d, e_f, a_e]) + "\n")
            (out / "pairs" / "c2.tsv").write_text(a_b + "\n")  # no version has commit c2
            clone_evo.shrink_pairs(out)
            self.assertEqual((out / "pairs" / "c1.tsv").read_text().splitlines(), [a_b, a_e])
            self.assertEqual((out / "pairs" / "c2.tsv").read_text(), "")
            clone_evo.shrink_pairs(out)  # again: nothing more goes
            self.assertEqual((out / "pairs" / "c1.tsv").read_text().splitlines(), [a_b, a_e])


if __name__ == "__main__":
    unittest.main()
