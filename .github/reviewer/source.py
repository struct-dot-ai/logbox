"""Bind direct Git inspection to the authorized revision without checking out the PR."""

import json
import os
import re
import subprocess
from pathlib import Path

from findings import SHA
from mapper import map_changes


class StaleRevision(ValueError):
    """The requested head changed after metadata collection."""


# Treat active markup, scripts and executable documentation directives
# conservatively even when they are outside the GitHub patch.
ACTIVE = re.compile(
    rb"^\s*(?:#!|(?:import|export)\b|\.\.\s+(?:raw|include|exec|code-cell)::)"
    rb"|<[a-z!/]|[{}]|\x00", re.I,
)


def verified_prose(root, base, head, candidates):
    try:
        return inspect_prose(root, base, head, candidates)
    except (OSError, subprocess.CalledProcessError):
        # An unavailable comparison grants no exemption. Still deliver findings.
        return set()


def inspect_prose(root, base, head, candidates):
    """Verify regular, non-executable docs blobs on both sides of the PR."""
    if not SHA.fullmatch(base) or not SHA.fullmatch(head):
        raise ValueError("Invalid review revision")

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root)

    def tree(revision):
        blobs = {}
        for entry in git("ls-tree", "-rz", revision, "--", "docs/").split(b"\0"):
            if entry.startswith(b"100644 blob "):
                info, name = entry.split(b"\t", 1)
                blobs[name] = info.split()[-1].decode("ascii")
        return blobs

    checked = {}

    def prose(blobs, path):
        oid = blobs.get(path.encode())
        if not oid:
            return False
        if oid not in checked:
            # Read the raw blob. Never check out the proposal or apply filters.
            with subprocess.Popen(["git", "cat-file", "blob", oid], cwd=root,
                                  stdout=subprocess.PIPE) as process:
                for line in process.stdout:
                    if ACTIVE.search(line):
                        checked[oid] = False
                        break
                else:
                    checked[oid] = process.wait() == 0
        return checked[oid]

    before = tree(git("merge-base", base, head).strip().decode("ascii"))
    after = tree(head)
    verified = set()
    for file in candidates:
        name, status = file["filename"], file["status"]
        old = file.get("previous_filename", name)
        if status != "added" and not prose(before, old):
            continue
        if status != "removed" and not prose(after, name):
            continue
        verified.add(name)
    return verified


def moved_lines(root, base, head, moves):
    """Measure both raw blobs without checking out the proposal."""
    if not SHA.fullmatch(base) or not SHA.fullmatch(head):
        raise ValueError("Invalid review revision")

    def count(revision, path):
        with subprocess.Popen(
            ["git", "cat-file", "blob", f"{revision}:{path}"], cwd=root,
            stdout=subprocess.PIPE,
        ) as process:
            lines = sum(1 for _ in process.stdout)
            if process.wait():
                raise OSError("Cannot read moved blob")
            return lines

    measured = {}
    try:
        before = subprocess.check_output(
            ["git", "merge-base", base, head], cwd=root
        ).strip().decode("ascii")
    except (OSError, subprocess.CalledProcessError):
        return measured
    for file in moves:
        name = file["filename"]
        try:
            measured[name] = max(count(before, file["previous_filename"]), count(head, name))
        except (OSError, ValueError):
            continue  # Missing measurements hold approval without losing findings.
    return measured


def matches_comparison(raw, files):
    """Compare GitHub placement data with the counts on the reviewed Git objects."""
    remaining = {f["filename"]: f for f in files}
    records = iter(raw.rstrip(b"\0").split(b"\0"))
    try:
        for entry in records:
            additions, deletions, name = entry.split(b"\t", 2)
            previous = None
            if not name:  # With -z Git gives a rename two separate path fields.
                previous, name = next(records).decode(), next(records)
            item = remaining.pop(name.decode())
            if (item.get("previous_filename") != previous or
                    (item["additions"], item["deletions"]) != (int(additions), int(deletions))):
                return False
    except (KeyError, ValueError, StopIteration):
        return False
    return not remaining


def prepare_source(root, directory):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root)

    metadata = json.loads((directory / "pr.json").read_text())
    base, head = metadata["base_sha"], metadata["head_sha"]
    for ref, expected in (("HEAD", base), ("refs/remotes/pr/head", head)):
        if not SHA.fullmatch(expected):
            raise ValueError("Invalid review revision")
        if git("rev-parse", "--verify", ref).strip().decode() != expected:
            raise StaleRevision("Review revision changed. Request a fresh review.")

    # Include both paths of moves. Only trusted base files supply mappings.
    comparison = f"{base}...{head}"
    raw = git("diff", "--no-ext-diff", "--no-textconv", "--no-renames",
              "--name-only", "-z", comparison, "--")
    paths = raw.decode().rstrip("\0").split("\0")
    if not raw:
        raise ValueError("Empty comparison")
    # The PR files API follows live main. If it moved during collection,
    # never use a smaller comparison to qualify this review for approval.
    placement = directory / "review-placement.json"
    if placement.exists():
        saved = json.loads(placement.read_text())
        data = saved["placement"]
        captured = {f["filename"] for f in data["files"]}
        captured.update(f["previous_filename"] for f in data["files"] if "previous_filename" in f)
        if set(paths) != captured:
            # A pinned location may have vanished from the live file list.
            # Preserve all findings and their locations in the review body.
            data.update(incomplete=True, summary_only=True, files=[], pinned_paths=paths)
            placement.write_text(json.dumps(saved))
        elif not data.get("incomplete"):
            stats = git("diff", "--no-ext-diff", "--no-textconv", "--find-renames",
                        "--numstat", "-z", comparison, "--")
            if not matches_comparison(stats, data["files"]):
                data["incomplete"] = True
                placement.write_text(json.dumps(saved))
    (directory / "mapping.json").write_text(json.dumps(map_changes(root, paths), indent=2))
    with (directory / "review-prompt.md").open("a") as prompt:
        prompt.write(
            f"\nGitHub metadata directory: {directory}\n"
            f"Base: {base}\nHead: {head}\n"
            f"git log --oneline {base}..{head} --\n"
            f"git diff --no-ext-diff --no-textconv {comparison} --\n"
        )


if __name__ == "__main__":
    try:
        prepare_source(Path.cwd(), Path(os.environ["RUNNER_TEMP"]))
    except StaleRevision as stale:
        print(stale)
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print("skip_code=head", file=output)
    else:
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print("current=true", file=output)
