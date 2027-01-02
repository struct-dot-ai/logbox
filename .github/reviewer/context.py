"""Authenticate the request and capture GitHub metadata for a read-only Git review."""

import base64
import hashlib
import json
import re

from findings import Revision, SHA

REPOSITORY = "struct-dot-ai/logbox"
MAINTAINERS = {"admin", "maintain"}
TRUSTED = MAINTAINERS | {"write"}
MARKER = re.compile(r"<!-- struct-review-v1:([A-Za-z0-9_-]+=*) -->$")
COMMAND = re.compile(rf"/review(?: ({SHA.pattern}))?")


class Skip(Exception):
    """A legitimate event for which no paid review is needed."""

    def __init__(self, message, code="inputs"):
        super().__init__(message)
        self.code = code


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def history(body):
    match = MARKER.search(body.strip())
    return json.loads(base64.urlsafe_b64decode(match[1])) if match else None


def trigger_id(event):
    return f"command-{event['repository']['id']}-{event['issue']['number']}-{int(event['comment']['id'])}"


def ready_pr(api, number):
    pr = api.get(f"pulls/{number}")
    if (pr["base"]["ref"] != "main" or pr["number"] != number
            or pr["draft"] or pr["state"] != "open"):
        raise Skip("Not an open, ready PR to main", "inactive")
    return pr


def current_pr(api, number):
    """Keep the trusted checkout fixed while main advances."""
    pr = ready_pr(api, number)
    return {**pr, "base": {**pr["base"], "sha": api.base}}


def requester(api, event):
    repo = event["repository"]
    if repo["full_name"] != REPOSITORY or repo["default_branch"] != "main":
        raise Skip("Unsupported repository or default branch")
    if "issue" not in event or "comment" not in event:
        raise Skip("A maintainer request is required")
    # A bare request reviews the current head at collection. A pinned
    # request additionally rejects pushes queued before collection.
    request = COMMAND.fullmatch(event["comment"]["body"].strip())
    if (
        "pull_request" not in event["issue"]
        or event["action"] != "created"
        or not request
        or event["comment"]["user"]["id"] != event["sender"]["id"]
    ):
        raise Skip("Expected /review with an optional full PR head SHA")
    number = event["issue"]["number"]
    requested_head = request[1]
    if type(number) is not int or number <= 0:
        raise ValueError("Invalid pull request number")

    roles = {}

    def role(user):
        if user["type"] != "User":
            return None
        login = user["login"]
        if not re.fullmatch(r"[a-zA-Z0-9-]+", login):
            return None
        if login not in roles:
            record = api.get(f"collaborators/{login}/permission")
            roles[login] = (record.get("user") or {}).get("id"), record.get("role_name")
        actor_id, name = roles[login]
        return name if actor_id == user["id"] else None

    # GitHub records the client App even when it acts as a user.
    # Check the attributed user and current role for each operation.
    if role(event["sender"]) not in MAINTAINERS:
        raise Skip("Only a maintainer may request a paid review", "authority")
    return number, requested_head, role


def authorize(api, event, *, progress=False, reviewed_head=None):
    number, requested_head, role = requester(api, event)
    pr = ready_pr(api, number) if progress else current_pr(api, number)
    revision = Revision.from_pr(pr)
    if revision.repository_id != event["repository"]["id"]:
        raise Skip("Unexpected repository")
    # At delivery a pinned command must still match the commit we analyzed.
    # A later push changes the allowed review event, never the target.
    if requested_head is not None and requested_head != (reviewed_head or revision.head):
        raise Skip("The event is stale", "head")
    return pr, revision, role


def review_context(api, event, bot, *, reviewed_head=None):
    pr, revision, role = authorize(api, event, reviewed_head=reviewed_head)
    number = revision.number
    evidence_head = reviewed_head or revision.head
    trusted = bool(
        (pr["head"].get("repo") or {}).get("id") == revision.repository_id
        and role(pr["user"]) in TRUSTED
    )

    reviews = api.pages(f"pulls/{number}/reviews")
    previous = {}
    prior_id = 0
    approved = False
    for review in sorted(reviews, key=lambda x: x["id"]):
        if (
            not review["user"]
            or review["user"]["type"] != "Bot"
            or review["user"]["login"] != bot
            or review["state"] not in {"COMMENTED", "APPROVED", "DISMISSED", "CHANGES_REQUESTED"}
        ):
            continue
        if review.get("commit_id") == evidence_head and review["state"] != "COMMENTED":
            approved = review["state"] == "APPROVED"
        saved = history(review["body"] or "")
        if saved:
            previous = saved["state"]
            prior_id = review["id"]
            if saved["event"] == trigger_id(event):
                raise Skip("Review already delivered")

    discussion = []
    inline = api.pages(f"pulls/{number}/comments")
    questions = {}
    for note in inline:
        if (note["user"] or {}).get("type") == "Bot" and note["user"]["login"] == bot:
            match = re.search(
                r"<!-- decision-v1:([0-9a-f]{64}) -->$", note["body"].strip()
            )
            if match:
                questions[note["id"]] = match[1]
    notes = [
        ("issue", api.pages(f"issues/{number}/comments")),
        ("inline", inline),
        ("review", reviews),
    ]
    for kind, note in ((kind, row) for kind, group in notes for row in group):
        user = note["user"]
        if (
            not user
            or not note["body"]
            or (user["login"] == "github-actions[bot]" and user["type"] == "Bot"
                and note["body"].endswith("<!-- struct-review-status -->"))
            or note["body"].strip() == "/review"
            or COMMAND.fullmatch(note["body"].strip())
        ):
            continue
        # Confirming intent is separate from approving code. The author may
        # confirm a decision under the same role and identity checks as anyone else.
        # Association describes the relationship reported on the comment.
        # Use the authenticated account ID and current role for authorization.
        can_confirm = role(user) in MAINTAINERS
        body = note["body"]
        # Supply the original question alongside replies and the visible review
        # alongside its structured history. Strip only our machine-only trailer.
        if user["type"] == "Bot" and user["login"] == bot:
            body = MARKER.sub("", body.strip()).rstrip()
        discussion.append(
            {
                "id": note["id"],
                "author": user["login"],
                "body": body,
                "url": note.get("html_url", ""),
                "maintainer": can_confirm,
                "kind": kind,
                "in_reply_to_id": note.get("in_reply_to_id"),
                "decision_hash": questions.get(note.get("in_reply_to_id"), ""),
                "review_id": note.get("pull_request_review_id"),
                # GitHub may remap an inline thread onto a later push.
                "commit_id": note.get("original_commit_id") or note.get("commit_id"),
                "created_at": note.get("created_at") or note.get("submitted_at"),
                "updated_at": note.get("updated_at") or note.get("submitted_at"),
            }
        )
    # IDs for issue comments, review replies and reviews are separate sequences,
    # so uniqueness holds per (kind, id) channel pair.
    if len({(n["kind"], n["id"]) for n in discussion}) != len(discussion):
        raise ValueError("Ambiguous discussion IDs")
    threads, metadata = api.discussion(number)
    # A PR can be edited by someone other than its author. Cross-check
    # the body and editor against GitHub, never a name quoted in the text.
    maintainer_description = (
        bool(pr["body"])
        and metadata.get("body") == pr["body"]
        and "lastEditedAt" in metadata
        and (metadata["lastEditedAt"] is None and metadata.get("editor") is None
             or (metadata.get("editor") or {}).get("databaseId") == pr["user"]["id"])
        and role(pr["user"]) in MAINTAINERS
    )
    context = dict(
        repository=REPOSITORY,
        number=number,
        base_sha=revision.base,
        head_sha=evidence_head,
        author=pr["user"]["login"],
        trusted=trusted,
        title=pr["title"],
        description=pr["body"] or "",
        maintainer_description=maintainer_description,
        changed_files=pr["changed_files"],
        previous=previous,
        comments=discussion,
        prior_review_id=prior_id,
        prior_approval=approved,
        threads=threads,
        checks=api.checks(evidence_head),
    )
    if reviewed_head is None:
        revision.check_current(current_pr(api, number))
    return revision, context


def delivery_files(api, revision, metadata):
    """Use GitHub's hunks only for inline placement and approval validation."""
    # GitHub returns at most 3,000 files. Never anchor or approve against a subset.
    files = api.pages(f"pulls/{revision.number}/files") if metadata["changed_files"] <= 3000 else []
    if not files or len(files) != metadata["changed_files"]:
        return dict(metadata, files=[], incomplete=True, summary_only=True)
    return dict(metadata, files=files, incomplete=any(not f.get("patch") for f in files))
