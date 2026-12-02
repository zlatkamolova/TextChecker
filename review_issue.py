"""Publish certificate IDs and verdicts to a single rolling review issue."""

from datetime import datetime, timezone
import json
import os
import re
import subprocess

TITLE = "За ръчен преглед"
ROW = re.compile(r"- (\d+) — (rejected|unsure)")


def gh(*args, body=None):
    return subprocess.run(
        ["gh", *args], input=body, text=True, capture_output=True, check=True
    ).stdout


def main():
    today = datetime.now(timezone.utc).date().isoformat()
    repo = os.environ["GITHUB_REPOSITORY"]
    entries = json.loads(os.environ["REVIEW"])
    pages = json.loads(gh("api", "--paginate", "--slurp",
                          f"repos/{repo}/issues?state=all&per_page=100"))
    issue = next((entry for page in pages for entry in page
                  if entry["title"] == TITLE and "pull_request" not in entry), None)
    if issue:
        lines = (issue["body"] or "").splitlines()
        if lines and lines[0] == today:
            entries = dict(ROW.findall(issue["body"])) | entries
    rows = [f"- {key} — {entries[key]}" for key in sorted(entries, key=int)]
    body = "\n".join([today, "", *rows, ""])
    if issue:
        number = str(issue["number"])
        gh("issue", "edit", number, "--repo", repo, "--body-file", "-", body=body)
        if issue["state"] == "closed":
            gh("issue", "reopen", number, "--repo", repo)
    else:
        gh("issue", "create", "--repo", repo, "--title", TITLE, "--body-file", "-", body=body)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        raise SystemExit("Обновяването на issue за ръчен преглед е неуспешно.") from None
