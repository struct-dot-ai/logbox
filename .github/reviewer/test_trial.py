"""Synthetic round trip through collection, evaluation and delivery. Run to print both reviews."""

import unittest

import context
import run
from test_review import BOT, FILE, HEAD, OWNER, Service, command
from test_verdict import NATURAL, OBSERVATION, cell, live_detail, sample_result


def trial():
    api = Service()
    event = command()
    event["comment"]["id"] = 79
    results = []
    row = sample_result()
    row["summary"] = "Shutdown now accepts a timeout override."
    choice = {
        "key": "timeout",
        "kind": "product",
        "title": "Timeout",
        "before": "Fixed at five seconds",
        "after": "Configurable timeout, default 5 seconds",
        "confirmation_comment_id": 0,
        "confirmation_kind": "",
        "confirmation_quote": "",
        "path": FILE["filename"],
        "line": 6,
    }
    row["decisions"] = [choice]
    requirement = row["requirements"][0]
    requirement.update(
        change="changed",
        decision_key="timeout",
        code=cell("covered", "src/task.py uses the supplied timeout when set."),
        product=cell(
            "updated", "The shutdown guide documents the override and default."
        ),
        live=cell(
            "missing",
            "Install this SDK and delay the receiver for ten seconds. "
            "Check that shutdown without an override returns within five seconds.",
        ),
    )

    row["findings"] = [dict(
        key="missing-install", severity="WARNING", path="", start_line=0, line=0,
        body="Verify the installed SDK with a delayed receiver.",
    )]

    def send(number, fields):
        results.append(fields)
        review = {
            **fields,
            "id": len(results),
            "user": {"type": "Bot", "login": BOT, "id": 15},
            "state": "COMMENTED",
        }
        api.rows["pulls/3/reviews"].append(review)
        for comment in fields["comments"]:
            api.rows["pulls/3/comments"].append(
                {**comment, "id": 30, "user": review["user"]}
            )
        return review

    def deliver(trigger):
        _, packet = context.review_context(api, trigger, BOT)
        run.deliver(
            api,
            trigger,
            BOT,
            {"fingerprint": run.fingerprint(packet, row), "result": row},
            send,
        )

    deliver(event)
    api.rows["pulls/3/comments"].append(
        {
            "id": 31,
            "user": OWNER,
            "author_association": "MEMBER",
            "in_reply_to_id": 30,
            "body": NATURAL,
            "html_url": f"https://github.com/{context.REPOSITORY}/pull/3#discussion_r31",
            "created_at": "2026-01-01T11:00:00Z",
            "updated_at": "2026-01-01T11:00:00Z",
            "commit_id": HEAD,
            "pull_request_review_id": 8,
        }
    )
    api.pr["body"] = (
        f"Delayed the receiver for 10 s.\nInstalled the candidate built at {HEAD}. {OBSERVATION}"
    )
    choice.update(confirmation_comment_id=31, confirmation_kind="inline", confirmation_quote=NATURAL)
    requirement["live"] = cell("pass", live_detail())
    row["findings"] = []
    deliver(command())
    return results


class Trial(unittest.TestCase):
    def test_round_trip(self):
        first, second = trial()
        self.assertEqual(len(first["comments"]), 1)
        self.assertIn("Missing · Install this SDK", first["body"])
        self.assertNotIn("Changes requested", first["body"])
        self.assertIn("I confirm P1.", first["comments"][0]["body"])
        self.assertNotIn("I confirm P1.", first["body"])
        self.assertFalse(second["comments"])
        self.assertIn("Confirmed by owner", second["body"])
        self.assertIn("live evidence reassessed", second["body"])
        self.assertNotIn("Human review required", second["body"])
        for review in first, second:
            self.assertEqual(set(review), {"commit_id", "body", "comments"})
            summary, details = review["body"].split("<details>")
            lead, reason = summary.strip().split("\n\n----\n\n")
            self.assertTrue(lead.startswith("Shutdown now accepts a timeout override."))
            self.assertEqual("Verify the installed SDK" in lead, review is first)
            if review is first:
                self.assertIn("A maintainer must confirm P1.", reason)
                self.assertIn("Resolve the WARNING or ERROR findings.", reason)
            else:
                self.assertEqual(reason, "Automated approvals are disabled for this review.")
            self.assertIn("| Behavior verified |", details.split("</details>")[0])
            self.assertIn("<!-- struct-review-v1:", details.split("</details>")[1])


if __name__ == "__main__":
    print(
        "# Example feedback\n\nSynthetic input and output. The accounts, paths, links, measurements and commits are illustrative.\n"
    )
    for review in trial():
        print(review["body"].split("<!--", 1)[0])
        for comment in review["comments"]:
            print("Inline question on the changed line\n")
            print(comment["body"].split("<!--", 1)[0])
