"""Struct Review. Only the trusted base checkout runs in this process."""

import base64
import json
import os
import re
import sys
from pathlib import Path

from context import Skip, current_pr, delivery_files, digest, review_context, trigger_id
from findings import Revision, prepare
from source import moved_lines, verified_prose
from transport import GitHub, HTTPFailure, publish, read_metadata, read_result, write_inputs
from verdict import decision_hash, evaluate, md, prose_paths


MAX_INLINE = 40


def fingerprint(metadata, result=None):
    # Ordinary CI progress can change while the reviewer runs. It never grants approval.
    text = json.dumps(result)
    cited = [row for row in metadata["checks"] if row["url"] and row["url"] in text]
    # GitHub relocates thread anchors when a branch changes. The comment text,
    # authors, thread identities and resolution state are still revalidated.
    threads = [{k: v for k, v in row.items() if k not in {"line", "isOutdated"}}
               for row in metadata["threads"]]
    comments = [{k: v for k, v in note.items() if k != "updated_at"}
                if note.get("kind") == "inline" else note for note in metadata["comments"]]
    return digest({**metadata, "checks": cited, "threads": threads, "comments": comments})


def payload(revision, current, metadata, result, event_id, *, approvals=False, appendix=None, outdated=False):
    result = json.loads(json.dumps(result))
    anchors = {}
    for decision in result.get("decisions", []):
        anchors[decision["key"]] = (decision.pop("path", ""), decision.pop("line", 0))
    run_id = int(os.environ.get("GITHUB_RUN_ID", "0"))
    recommendation = evaluate(result, metadata, run_id=run_id)
    approve = approvals and recommendation["verdict"] == "APPROVE"
    adverse = approvals and recommendation["verdict"] == "REQUEST_CHANGES"
    body = recommendation["summary"]
    details = recommendation.get("details", "")
    # No workflow output or model text can supply arbitrary GitHub request fields.
    if metadata.get("summary_only"):
        revision.check_current(current)
        fields = {"commit_id": revision.head, "body": body, "comments": []}
        unplaced = []
        approve = False
    else:
        fields, unplaced = prepare(
            revision, current, metadata["files"],
            {"summary": body, "findings": recommendation["findings"]},
        )
    # Findings and questions share one budget. Keep the full verdict and history.
    comments = fields["comments"]
    if len(comments) > MAX_INLINE:
        unplaced.extend(comments[MAX_INLINE:])
        del comments[MAX_INLINE:]
    prior = {d["key"]: d for d in metadata["previous"].get("decisions", [])}
    # A new decision gets one question in a resolvable inline discussion.
    # When the anchor is unavailable, keep the question in the summary instead.
    for decision in recommendation["state"].get("decisions", []):
        if decision.get("reply_hash"):
            continue
        old = prior.get(decision["key"])
        if (
            old
            and not old.get("reply_hash")
            and decision_hash(old) == decision_hash(decision)
        ):
            continue
        path, line = anchors.get(decision["key"], ("", 0))
        if (
            type(line) != int
            or line < 1
            or path not in {f["filename"] for f in metadata["files"]}
        ):
            continue
        label = decision["id"]
        question = next(
            (s for s in (details or body).splitlines() if f"**{label}** · Should " in s), ""
        )
        if question and len(comments) == MAX_INLINE:
            located = f"{question} · {md(path)} L{line}"
            body = body.replace(question, located, 1)
            details = details.replace(question, located, 1)
        elif question:
            inline, _ = prepare(
                revision,
                current,
                metadata["files"],
                {
                    "summary": "Decision",
                    "findings": [
                        {
                            "path": path,
                            "start_line": line,
                            "line": line,
                            "body": question.removeprefix("- "),
                        }
                    ],
                },
            )
            if inline["comments"]:
                inline["comments"][0]["body"] += (
                    f"\n\n<!-- decision-v1:{decision_hash(decision)} -->"
                )
                comments.extend(inline["comments"])
                body = body.replace(question, "", 1)
    if outdated:
        # The new diff may no longer have these anchors. Keep the original
        # locations in the body and never change approval state on a push.
        approve = adverse = False
        unplaced.extend(comments)
        comments.clear()
    notes = []
    for f in unplaced:
        start, end = f.get("start_line", f["line"]), f["line"]
        span = str(end) if start == end else f"{start}–{end}"
        notes.append(f"- {md(f['path'])} L{span} — {f['body']}")
    saved = {
        "event": event_id,
        "base": revision.base,
        "head": revision.head,
        "state": recommendation["state"],
    }
    marker = base64.urlsafe_b64encode(
        json.dumps(saved, separators=(",", ":")).encode()
    ).decode()
    summary, separator, verification = body.partition("<details>")
    if notes:
        heading = "\n\n----\n\n### Additional Findings (Could Not Be Attached Inline)\n\n"
        extra = heading + "\n".join(notes)
        if details:
            details += extra
        else:
            lead, rule, explanation = summary.partition("\n\n----\n\n")
            summary = lead.rstrip() + extra + rule + explanation
    if separator:
        verification = separator + verification
    reason = recommendation.get("explanation", "")
    if outdated:
        reason = (f"Feedback on `{revision.head}` only. The PR head changed. "
                  "Request a fresh review with `/review` for the new commit.")
        summary = summary.rstrip() + "\n\n----\n\n" + reason
    elif not approvals and recommendation["verdict"] == "APPROVE":
        reason = "Automated approvals are disabled for this review."
        summary = summary.rstrip() + "\n\n----\n\n" + reason
    body = "\n\n".join(filter(None, (summary.rstrip(), verification)))
    # Placement can add notes and locations after the verification table was sized.
    if len(body.encode()) > 32_000:
        details = details or body
        body = (md(result["summary"]) + "\n\n----\n\nHuman review required. "
                "The review exceeds the comment limit. See the linked report.")
        if reason:
            body += " " + reason
        approve = False
    if details:
        if run_id <= 0 or appendix is None:
            raise ValueError("Missing destination for review overflow")
        url = f"https://github.com/{metadata['repository']}/actions/runs/{run_id}"
        body += f"\n\n[Full review details in the Actions run summary]({url})"
        appendix.append(f"## Review findings for PR #{revision.number} at `{revision.head}`\n\n"
                        + details + "\n")
    fields["body"] = f"{body}\n\n<!-- struct-review-v1:{marker} -->"
    if len(fields["body"].encode()) > 64_000:
        raise ValueError("Review exceeds the single-summary limit")
    return fields, approve, adverse


def capture(api, revision, metadata):
    """Keep GitHub's original hunks separate from the model's input files."""
    data = delivery_files(api, revision, metadata)
    pr = current_pr(api, revision.number)
    if revision != Revision.from_pr(pr):
        raise Skip("The PR changed during collection", "head")
    return {
        "pr": {
            "state": pr["state"], "number": revision.number,
            "base": {"repo": {"id": revision.repository_id}, "sha": revision.base},
            "head": {"sha": revision.head}, "changed_files": metadata.get("changed_files", pr["changed_files"]),
        },
        "placement": {k: data[k] for k in ("files", "incomplete", "summary_only") if k in data},
    }


def deliver(api, event, bot, bundle, send=publish, *, approvals=False, receipt=None, snapshot=None):
    if snapshot is None:
        revision, metadata = review_context(api, event, bot)
        snapshot = capture(api, revision, metadata), metadata
    captured, metadata = snapshot
    current = captured["pr"]
    revision = Revision.from_pr(current)
    if (revision.number != event["issue"]["number"]
            or revision.repository_id != event["repository"]["id"]
            or revision.head != metadata["head_sha"] or revision.base != metadata["base_sha"]
            or fingerprint(metadata, bundle["result"]) != bundle["fingerprint"]):
        raise Skip("Review inputs changed before delivery")
    metadata = {**metadata, **captured["placement"]}
    files = metadata["files"]
    moves = [f for f in files if "previous_filename" in f]
    if moves or sum(f["additions"] + f["deletions"] for f in files) > 1000:
        candidates = [f for f in files if prose_paths(f)]
        if candidates:
            metadata["prose_files"] = verified_prose(Path.cwd(), revision.base, revision.head, candidates)
        moves = [f for f in moves if f["filename"] not in metadata.get("prose_files", ())]
        if moves:
            metadata["moved_lines"] = moved_lines(Path.cwd(), revision.base, revision.head, moves)

    def render(outdated):
        appendix = []
        fields, approve, adverse = payload(
            revision, current, metadata, bundle["result"], trigger_id(event),
            approvals=approvals, appendix=appendix, outdated=outdated,
        )
        return fields, approve, adverse, appendix

    fields, approve, adverse, appendix = render(False)
    # Recheck after rendering. Even feedback on an older commit must still
    # have an authorized requester, current citations and a unique event.
    final_revision, latest = review_context(api, event, bot, reviewed_head=revision.head)
    if "changed_files" in metadata:
        latest = dict(latest, changed_files=metadata["changed_files"])
    if fingerprint(latest, bundle["result"]) != bundle["fingerprint"]:
        raise Skip("Review inputs changed before submission")
    live = Revision.from_pr(current_pr(api, revision.number))
    if any(r.repository_id != revision.repository_id or r.number != revision.number
           or r.base != revision.base for r in (final_revision, live)):
        raise Skip("The review target changed")
    outdated = revision.head != final_revision.head or revision.head != live.head
    if outdated:
        fields, approve, adverse, appendix = render(True)
    if appendix:
        details = "".join(appendix)
        if len(details.encode()) > 1024 * 1024:
            raise ValueError("Review details exceed the Actions step summary limit")
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as output:
            output.write(details)
    if approve:
        expected = "APPROVED"
        response = send(revision.number, fields, approve=True)
    elif adverse and metadata.get("prior_approval"):
        # A comment alone leaves a previous approval on this commit effective.
        expected = "CHANGES_REQUESTED"
        response = send(revision.number, fields, supersede=True)
    else:
        expected = "COMMENTED"
        response = send(revision.number, fields)
    if response["commit_id"] != revision.head or response["state"] != expected:
        raise ValueError("Unexpected review receipt")
    try:
        latest = current_pr(api, revision.number)
    except Skip as exc:
        raise Skip(f"Feedback was delivered. {exc}", "posted") from exc
    if not outdated and revision != Revision.from_pr(latest):
        raise Skip(
            "Feedback was delivered on a superseded commit. Review the new head.", "posted"
        )
    if receipt is not None:
        receipt(expected)
    return response["id"]


def main(stage):
    env = os.environ
    if env["STRUCT_REVIEW_MODE"] not in {"feedback", "approve"} or env["GITHUB_EVENT_NAME"] != "issue_comment":
        raise Skip("Review is disabled", "disabled")
    if env["GITHUB_RUN_ATTEMPT"] != "1":
        raise Skip("Use a new maintainer /review comment to retry")
    app_slug = env["APP_SLUG"].removesuffix("[bot]")
    if not re.fullmatch(r"[a-z0-9-]+", app_slug):
        raise ValueError("Expected the installed App slug")
    bot = app_slug + "[bot]"
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text())
    if "issue" not in event or "comment" not in event:
        raise ValueError("Mismatched event")
    api = GitHub(env.get("REVIEW_BASE", env["GITHUB_SHA"]), env["GITHUB_RUN_ID"], env.get("GH_TOKEN", ""))
    directory = Path(env["RUNNER_TEMP"])
    result_file = directory / "review.json"
    if stage == "collect":
        revision, metadata = review_context(api, event, bot)
        if env.get("REVIEW_HEAD", metadata["head_sha"]) != metadata["head_sha"]:
            raise Skip("The PR changed since authorization", "head")
        (directory / "review-placement.json").write_text(json.dumps(capture(api, revision, metadata)))
        write_inputs(metadata, directory)
        with open(env["GITHUB_OUTPUT"], "a") as output:
            print("eligible=true", file=output)
    elif stage == "validate":
        metadata = read_metadata(directory)
        result = read_result(directory / "codex-output.json", metadata)
        result_file.write_text(
            json.dumps({"fingerprint": fingerprint(metadata, result), "result": result})
        )
    elif stage == "deliver":
        if env["ISSUED_APP_SLUG"] != app_slug:
            raise ValueError("Unexpected App identity")
        def record(state):
            with open(env["GITHUB_OUTPUT"], "a") as output:
                print(f"review_state={state}", file=output)

        review_id = deliver(
            api, event, bot, json.loads(result_file.read_text()),
            approvals=env["STRUCT_REVIEW_MODE"] == "approve", receipt=record,
            snapshot=(json.loads((directory / "review-placement.json").read_text()), read_metadata(directory)),
        )
        print(f"Delivered review {int(review_id)}")
    else:
        raise ValueError("Unknown stage")


def entrypoint(stage):
    try:
        main(stage)
    except Skip as skipped:
        print(skipped)
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print(f"skip_code={skipped.code}", file=output)
    except HTTPFailure as failure:
        print(
            f"Review could not complete (HTTP {failure.status}). Human review required.",
            file=sys.stderr,
        )
        sys.exit(1)
    except Exception as failure:  # noqa: BLE001 -- do not log request or model data
        # Avoid putting model content, PR text or service response bodies in Actions logs.
        print(
            f"Review could not complete ({type(failure).__name__}). Human review required.",
            file=sys.stderr,
        )
        sys.exit(1)


if __name__ == "__main__":
    entrypoint(sys.argv[1])
