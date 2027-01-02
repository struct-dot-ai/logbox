"""Validate review results against one GitHub PR snapshot. No API access."""

import re
from dataclasses import dataclass

HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: .*)?")
SHA = re.compile("[0-9a-f]{40}")


@dataclass(frozen=True)
class Revision:
    repository_id: int
    number: int
    base: str
    head: str

    @classmethod
    def from_pr(cls, pr):
        revision = cls(
            pr["base"]["repo"]["id"], pr["number"], pr["base"]["sha"], pr["head"]["sha"]
        )
        if not SHA.fullmatch(revision.head) or not SHA.fullmatch(revision.base):
            raise ValueError("Expected full commit IDs")
        return revision

    def check_current(self, pr):
        if pr["state"] != "open" or self != Revision.from_pr(pr):
            raise ValueError("The reviewed pull request changed or closed")


def right_hunks(patch):
    """Return complete right-side hunk intervals and the additions in each."""
    if not patch:
        return []
    hunks = []
    old = new = 0
    start = cursor = None
    additions = set()
    for line in patch.rstrip("\n").split("\n"):
        header = HUNK.fullmatch(line)
        if header:
            if old or new:
                return []
            old = int(header[2] or 1)
            new = int(header[4] or 1)
            start = cursor = int(header[3])
            additions = set()
        elif line == r"\ No newline at end of file":
            continue
        elif start is None or not line or line[0] not in " +-":
            return []
        else:
            if line[0] == "+":
                additions.add(cursor)
            if line[0] != "+":
                old -= 1
            if line[0] != "-":
                new -= 1
                cursor += 1
            if old < 0 or new < 0:
                return []
            if not old and not new:
                if additions:
                    hunks.append((start, cursor, additions))
                start = None
    return [] if old or new else hunks


def prepare(revision, current, files, result):
    """Return review fields and unplaced findings without choosing a verdict."""
    revision.check_current(current)
    if set(result) != {"summary", "findings"} or not isinstance(
        result["findings"], list
    ):
        raise ValueError("Expected a structured review")
    if not isinstance(result["summary"], str) or not result["summary"].strip():
        raise ValueError("Empty review summary")
    hunks = {f["filename"]: right_hunks(f.get("patch")) for f in files}
    if len(hunks) != len(files) or len(files) != current["changed_files"]:
        raise ValueError("Expected the complete changed-file list")
    comments, unplaced = [], []
    for item in result["findings"]:
        if set(item) != {"path", "start_line", "line", "body"}:
            raise ValueError("Unexpected finding fields")
        path, start, end, body = (
            item[k] for k in ("path", "start_line", "line", "body")
        )
        if not isinstance(body, str) or not body.strip() or path not in hunks:
            raise ValueError("Empty finding or unknown file")
        if type(start) is not int or type(end) is not int or not 1 <= start <= end:
            raise ValueError("Invalid finding range")
        if not any(
            lo <= start <= end < hi and end in added for lo, hi, added in hunks[path]
        ):
            unplaced.append(item)
            continue
        comment = {"path": path, "body": body, "line": end, "side": "RIGHT"}
        if start < end:
            comment.update(start_line=start, start_side="RIGHT")
        comments.append(comment)
    return {
        "commit_id": revision.head,
        "body": result["summary"],
        "comments": comments,
    }, unplaced
