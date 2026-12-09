#!/usr/bin/env python3
"""Run OmniCCG, with its bundled NiCad 6.2, on the commits of a local Git repository.

    ./run.sh <repo-dir> [--out DIR] [--fixed-leaps N | --from-commit SHA | --main-line [--until DATE]]
             [--first N | --last N] [--rename blind|none]

Writes ccg_data.xml and ccg_metrics.xml to <repo-dir>/clone-results/, or to --out DIR,
NiCad's clone pairs of every analysed commit that the pattern detection can
look up to pairs/<commit>.tsv there, the code of the copies to code.tsv, the
analysed commits to commits.tsv, and the commits NiCad failed on, if any, to
skipped.txt.
Your repository is never changed: OmniCCG works on a fresh clone of it.
"""
import argparse
import hashlib
import json
import os
import re
import resource
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

import omniccg.core
import omniccg.get_method_name
from omniccg.core import execute_omniccg


# Which files are analysed (analysed()): the version is kept with results, so
# that results of another rule are never mixed with these. Rule 1, before:
# .java files without "test" in their name.
RULE = 2
WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")  # the words of a name: src-gen, androidTest
TEST_WORDS, GENERATED_WORDS = {"test", "tests", "testing"}, {"gen", "generated"}


def excluded_folder(name: str) -> bool:
    """A folder of test code (src/test, foo.tests, integration-tests, androidTest)
    or of generated code (src-gen, xtend-gen, gen, generated-sources): it has one
    of their words. Not org/testng, testcontainers or attestation."""
    return bool({w.lower() for w in WORD.findall(name)} & (TEST_WORDS | GENERATED_WORDS))


def analysed(path: str) -> bool:
    """Whether a file, by its path in the repository, is analysed: a .java file
    without "test" in its name (as OmniCCG chooses) in no folder of test or
    generated code."""
    *folders, name = path.split("/")
    return name.lower().endswith(".java") and "test" not in name.lower() and not any(map(excluded_folder, folders))

# Java tokens. Comments are matched so that they can be left out; a "//" inside
# a string stays part of the string, because the string is matched first.
TOKEN = re.compile(r"""
      "(?:\\.|[^"\\\n])*"?                       # string literal
    | '(?:\\.|[^'\\\n])*'?                       # character literal
    | /\*.*?(?:\*/|\Z)                            # block comment
    | //[^\n]*                                     # line comment
    | (?:[^\W\d]|\$)[\w$]*                          # identifier or keyword
    | 0[xX][0-9a-fA-F_]+[lL]?                       # hexadecimal number
    | \d[\d_]*(?:\.\d*)?(?:[eE][+-]?\d+)?[lLfFdD]?   # decimal number
    | \S                                           # anything else
""", re.S | re.X)


def tokens(code: str) -> list:
    """The Java tokens of code, without comments and whitespace.

    Two versions of a copy with the same tokens differ only in layout or
    comments: the pattern detection doesn't count that as a change.
    """
    return [t for t in TOKEN.findall(code) if not t.startswith(("//", "/*"))]


def history_numbers(history: str) -> dict:
    """Commit -> (number, date), from OmniCCG's history file (newest first).

    OmniCCG numbers the commits from the oldest, starting at 1, in the order of
    this file: the number of a version in ccg_data.xml.
    """
    lines = [line.split() for line in history.splitlines() if line.strip()]
    return {fields[0]: (nr, fields[1] if len(fields) > 1 else "")
            for nr, fields in enumerate(reversed(lines), start=1)}


def changed_files(before: dict, after: dict) -> int:
    """How many files changed, were added or were removed: file -> content digest."""
    return sum(before.get(file) != digest for file, digest in after.items()) + len(before.keys() - after.keys())


def clean_clone(repo: Path) -> Path:
    """A fresh clone of repo's committed history inside OmniCCG's workspace.

    Given the user's folder, OmniCCG would copy untracked files too and run
    `checkout -f` in the copy. The clone keeps the repository's name, which
    OmniCCG uses for its workspace.
    """
    dest = Path(omniccg.core.__file__).parent / "cloned_repositories" / repo.name / "source" / repo.name
    shutil.rmtree(dest, ignore_errors=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "clone", "--quiet", str(repo), str(dest)], check=True)
    return dest


def limit_history(first, last) -> None:
    """Keep only the oldest `first` or newest `last` commits OmniCCG selected.

    OmniCCG writes its commit list to a history file (newest first), then reads
    it back. Trimming the file in between keeps OmniCCG's own selection.
    """
    if not first and not last:
        return
    original = omniccg.core.PrepareGitHistory

    def limited(ctx):
        original(ctx)
        hist = Path(ctx.paths.hist_file)
        lines = [line for line in hist.read_text().splitlines() if line.strip()]
        hist.write_text("\n".join(lines[-first:] if first else lines[:last]))

    omniccg.core.PrepareGitHistory = limited


def main_line(until) -> None:
    """Analyse only the main line of the checked-out branch, not all branches.

    OmniCCG lists the commits of every branch by date, so neighbours in its list
    can come from different branches and switching between them looks like code
    changing. Here: the first-parent history, only the commits that change a Java
    file OmniCCG analyses, and only those before the date `until` (if given).
    """
    def prepare(ctx):
        lines = main_line_commits(ctx.paths.repo_dir, until)
        Path(ctx.paths.hist_file).write_text("\n".join(lines))
        print(f"{len(lines)} main-line commits change Java code")

    omniccg.core.PrepareGitHistory = prepare


def main_line_commits(where, until) -> list:
    """The commits main_line analyses, newest first: "<short hash> <date>" each:
    the first-parent commits that change a file that is analysed (analysed())."""
    rev = "HEAD"
    if until:
        # The newest main-line commit before the date. From there back, the
        # history is complete even if some commits carry odd dates.
        rev = git(where, "rev-list", "--first-parent", "-1", f"--before={until}T00:00:00Z", "HEAD").strip()
        if not rev:
            return []
    # Each commit as \x01<hash> <date>, then the files it changes; all ended by NUL.
    # A moved file under both its paths: moving a file out of the analysis changes it.
    commits, current, changes_code = [], None, False
    log = git(where, "log", "--first-parent", "-m", "--format=%x01%h %cs", "--name-only", "--no-renames", "-z", rev)
    for field in log.split("\0"):
        if field.startswith("\x01"):
            if changes_code:
                commits.append(current)
            current, changes_code = field[1:], False
        elif field.strip("\n") and analysed(field.lstrip("\n")):
            changes_code = True
    if changes_code:
        commits.append(current)
    return commits


def git(where, *args) -> str:
    return subprocess.run(["git", "-C", str(where), *args], check=True, text=True, errors="replace",
                          stdout=subprocess.PIPE).stdout


class Functions:
    """The functions of Java files as NiCad extracts them, processed once per content.

    NiCad starts one process per Java file at every commit, and then renames all
    functions again, although a commit changes only a few files. This runs the
    same NiCad programs, but only on files whose content is new.
    """
    PLACEHOLDER = "@@FILE@@"

    def __init__(self, nicad: Path, rename: str):
        self.nicad, self.rename = nicad, rename
        self.known, self.previous = {}, {}  # content digest -> NiCad's XML
        self.digests = {}  # file -> digest of its content at this commit
        self.previous_digests = {}  # the same, at the commit before
        self.commits = 0  # how many commits were started
        self.files = []  # every file of OmniCCG's copy of the code at this commit
        self.copy = self.checkout = None  # OmniCCG's copy of the code and the checkout it copies, ending in "/"

    def place(self, copy: Path, checkout: Path) -> None:
        self.copy, self.checkout = str(copy) + os.sep, str(checkout) + os.sep

    def digest_of(self, file):
        """The digest of a Java file of this commit, or None. OmniCCG names a file
        by its path in its copy of the code (dataset/production/) or in the
        checkout it copied it from (repo/): the same content."""
        path = str(file)
        digest = self.digests.get(path)
        if digest is None and self.checkout and path.startswith(self.checkout):
            digest = self.digests.get(self.copy + path[len(self.checkout):])
        return digest

    def list(self, production: Path) -> list:
        """Note every file of OmniCCG's copy of the code at this commit, and
        return the Java files NiCad analyses, as java_files does."""
        self.files = [file for file in sorted(production.rglob("*")) if file.is_file()]
        return [file for file in self.files if file.suffix == ".java"]

    def next_commit(self) -> None:
        """Forget the files seen in neither this commit nor the one before."""
        self.previous, self.known = self.known, {}
        self.previous_digests = dict(self.digests)
        self.digests.clear()  # the same dictionary: remember_by_content holds it
        self.commits += 1

    def changed(self) -> int:
        """How many files this commit changed since the one before; 0 for the first
        commit, which has no commit before it to compare with."""
        return changed_files(self.previous_digests, self.digests) if self.commits > 1 else 0

    def digest(self, file: Path) -> bytes:
        digest = self.digests[str(file)] = hashlib.sha256(file.read_bytes()).digest()
        return digest

    def record_rest(self, production: Path) -> None:
        """Record the digests of the files not processed yet, so that a commit that
        failed halfway still has all of them to compare the next commit with."""
        for file in java_files(production):
            if str(file) not in self.digests:
                try:
                    self.digest(file)
                except OSError:
                    pass

    def of(self, file: Path) -> str:
        digest = self.digest(file)
        xml = self.known.get(digest, self.previous.get(digest))
        if xml is None:
            xml = self.extract(file)
        self.known[digest] = xml
        return xml.replace(self.PLACEHOLDER, escape(str(file), {'"': "&quot;"}))

    def extract(self, file: Path) -> str:
        # NiCad ignores a file it cannot parse: there is no output then.
        xml = self.run([self.nicad / "txl/java-extract-functions.x", file, "-", self.PLACEHOLDER], "")
        if not xml.strip():
            return ""
        if self.rename != "none":
            renamer = self.nicad / f"txl/java-rename-{self.rename}-functions.x"
            xml = self.run([self.nicad / "tools/streamprocess.x", f"'{renamer}' stdin"], xml)
        return xml

    @staticmethod
    def run(command, text: str) -> str:
        """Run a NiCad program on text. Its stack limit is set by deep_stack."""
        try:
            return subprocess.run([str(c) for c in command], input=text.encode("utf-8", "surrogateescape"),
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  timeout=120).stdout.decode("utf-8", "surrogateescape")
        except subprocess.TimeoutExpired:
            print(f"Skipped (NiCad took over 120 s): {command}")
            return ""


def deep_stack() -> None:
    """Give NiCad's programs all the stack they may have, as NiCad's own scripts
    do (ulimit -s hard), by setting it once here for every process started.
    Setting it in each new process (preexec_fn) makes Python copy its own memory
    to start the process, which with a large genealogy (gigabytes, by the end of
    a long history) costs more than the program itself."""
    hard = resource.getrlimit(resource.RLIMIT_STACK)[1]
    resource.setrlimit(resource.RLIMIT_STACK, (hard, hard))


def job_cgroup(proc, cgroups) -> Path:
    """The folder of this process's cgroup (a job of run.py has one of its own)."""
    group = re.search(r"^0::(.*)$", (proc / "self" / "cgroup").read_text(), re.M).group(1).strip()
    return cgroups / group.lstrip("/")


def anonymous_memory(cgroup: Path) -> int:
    return int(re.search(r"^anon (\d+)$", (cgroup / "memory.stat").read_text(), re.M).group(1))


def memory_in_use(proc=Path("/proc"), cgroups=Path("/sys/fs/cgroup")) -> int:
    """Bytes of memory this job holds that can't be given back: the anonymous
    memory of its cgroup (this process and NiCad's), not the files the kernel
    caches for it. Without a cgroup, the most this process has held."""
    try:
        return anonymous_memory(job_cgroup(proc, cgroups))
    except (OSError, AttributeError, ValueError):
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024


def memory_left(proc=Path("/proc"), cgroups=Path("/sys/fs/cgroup")):
    """Bytes this job may still take before its memory limit (memory.max of its
    cgroup less its anonymous memory), or None if it has no limit."""
    try:
        cgroup = job_cgroup(proc, cgroups)
        limit = (cgroup / "memory.max").read_text().strip()
        return None if limit == "max" else int(limit) - anonymous_memory(cgroup)
    except (OSError, AttributeError, ValueError):
        return None


class StopAnalysis(Exception):
    """The analysis stops before `commit`: the memory in use (`used`) is above
    `limit`. nr: the number of the last analysed commit."""

    def __init__(self, nr: int, commit: str, used: int, limit: int):
        super().__init__(f"{used} bytes in use, above {limit}, before commit {commit}")
        self.nr, self.commit, self.used, self.limit = nr, commit, used, limit


def check_memory(limit, nr: int, commit: str, used=None) -> None:
    """Stop the analysis (StopAnalysis) before `commit` if the memory in use is above `limit` bytes."""
    if limit is not None and (in_use := (used or memory_in_use)()) > limit:
        raise StopAnalysis(nr, commit, in_use, limit)


class Remembered:
    """A function of a Java file's content (and of other arguments, such as
    lines), computed once per content, like Functions: what is remembered are
    the files of this commit and of the one before. A file that isn't a Java
    file of this commit is computed every time."""

    def __init__(self, compute, functions: Functions):
        self.compute, self.functions = compute, functions
        self.commit, self.now, self.before = 0, {}, {}  # digest -> {arguments: result}

    def __call__(self, file, *arguments):
        digest = self.functions.digest_of(file)
        if digest is None:
            return self.compute(file, *arguments)
        if self.commit != self.functions.commits:
            self.before = self.now if self.commit == self.functions.commits - 1 else {}
            self.now, self.commit = {}, self.functions.commits
        results = self.now.get(digest)
        if results is None:
            results = self.now[digest] = self.before.get(digest, {})
        if arguments not in results:
            results[arguments] = self.compute(file, *arguments)
        return results[arguments]


def java_files(production: Path) -> list:
    """The Java files NiCad analyses, in order: .java (like NiCad: not .JAVA)."""
    return [file for file in sorted(production.rglob("*")) if file.suffix == ".java" and file.is_file()]


def detect_clones(out: Path, rename: str, stop_at: int = None) -> "Genealogy":
    """Run NiCad's clone detection itself, instead of OmniCCG's call of nicad6,
    and OmniCCG's genealogy analysis as Genealogy. Returns the latter: its
    write_pairs must be called when OmniCCG is done. stop_at: bytes of memory
    in use above which the analysis stops before the next commit (StopAnalysis).

    The same NiCad programs and parameters as nicad6's default.cfg (functions,
    threshold 0.30, at least 6 lines, clustered), but with identifiers renamed
    first if `rename` says so, and with the functions of unchanged files reused.

    It also saves what OmniCCG doesn't keep. NiCad's clone classes join
    overlapping pairs: in a class A, B, C, the copies A and C need not be clones.
    pairs/<commit>.tsv says which are, for the copies of the clone class
    versions that ccg_data.xml gives that commit (see Genealogy.found). Each
    line is one pair: file, start line, end line and code hash of both copies,
    then NiCad's similarity in percent. Paths are relative to the repository,
    like the copies in ccg_data.xml. The hash is OmniCCG's own, of the original
    code (not renamed), so a pair can be matched to the copies in ccg_data.xml
    even where OmniCCG kept old line numbers. Python randomises hash() per
    process, so it can only be computed here, during OmniCCG's run.
    """
    shutil.rmtree(out / "pairs", ignore_errors=True)
    (out / "pairs").mkdir(parents=True)
    # code.tsv: each copy's code once per file and hash. One line per copy: file,
    # hash, its tokens as a JSON list (see tokens), then the code as a JSON
    # string ("</" escaped, so the report can embed it in a <script> element).
    # commits.tsv: per analysed commit, its number and date as in ccg_data.xml,
    # and how many of the analysed Java files it has and changed (0 for the first
    # analysed commit: there is nothing before it to compare with).
    code_file, skipped_file, commits_file = out / "code.tsv", out / "skipped.txt", out / "commits.tsv"
    code_file.unlink(missing_ok=True)
    skipped_file.unlink(missing_ok=True)
    commits_file.write_text("nr\tcommit\tdate\tjava_files\tchanged_java_files\n")
    numbers = {}
    analysed = [0]  # the number of the last analysed commit
    stored = set()
    nicad = Path(omniccg.core.__file__).parent / "tools" / "NiCad"
    functions = Functions(nicad, rename)
    genealogy = Genealogy(out / "pairs", functions)
    deep_stack()

    def tool(name, *args) -> str:
        result = subprocess.run([str(nicad / "tools" / name), *args], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, encoding="utf-8", errors="surrogateescape")
        if result.returncode != 0:
            raise RuntimeError(f"{name}: {result.stderr.strip()[-300:]}")
        return result.stdout

    def detect(ctx, commit) -> None:
        classes = Path(ctx.paths.clone_detector_xml)
        classes.parent.mkdir(parents=True, exist_ok=True)
        production = Path(ctx.paths.prod_data_dir)
        work = production.parent
        if not numbers:
            numbers.update(history_numbers(Path(ctx.paths.hist_file).read_text(errors="replace")))
        check_memory(stop_at, analysed[0], commit)  # the commit before is done, genealogy and all
        functions.place(production, Path(ctx.paths.repo_dir))
        functions.next_commit()
        try:
            extracted = work / "functions.xml"
            with extracted.open("w", encoding="utf-8", errors="surrogateescape") as f:
                for file in functions.list(production):
                    f.write(functions.of(file))
            found = work / "pairs.xml"
            xml = tool("clonepairs.x", str(extracted), "0.30", "6", "2500")
            found.write_text(xml, encoding="utf-8", errors="surrogateescape")
            clustered = tool("cloneclasses.x", str(found))
            pairs = pair_lines(ET.fromstring(clean(xml)), production)
            ET.fromstring(clean(clustered))
        except (RuntimeError, ET.ParseError, OSError) as e:
            # One bad commit must not end the run: it counts as not analysed.
            print(f"Skipped commit {commit}: {e}")
            functions.record_rest(production)
            with skipped_file.open("a") as f:
                f.write(f"{commit}\t{' '.join(str(e).split())}\n")
            classes.write_text("<clones></clones>")
            return
        finally:
            nr, day = numbers.get(commit, (0, ""))
            analysed[0] = nr
            with commits_file.open("a") as f:
                f.write(f"{nr}\t{commit}\t{day}\t{len(functions.digests)}\t"
                        f"{functions.changed()}\n")
        classes.write_text(clean(clustered), encoding="utf-8")
        genealogy.found(commit, pairs)

    def clean(xml: str) -> str:
        return xml.encode("utf-8", "replace").decode("utf-8")

    def pair_lines(root, production) -> list:
        """NiCad's clone pairs as (copies, line of pairs/<commit>.tsv), a copy being (file, code hash)."""
        pairs, paths, prefix = [], {}, str(production) + os.sep
        texts, new_code = {}, []  # the lines of each file read, and the lines code.tsv gets at this commit
        try:
            for clone in root.iter("clone"):
                fields, copies = [], []
                for s in clone.findall("source"):
                    file, start, end = s.get("file"), int(s.get("startline")), int(s.get("endline"))
                    path = paths.get(file)
                    if path is None:  # relative to the copy of the code; relpath is slow for every copy of every pair
                        path = paths[file] = file[len(prefix):] if file.startswith(prefix) else os.path.relpath(file, production)
                    code_hash = str(hash(omniccg.core.GetCloneFragment(file, start, end)))
                    fields += [path, str(start), str(end), code_hash]
                    copies.append((path, code_hash))
                    if (path, code_hash) not in stored:
                        stored.add((path, code_hash))
                        new_code.append(code_line(path, code_hash, file, start, end, texts))
                pairs.append((tuple(copies), "\t".join(fields + [clone.get("similarity")])))
        finally:
            if new_code:
                with code_file.open("a", encoding="utf-8") as f:
                    f.writelines(new_code)
        return pairs

    def code_line(path, code_hash, file, start, end, texts: dict) -> str:
        """A copy's line of code.tsv. texts: the lines of the files read at this commit."""
        lines = texts.get(file)
        if lines is None:
            lines = texts[file] = Path(file).read_text(encoding="utf-8", errors="replace").splitlines()
        text = "\n".join(lines[start - 1:end])
        return f"{path}\t{code_hash}\t{json.dumps(tokens(text))}\t{json.dumps(text).replace('</', '<' + chr(92) + '/')}\n"

    omniccg.core.RunCloneDetection = detect
    omniccg.core.RunGenealogyAnalysis = genealogy
    remember_by_content(functions)
    return genealogy


def remember_by_content(functions: Functions) -> None:
    """Compute the method name and the code of a copy once per content of its file.

    OmniCCG parses the whole file for each copy, twice per commit.
    """
    omniccg.core.get_enclosing_java_method = Remembered(MethodNames(functions), functions)
    omniccg.core.GetCloneFragment = Remembered(omniccg.core.GetCloneFragment, functions)


class MethodNames:
    """OmniCCG's get_enclosing_java_method, with the same result, parsing a file
    once per content instead of once per copy in it: OmniCCG strips the comments
    of the whole file, character by character, for every copy. The parse
    (methods_by_line) and the choice for a copy (enclosing_method) are OmniCCG's
    code, split in two."""

    def __init__(self, functions: Functions):
        self.parsed = Remembered(methods_by_line, functions)

    def __call__(self, file_path, startline, endline):
        return enclosing_method(*self.parsed(file_path), startline, endline)


def methods_by_line(file_path) -> tuple:
    """The first half of OmniCCG's get_enclosing_java_method: the file's lines
    without comments, and the method each line is in."""
    names = omniccg.get_method_name
    with vars(names).get("open", open)(file_path, "r", encoding="utf-8") as f:  # accept_any_encoding's, if set
        raw = f.read()

    src = names._strip_comments(raw)
    lines = src.splitlines()

    brace_depth = 0
    current_method = None
    method_stack = []
    line_to_method = {}
    sig_buf = []
    awaiting_body_for = None

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if awaiting_body_for is None and current_method is None:
            if (
                "(" in stripped
                or stripped.startswith("@")
                or re.search(
                    r"\b(public|protected|private|static|final|abstract|synchronized|native|strictfp)\b",
                    stripped,
                )
            ):
                sig_buf.append(stripped)
                joined = " ".join(sig_buf)
                if ")" in joined:
                    name = names._is_method_signature(joined)
                    if name:
                        awaiting_body_for = name
                    if joined.rstrip().endswith(";"):
                        sig_buf = []
                        awaiting_body_for = None
            else:
                sig_buf = []

        opens = names.BLOCK_START_RE.findall(line)
        closes = names.BLOCK_END_RE.findall(line)

        if awaiting_body_for and opens:
            method_stack.append((awaiting_body_for, brace_depth))
            current_method = awaiting_body_for
            awaiting_body_for = None
            sig_buf = []
        brace_depth += len(opens)

        if current_method:
            line_to_method[idx] = current_method

        if closes:
            brace_depth -= len(closes)
            while method_stack and brace_depth <= method_stack[-1][1]:
                method_stack.pop()
                current_method = method_stack[-1][0] if method_stack else None

        if awaiting_body_for:
            joined = " ".join(sig_buf)
            if joined.rstrip().endswith(";"):
                awaiting_body_for = None
                sig_buf = []
    return lines, line_to_method


def enclosing_method(lines, line_to_method, startline, endline):
    """The second half of OmniCCG's get_enclosing_java_method: the method that
    covers most of the lines, or else a signature up to 50 lines above."""
    startline = max(1, startline)
    endline = max(startline, endline)

    coverage = {}
    for ln in range(startline, min(endline, len(lines)) + 1):
        if ln in line_to_method:
            coverage[line_to_method[ln]] = coverage.get(line_to_method[ln], 0) + 1

    if coverage:
        return max(coverage.items(), key=lambda kv: kv[1])[0]

    lookback = max(1, startline - 50)
    text_above = "\n".join(lines[lookback - 1: startline])
    candidate = None
    acc = []
    for raw_line in text_above.splitlines():
        s = raw_line.strip()
        if s.startswith("@") or "(" in s or re.search(
            r"\b(public|protected|private|static|final|abstract|synchronized|native|strictfp)\b",
            s,
        ):
            acc.append(s)
        else:
            acc = []
        joined = " ".join(acc)
        if "{" in s and joined:
            name = omniccg.get_method_name._is_method_signature(joined)
            if name:
                candidate = name
            acc = []
    return candidate


def pattern(before, now) -> tuple:
    """OmniCCG's GetPattern of a lineage's last clone class and the class that
    continues it, with a set instead of comparing every copy with every copy:
    the evolution (by the number of copies) and the change (by their code)."""
    if len(before.fragments) == len(now.fragments):
        evolution = "Same"
    elif len(before.fragments) > len(now.fragments):
        evolution = "Subtract"
    else:
        evolution = "Add"
    # Of the class with fewer copies (now, if as many), how many have code the other has
    known, compared = (before, now) if evolution in ("Same", "Subtract") else (now, before)
    codes = {f.function_hash for f in known.fragments}
    matched = sum(f.function_hash in codes for f in compared.fragments)
    change = "Same" if matched == len(compared.fragments) else "Consistent" if matched == 0 else "Inconsistent"
    return evolution, change


def check_double_match(original, first, second) -> int:
    """OmniCCG's CheckDoubleMatch, with sets: 1 or 2 if only the first or only
    the second class has a copy in the same file as a copy of the original, at
    the same line or with the same code; 0 otherwise."""
    def strict(clone_class) -> bool:
        lines = {(f.file, f.ls) for f in clone_class.fragments}
        codes = {(f.file, f.function_hash) for f in clone_class.fragments}
        return any((f.file, f.ls) in lines or (f.file, f.function_hash) in codes for f in original.fragments)
    a, b = strict(first), strict(second)
    return 0 if a == b else 1 if a else 2


class Genealogy:
    """OmniCCG's genealogy analysis (RunGenealogyAnalysis), with the same result.

    At every commit OmniCCG continues each clone class in the first lineage, in
    the order the lineages were started (ended ones too), whose last version has
    a copy in the same file and method as a copy of the class. It finds that
    lineage by comparing the class with every lineage, copy by copy: with
    hundreds of thousands of clone pairs (eclipselink) that takes minutes per
    commit. Here the lineages are indexed by the files and methods of their
    last version, the candidates are tried in OmniCCG's order, and classes are
    compared with sets (pattern, check_double_match).

    It also computes OmniCCG's density of clones (Density), and writes NiCad's
    clone pairs (found).
    """
    COPY = re.compile(r"cloned_repositories/[^/]+/repo/(.*)$")  # Genealogy.rsc's relative()

    def __init__(self, pairs: Path, functions: Functions):
        self.folder = pairs
        self.places = {}  # (file, method) -> the numbers of the lineages whose last version has a copy there
        self.last = []  # per lineage: the (file, method) of its last version's copies
        self.given = {}  # commit -> the versions given that commit, while its pairs wait
        self.waiting = {}  # commit -> NiCad's clone pairs, until they can be written
        self.density = Density(functions)
        self.state = self.history = None  # OmniCCG's lineages and densities, and its history file, for finish()

    def index(self, number: int, lineage) -> None:
        """Index a lineage by its last version, instead of by the one before."""
        for place in self.last[number]:
            self.places[place].discard(number)
        self.last[number] = {(f.file, f.function_name) for f in lineage.versions[-1].cloneclass.fragments}
        for place in self.last[number]:
            self.places.setdefault(place, set()).add(number)

    def start(self, lineages: list, clone_class, nr: int, commit: str) -> None:
        lineage = omniccg.core.Lineage()
        lineage.versions.append(omniccg.core.CloneVersion(clone_class, commit, nr))
        lineages.append(lineage)
        self.last.append(set())
        self.index(len(lineages) - 1, lineage)
        self.given.setdefault(commit, []).append(lineage.versions[0])

    def __call__(self, ctx, nr: int, commit: str) -> None:
        print(f"Extract Code Code Genealogy (CCG) - Hash Commit {commit}")
        self.state, self.history = ctx.state, ctx.paths.hist_file
        classes = omniccg.core.parseCloneClassFile(ctx, ctx.paths.clone_detector_xml)
        parsed = list(classes)  # as OmniCCG parses them again for the density
        lineages = ctx.state.p_lin_data
        if len(self.last) != len(lineages):
            raise RuntimeError("OmniCCG's lineages were changed outside Genealogy")
        given = self.given.setdefault(commit, [])
        if not lineages:
            for clone_class in classes:
                self.start(lineages, clone_class, nr, commit)
        else:
            for clone_class in classes:  # grows when a lineage gives its class back, as in OmniCCG
                candidates = set().union(*(self.places.get((f.file, f.function_name), ()) for f in clone_class.fragments))
                for number in sorted(candidates):
                    lineage = lineages[number]
                    if lineage.versions[-1].nr == nr:  # continued at this commit already
                        if len(lineage.versions) < 2:
                            continue
                        double = check_double_match(lineage.versions[-2].cloneclass, lineage.versions[-1].cloneclass,
                                                    clone_class)
                        if double == 1:
                            continue
                        if double == 2:
                            classes.append(lineage.versions[-1].cloneclass)
                            lineage.versions.pop()
                    last = lineage.versions[-1]
                    evolution, change = pattern(last.cloneclass, clone_class)
                    if evolution == change == last.evolution_pattern == last.change_pattern == "Same":
                        last.nr, last.hash = nr, commit  # OmniCCG moves an unchanged version on
                        given.append(last)
                    else:
                        lineage.versions.append(omniccg.core.CloneVersion(clone_class, commit, nr, evolution, change))
                        given.append(lineage.versions[-1])
                    self.index(number, lineage)
                    break
                else:
                    self.start(lineages, clone_class, nr, commit)
        self.density(ctx, nr, classes, parsed)
        self.write_pairs(keep=commit)

    def found(self, commit: str, pairs: list) -> None:
        """NiCad's clone pairs at a commit, as (copies, line), a copy being its
        file and code hash. The pattern detection looks up only the pairs of a
        version's copies, at the commit ccg_data.xml gives that version. OmniCCG
        moves an unchanged lineage's last version on to every commit where it
        follows it again, but no version ever gets an earlier commit: so the
        pairs wait until the genealogy of the next commit has been made."""
        self.waiting[commit] = pairs

    def write_pairs(self, keep: str = None) -> None:
        """Write the pairs waiting, but those of commit `keep`: each that has a
        copy in a version that still has its commit. Call it without `keep`
        when OmniCCG is done."""
        for commit in [c for c in self.waiting if c != keep]:
            copies = {(self.relative(f.file), str(f.function_hash))
                      for v in self.given.get(commit, ()) if v.hash == commit for f in v.cloneclass.fragments}
            kept = [line for pair, line in self.waiting.pop(commit) if any(c in copies for c in pair)]
            (self.folder / f"{commit}.tsv").write_text("".join(line + "\n" for line in kept), encoding="utf-8")
        for commit in [c for c in self.given if c != keep and c not in self.waiting]:
            del self.given[commit]

    @classmethod
    def relative(cls, file: str) -> str:
        """A copy's file, relative to the repository, as the pattern detection reads it."""
        match = cls.COPY.search(file)
        return match.group(1) if match else file


VERSION = re.compile(r'<version nr="(-?\d+)"')


def last_versions_per_commit(out: Path) -> None:
    """Write out/lineages.xml: OmniCCG's genealogy (ccg_data.xml) with only the
    last version of each lineage per commit, line for line as OmniCCG wrote it.
    The pattern detection uses no other (perCommit in Genealogy.rsc). OmniCCG
    can give a lineage many versions per commit, when several classes match it
    by file and method name: guava has 1.8 million versions in 4,086 commits,
    1.9 GB, of which the pattern detection uses 7%."""
    source, target = out / "ccg_data.xml", out / "lineages.xml"
    if not source.exists():
        return
    writing = target.with_name("lineages.xml.writing")
    with source.open(encoding="utf-8", errors="surrogateescape") as lines, \
            writing.open("w", encoding="utf-8", errors="surrogateescape") as kept:
        waiting, nr = [], None  # the last version read, until the next shows whether it is its commit's last
        for line in lines:
            if line.count("<version ") > 1:  # not OmniCCG's one element per line: leave it to ccg_data.xml
                kept.close()
                writing.unlink()
                return
            match = VERSION.search(line)
            if match or line.strip() == "</lineage>":
                if waiting and (match is None or match.group(1) != nr):
                    kept.writelines(waiting)
                waiting, nr = ([line], match.group(1)) if match else ([], None)
                if match is None:
                    kept.write(line)
            elif waiting:
                waiting.append(line)
            else:
                kept.write(line)
    writing.replace(target)


def shrink_pairs(out: Path) -> None:
    """Keep in out/pairs/ only the pairs of the copies of the clone class versions
    of that commit in out/lineages.xml (or else ccg_data.xml): those the pattern
    detection looks up, and what clone_evo.py now writes anyway (a superset of
    them). Results from before kept every clone pair of every commit: up to 81 GB
    for one repository."""
    genealogy = next((g for g in (out / "lineages.xml", out / "ccg_data.xml") if g.exists()), None)
    if not (out / "pairs").is_dir() or genealogy is None:
        return
    copies = {}  # commit -> the copies of its versions, as (file, code hash)
    for _, element in ET.iterparse(genealogy):
        if element.tag == "version":
            copies.setdefault(element.get("hash"), set()).update(
                (Genealogy.relative(s.get("file")), s.get("hash")) for s in element.iter("source"))
            element.clear()
    for file in (out / "pairs").glob("*.tsv"):
        wanted = copies.get(file.stem, set())
        shrunk = file.with_suffix(".tsv.shrinking")
        with file.open(encoding="utf-8", errors="surrogateescape") as lines, \
                shrunk.open("w", encoding="utf-8", errors="surrogateescape") as kept:
            for line in lines:
                f = line.rstrip("\n").split("\t")
                if len(f) > 7 and ((f[0], f[3]) in wanted or (f[4], f[7]) in wanted):
                    kept.write(line)
        shrunk.replace(file)


class Density:
    """OmniCCG's density of clones (RunDensityAnalysis), for ccg_metrics.xml,
    with the same result: without parsing the clone classes again, and with
    the methods and lines of a file counted once per content instead of
    reading every file at every commit."""

    def __init__(self, functions: Functions):
        self.functions = functions
        self.methods = Remembered(lambda file: omniccg.core.count_java_methods_in_file(file), functions)
        self.lines = Remembered(count_lines, functions)

    def __call__(self, ctx, nr: int, classes: list, parsed: list) -> None:
        """classes: the commit's clone classes after the genealogy, which can add
        some (OmniCCG's pcloneclasses); parsed: those parsed from NiCad's result."""
        density = ctx.state.p_dens_data
        if not os.path.exists(ctx.paths.clone_detector_xml) or not parsed:
            density.append((nr, 0, 0))
            return
        methods = sum(self.methods(file) for file in {f.file for clone_class in parsed for f in clone_class.fragments})
        try:
            of_functions = 100 * (float(sum(len(clone_class.fragments) for clone_class in parsed)) / methods)
        except Exception:
            of_functions = 0.0
        lines = self.total_lines(ctx.paths.prod_data_dir)
        cloned = sum(clone_class.countLOC() for clone_class in classes)
        density.append((nr, of_functions, 100 * (float(cloned) / lines) if lines else 0.0))

    def total_lines(self, production: str) -> int:
        """OmniCCG's _cloc_total_loc: by cloc if it is there, else the lines of every file."""
        core = omniccg.core
        if any(cloc and os.path.exists(str(cloc)) for cloc in
               (os.path.join(Path(production).parents[2], "tools", "cloc", "cloc-1.72.pl"), core.which("cloc"))):
            return core._cloc_total_loc(production)
        return sum(self.lines(file) for file in self.functions.files)


def count_lines(file) -> int:
    """The lines of a file, as OmniCCG counts them without cloc."""
    try:
        with open(file, "r", encoding="utf-8", errors="ignore") as f:
            return sum(1 for _ in f)
    except Exception:
        return 0


class SourceCopy:
    """OmniCCG's PrepareSourceCode, with the same result, copying only what git changed.

    At every commit OmniCCG deletes its copy of the code and copies every
    chosen file of the checkout again: the .java files without "test" in their
    name. Here a file is copied again only if git changed it since the last
    copy, and one no longer chosen is deleted. A symbolic link is copied every
    time: git doesn't say when the file it points to changes.
    """

    def __init__(self):
        self.commit = None  # the checkout's commit at the last copy
        self.copied = set()  # the files copied, relative to the checkout
        self.links = set()  # of those, the symbolic links

    def __call__(self, ctx) -> bool:
        core, p = omniccg.core, ctx.paths
        print("Preparing source code")
        root = os.path.abspath(p.repo_dir)
        if not os.path.isdir(root):
            core.printError(f"Repository directory not found: {root}")
            return False
        commit = git(root, "rev-parse", "HEAD").strip()
        changed = self.changed(root, commit)
        if changed is None:  # start afresh, as OmniCCG does every time
            if os.path.exists(p.data_dir):
                core.safe_rmtree(p.data_dir)
            self.copied, self.links = set(), set()
        for folder in (p.res_dir, p.clone_detector_dir, p.data_dir, p.prod_data_dir):
            os.makedirs(folder, exist_ok=True)
        production = Path(p.prod_data_dir)
        chosen = {}  # the files analysed (analysed()), without looking into .git and folders of test or generated code
        if not any(part == ".git" for part in Path(root).parts):
            for folder, folders, files in os.walk(root):  # like rglob, not into links to folders
                folders[:] = [f for f in folders if f != ".git" and not excluded_folder(f)]
                for name in files:
                    src = os.path.join(folder, name)
                    if analysed(src[len(root) + 1:]) and os.path.isfile(src):
                        chosen[src[len(root) + 1:]] = Path(src)
        for gone in self.copied - chosen.keys():
            remove(production / gone, production)
        self.copied &= chosen.keys()
        self.links &= chosen.keys()
        found = False
        for relative, src in chosen.items():
            if relative in self.copied and relative not in changed and relative not in self.links:
                found = True
                continue
            dst = production / relative
            os.makedirs(dst.parent, exist_ok=True)
            try:
                if dst.is_dir() and not dst.is_symlink():  # a folder of that name before
                    shutil.rmtree(dst)
                shutil.copy2(src, dst)
            except Exception:  # OmniCCG leaves out a file it can't copy
                dst.unlink(missing_ok=True)
                self.copied.discard(relative)
                self.links.discard(relative)
            else:
                found = True
                self.copied.add(relative)
                (self.links.add if src.is_symlink() else self.links.discard)(relative)
        self.commit = commit
        print("Source code ready for clone analysis.\n")
        return found

    def changed(self, root: str, commit: str):
        """The files git changed since the last copy, relative to the checkout,
        or None if there was no copy yet or git can't tell."""
        if self.commit is None:
            return None
        if commit == self.commit:
            return set()
        try:
            names = subprocess.run(["git", "-C", root, "diff", "--name-only", "--no-renames", "-z", self.commit, commit],
                                   check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout
        except subprocess.CalledProcessError:
            return None
        return {os.fsdecode(name) for name in names.split(b"\0") if name}


def remove(file: Path, top: Path) -> None:
    """Delete a file and the folders it leaves empty, up to top."""
    if file.is_dir() and not file.is_symlink():
        shutil.rmtree(file)
    else:
        file.unlink(missing_ok=True)
    folder = file.parent
    while folder != top and folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
        folder = folder.parent


def speed_up() -> None:
    """Leave out what costs OmniCCG time without changing its result."""
    class NoSleep:  # OmniCCG's time: it sleeps twice per commit
        def __getattr__(self, name):
            return getattr(time, name)

        def sleep(self, seconds):
            pass

    omniccg.core.time = NoSleep()
    omniccg.core.PrepareSourceCode = SourceCopy()


def keep_links() -> None:
    """Copy the clone into OmniCCG's workspace with its symbolic links as links,
    as git checks them out. OmniCCG's copy follows them, and stops at one whose
    target isn't in the repository, such as Android's links to other repositories."""
    original = omniccg.core.SetupRepo

    def setup(ctx):
        if not ctx.settings.local_path:
            return original(ctx)
        dest = Path(ctx.paths.repo_dir)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            omniccg.core.safe_rmtree(dest)
        shutil.copytree(ctx.settings.local_path, dest, symlinks=True)

    omniccg.core.SetupRepo = setup


def accept_any_encoding() -> None:
    """Let OmniCCG read files that aren't UTF-8 when it looks up method names."""
    def tolerant(file, mode="r", **options):
        if "b" not in mode:
            options["errors"] = "replace"
        return open(file, mode, **options)

    omniccg.get_method_name.open = tolerant


def quiet_end() -> None:
    """OmniCCG's own end of a run does nothing; finish() writes it instead.
    OmniCCG builds the whole genealogy as one text, parses that again for its
    metrics report, and joins both into one more text that clone_evo doesn't
    use: gigabytes for a long history (guava ran out of memory there and lost
    the genealogy itself). It also rewrote all lineages twice per commit."""
    core = omniccg.core
    core.WriteLineageFile = lambda ctx, lineages, filename: None
    core.WriteDensityFile = lambda ctx, densities, filename: None
    core.generate_detailed_report = lambda lineages_xml, *args: ""
    core.build_genealogy_xml = lambda lineages_xml, metrics_xml: None


def write_genealogy(lineages: list, path: Path) -> None:
    """OmniCCG's genealogy file, the same bytes, written lineage by lineage
    instead of from one text of the whole genealogy."""
    with path.open("w", encoding="utf-8") as f:
        f.write("<lineages>\n")
        for lineage in lineages:
            f.write(lineage.toXML())
        f.write("</lineages>\n")


# Of a job's memory, kept free when a process of its own may take the rest: the
# kernel counts more for the job than its processes' memory.
HEADROOM = 128 * 2**20

METRICS = """
import json, resource, sys
from pathlib import Path
try:  # the first process to be killed if memory runs out, not the analysis
    Path("/proc/self/oom_score_adj").write_text("1000")
except OSError:
    pass
if int(sys.argv[4]):  # at most this much memory: running out is then a MemoryError, not a kill
    resource.setrlimit(resource.RLIMIT_AS, (int(sys.argv[4]), int(sys.argv[4])))
from omniccg.metrics import generate_detailed_report
out, commits, density = Path(sys.argv[1]), int(sys.argv[2]), json.loads(Path(sys.argv[3]).read_text())
report = generate_detailed_report((out / "ccg_data.xml").read_text(encoding="utf-8"), commits, [tuple(d) for d in density])
(out / "ccg_metrics.xml.writing").write_text(report, encoding="utf-8")
"""


def write_metrics(out: Path, commits: int, density: list) -> None:
    """OmniCCG's metrics report (ccg_metrics.xml) of out/ccg_data.xml, in a
    process of its own: it parses the whole genealogy, and may take only the
    memory the job has left. If the kernel killed it for the job's memory,
    systemd would end the whole job with it (DefaultOOMPolicy=stop). If it
    fails, ccg_metrics.xml is left empty; nothing else uses it. commits:
    OmniCCG's number of commits (the last version number), density: its
    density per commit."""
    densities, report = out / "density.json", out / "ccg_metrics.xml.writing"
    densities.write_text(json.dumps(density))
    left = memory_left()
    limit = 0 if left is None else max(left - HEADROOM, 1)
    done = subprocess.run([sys.executable, "-c", METRICS, str(out), str(commits), str(densities), str(limit)],
                          stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace")
    densities.unlink()
    if done.returncode == 0 and report.exists():
        report.replace(out / "ccg_metrics.xml")
        return
    report.unlink(missing_ok=True)
    print(f"OmniCCG's metrics report failed ({' '.join(done.stderr.split())[-200:] or done.returncode}); "
          "ccg_metrics.xml is left empty.")
    (out / "ccg_metrics.xml").write_text("<metrics></metrics>")


def history_length(history) -> int:
    """How many commits OmniCCG's history file lists: its number of commits."""
    return sum(1 for line in Path(history).read_text(errors="replace").splitlines() if line.strip())


def finish(out: Path, genealogy: "Genealogy", last_nr) -> bool:
    """Write the genealogy OmniCCG made (ccg_data.xml, ccg_metrics.xml) and what
    the pattern detection reads (lineages.xml, pairs/). last_nr: the number of
    the last analysed commit if the analysis stopped early (the metrics count
    the lineages alive there), else None. False if there is no genealogy."""
    state = genealogy.state
    if state is None or not state.p_lin_data:
        return False
    out.mkdir(parents=True, exist_ok=True)
    write_genealogy(state.p_lin_data, out / "ccg_data.xml")
    density = list(state.p_dens_data)
    genealogy.state = state = None  # the genealogy can go before the report parses its file
    write_metrics(out, last_nr if last_nr is not None else history_length(genealogy.history), density)
    last_versions_per_commit(out)
    shrink_pairs(out)  # only now is it known which versions the pattern detection uses
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repo", type=Path, help="the repository's top folder")
    parser.add_argument("--out", type=Path, help="results folder (default: <repo>/clone-results)")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--fixed-leaps", type=int, metavar="N", help="analyse every Nth commit")
    selection.add_argument("--from-commit", metavar="SHA", help="analyse the commits after SHA")
    selection.add_argument("--main-line", action="store_true",
                           help="only the checked-out branch's first-parent commits that change Java code")
    parser.add_argument("--until", type=date.fromisoformat, metavar="DATE",
                        help="with --main-line: only the commits before DATE (YYYY-MM-DD)")
    parser.add_argument("--rename", choices=["blind", "none"], default="blind",
                        help="NiCad's identifier renaming before comparing code (default: blind)")
    limit = parser.add_mutually_exclusive_group()
    limit.add_argument("--first", type=int, metavar="N", help="only the oldest N of those commits")
    limit.add_argument("--last", type=int, metavar="N", help="only the newest N of those commits")
    parser.add_argument("--stop-at-memory", type=float, metavar="GB",
                        help="stop before the next commit once the job holds more than GB of memory, keeping the "
                             "commits analysed until then (stopped.txt says where)")
    args = parser.parse_args()
    if args.until and not args.main_line:
        parser.error("--until needs --main-line")

    repo = args.repo.expanduser().resolve()
    if not (repo / ".git").exists():
        parser.error(f"{repo} is not the top folder of a Git repository")
    out = (args.out.expanduser().resolve() if args.out else repo / "clone-results")

    user = {"clone_detector": "nicad"}
    if args.from_commit:
        user["from_a_specific_commit"] = args.from_commit
    else:
        user["from_first_commit"] = True
    if args.fixed_leaps:
        user["fixed_leaps"] = args.fixed_leaps

    if args.main_line:
        main_line(args.until)
    limit_history(args.first, args.last)
    genealogy = detect_clones(out, args.rename, int(args.stop_at_memory * 2**30) if args.stop_at_memory else None)
    speed_up()
    keep_links()
    accept_any_encoding()
    quiet_end()
    for old in ("ccg_data.xml", "ccg_metrics.xml", "lineages.xml", "stopped.txt"):  # don't leave a previous run's behind
        (out / old).unlink(missing_ok=True)
    source = str(clean_clone(repo))
    last_nr = None
    try:
        # OmniCCG requires git_repository even when it copies from local_path.
        execute_omniccg({"git_repository": source, "local_path": source, "user_settings": user})
    except StopAnalysis as stop:
        last_nr = stop.nr
        (out / "stopped.txt").write_text(f"memory\t{stop.nr}\t{stop.commit}\t{stop.used}\t{stop.limit}\n")
        print(f"Stopped before commit {stop.commit}: {stop.used / 2**30:.2f} GB of memory in use, above "
              f"{stop.limit / 2**30:.2f} GB. The {stop.nr} commits analysed until then are kept.")
    genealogy.write_pairs()  # the last commit's
    if not finish(out, genealogy, last_nr):
        print("OmniCCG found no clone genealogy.")
        return 0
    print(f"Done: results in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
