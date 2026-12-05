#!/usr/bin/env python3
"""Run OmniCCG, with its bundled NiCad 6.2, on every commit of a local Git repository.

    ./run.sh <repo-dir> [--out DIR] [--fixed-leaps N | --from-commit SHA] [--first N | --last N]

Writes clone genealogy, metrics, and type-specific clone pairs to
<project-dir>/results/<repo-name>/, or to --out DIR.
Your repository is never changed: OmniCCG works on a fresh clone of it.
"""
import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import omniccg.core
from omniccg.cli_operations import write_xml_result
from omniccg.core import execute_omniccg
from clone_details import build_payload, collect_commit_pairs, temporary_type_configs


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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repo", type=Path, help="the repository's top folder")
    parser.add_argument(
        "--out",
        type=Path,
        help="results folder (default: <project-dir>/results/<repo-name>)",
    )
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
    out = (
        args.out.expanduser().resolve()
        if args.out
        else Path(__file__).resolve().parent / "results" / repo.name
    )

    user = {"clone_detector": "nicad"}
    if args.from_commit:
        user["from_a_specific_commit"] = args.from_commit
    else:
        user["from_first_commit"] = True
    if args.fixed_leaps:
        user["fixed_leaps"] = args.fixed_leaps

    limit_history(args.first, args.last)
    for old in ("ccg_data.xml", "ccg_metrics.xml", "clone_pairs.json"):
        (out / old).unlink(missing_ok=True)

    selected_hashes: list[str] = []
    details_by_hash: dict[str, dict[str, object]] = {}
    original_prepare_history = omniccg.core.PrepareGitHistory
    original_run_detection = omniccg.core.RunCloneDetection
    nicad_dir = Path(omniccg.core.__file__).parent / "tools" / "NiCad"

    def prepare_history(ctx) -> None:
        original_prepare_history(ctx)
        lines = [
            line.split(None, 1)[0]
            for line in Path(ctx.paths.hist_file).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        selected_hashes[:] = reversed(lines)

    def run_detection_with_types(ctx, current_hash: str) -> None:
        original_run_detection(ctx, current_hash)
        if current_hash not in selected_hashes:
            raise RuntimeError(f"OmniCCG analyzed an unselected commit: {current_hash}")
        commit_nr = selected_hashes.index(current_hash) + 1
        details_by_hash[current_hash] = collect_commit_pairs(
            Path(ctx.paths.prod_data_dir),
            nicad_dir,
            type_configs,
            commit_nr,
            current_hash,
        )

    run_started = time.perf_counter()
    source = str(clean_clone(repo))
    # OmniCCG requires git_repository even when it copies from local_path.
    with temporary_type_configs(nicad_dir) as type_configs:
        omniccg.core.PrepareGitHistory = prepare_history
        omniccg.core.RunCloneDetection = run_detection_with_types
        try:
            _, lineages, metrics = execute_omniccg(
                {"git_repository": source, "local_path": source, "user_settings": user}
            )
        finally:
            omniccg.core.PrepareGitHistory = original_prepare_history
            omniccg.core.RunCloneDetection = original_run_detection

    commits = [
        details_by_hash.get(hash_, {"nr": index, "sha": hash_, "pairs": []})
        for index, hash_ in enumerate(selected_hashes, start=1)
    ]
    out.mkdir(parents=True, exist_ok=True)
    payload = build_payload(commits)
    payload["durationSeconds"] = round(time.perf_counter() - run_started, 3)
    (out / "clone_pairs.json").write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    if lineages is None and metrics is None:
        print("OmniCCG found no clone genealogy.")
        lineages = "<lineages />"
        metrics = "<metrics />"
    write_xml_result(lineages, metrics, str(out))
    print(f"Done: results in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
