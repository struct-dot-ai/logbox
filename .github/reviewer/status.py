"""Report review progress from isolated jobs with no model or App credentials."""

import json
import os
import re
from pathlib import Path
import subprocess
import sys

from context import REPOSITORY, Skip, authorize, requester
from findings import SHA
from transport import GitHub


def change(method, path, **data):
    args = ["gh", "api", "-X", method, f"repos/{REPOSITORY}/{path}"]
    if data:
        args += ["--input", "-"]
    response = subprocess.run(args, input=json.dumps(data), text=True, capture_output=True, timeout=30)
    if response.returncode:
        # Never print raw API output. Keep the status for diagnosing failed writes.
        code = re.search(r"\(HTTP ([1-5][0-9]{2})\)", response.stderr)
        suffix = f" (HTTP {code[1]})" if code else ""
        raise RuntimeError(f"GitHub could not update {path}{suffix}")
    return json.loads(response.stdout or "{}")


REASONS = {
    "head": "The requested commit is no longer the PR head.",
    "inactive": "The PR is closed, a draft, or no longer targets main.",
    "workflow": "The workflow changed or main was rewritten.",
    "authority": "The requester no longer has maintainer access.",
    "inputs": "The PR or its review inputs changed.",
    "disabled": "Review is disabled.",
    "cancelled": "The job was cancelled or superseded.",
    "posted": "Feedback was posted, but the revision changed before the final check.",
}


def skipped(number, comment, url, code):
    # Only fixed messages from trusted workflow code go into public comments.
    reason = REASONS.get(code, "No review receipt was recorded.")
    title = "Review superseded" if code == "posted" else "Review skipped"
    retry = "" if code in {"disabled", "inactive"} else " Request a fresh pass with `/review` if needed."
    change("POST", f"issues/{int(number)}/comments",
           body=f"{title} for [this request](https://github.com/{REPOSITORY}/pull/{int(number)}"
                f"#issuecomment-{int(comment)}). {reason}{retry} [Run details]({url})."
                "\n\n<!-- struct-review-status -->")


def begin(api, event, url, emit=lambda **values: None):
    try:
        _, revision, _ = authorize(api, event, progress=True)
    except Skip as exc:
        # Only reached after verifying the command and the current maintainer.
        if exc.code in {"head", "inactive"}:
            skipped(event["issue"]["number"], event["comment"]["id"], url, exc.code)
        return {}
    result = {"head": revision.head}
    try:
        # Scope reactions to the triggering comment so simultaneous reviews
        # cannot clear one another's progress.
        path = f"issues/comments/{int(event['comment']['id'])}/reactions"
        reaction = change("POST", path, content="eyes")
        if reaction.get("id"):
            result["reaction"] = int(reaction["id"])
    except (RuntimeError, subprocess.TimeoutExpired):
        print("::warning::Could not add the review reaction")
        number = int(event["issue"]["number"])
        comment = int(event["comment"]["id"])
        try:
            change("POST", f"issues/{number}/comments",
                   body=f"Accepted [this request](https://github.com/{REPOSITORY}/pull/{number}"
                        f"#issuecomment-{comment}) for `{revision.head[:12]}`. [Track the run]({url})."
                        "\n\n<!-- struct-review-status -->")
        except (RuntimeError, subprocess.TimeoutExpired):
            print("::warning::Could not acknowledge the request. See the PR Review check")
    emit(target=revision.head, reaction=result.get("reaction", ""))
    return result


def recover_check(env, url):
    # A runner can die after the API creates a check and before it exports
    # the ID. Match only this workflow run's check on the authorized SHA.
    for page in range(1, 11):
        rows = change("GET", f"commits/{env['TARGET']}/check-runs"
                      f"?check_name=PR%20Review&filter=all&per_page=100&page={page}")["check_runs"]
        for row in rows:
            if (row["app"]["id"] == 15368 and row["details_url"] == url
                    and row["head_sha"] == env["TARGET"] and row["name"] == "PR Review"):
                return int(row["id"])
        if len(rows) < 100:
            break
    return None


def clear_reaction(reactions, reaction_id):
    if reaction_id:
        change("DELETE", f"{reactions}/{int(reaction_id)}")
        return
    # GitHub allows one eyes reaction per account on this comment.
    page = 1
    while True:
        rows = change("GET", f"{reactions}?content=eyes&per_page=100&page={page}")
        for row in rows:
            if (row.get("user") or {}).get("login") == "github-actions[bot]":
                change("DELETE", f"{reactions}/{int(row['id'])}")
                return
        if len(rows) < 100:
            return
        page += 1


def finish(number, url, env):
    issue = f"issues/{number}"
    state = env["REVIEW_STATE"]
    results = (env.get("BEGIN_RESULT", "success"), env["JOB_RESULT"])
    failed = "failure" in results
    # A receipt may have been exported before GitHub cancelled the job.
    delivered = (results == ("success", "success")
                 and state in {"APPROVED", "COMMENTED", "CHANGES_REQUESTED"})
    outcome = "failure" if failed else "success" if delivered else "cancelled"
    try:
        check = int(env["CHECK_ID"]) if env.get("CHECK_ID") else None
        if not check and env.get("TARGET"):
            check = recover_check(env, url)
        if check:
            change("PATCH", f"check-runs/{check}", status="completed", conclusion=outcome)
    finally:
        reactions = f"issues/comments/{int(env['COMMENT_ID'])}/reactions"
        try:
            clear_reaction(reactions, env.get("REACTION_ID"))
        except (RuntimeError, subprocess.TimeoutExpired):
            print("::warning::Could not clear the review reaction")
        # Startup can fail before GitHub allocates a check.
        if failed:
            change("POST", f"{issue}/comments",
                   body=f"⚠️ PR review failed. Check the [workflow logs]({url}).\n\n<!-- struct-review-status -->")
        elif not delivered:
            reason = "cancelled" if "cancelled" in results else env.get("SKIP_CODE")
            skipped(number, env["COMMENT_ID"], url, reason)
    if delivered:
        if state == "APPROVED":
            # Historical audit label. The GitHub review on the current SHA is authoritative.
            try:
                change("POST", "labels", name="ai-approved", color="0E8A16",
                       description="Received an automated approval. Check the reviewed commit.")
            except RuntimeError:
                # Already present, or unavailable. Attaching the label must succeed.
                pass
            change("POST", f"{issue}/labels", labels=["ai-approved"])
        try:
            change("POST", reactions, content="+1")
        except (RuntimeError, subprocess.TimeoutExpired):
            # The verified receipt is authoritative even when reactions are unavailable.
            print("::warning::Could not acknowledge the delivered review")


def main(stage):
    env = os.environ
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text())
    url = f"https://github.com/{REPOSITORY}/actions/runs/{int(env['GITHUB_RUN_ID'])}"
    if event["repository"]["full_name"] != REPOSITORY or env["GITHUB_RUN_ATTEMPT"] != "1":
        raise ValueError("Unexpected repository or replay")
    if stage == "progress":
        target = env["TARGET"]
        if not SHA.fullmatch(target):
            raise ValueError("Invalid target")
        check = change("POST", "check-runs", name="PR Review", head_sha=target,
                       status="in_progress", details_url=url)
        with open(env["GITHUB_OUTPUT"], "a") as output:
            print(f"check={int(check['id'])}", file=output)
    elif stage == "begin":
        api = GitHub(env["GITHUB_SHA"], env["GITHUB_RUN_ID"], env["GH_TOKEN"])
        def emit(**values):
            with open(env["GITHUB_OUTPUT"], "a") as output:
                for key, value in values.items():
                    print(f"{key}={value}", file=output)
        begin(api, event, url, emit)
    elif stage == "finish":
        if not env.get("TARGET"):
            # No target means progress could not start. Revalidate before
            # clearing the reaction or reporting a startup failure.
            authorized = False
            try:
                api = GitHub(env["GITHUB_SHA"], env["GITHUB_RUN_ID"], env["GH_TOKEN"])
                requester(api, event)
                authorized = True
            except Skip:
                return
            finally:
                # A role change or failed permission read must not strand
                # the owned reaction. Keep transport errors visible to Actions.
                if not authorized:
                    try:
                        clear_reaction(f"issues/comments/{int(event['comment']['id'])}/reactions", None)
                    except (RuntimeError, subprocess.TimeoutExpired):
                        print("::warning::Could not clear the review reaction")
        finish(int(event["issue"]["number"]), url, env)


if __name__ == "__main__":
    main(sys.argv[1])
