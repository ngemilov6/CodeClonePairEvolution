"""Tests of the helpers in clone_evo.py and experiments/run.py.

    .venv/bin/python -m unittest discover -s tests
"""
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


if __name__ == "__main__":
    unittest.main()
