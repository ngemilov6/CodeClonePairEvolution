"""Collect commit-specific NiCad clone pairs and source snippets."""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from pathlib import Path
from typing import Generator, TypedDict


class Copy(TypedDict):
    id: str
    file: str
    start: int
    end: int
    code: str


class Pair(TypedDict):
    copies: list[Copy]
    types: list[str]


class CommitSnapshot(TypedDict):
    nr: int
    sha: str
    pairs: list[Pair]


TYPE_DETECTORS = (
    ("Type 1", "type1", "", "0.00"),
    ("Type 2", "type2", "-blind", "0.00"),
    ("Type 3-1", "type3-1", "", "0.30"),
    ("Type 3-2", "type3-2", "-blind", "0.30"),
)

TYPE_CATEGORIES = (
    ("Type 1", "Type-1"),
    ("Type 2", "Type-2"),
    ("Type 3-1", "Type3-a"),
    ("Type 3-2", "Type3-b"),
)


def classify_clone_type(detected_types: list[str]) -> str:
    """Assign overlapping NiCad matches to one tab category."""
    for detector_type, category in TYPE_CATEGORIES:
        if detector_type in detected_types:
            return category
    raise ValueError(f"Clone pair has no supported NiCad type: {detected_types}")


@contextmanager
def temporary_type_configs(nicad_dir: Path) -> Generator[dict[str, str], None, None]:
    """Create NiCad type configs with the same minimum size as OmniCCG's run."""
    config_dir = nicad_dir / "config"
    created: list[Path] = []
    configs: dict[str, str] = {}
    try:
        for label, config_name, _, _ in TYPE_DETECTORS:
            source = (config_dir / f"{config_name}.cfg").read_text(encoding="utf-8")
            adjusted, replacements = re.subn(
                r"(?m)^minsize=10$", "minsize=6", source
            )
            if replacements != 1:
                raise ValueError(
                    f"Expected one minsize=10 setting in {config_name}.cfg"
                )
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                prefix="clone-evolution-",
                suffix=".cfg",
                dir=config_dir,
                delete=False,
            ) as config_file:
                config_file.write(adjusted)
                config_path = Path(config_file.name)
            created.append(config_path)
            configs[label] = config_path.stem
        yield configs
    finally:
        for config_path in created:
            config_path.unlink(missing_ok=True)


def _read_copy(source: ET.Element, production_dir: Path, commit: str) -> Copy:
    source_file = source.get("file")
    if not source_file:
        raise ValueError("NiCad clone pair has a source without a file path")

    raw_path = Path(source_file)
    if raw_path.is_absolute():
        source_path = raw_path
    else:
        source_path = production_dir / raw_path
        if not source_path.exists() and raw_path.parts[:1] == (production_dir.name,):
            source_path = production_dir.parent / raw_path

    production_root = production_dir.resolve()
    resolved_source = source_path.resolve()
    try:
        relative_file = resolved_source.relative_to(production_root).as_posix()
    except ValueError as exc:
        raise ValueError(
            f"NiCad source path is outside the production tree: {source_file}"
        ) from exc

    try:
        start = int(source.attrib["startline"])
        end = int(source.attrib["endline"])
    except (KeyError, ValueError) as exc:
        raise ValueError(f"NiCad source has invalid line bounds: {source_file}") from exc
    if start < 1 or end < start:
        raise ValueError(f"NiCad source has invalid line bounds: {source_file}")

    lines = resolved_source.read_text(encoding="utf-8", errors="replace").splitlines(
        keepends=True
    )
    if end > len(lines):
        raise ValueError(
            f"NiCad source range {start}-{end} exceeds {relative_file} "
            f"({len(lines)} lines)"
        )
    code = "".join(lines[start - 1 : end])
    return {
        "id": hashlib.sha256(
            f"{commit}\0{relative_file}\0{start}\0{end}".encode("utf-8")
        ).hexdigest(),
        "file": relative_file,
        "start": start,
        "end": end,
        "code": code,
    }


def _parse_pairs(
    xml_path: Path, production_dir: Path, commit: str
) -> list[tuple[Copy, Copy]]:
    root = ET.parse(xml_path).getroot()
    pairs: list[tuple[Copy, Copy]] = []
    for clone in root.iter("clone"):
        sources = [child for child in clone if child.tag == "source"]
        if len(sources) != 2:
            raise ValueError(
                f"Expected a two-source NiCad clone pair in {xml_path}, "
                f"found {len(sources)}"
            )
        copies = [_read_copy(source, production_dir, commit) for source in sources]
        copies.sort(key=lambda copy: (copy["file"], copy["start"], copy["end"]))
        pairs.append((copies[0], copies[1]))
    return pairs


def collect_commit_pairs(
    production_dir: Path,
    nicad_dir: Path,
    configs: dict[str, str],
    commit_nr: int,
    commit: str,
) -> CommitSnapshot:
    """Run the four NiCad type configs on the current commit's Java sources."""
    system_stem = f"{production_dir.name}_functions"
    pair_types: dict[tuple[str, str], Pair] = {}
    cleanup_dirs = {
        production_dir.parent / f"{system_stem}{rename}-clones"
        for _, _, rename, _ in TYPE_DETECTORS
    }
    try:
        for label, config_name, rename, threshold in TYPE_DETECTORS:
            print(f" >>> NiCad {label} pass for commit #{commit_nr} ({commit})")
            result = subprocess.run(
                [
                    "./nicad6",
                    "functions",
                    "java",
                    str(production_dir),
                    configs[label],
                ],
                cwd=nicad_dir,
                capture_output=True,
                text=True,
            )
            if result.returncode:
                raise RuntimeError(
                    f"NiCad {config_name} failed for commit {commit} "
                    f"(exit {result.returncode}):\n{result.stdout}\n{result.stderr}"
                )

            output_stem = f"{system_stem}{rename}"
            output_xml = (
                production_dir.parent
                / f"{output_stem}-clones"
                / f"{output_stem}-clones-{threshold}.xml"
            )
            if not output_xml.is_file():
                raise FileNotFoundError(
                    f"NiCad {config_name} did not create {output_xml}"
                )
            for first, second in _parse_pairs(output_xml, production_dir, commit):
                key = (str(first["id"]), str(second["id"]))
                pair = pair_types.setdefault(
                    key, {"copies": [first, second], "types": []}
                )
                if label not in pair["types"]:
                    pair["types"].append(label)

        print(f" >>> Type-specific clone pairs: {len(pair_types)}")
        return {
            "nr": commit_nr,
            "sha": commit,
            "pairs": sorted(
                pair_types.values(),
                key=lambda pair: tuple(copy["id"] for copy in pair["copies"]),
            ),
        }
    finally:
        for path in cleanup_dirs:
            if path.exists():
                shutil.rmtree(path)
        for log in production_dir.parent.glob(
            f"{production_dir.name}_functions*clones-*.log"
        ):
            log.unlink(missing_ok=True)


def build_payload(commits: list[CommitSnapshot]) -> dict[str, object]:
    """Deduplicate source text while retaining every pair in every commit."""
    copy_index: dict[str, dict[str, object]] = {}
    snippets: dict[str, str] = {}
    report_commits: list[dict[str, object]] = []
    pair_count = 0

    for commit in commits:
        report_pairs = []
        for pair in commit["pairs"]:
            copy_ids: list[str] = []
            for copy in pair["copies"]:
                code = str(copy["code"])
                snippet_id = hashlib.sha256(code.encode("utf-8")).hexdigest()
                snippets.setdefault(snippet_id, code)
                copy_id = str(copy["id"])
                copy_index[copy_id] = {
                    "file": copy["file"],
                    "start": copy["start"],
                    "end": copy["end"],
                    "snippet": snippet_id,
                }
                copy_ids.append(copy_id)
            report_pairs.append(
                {
                    "category": classify_clone_type(pair["types"]),
                    "copies": copy_ids,
                }
            )
        pair_count += len(report_pairs)
        report_commits.append(
            {"nr": commit["nr"], "sha": commit["sha"], "pairs": report_pairs}
        )

    return {
        "available": True,
        "analyzedCommits": len(commits),
        "pairCount": pair_count,
        "detectors": [detector[0] for detector in TYPE_DETECTORS],
        "commits": report_commits,
        "copies": copy_index,
        "snippets": snippets,
    }
