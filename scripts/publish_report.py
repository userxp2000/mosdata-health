#!/usr/bin/env python3
"""Publish a dataset health report to the `reports` branch.

data.mos.ru geo-filters GitHub-hosted runners, so the report is generated on a
machine that can reach the portal. This script runs `mosdata-health check`,
then commits the report to a standalone `reports` branch (reports only, no
code) so that `main` stays free of bot commits.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATASET = "62743"
DEFAULT_BRANCH = "reports"
FALLBACK_NAME = "mosdata-health"
FALLBACK_EMAIL = "mosdata-health@users.noreply.github.com"


def run(args: list[str], cwd: Path, capture: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=capture,
        check=False,
    )


def git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return run(["git", *args], cwd=cwd)


def git_config(cwd: Path, key: str, fallback: str) -> str:
    return git(cwd, "config", "--get", key).stdout.strip() or fallback


def generate_report(dataset_id: str, output: Path) -> None:
    print(f"Running mosdata-health check {dataset_id}...")
    proc = run(
        [sys.executable, "-m", "mosdata_health.cli", "check", dataset_id, "--output", str(output)],
        cwd=REPO_ROOT,
        capture=False,
    )
    if proc.returncode != 0:
        raise SystemExit(f"mosdata-health check failed with exit code {proc.returncode}")
    if not output.is_file():
        raise SystemExit(f"Report was not written: {output}")


def publish_report(report: Path, dataset_id: str, branch: str, remote: str) -> None:
    remote_url = git(REPO_ROOT, "remote", "get-url", remote).stdout.strip()
    if not remote_url:
        raise SystemExit(f"Git remote {remote!r} is not configured")

    name = git_config(REPO_ROOT, "user.name", FALLBACK_NAME)
    email = git_config(REPO_ROOT, "user.email", FALLBACK_EMAIL)
    message = f"chore: health report for {dataset_id} ({datetime.now(UTC).strftime('%Y-%m-%d')})"

    with tempfile.TemporaryDirectory(prefix="mosdata-reports-") as tmp:
        work = Path(tmp)
        git(work, "init", "-q")
        git(work, "config", "core.autocrlf", "false")
        git(work, "remote", "add", "origin", remote_url)

        if git(work, "fetch", "--depth=1", "origin", branch).returncode == 0:
            git(work, "checkout", "-q", "-B", branch, "FETCH_HEAD")
        else:
            git(work, "checkout", "-q", "--orphan", branch)

        target = work / "reports" / f"{dataset_id}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        # Normalize line endings so the report is identical on Windows and Linux.
        target.write_text(report.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
        git(work, "add", f"reports/{dataset_id}.md")

        if git(work, "diff", "--cached", "--quiet").returncode == 0:
            print("Report is unchanged, nothing to commit.")
            return

        git(
            work,
            "-c",
            f"user.name={name}",
            "-c",
            f"user.email={email}",
            "commit",
            "-q",
            "-m",
            message,
        )
        push = git(work, "push", "origin", branch)
        if push.returncode != 0:
            raise SystemExit(f"git push failed:\n{push.stderr.strip()}")
        print(f"Pushed reports/{dataset_id}.md to {branch}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default=DEFAULT_DATASET, help="dataset id (default: 62743)")
    parser.add_argument("--branch", default=DEFAULT_BRANCH, help="target branch (default: reports)")
    parser.add_argument("--remote", default="origin", help="git remote name (default: origin)")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="mosdata-report-") as tmp:
        report = Path(tmp) / f"report_{args.dataset}.md"
        generate_report(args.dataset, report)
        publish_report(report, args.dataset, args.branch, args.remote)


if __name__ == "__main__":
    main()
