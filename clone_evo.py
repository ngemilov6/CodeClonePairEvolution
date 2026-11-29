#!/usr/bin/env python3
"""Run OmniCCG, with its bundled NiCad 6.2, on every commit of a local Git repository.

    ./run.sh <repo-dir> [--out DIR] [--fixed-leaps N | --from-commit SHA] [--first N | --last N]

Writes ccg_data.xml and ccg_metrics.xml to <repo-dir>/clone-results/, or to --out DIR,
NiCad's clone pairs of every analysed commit to pairs/<commit>.tsv there, and
the code of the copies to code.tsv.
Your repository is never changed: OmniCCG works on a fresh clone of it.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import omniccg.core
from omniccg.cli_operations import write_xml_result
from omniccg.core import execute_omniccg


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


def keep_pairs(folder: Path) -> None:
    """Save NiCad's clone pairs of each commit before OmniCCG deletes them.

    OmniCCG keeps only NiCad's clone classes, which join overlapping pairs: in a
    class A, B, C, the copies A and C need not be clones. The pairs file says
    which are. Each line of pairs/<commit>.tsv is one pair: file, start line, end
    line and code hash of both copies, then NiCad's similarity in percent. Paths
    are relative to the repository, like the copies in ccg_data.xml.

    The code hash is OmniCCG's own, so a pair can be matched to the copies in
    ccg_data.xml even where OmniCCG kept old line numbers. Python randomises
    hash() per process, so it can only be computed here, during OmniCCG's run.
    """
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    # code.tsv: each copy's code once per file and hash, for the report. One line
    # per copy: file, hash, then the code as a JSON string ("</" escaped, so the
    # report can embed it in a <script> element).
    code_file = folder.parent / "code.tsv"
    code_file.unlink(missing_ok=True)
    stored = set()
    current = {}
    detect = omniccg.core.RunCloneDetection

    def detect_and_remember(ctx, commit):
        current.update(commit=commit, production=ctx.paths.prod_data_dir)
        detect(ctx, commit)

    def save(clones_dir: Path) -> None:
        production = current["production"]
        lines = []
        found = clones_dir / f"{Path(production).name}_functions-clones-0.30.xml"
        if found.exists():
            for clone in ET.parse(found).getroot().iter("clone"):
                fields = []
                for s in clone.findall("source"):
                    start, end = int(s.get("startline")), int(s.get("endline"))
                    code = omniccg.core.GetCloneFragment(s.get("file"), start, end)
                    path = os.path.relpath(s.get("file"), production)
                    fields += [path, str(start), str(end), str(hash(code))]
                    store_code(path, str(hash(code)), s.get("file"), start, end)
                lines.append("\t".join(fields + [clone.get("similarity")]))
        (folder / f"{current['commit']}.tsv").write_text("".join(line + "\n" for line in lines))

    def store_code(path, code_hash, file, start, end):
        if (path, code_hash) in stored:
            return
        stored.add((path, code_hash))
        text = Path(file).read_text(encoding="utf-8", errors="replace").splitlines()[start - 1:end]
        with code_file.open("a", encoding="utf-8") as out:
            out.write(f"{path}\t{code_hash}\t{json.dumps(chr(10).join(text)).replace('</', '<' + chr(92) + '/')}\n")

    class SavingShutil:
        """OmniCCG's shutil, saving the pairs when it deletes NiCad's output."""
        def __getattr__(self, name):
            return getattr(shutil, name)

        def rmtree(self, path, *args, **kwargs):
            if str(path).endswith("_functions-clones") and "commit" in current:
                save(Path(path))
            return shutil.rmtree(path, *args, **kwargs)

    omniccg.core.RunCloneDetection = detect_and_remember
    omniccg.core.shutil = SavingShutil()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repo", type=Path, help="the repository's top folder")
    parser.add_argument("--out", type=Path, help="results folder (default: <repo>/clone-results)")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--fixed-leaps", type=int, metavar="N", help="analyse every Nth commit")
    selection.add_argument("--from-commit", metavar="SHA", help="analyse the commits after SHA")
    limit = parser.add_mutually_exclusive_group()
    limit.add_argument("--first", type=int, metavar="N", help="only the oldest N of those commits")
    limit.add_argument("--last", type=int, metavar="N", help="only the newest N of those commits")
    args = parser.parse_args()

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

    limit_history(args.first, args.last)
    keep_pairs(out / "pairs")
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
