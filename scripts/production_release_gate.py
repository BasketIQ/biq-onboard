"""Admit only the immutable source of a published service release."""

import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


def validate_event(event_name, event, sha, checkout):
    if event_name != "release" or event.get("action") != "published":
        raise ValueError("Production requires a GitHub release publication event.")
    release = event.get("release", {})
    tag = release.get("tag_name", "")
    if (
        not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag)
        or release.get("draft") is not False
        or release.get("prerelease") is not False
    ):
        raise ValueError("Production requires a stable service release.")
    if not re.fullmatch(r"[0-9a-f]{40}", sha) or checkout != sha:
        raise ValueError("The checkout must match the immutable release SHA.")
    return tag


def validate_receipt(receipt, sha):
    if (
        receipt.get("source_sha") != sha
        or receipt.get("environment") != "staging"
        or receipt.get("project") != "spain-nextgen-staging"
        or receipt.get("service") != "biq-onboard-staging"
        or receipt.get("smoke_passed") is not True
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", receipt.get("image_digest", ""))
        or not re.fullmatch(r"biq-onboard-staging-[a-z0-9-]+", receipt.get("revision", ""))
        or type(receipt.get("run_id")) is not int
        or receipt["run_id"] <= 0
    ):
        raise ValueError("Release requires an exact canonical Onboard staging receipt.")


def github_api(path):
    return json.loads(subprocess.check_output(["gh", "api", path]))


def get_verified_receipt(repo, tag, sha):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        subprocess.run([
            "gh", "release", "download", tag, "--repo", repo,
            "--pattern", "deploy-receipt.json", "--dir", str(root / "release"),
        ], check=True)
        receipt = json.loads((root / "release" / "deploy-receipt.json").read_text())
        validate_receipt(receipt, sha)
        run_id = str(receipt["run_id"])
        run = github_api(f"repos/{repo}/actions/runs/{run_id}")
        if run["path"] != ".github/workflows/deploy-staging.yml" or run["conclusion"] != "success":
            raise ValueError("Staging receipt must point to a successful staging workflow.")
        subprocess.run([
            "gh", "run", "download", run_id, "--repo", repo,
            "--name", "onboard-staging-promotion-receipt", "--dir", str(root / "run"),
        ], check=True)
        trusted = json.loads((root / "run" / "deploy-receipt.json").read_text())
        if trusted != receipt:
            raise ValueError("Release receipt differs from the staging workflow artifact.")
        return trusted


def main():
    repo = os.environ["GITHUB_REPOSITORY"]
    sha = os.environ["GITHUB_SHA"]
    checkout = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    tag = validate_event(os.environ["GITHUB_EVENT_NAME"], event, sha, checkout)
    tag_commit = github_api(f"repos/{repo}/commits/{tag}")
    if tag_commit["sha"] != sha:
        raise ValueError("GitHub tag does not resolve to the published event SHA.")
    subprocess.run(["git", "merge-base", "--is-ancestor", sha, "origin/main"], check=True)
    runs = github_api(
        f"repos/{repo}/actions/workflows/ci.yml/runs?head_sha={sha}&event=push&status=success&per_page=100"
    )
    if not any(
        run["head_sha"] == sha and run["head_branch"] == "main"
        and run["event"] == "push" and run["conclusion"] == "success"
        for run in runs["workflow_runs"]
    ):
        raise ValueError("No successful main CI run for the release SHA.")
    receipt = get_verified_receipt(repo, tag, sha)
    with Path(os.environ["GITHUB_ENV"]).open("a") as environment:
        environment.write(f"SERVICE_RELEASE_DIGEST={receipt['image_digest']}\n")
    print(f"Published release {tag} refers to main CI source {sha} and staging run {receipt['run_id']}.")


if __name__ == "__main__":
    main()
