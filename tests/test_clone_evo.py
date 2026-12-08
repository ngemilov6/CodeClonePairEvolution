"""Tests of the helpers in clone_evo.py and experiments/run.py.

    .venv/bin/python -m unittest discover -s tests
"""
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))

import clone_evo  # noqa: E402
import run  # noqa: E402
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

    def rows(self):
        return [{"repo": name, "stratum": "s", "role": role, "url": ""}
                for name, role in (("a/one", "selected"), ("a/two", "selected"), ("a/three", "reserve"), ("a/four", "reserve"))]

    def test_a_network_failure_is_not_replaced(self):
        status = {"a/one": "planned", "a/two": "clone_failed", "a/three": "planned", "a/four": "planned"}
        with mock.patch.object(run, "clone", lambda row: {"repo": row["repo"], "stratum": "s", "status": status[row["repo"]]}):
            chosen, replaced, failed = run.choose(self.rows(), None, mock.Mock(map=map))
        self.assertEqual([p["repo"] for p in chosen], ["a/one"])
        self.assertEqual([p["repo"] for p in failed], ["a/two"])
        self.assertEqual(replaced, [])

    def test_an_unavailable_repository_is_replaced_by_the_next_reserve(self):
        status = {"a/one": "planned", "a/two": "unavailable", "a/three": "planned", "a/four": "planned"}
        with mock.patch.object(run, "clone", lambda row: {"repo": row["repo"], "stratum": "s", "status": status[row["repo"]]}):
            chosen, replaced, failed = run.choose(self.rows(), None, mock.Mock(map=map))
        self.assertEqual([p["repo"] for p in chosen], ["a/one", "a/three"])
        self.assertEqual([p["repo"] for p in replaced], ["a/two"])


class Limits(unittest.TestCase):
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
                (out / "run.json").write_text(run.json.dumps({"status": status}))
                self.assertEqual(run.patterns_only("a/b"), again, status)
            (out / "ccg_data.xml").unlink()
            (out / "run.json").write_text(run.json.dumps({"status": "patterns_failed"}))
            self.assertFalse(run.patterns_only("a/b"))

    def test_patterns_again_keep_the_genealogy_and_the_log(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(run, "DATA", Path(d)):
            out = Path(d) / "results" / "a__b"
            (out / "pairs").mkdir(parents=True)
            (out / "pairs" / "c1.tsv").write_text("A.java\t1\t5\t1\tB.java\t1\t5\t2\t90\n")  # of no version: not looked up
            (out / "ccg_data.xml").write_text("<lineages></lineages>")
            (out / "log.txt").write_text("OmniCCG's log\n")
            (out / "run.json").write_text(run.json.dumps({"status": "patterns_failed", "omniccg_seconds": 99}))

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


class EndOfOmniCCG(unittest.TestCase):
    def test_a_failed_metrics_report_keeps_the_genealogy(self):
        def failing(xml_text, *args):
            raise clone_evo.ET.ParseError("out of memory: line 1, column 0")

        with mock.patch.object(clone_evo.omniccg.core, "generate_detailed_report", failing), \
                mock.patch.object(clone_evo.omniccg.core, "build_genealogy_xml", None):
            clone_evo.survive_the_end()
            with mock.patch("builtins.print"):
                report = clone_evo.omniccg.core.generate_detailed_report("<lineages/>", 3, [])
            self.assertEqual(clone_evo.ET.fromstring(report).tag, "metrics")
            self.assertIsNone(clone_evo.omniccg.core.build_genealogy_xml("<lineages/>", report))

    def test_a_working_metrics_report_is_kept(self):
        with mock.patch.object(clone_evo.omniccg.core, "generate_detailed_report", lambda *a: "<metrics>x</metrics>"), \
                mock.patch.object(clone_evo.omniccg.core, "build_genealogy_xml", None):
            clone_evo.survive_the_end()
            self.assertEqual(clone_evo.omniccg.core.generate_detailed_report("<lineages/>", 3, []), "<metrics>x</metrics>")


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
        lineages = []
        for nrs in ([1, 1, 2], [3], [2, 2, 2, 5, 5, 6]):
            lineage = core.Lineage()
            for i, nr in enumerate(nrs):
                lineage.versions.append(core.CloneVersion(clone_classes([[["A.java", 1, 5, "f", i], ["B.java", 1, 5, "f", nr]]])[0],
                                                          f"c{nr}", nr, "Same", "Consistent"))
            lineages.append(lineage)
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            core.WriteLineageFile(None, lineages, str(out / "ccg_data.xml"))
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
