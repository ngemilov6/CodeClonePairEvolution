#!/usr/bin/env python3
"""Fetch Java percentages or repository sizes for repositories in a CSV."""

import argparse
import csv
import json
import os
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


DEFAULT_CSV = (
    Path.home() / "Downloads" / "SE-ResearchPaper-FilteredGitHubRepos - Main.csv"
)
GITHUB_API = "https://api.github.com/repos"
API_TIMEOUT_SECONDS = 15


class GitHubAPIError(Exception):
    """An expected error while requesting repository data from GitHub."""


def repository_name(github_url):
    """Return owner/repository from a GitHub URL."""
    parsed = urlparse(github_url.strip())
    parts = parsed.path.strip("/").removesuffix(".git").split("/")
    if parsed.hostname != "github.com" or len(parts) != 2 or not all(parts):
        raise ValueError(f"not a GitHub repository URL: {github_url!r}")
    return "/".join(parts)


def fetch_github_data(path, token=None):
    """Fetch a repository resource from GitHub's REST API."""
    request = Request(
        f"{GITHUB_API}/{path}",
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "repo-data-scraper",
        },
    )
    if token:
        request.add_header("Authorization", f"Bearer {token}")

    try:
        with urlopen(request, timeout=API_TIMEOUT_SECONDS) as response:
            data = json.load(response)
    except HTTPError as error:
        if error.code == 401:
            raise SystemExit(
                "GitHub rejected the token. Check the GITHUB_TOKEN environment variable."
            ) from error
        if error.code == 429 or (
            error.code == 403
            and error.headers.get("X-RateLimit-Remaining") == "0"
        ):
            raise SystemExit(
                "GitHub API rate limit reached. Set GITHUB_TOKEN to an access token "
                "and try again."
            ) from error
        raise GitHubAPIError(
            f"GitHub API returned HTTP {error.code} ({error.reason})"
        ) from error
    except (URLError, TimeoutError, json.JSONDecodeError) as error:
        raise GitHubAPIError(f"request failed: {error}") from error

    if not isinstance(data, dict):
        raise GitHubAPIError("GitHub returned an unexpected response")
    return data


def fetch_languages(repo, token=None):
    """Fetch GitHub's language byte counts for one repository."""
    data = fetch_github_data(f"{repo}/languages", token)
    if any(
        not isinstance(language, str) or not isinstance(size, int)
        for language, size in data.items()
    ):
        raise GitHubAPIError("GitHub returned an unexpected language response")
    return data


def fetch_repository_size(repo, token=None):
    """Fetch GitHub's repository size in kilobytes."""
    data = fetch_github_data(repo, token)
    size = data.get("size")
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        raise GitHubAPIError("GitHub returned an unexpected repository size")
    return size


def java_percentage(languages):
    total_bytes = sum(languages.values())
    if not total_bytes:
        return "0.00%"
    return f"{languages.get('Java', 0) / total_bytes * 100:.2f}%"


def main():
    parser = argparse.ArgumentParser(
        description="Fetch Java percentages or GitHub repository sizes for a CSV."
    )
    parser.add_argument(
        "csv_path",
        nargs="?",
        type=Path,
        default=DEFAULT_CSV,
        help=f"input CSV (default: {DEFAULT_CSV})",
    )
    parser.add_argument(
        "--limit",
        type=int,
        help="process at most this many CSV rows, useful for a small test run",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help="output CSV path (default: chosen automatically beside the input CSV)",
    )
    parser.add_argument(
        "--repo-size",
        action="store_true",
        help="append GitHub's repository size in KB instead of writing Java percentages",
    )
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be a positive integer")

    default_output_name = (
        f"{args.csv_path.stem}_with_repo_size.csv"
        if args.repo_size
        else "java_percentages.csv"
    )
    output_path = args.output or args.csv_path.with_name(default_output_name)
    if output_path.resolve() == args.csv_path.resolve():
        parser.error("output path must be different from the input CSV")

    token = os.environ.get("GITHUB_TOKEN")
    processed = 0
    failed = 0
    output_rows = []
    output_header = []
    try:
        with args.csv_path.open(encoding="utf-8-sig", newline="") as csv_file:
            reader = csv.DictReader(csv_file)
            if not reader.fieldnames or "Github URL" not in reader.fieldnames:
                raise SystemExit("CSV must contain a 'Github URL' column.")
            if args.repo_size and "Repository size (KB)" in reader.fieldnames:
                raise SystemExit("CSV already contains a 'Repository size (KB)' column.")
            output_header = (
                reader.fieldnames + ["Repository size (KB)"]
                if args.repo_size
                else ["Java percentage"]
            )

            for line_number, row in enumerate(reader, start=2):
                if args.limit is not None and processed + failed >= args.limit:
                    break
                input_values = [row.get(field, "") for field in reader.fieldnames]
                try:
                    repo = repository_name(row.get("Github URL") or "")
                    print(
                        f"Fetching {repo} (CSV line {line_number})",
                        file=sys.stderr,
                        flush=True,
                    )
                    if args.repo_size:
                        result = fetch_repository_size(repo, token)
                        output_rows.append(input_values + [result])
                    else:
                        languages = fetch_languages(repo, token)
                        output_rows.append([java_percentage(languages)])
                    processed += 1
                except ValueError as error:
                    print(f"CSV line {line_number}: {error}", file=sys.stderr)
                    output_rows.append(
                        input_values + [""]
                        if args.repo_size
                        else [""]
                    )
                    failed += 1
                except GitHubAPIError as error:
                    print(
                        f"CSV line {line_number} ({row.get('Github URL', '')}): {error}",
                        file=sys.stderr,
                    )
                    output_rows.append(
                        input_values + [""]
                        if args.repo_size
                        else [""]
                    )
                    failed += 1
    except KeyboardInterrupt:
        raise SystemExit(
            "Interrupted before completion; no output file was written. "
            "Rerun the script to start again."
        )
    except OSError as error:
        raise SystemExit(f"Could not read CSV file {args.csv_path}: {error}") from error

    try:
        with output_path.open("w", encoding="utf-8-sig", newline="") as output_file:
            writer = csv.writer(output_file)
            writer.writerow(output_header)
            writer.writerows(output_rows)
    except OSError as error:
        raise SystemExit(f"Could not write output file {output_path}: {error}") from error

    print(
        f"Wrote {len(output_rows)} rows to {output_path} "
        f"({processed} processed, {failed} failed).",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()