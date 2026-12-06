#!/usr/bin/env python3
"""Run OmniCCG, with its bundled NiCad 6.2, on the commits of a local Git repository.

    ./run.sh <repo-dir> [--out DIR] [--fixed-leaps N | --from-commit SHA | --main-line [--until DATE]]
             [--first N | --last N] [--rename blind|none]

Writes ccg_data.xml and ccg_metrics.xml to <repo-dir>/clone-results/, or to --out DIR,
NiCad's clone pairs of every analysed commit to pairs/<commit>.tsv there, the
code of the copies to code.tsv, the analysed commits to commits.tsv, and the
commits NiCad failed on, if any, to skipped.txt.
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
from omniccg.cli_operations import write_xml_result
from omniccg.core import execute_omniccg


# The files OmniCCG analyses: .java files without "test" in their name.
JAVA_FILES = [":(icase)*.java", ":(exclude,icase,glob)**/*test*.java"]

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
    """The commits main_line analyses, newest first: "<short hash> <date>" each."""
    rev = "HEAD"
    if until:
        # The newest main-line commit before the date. From there back, the
        # history is complete even if some commits carry odd dates.
        rev = git(where, "rev-list", "--first-parent", "-1", f"--before={until}T00:00:00Z", "HEAD").strip()
        if not rev:
            return []
    return git(where, "log", "--first-parent", "-m", "--format=%h %cs", rev, "--", *JAVA_FILES).splitlines()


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
        def deep_stack():  # as in NiCad's Extract script (ulimit -s hard)
            hard = resource.getrlimit(resource.RLIMIT_STACK)[1]
            resource.setrlimit(resource.RLIMIT_STACK, (hard, hard))
        try:
            return subprocess.run([str(c) for c in command], input=text.encode("utf-8", "surrogateescape"),
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=120,
                                  preexec_fn=deep_stack).stdout.decode("utf-8", "surrogateescape")
        except subprocess.TimeoutExpired:
            print(f"Skipped (NiCad took over 120 s): {command}")
            return ""


def java_files(production: Path) -> list:
    """The Java files NiCad analyses, in order: .java (like NiCad: not .JAVA)."""
    return [file for file in sorted(production.rglob("*")) if file.suffix == ".java" and file.is_file()]


def detect_clones(out: Path, rename: str) -> None:
    """Run NiCad's clone detection itself, instead of OmniCCG's call of nicad6.

    The same NiCad programs and parameters as nicad6's default.cfg (functions,
    threshold 0.30, at least 6 lines, clustered), but with identifiers renamed
    first if `rename` says so, and with the functions of unchanged files reused.

    It also saves what OmniCCG doesn't keep. NiCad's clone classes join
    overlapping pairs: in a class A, B, C, the copies A and C need not be clones.
    pairs/<commit>.tsv says which are. Each line is one pair: file, start line,
    end line and code hash of both copies, then NiCad's similarity in percent.
    Paths are relative to the repository, like the copies in ccg_data.xml. The
    hash is OmniCCG's own, of the original code (not renamed), so a pair can be
    matched to the copies in ccg_data.xml even where OmniCCG kept old line
    numbers. Python randomises hash() per process, so it can only be computed
    here, during OmniCCG's run.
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
    stored = set()
    nicad = Path(omniccg.core.__file__).parent / "tools" / "NiCad"
    functions = Functions(nicad, rename)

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
        functions.next_commit()
        try:
            extracted = work / "functions.xml"
            with extracted.open("w", encoding="utf-8", errors="surrogateescape") as f:
                for file in java_files(production):
                    f.write(functions.of(file))
            found = work / "pairs.xml"
            xml = tool("clonepairs.x", str(extracted), "0.30", "6", "2500")
            found.write_text(xml, encoding="utf-8", errors="surrogateescape")
            clustered = tool("cloneclasses.x", str(found))
            lines = pair_lines(ET.fromstring(clean(xml)), production)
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
            with commits_file.open("a") as f:
                f.write(f"{nr}\t{commit}\t{day}\t{len(functions.digests)}\t"
                        f"{functions.changed()}\n")
        classes.write_text(clean(clustered), encoding="utf-8")
        (out / "pairs" / f"{commit}.tsv").write_text("".join(line + "\n" for line in lines), encoding="utf-8")

    def clean(xml: str) -> str:
        return xml.encode("utf-8", "replace").decode("utf-8")

    def pair_lines(root, production) -> list:
        lines = []
        for clone in root.iter("clone"):
            fields = []
            for s in clone.findall("source"):
                file, start, end = s.get("file"), int(s.get("startline")), int(s.get("endline"))
                path, code_hash = os.path.relpath(file, production), str(hash(omniccg.core.GetCloneFragment(file, start, end)))
                fields += [path, str(start), str(end), code_hash]
                if (path, code_hash) not in stored:
                    stored.add((path, code_hash))
                    store_code(path, code_hash, file, start, end)
            lines.append("\t".join(fields + [clone.get("similarity")]))
        return lines

    def store_code(path, code_hash, file, start, end) -> None:
        text = "\n".join(Path(file).read_text(encoding="utf-8", errors="replace").splitlines()[start - 1:end])
        with code_file.open("a", encoding="utf-8") as f:
            f.write(f"{path}\t{code_hash}\t{json.dumps(tokens(text))}\t{json.dumps(text).replace('</', '<' + chr(92) + '/')}\n")

    omniccg.core.RunCloneDetection = detect
    remember_by_content(functions.digests)


def remember_by_content(digests: dict) -> None:
    """Compute the method name and the code hash of a function once per content.

    OmniCCG parses the whole file for each function, twice per commit.
    """
    def remembered(compute):
        known = {}

        def lookup(file, start, end):
            digest = digests.get(str(file))
            if digest is None:
                return compute(file, start, end)
            key = (digest, start, end)
            if key not in known:
                known[key] = compute(file, start, end)
            return known[key]
        return lookup

    omniccg.core.get_enclosing_java_method = remembered(omniccg.core.get_enclosing_java_method)
    omniccg.core.GetCloneFragment = remembered(omniccg.core.GetCloneFragment)


def speed_up() -> None:
    """Leave out what costs OmniCCG time without changing its result."""
    class NoSleep:  # OmniCCG's time: it sleeps twice per commit
        def __getattr__(self, name):
            return getattr(time, name)

        def sleep(self, seconds):
            pass

    omniccg.core.time = NoSleep()

    # OmniCCG rewrites all lineages to a file twice per commit, but uses only the
    # last result, which it writes right after the density file.
    write_lineages, write_density = omniccg.core.WriteLineageFile, omniccg.core.WriteDensityFile

    def density_and_then_lineages(ctx, *args):
        omniccg.core.WriteLineageFile = write_lineages
        return write_density(ctx, *args)

    omniccg.core.WriteLineageFile = lambda ctx, lineages, file: None
    omniccg.core.WriteDensityFile = density_and_then_lineages


def accept_any_encoding() -> None:
    """Let OmniCCG read files that aren't UTF-8 when it looks up method names."""
    def tolerant(file, mode="r", **options):
        if "b" not in mode:
            options["errors"] = "replace"
        return open(file, mode, **options)

    omniccg.get_method_name.open = tolerant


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
    detect_clones(out, args.rename)
    speed_up()
    accept_any_encoding()
    for old in ("ccg_data.xml", "ccg_metrics.xml"):  # don't leave a previous run's result behind
        (out / old).unlink(missing_ok=True)
    source = str(clean_clone(repo))
    # OmniCCG requires git_repository even when it copies from local_path.
    _, lineages, metrics = execute_omniccg(
        {"git_repository": source, "local_path": source, "user_settings": user})
    if lineages is None and metrics is None:
        print("OmniCCG found no clone genealogy.")
        return 0
    out.mkdir(parents=True, exist_ok=True)
    write_xml_result(lineages, metrics, str(out))
    print(f"Done: results in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
