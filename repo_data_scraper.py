#!/usr/bin/env python3
"""Write Java language percentages for repositories in a CSV."""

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


def fetch_languages(repo, token=None):
    """Fetch GitHub's language byte counts for one repository."""
    request = Request(
        f"{GITHUB_API}/{repo}/languages",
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

    if not isinstance(data, dict) or any(
        not isinstance(language, str) or not isinstance(size, int)
        for language, size in data.items()
    ):
        raise GitHubAPIError("GitHub returned an unexpected language response")
    return data


def java_percentage(languages):
    total_bytes = sum(languages.values())
    if not total_bytes:
        return "0.00%"
    return f"{languages.get('Java', 0) / total_bytes * 100:.2f}%"


def main():
    parser = argparse.ArgumentParser(
        description="Write a one-column CSV of Java percentages for repositories."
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
        help="output CSV path (default: java_percentages.csv beside the input CSV)",
    )
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be a positive integer")

    output_path = args.output or args.csv_path.with_name("java_percentages.csv")
    if output_path.resolve() == args.csv_path.resolve():
        parser.error("output path must be different from the input CSV")

    token = os.environ.get("GITHUB_TOKEN")
    processed = 0
    failed = 0
    percentages = []
    try:
        with args.csv_path.open(encoding="utf-8-sig", newline="") as csv_file:
            reader = csv.DictReader(csv_file)
            if not reader.fieldnames or "Github URL" not in reader.fieldnames:
                raise SystemExit("CSV must contain a 'Github URL' column.")

            for line_number, row in enumerate(reader, start=2):
                if args.limit is not None and processed + failed >= args.limit:
                    break
                try:
                    repo = repository_name(row.get("Github URL") or "")
                    print(
                        f"Fetching {repo} (CSV line {line_number})",
                        file=sys.stderr,
                        flush=True,
                    )
                    languages = fetch_languages(repo, token)
                    percentages.append([java_percentage(languages)])
                    processed += 1
                except ValueError as error:
                    print(f"CSV line {line_number}: {error}", file=sys.stderr)
                    percentages.append([""])
                    failed += 1
                except GitHubAPIError as error:
                    print(
                        f"CSV line {line_number} ({row.get('Github URL', '')}): {error}",
                        file=sys.stderr,
                    )
                    percentages.append([""])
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
            writer.writerow(["Java percentage"])
            writer.writerows(percentages)
    except OSError as error:
        raise SystemExit(f"Could not write output file {output_path}: {error}") from error

    print(
        f"Wrote {len(percentages)} rows to {output_path} "
        f"({processed} processed, {failed} failed).",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()