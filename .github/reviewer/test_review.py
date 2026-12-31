"""Exercise real review control flow without external services or installation credentials."""

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import context
import run
import transport
from findings import Revision, prepare, right_hunks

BASE, HEAD = "a" * 40, "b" * 40
BOT = "example[bot]"
REPO = {"id": 42, "full_name": context.REPOSITORY, "default_branch": "main"}
AUTHOR = {"login": "alex", "type": "User", "id": 4}
OWNER = {"login": "owner", "type": "User", "id": 5}
FILE = {
    "filename": "src/task.py",
    "status": "modified",
    "additions": 1,
    "deletions": 1,
    "patch": "@@ -5,2 +5,2 @@\n before\n-old\n+new",
}
PR = {
    "number": 3,
    "base": {"repo": REPO, "sha": BASE, "ref": "main"},
    "head": {"repo": REPO, "sha": HEAD},
    "state": "open",
    "draft": False,
    "user": AUTHOR,
    "title": "Restore a guarantee",
    "body": "Synthetic example",
    "changed_files": 1,
}


class Service:
    base = BASE
    event_id = "100"

    def __init__(self):
        self.main = BASE
        self.pr = copy.deepcopy(PR)
        self.rows = {
            "pulls/3/reviews": [],
            "issues/3/comments": [],
            "pulls/3/comments": [],
            "pulls/3/files": [dict(FILE)],
        }
        self.roles = {"alex": "write", "owner": "maintain"}

    def get(self, path):
        if path == "pulls/3":
            return self.pr
        if path == "git/ref/heads/main" or path.startswith("compare/"):
            raise AssertionError("Delivery must use the pinned comparison")
        login = path.split("/")[1]
        return {
            "role_name": self.roles[login],
            "user": OWNER if login == "owner" else AUTHOR,
        }

    def pages(self, path):
        return self.rows[path]

    def discussion(self, number):
        return [], {"body": self.pr["body"], "lastEditedAt": None, "editor": None}

    def checks(self, head):
        return []


def command(user=OWNER, head=HEAD):
    return {
        "repository": REPO,
        "action": "created",
        "sender": user,
        "issue": {"number": 3, "pull_request": {}},
        "comment": {"id": 80, "user": user, "body": f"/review {head}"},
    }


class TrialEvents(unittest.TestCase):
    def test_collect_current_comment_for_both_origins(self):
        for repo_id in (REPO["id"], 100):
            with self.subTest(repo_id=repo_id), tempfile.TemporaryDirectory() as temp:
                api = Service()
                api.pr["head"]["repo"] = {"id": repo_id}
                directory = Path(temp)
                path = directory / "event.json"
                path.write_text(json.dumps(command()))
                env = {
                    "STRUCT_REVIEW_MODE": "feedback",
                    "GITHUB_EVENT_NAME": "issue_comment",
                    "GITHUB_RUN_ATTEMPT": "1",
                    "APP_SLUG": "example",
                    "GITHUB_EVENT_PATH": str(path),
                    "GITHUB_SHA": "e" * 40,
                    "REVIEW_BASE": BASE,
                    "GITHUB_RUN_ID": "100",
                    "RUNNER_TEMP": temp,
                    "GITHUB_OUTPUT": str(directory / "output"),
                }
                with patch.dict(os.environ, env, clear=True), patch.object(
                    run, "GitHub", return_value=api
                ) as client:
                    run.main("collect")
                self.assertEqual(client.call_args.args[0], BASE)
                packet = transport.read_metadata(directory)
                self.assertEqual(packet["head_sha"], HEAD)
                self.assertEqual(packet["trusted"], repo_id == REPO["id"])
                self.assertEqual((directory / "output").read_text(), "eligible=true\n")

    def test_only_new_comment_events_can_start_the_trial(self):
        for event in ("pull_request_target", "pull_request", "push", "workflow_dispatch"):
            with self.subTest(event=event):
                env = {"STRUCT_REVIEW_MODE": "feedback", "GITHUB_EVENT_NAME": event}
                with patch.dict(os.environ, env, clear=True), self.assertRaises(context.Skip):
                    run.main("collect")

    def test_trial_requires_feedback_mode_and_the_first_attempt(self):
        for mode, attempt in (("", "1"), ("feedback", "2")):
            with self.subTest(mode=mode, attempt=attempt):
                env = {
                    "STRUCT_REVIEW_MODE": mode,
                    "GITHUB_EVENT_NAME": "issue_comment",
                    "GITHUB_RUN_ATTEMPT": attempt,
                }
                with patch.dict(os.environ, env, clear=True), self.assertRaises(context.Skip):
                    run.main("collect")

    def test_app_slug_normalizes_optional_bot_suffix(self):
        with tempfile.TemporaryDirectory() as temp:
            api = Service()
            directory = Path(temp)
            path = directory / "event.json"
            path.write_text(json.dumps(command()))
            base_env = {
                "STRUCT_REVIEW_MODE": "feedback",
                "GITHUB_EVENT_NAME": "issue_comment",
                "GITHUB_RUN_ATTEMPT": "1",
                "GITHUB_EVENT_PATH": str(path),
                "GITHUB_SHA": "e" * 40,
                "REVIEW_BASE": BASE,
                "GITHUB_RUN_ID": "100",
                "RUNNER_TEMP": temp,
                "GITHUB_OUTPUT": str(directory / "output"),
            }
            with patch.dict(os.environ, {**base_env, "APP_SLUG": "struct-review[bot]"}, clear=True), \
                    patch.object(run, "GitHub", return_value=api):
                run.main("collect")
            self.assertEqual((directory / "output").read_text(), "eligible=true\n")
            for bad in ("", "struct-review[bot][bot]", "Bad_Slug"):
                with self.subTest(slug=bad), \
                        patch.dict(os.environ, {**base_env, "APP_SLUG": bad}, clear=True), \
                        self.assertRaisesRegex(ValueError, "App slug"):
                    run.main("collect")


class Flow(unittest.TestCase):
    def setUp(self):
        self.api = Service()
        self.event = command()
        self.event["comment"]["id"] = 79

    def collect(self, event=None):
        return context.review_context(self.api, event or self.event, BOT)

    def test_unrelated_merge_keeps_review_and_ignores_previous_skip_notice(self):
        self.api.rows["pulls/3/files"][0]["filename"] = ".github/reviewer/status.py"
        _, packet = self.collect()
        bundle = {"fingerprint": run.fingerprint(packet), "result": {}}
        self.api.main = "e" * 40
        self.api.rows["issues/3/comments"].append(dict(
            user=dict(login="github-actions[bot]", type="Bot"),
            body="Review skipped.\n\n<!-- struct-review-status -->",
        ))
        self.api.rows["issues/3/comments"].append(dict(
            user=dict(login="github-actions[bot]", type="Bot"),
            body="PR review failed.\n\n<!-- struct-review-status -->",
        ))
        receipt = {"id": 9, "commit_id": HEAD, "state": "COMMENTED"}
        for base in (BASE, self.api.main):
            with self.subTest(cached=base == BASE):
                self.api.pr["base"]["sha"] = base
                self.assertEqual(run.deliver(self.api, self.event, BOT, bundle, lambda *_: receipt), 9)

    def test_shared_ci_change_survives_each_main_advance(self):
        from test_verdict import sample_result

        # The CI selector affects every component. CLI and both alert card
        # merges previously discarded three completed passes on this PR.
        self.api.rows["pulls/3/files"][0]["filename"] = ".github/scripts/ci_scope.py"
        revision, packet = self.collect()
        captured = run.capture(self.api, revision, packet)
        result = sample_result()
        bundle = dict(result=result, fingerprint=run.fingerprint(packet, result))

        def send(number, fields, *, approve=False):
            self.assertTrue(approve)
            self.assertEqual(fields["commit_id"], HEAD)
            self.assertIn(BASE, fields["body"])
            return dict(id=9, commit_id=HEAD, state="APPROVED")

        self.api.rows.pop("pulls/3/files")
        for merge in ("9f86d38", "3e05213", "35a5bfa"):
            with self.subTest(merge=merge):
                self.api.pr["base"]["sha"] = merge.ljust(40, "0")
                self.api.pr["changed_files"] = 2
                self.assertEqual(run.deliver(self.api, self.event, BOT, bundle, send,
                                            approvals=True, snapshot=(captured, packet)), 9)

    def test_relocated_inline_comment_preserves_delivery_but_edits_invalidate_it(self):
        from test_verdict import sample_result

        note = dict(id=350, user=AUTHOR, body="This still applies.", commit_id=HEAD,
                    original_commit_id=HEAD, updated_at="2026-01-01T00:00:00Z")
        self.api.rows["pulls/3/comments"].append(note)
        thread = dict(isResolved=False, isOutdated=False, path="src/task.py", line=6)
        self.api.discussion = lambda number: ([thread.copy()], {})
        rev, packet = self.collect()
        saved = run.capture(self.api, rev, packet), packet
        result = sample_result()
        bundle = dict(result=result, fingerprint=run.fingerprint(packet, result))
        self.api.pr["head"]["sha"] = "c" * 40
        note.update(commit_id="c" * 40, updated_at="2026-01-02T00:00:00Z")
        thread.update(isOutdated=True, line=None)

        def send(number, fields):
            self.assertEqual(fields["commit_id"], HEAD)
            self.assertIn("The PR head changed", fields["body"])
            return dict(id=7, state="COMMENTED", commit_id=HEAD)

        self.assertEqual(run.deliver(self.api, self.event, BOT, bundle, send,
                                     approvals=True, snapshot=saved), 7)
        note["body"] = "I withdraw this."
        with self.assertRaisesRegex(context.Skip, "inputs changed"):
            run.deliver(self.api, self.event, BOT, bundle, self.fail, approvals=True, snapshot=saved)

    def test_retargeting_does_not_deliver_a_pinned_review(self):
        revision, packet = self.collect()
        captured = run.capture(self.api, revision, packet)
        bundle = dict(result={}, fingerprint=run.fingerprint(packet))
        for change in (dict(state="closed"), dict(draft=True),
                       dict(base=dict(PR["base"], ref="release"))):
            self.api.pr = dict(PR, **change)
            with self.subTest(change=change), self.assertRaises(context.Skip):
                run.deliver(self.api, self.event, BOT, bundle, self.fail,
                            snapshot=(captured, packet))

    def test_inactive_pr_skips_before_comparison(self):
        self.api.pr["base"]["sha"] = "c" * 40
        for draft, state in [(True, "open"), (False, "closed")]:
            self.api.pr.update(draft=draft, state=state)
            with self.assertRaisesRegex(context.Skip, "ready PR"):
                self.collect()

    def test_main_moves_at_post_reports_delivery(self):
        _, packet = self.collect()
        bundle = {"fingerprint": run.fingerprint(packet), "result": {}}

        def send(number, fields):
            self.api.pr["base"]["sha"] = "e" * 40
            return {"id": 9, "commit_id": HEAD, "state": "COMMENTED"}

        self.assertEqual(run.deliver(self.api, self.event, BOT, bundle, send), 9)

    def test_fork_needs_independent_authorization(self):
        self.api.pr["head"]["repo"] = {"id": 100}
        with self.assertRaises(context.Skip):
            self.collect({"repository": REPO, "action": "opened", "pull_request": self.api.pr})
        with self.assertRaises(context.Skip):
            self.collect(command(AUTHOR))
        _, packet = self.collect(command())
        self.assertFalse(packet["trusted"])

    def test_fork_request_does_not_authorize_the_next_push(self):
        self.api.pr["head"]["repo"] = {"id": 100}
        self.collect(command())
        self.api.pr["head"]["sha"] = "c" * 40
        with self.assertRaisesRegex(context.Skip, "maintainer request"):
            self.collect({"repository": REPO, "action": "synchronize", "pull_request": self.api.pr})

    def test_app_opened_pr_gets_comments_and_keeps_its_history(self):
        from test_verdict import file, finding, sample_result, snapshot

        self.api.pr.update(body=snapshot()["description"],
                           user={"login": "example-sync[bot]", "type": "Bot", "id": 77})
        self.api.rows["pulls/3/files"] = [file()]
        reviews = self.api.rows["pulls/3/reviews"]

        def send(number, fields):
            reviews.append(dict(fields, id=55 + len(reviews), state="COMMENTED",
                                user=dict(login=BOT, type="Bot")))
            return reviews[-1]

        for event, issues in ((self.event, [finding()]), (command(), [])):
            _, packet = self.collect(event)
            self.assertFalse(packet["trusted"] or packet["maintainer_description"])
            result = dict(sample_result(), findings=issues)
            bundle = dict(result=result, fingerprint=run.fingerprint(packet, result))
            run.deliver(self.api, event, BOT, bundle, send, approvals=True)
            self.assertEqual(len(reviews[-1]["comments"]), len(issues))
            self.assertNotIn("Incomplete", reviews[-1]["body"])
            self.assertIn("A human reviewer must approve this PR.", reviews[-1]["body"])
        self.assertEqual(packet["previous"], context.history(reviews[0]["body"])["state"])

    def test_queued_request_cannot_follow_a_push_before_collection(self):
        self.api.pr["head"]["repo"] = {"id": 100}
        queued = command()
        new_head = "c" * 40
        self.api.pr["head"]["sha"] = new_head
        with self.assertRaisesRegex(context.Skip, "stale"):
            self.collect(queued)
        fresh = command(head=new_head)
        fresh["comment"]["id"] += 1
        self.api.rows["issues/3/comments"].append(fresh["comment"])
        _, packet = self.collect(fresh)
        self.assertEqual(packet["head_sha"], new_head)
        self.assertEqual(packet["comments"], [])

    def test_manual_command_rechecked_before_delivery(self):
        event = command()
        _, packet = self.collect(event)
        self.api.pr["head"]["sha"] = "c" * 40
        bundle = {"fingerprint": run.fingerprint(packet), "result": {}}
        with self.assertRaisesRegex(context.Skip, "stale"):
            run.deliver(self.api, event, BOT, bundle, self.fail)

    def test_write_marks_trusted_but_only_maintainers_can_request(self):
        _, packet = self.collect()
        self.assertTrue(packet["trusted"])
        with self.assertRaisesRegex(context.Skip, "maintainer"):
            self.collect(command(AUTHOR))
        self.api.roles["alex"] = "read"
        self.assertFalse(self.collect()[1]["trusted"])

    def test_no_paid_review_for_draft_or_stale_event(self):
        for key, value in [("draft", True), ("state", "closed")]:
            self.api.pr = copy.deepcopy(PR)
            self.api.pr[key] = value
            with self.assertRaises(context.Skip):
                self.collect(command())
        self.api.pr = copy.deepcopy(PR)
        self.api.pr["head"]["sha"] = "f" * 40
        with self.assertRaises(context.Skip):
            self.collect()

    def test_bare_request_binds_at_collection_and_rechecks_before_delivery(self):
        event = command()
        event["comment"]["body"] = "/review"
        event["comment"]["performed_via_github_app"] = {"id": 4}
        self.api.pr["head"]["repo"] = {"id": 100}
        revision, packet = self.collect(event)
        self.assertFalse(packet["trusted"])
        self.assertEqual(revision.head, HEAD)
        bundle = {"fingerprint": run.fingerprint(packet), "result": {}}
        self.api.pr["head"]["sha"] = "c" * 40
        with self.assertRaises(context.Skip):
            run.deliver(self.api, event, BOT, bundle, self.fail)
        self.api.roles["owner"] = "write"
        with self.assertRaisesRegex(context.Skip, "maintainer"):
            self.collect(event)

    def test_no_bot_loop_or_incidental_commands(self):
        for comment in (
            {"body": f"/review {HEAD[:12]}"},
            {"body": f"/review {HEAD}\nextra"},
            {"body": f"/review {HEAD} {BASE}"},
            {"body": "say /review"},
            {"body": "/review now"},
            {"user": AUTHOR},
        ):
            event = command()
            event["comment"].update(comment)
            with self.assertRaises(context.Skip):
                self.collect(event)
        with self.assertRaises(context.Skip):
            self.collect(command({**OWNER, "type": "Bot"}))

    def test_app_request_uses_current_sender_permissions(self):
        event = command()
        event["comment"]["performed_via_github_app"] = {"id": 4}
        for role in ("maintain", "admin"):
            self.api.roles["owner"] = role
            _, packet = self.collect(event)
            self.assertTrue(packet["trusted"])

        bundle = {"fingerprint": run.fingerprint(packet), "result": {}}
        self.api.roles["owner"] = "write"
        with self.assertRaisesRegex(context.Skip, "maintainer"):
            run.deliver(self.api, event, BOT, bundle, self.fail)
        for role in ("write", "triage", "read", "none"):
            self.api.roles["owner"] = role
            with self.assertRaisesRegex(context.Skip, "maintainer"):
                self.collect(event)

        self.api.roles["owner"] = "admin"
        for actor in ({**OWNER, "type": "Bot"}, {**OWNER, "id": 151}):
            invalid = command(actor)
            invalid["comment"]["performed_via_github_app"] = {"id": 4}
            with self.assertRaises(context.Skip):
                self.collect(invalid)
        event["comment"]["user"] = AUTHOR
        with self.assertRaisesRegex(context.Skip, "Expected /review"):
            self.collect(event)

    def test_check_current_permissions_and_identity(self):
        for role in ["read", "triage", "write", "other"]:
            self.api.roles["owner"] = role
            with self.assertRaises(context.Skip):
                self.collect(command())
        self.api.roles["owner"] = "admin"
        with self.assertRaises(context.Skip):
            self.collect(command({**OWNER, "id": 151}))

    def test_comment_metadata(self):
        self.api.roles["alex"] = "admin"
        rows = self.api.rows["issues/3/comments"]
        for i, user in enumerate([OWNER, AUTHOR, OWNER, OWNER], 1):
            rows.append(
                {
                    "id": i,
                    "author_association": "MEMBER",
                    "body": "I confirm P1.",
                    "html_url": f"https://github.com/{context.REPOSITORY}/pull/3#issuecomment-{i}",
                    "user": user,
                }
            )
        rows[2]["performed_via_github_app"] = {"id": 1}
        rows[3]["author_association"] = "NONE"
        self.assertEqual(
            [c["maintainer"] for c in self.collect()[1]["comments"]],
            [True, True, True, True],
        )

    def test_confirmations_use_current_user_role_across_channels(self):
        self.api.roles["alex"] = "admin"
        for i, path in enumerate(("issues/3/comments", "pulls/3/comments", "pulls/3/reviews"), 1):
            self.api.rows[path].append(dict(
                id=i, user=AUTHOR, body="I confirm P1.", performed_via_github_app={"id": 4},
                html_url=f"https://github.com/{context.REPOSITORY}/pull/3#discussion_r{i}",
            ))
        self.assertTrue(self.collect()[1]["maintainer_description"])
        self.assertEqual([n["maintainer"] for n in self.collect()[1]["comments"]], [True] * 3)
        self.api.roles["alex"] = "write"
        self.assertEqual([n["maintainer"] for n in self.collect()[1]["comments"]], [False] * 3)
        self.api.roles["alex"] = "maintain"
        for path in ("issues/3/comments", "pulls/3/comments", "pulls/3/reviews"):
            self.api.rows[path][-1].update(user=dict(AUTHOR, id=123), author_association="OWNER")
        self.assertEqual([n["maintainer"] for n in self.collect()[1]["comments"]], [False] * 3)

    def test_author_confirmation_requires_current_identity_and_role_with_any_client(self):
        note = {
            "id": 17,
            "author_association": "MEMBER",
            "body": "I confirm P1.",
            "html_url": f"https://github.com/{context.REPOSITORY}/pull/3#issuecomment-17",
            "user": AUTHOR,
        }
        self.api.rows["issues/3/comments"].append(note)

        def can_confirm():
            return self.collect()[1]["comments"][0]["maintainer"]

        for role in ("maintain", "admin", "write", "triage", "read", "none"):
            with self.subTest(role=role):
                self.api.roles["alex"] = role
                self.assertEqual(can_confirm(), role in {"maintain", "admin"})

        note["performed_via_github_app"] = {"id": 4}
        self.api.roles["alex"] = "write"
        self.assertFalse(can_confirm())
        self.api.roles["alex"] = "maintain"
        self.assertTrue(can_confirm())
        note["user"] = {**AUTHOR, "type": "Bot"}
        self.assertFalse(can_confirm())
        note["user"] = {**AUTHOR, "id": 151}
        self.assertFalse(can_confirm())

    def test_description_requires_current_maintainer_and_matching_editor(self):
        self.assertFalse(self.collect()[1]["maintainer_description"])
        self.api.roles["alex"] = "maintain"
        self.assertTrue(self.collect()[1]["maintainer_description"])
        self.api.pr["performed_via_github_app"] = {"id": 4}
        self.assertTrue(self.collect()[1]["maintainer_description"])
        for editor, expected in ((None, False), (OWNER, False), (AUTHOR, True)):
            meta = dict(body=PR["body"], lastEditedAt="2026-01-01T00:00:00Z",
                        editor={"databaseId": editor["id"]} if editor else None)
            with patch.object(self.api, "discussion", return_value=([], meta)):
                self.assertIs(self.collect()[1]["maintainer_description"], expected)
                meta["body"] = "Stale"
                self.assertFalse(self.collect()[1]["maintainer_description"])

    def test_push_during_review_and_context_change(self):
        _, packet = self.collect()
        bundle = {"fingerprint": run.fingerprint(packet), "result": {}}
        self.api.pr["body"] = "different evidence"
        with self.assertRaises(context.Skip):
            run.deliver(self.api, self.event, BOT, bundle, self.fail)
        self.api.pr["head"]["sha"] = "f" * 40
        with self.assertRaises(context.Skip):
            run.deliver(self.api, self.event, BOT, bundle, self.fail)
        with self.assertRaises(ValueError):
            Revision.from_pr(PR).check_current(self.api.pr)

    def test_replay_and_malformed_result_are_never_approval(self):
        _, packet = self.collect()
        bundle = {"fingerprint": run.fingerprint(packet), "result": {}}

        def send(number, fields):
            self.assertNotIn("event", fields)
            self.assertIn("Incomplete", fields["body"])
            row = {
                **fields,
                "id": 55,
                "user": {"type": "Bot", "login": BOT},
                "state": "COMMENTED",
            }
            self.api.rows["pulls/3/reviews"].append(row)
            return row

        self.assertEqual(run.deliver(self.api, self.event, BOT, bundle, send), 55)
        with self.assertRaises(context.Skip):
            self.collect()
        self.api.event_id = "101"
        with self.assertRaises(context.Skip):
            self.collect()
        self.assertEqual(self.collect(command())[1]["prior_review_id"], 55)

    def test_partial_files(self):
        self.api.pr["changed_files"] = 2
        revision, metadata = self.collect()
        self.assertTrue(context.delivery_files(self.api, revision, metadata)["summary_only"])

    def test_large_file_list_keeps_feedback_without_approval(self):
        from test_verdict import finding, sample_result

        self.api.pr["changed_files"] = 3001
        self.api.rows.pop("pulls/3/files")
        revision, metadata = self.collect()
        data = context.delivery_files(self.api, revision, metadata)
        for issues in ([], [finding("ERROR")]):
            result = dict(sample_result(), findings=issues)
            fields, approved, adverse = run.payload(
                revision, self.api.pr, data, result, "1", approvals=True
            )
            self.assertFalse(approved or fields["comments"])
            self.assertEqual(adverse, bool(issues))
            self.assertIn("complete file list", fields["body"])
            if issues:
                self.assertIn("Flush may outlast", fields["body"])

    def large_verification_table(self):
        from test_verdict import file, sample_result, snapshot

        self.api.pr["body"] = snapshot()["description"]
        self.api.rows["pulls/3/files"] = [file()]
        result = sample_result()
        row = result["requirements"].pop()
        for i in range(16):
            item = dict(copy.deepcopy(row), key=f"check-{i}", title=f"Verify timeout {i}")
            for field in ("product", "architecture", "code", "tests"):
                item[field]["detail"] = f"Passed check {i} in {field}. " + "x" * 520
            result["requirements"].append(item)
        return result

    def test_line_limit_explanation_survives_verification_overflow(self):
        from test_verdict import file

        result = self.large_verification_table()
        self.api.rows["pulls/3/files"] = [file(lines=1000)]
        revision, metadata = self.collect()
        packet = context.delivery_files(self.api, revision, metadata)
        appendix = []
        with patch.dict(os.environ, GITHUB_RUN_ID="123"):
            fields, approved, adverse = run.payload(
                revision, PR, packet, result, "1", approvals=True, appendix=appendix,
            )
        self.assertFalse(approved or adverse)
        self.assertIn("1001 changed lines is above the 1000-line limit", fields["body"])
        self.assertIn("actions/runs/123", fields["body"])
        self.assertIn("Passed check 15 in tests.", appendix[0])

    def test_large_verification_table_is_delivered_without_approval(self):
        result = self.large_verification_table()
        sent = []

        def send(number, fields, *, approve=False):
            self.assertFalse(approve)
            sent.append(fields)
            return dict(id=21, state="COMMENTED", commit_id=HEAD)

        _, packet = self.collect()
        expected = run.fingerprint(packet, result)
        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary"
            with patch.dict(os.environ, GITHUB_RUN_ID="123", GITHUB_STEP_SUMMARY=str(summary)):
                run.deliver(self.api, self.event, BOT, dict(result=result, fingerprint=expected),
                            send, approvals=True)
            self.assertIn("actions/runs/123", sent[0]["body"])
            self.assertIn("Human review required", sent[0]["body"])
            self.assertLess(len(sent[0]["body"].encode()), 64000)
            saved = context.history(sent[0]["body"])["state"]
            self.assertEqual(len(saved["requirements"]), 16)
            report = summary.read_text()
            self.assertGreater(len(report.encode()), 32000)
            for i in range(16):
                self.assertIn(f"Passed check {i} in tests.", report)

    def test_decision_history_overflow_preserves_evidence_and_supersedes(self):
        from test_verdict import sample_result, snapshot

        self.api.pr["body"] = snapshot()["description"]
        self.api.rows["pulls/3/reviews"].append(dict(
            id=1, user=dict(login=BOT, type="Bot"), commit_id=HEAD,
            state="APPROVED", body="",
        ))
        result = sample_result()
        row = result["requirements"].pop()
        for i in range(20):
            result["decisions"].append(dict(
                key=f"choice-{i}", kind="product",
                title=f"Choice {i}".ljust(120, "x"),
                before="a" * 360, after=f"Proposal {i}".ljust(360, "b"),
                confirmation_comment_id=0, confirmation_kind="", confirmation_quote="",
            ))
            result["requirements"].append(dict(
                row, key=f"rule-{i}", title=f"Rule {i}".ljust(160, "x"),
                change="changed", decision_key=f"choice-{i}",
            ))
        _, metadata = self.collect()
        bundle = dict(result=result, fingerprint=run.fingerprint(metadata, result))
        sent = []

        def send(number, fields, *, approve=False, supersede=False):
            self.assertFalse(approve)
            self.assertTrue(supersede)
            sent.append(fields)
            return dict(id=22, state="CHANGES_REQUESTED", commit_id=HEAD)

        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary"
            with patch.dict(os.environ, GITHUB_RUN_ID="123", GITHUB_STEP_SUMMARY=str(summary)):
                run.deliver(self.api, self.event, BOT, bundle, send, approvals=True)
            report = summary.read_text()
            for token in ("Choice 19", "Proposal 19", "Rule 19", "4.99 seconds"):
                self.assertIn(token, report)

        body = sent[0]["body"]
        self.assertLess(len(body.encode()), 64000)
        self.assertIn("actions/runs/123", body)
        self.assertIn("review-overflow-", body)
        state = context.history(body)["state"]
        self.assertLessEqual(len(json.dumps(state)), 21500)
        hold, = state["findings"]
        self.assertEqual(hold["severity"], "ERROR")
        self.assertIn("run 123", hold["body"])

        prior = snapshot(number=3, previous=state)
        again = run.evaluate(sample_result(), prior)
        self.assertEqual(again["verdict"], "APPROVE")
        self.assertEqual(again["state"]["findings"], [])
        resolved = dict(sample_result(), resolved=[dict(
            key=hold["key"], verified=True, evidence="All proposed changes were withdrawn and verified.",
        )])
        self.assertEqual(run.evaluate(resolved, prior)["verdict"], "APPROVE")

    def test_inline_limit_preserves_large_report_and_supersedes_approval(self):
        from test_verdict import PATH, file, finding

        self.api.rows["pulls/3/reviews"].append(dict(
            id=1, user=dict(login=BOT, type="Bot"), commit_id=HEAD, state="APPROVED", body="",
        ))
        for count in (41, 40):
            with self.subTest(blockers=count), tempfile.TemporaryDirectory() as tmp:
                result = self.large_verification_table()
                self.api.rows["pulls/3/files"] = [file(lines=42)]
                result["findings"] = [
                    dict(finding("ERROR"), key=f"defect-{i}", body=f"Fix defect {i}.",
                         start_line=i if i <= 40 else 40, line=i)
                    for i in range(1, count + 1)
                ]
                if count == 40:
                    result["requirements"][0].update(change="changed", decision_key="timeout")
                    result["decisions"] = [dict(
                        key="timeout", kind="product", title="Timeout", before="Fixed deadline",
                        after="Configurable deadline", confirmation_comment_id=0,
                        confirmation_kind="", confirmation_quote="", path=PATH, line=42,
                    )]
                _, metadata = self.collect()
                bundle = dict(result=result, fingerprint=run.fingerprint(metadata, result))
                sent, receipts = [], []

                def send(number, fields, *, approve=False, supersede=False):
                    self.assertFalse(approve)
                    self.assertTrue(supersede)
                    sent.append(fields)
                    return dict(id=22, state="CHANGES_REQUESTED", commit_id=HEAD)

                summary = Path(tmp) / "summary"
                with patch.dict(os.environ, GITHUB_RUN_ID="123", GITHUB_STEP_SUMMARY=str(summary)):
                    run.deliver(self.api, self.event, BOT, bundle, send,
                                approvals=True, receipt=receipts.append)
                self.assertEqual(receipts, ["CHANGES_REQUESTED"])
                fields, = sent
                body = fields["body"]
                self.assertLess(len(body.encode()), 64_000)
                self.assertIn("actions/runs/123", body)
                saved = context.history(body)["state"]
                self.assertEqual(saved["findings"], result["findings"])
                self.assertEqual(len(saved["requirements"]), 16)
                self.assertEqual(len(fields["comments"]), 40)
                for i, comment in enumerate(fields["comments"], 1):
                    self.assertEqual((comment["path"], comment["line"]), (PATH, i))
                    self.assertIn(f"Fix defect {i}.", comment["body"])
                report = summary.read_text()
                self.assertIn("Passed check 15 in tests.", report)
                if count == 41:
                    self.assertIn(f"{PATH} L40–41 — ❌ **ERROR** Fix defect 41.", report)
                else:
                    decision, = saved["decisions"]
                    self.assertEqual(decision["key"], "timeout")
                    self.assertFalse(decision["reply_hash"])
                    self.assertIn("**P1** · Should Timeout", body)
                    self.assertIn(f"” · {PATH} L42", report)
                    self.assertIn("Configurable deadline", report)

    def test_inline_overflow_before_and_after_summary_limit(self):
        from test_verdict import PATH, file, finding, sample_result, snapshot

        self.api.pr["body"] = snapshot()["description"]
        self.api.rows["pulls/3/files"] = [file(lines=50)]
        rev, metadata = self.collect()
        packet = context.delivery_files(self.api, rev, metadata)
        for count, width, fits in ((40, 0, True), (41, 0, True), (50, 609, False), (50, 800, False)):
            with self.subTest(count=count, width=width), patch.dict(os.environ, GITHUB_RUN_ID="123"):
                result = sample_result()
                result["requirements"][0]["tests"]["detail"] += " Passed locally."
                result["findings"] = [
                    dict(finding("INFO"), key=f"note-{i}", start_line=i, line=i,
                         body=f"Note {i}. " + ("@" * width if i > 40 else ""))
                    for i in range(1, count + 1)
                ]
                appendix = []
                fields, approved, adverse = run.payload(
                    rev, PR, packet, result, "1", approvals=True, appendix=appendix,
                )
                self.assertEqual(approved, fits)
                self.assertFalse(adverse)
                self.assertEqual(len(fields["comments"]), 40)
                self.assertLess(len(fields["body"].encode()), 64_000)
                self.assertEqual(context.history(fields["body"])["state"]["findings"],
                                 result["findings"])
                self.assertEqual(bool(appendix), not fits)
                report = appendix[0] if appendix else fields["body"]
                for i in range(41, count + 1):
                    self.assertIn(f"{PATH} L{i} — ℹ️ **INFO** Note {i}.", report)

    @patch.dict(os.environ, GITHUB_RUN_ID="123")
    def test_rendered_byte_limit_includes_the_heading_and_feedback_mode(self):
        from test_verdict import file, finding, sample_result, snapshot

        revision = Revision.from_pr(PR)
        packet = snapshot(number=3, files=[file(lines=50)])
        result = sample_result()
        result["findings"] = [
            dict(finding("INFO"), key=f"note-{i}", start_line=i, line=i,
                 body=f"Note {i}. " + ("é" + "@" * 590 if i > 40 else ""))
            for i in range(1, 51)
        ]

        def render(enabled=True):
            appendix = []
            fields, approved, adverse = run.payload(
                revision, PR, packet, result, "1", approvals=enabled, appendix=appendix,
            )
            self.assertFalse(adverse)
            self.assertEqual(len(fields["comments"]), 40)
            self.assertEqual(context.history(fields["body"])["state"]["findings"], result["findings"])
            visible = fields["body"].split("\n\n<!-- struct-review-v1:", 1)[0]
            report = appendix[0].split("\n\n", 1)[1].removesuffix("\n") if appendix else visible
            self.assertIn("é&#64;", report)
            self.assertIn("### Additional Findings", report)
            for i in range(41, 51):
                self.assertIn(f"Note {i}.", report)
            return len(report.encode()), approved, bool(appendix), visible

        baseline, approved, linked, _ = render()
        self.assertTrue(approved and not linked)
        original = [row["body"] for row in result["findings"][40:]]
        for target in (31999, 32000, 32001, 32037, 32038):
            with self.subTest(target=target):
                padding, extra = divmod(target - baseline, 10)
                self.assertGreater(padding, 0)
                for i, row in enumerate(result["findings"][40:]):
                    row["body"] = original[i] + "x" * (padding + (i < extra))
                raw, approved, linked, visible = render()
                self.assertEqual((raw, approved, linked), (target, target <= 32000, target > 32000))
                self.assertEqual("actions/runs/123" in visible, linked)
                print(f"Review bytes={raw} approved={approved} appendix={linked} retained=50")
                if target == 31999:
                    raw, approved, linked, visible = render(enabled=False)
                    self.assertGreater(raw, 32000)
                    self.assertTrue(linked and not approved)
                    self.assertIn("Automated approvals are disabled for this review.", visible)

    def test_partial_info_overflow_preserves_feedback_without_blockers(self):
        self.check_info_overflow(complete=False)

    def test_complete_info_overflow_keeps_feedback_and_requirements(self):
        self.check_info_overflow(complete=True)

    def check_info_overflow(self, *, complete):
        from test_verdict import finding, sample_result

        records = [dict(finding("INFO", FILE["filename"]), key=f"note-{i}",
                        body=f"Observation {i} @someone <img> " + "x" * 1200 + f" end {i}.")
                   for i in range(50)]
        result = dict(sample_result(), complete=complete, findings=records)
        _, metadata = self.collect()
        bundle = dict(result=result, fingerprint=run.fingerprint(metadata, result))
        sent = []

        def send(number, fields):
            sent.append(fields)
            return dict(id=23, state="COMMENTED", commit_id=HEAD)

        with tempfile.TemporaryDirectory() as tmp:
            summary = Path(tmp) / "summary"
            with patch.dict(os.environ, GITHUB_RUN_ID="123", GITHUB_STEP_SUMMARY=str(summary)):
                run.deliver(self.api, self.event, BOT, bundle, send, approvals=True)
            fields, = sent
            self.assertFalse(fields["comments"])
            self.assertLess(len(fields["body"].encode()), 64_000)
            self.assertIn("actions/runs/123", fields["body"])
            self.assertNotIn("Open blockers:", fields["body"])
            saved = context.history(fields["body"])["state"]
            if complete:
                self.assertEqual(saved["findings"], [])
                self.assertEqual(saved["requirements"][0]["key"], "default-timeout")
            else:
                self.assertEqual(saved, {})
            report = summary.read_text()
            self.assertNotIn("@someone", report)
            self.assertNotIn("<img>", report)
            for i in range(50):
                self.assertIn(f"**INFO** note-{i} · src/task.py L1–1 · Observation {i} ", report)
                self.assertIn(f" end {i}.", report)

    def test_overflow_publishes_recoverable_details_and_keeps_hold(self):
        from test_verdict import finding, sample_result

        reviews = self.api.rows["pulls/3/reviews"]
        records = [dict(finding("ERROR", FILE["filename"]), key=f"defect-{i}",
                        body=f"Trigger {i} @someone <img> " + "x" * 1200 + f" use correction {i}.")
                   for i in range(51)]

        def send(number, fields):
            self.assertLess(len(fields["body"].encode()), 64000)
            self.assertFalse(fields["comments"])
            review = dict(id=800 + len(reviews), body=fields["body"], commit_id=HEAD,
                          user=dict(login=BOT, type="Bot"), state="COMMENTED")
            reviews.append(review)
            return review

        with tempfile.TemporaryDirectory() as tmp:
            for i, batch in enumerate((records[:50], records[50:]), 1):
                summary = Path(tmp) / str(i)
                self.event["comment"]["id"] += 1
                _, metadata = self.collect()
                result = dict(sample_result(), complete=False, findings=batch)
                bundle = dict(result=result, fingerprint=run.fingerprint(metadata, result))
                with patch.dict(os.environ, GITHUB_STEP_SUMMARY=str(summary), GITHUB_RUN_ID=str(i)):
                    run.deliver(self.api, self.event, BOT, bundle, send)
                body = reviews[-1]["body"]
                self.assertIn(f"https://github.com/{context.REPOSITORY}/actions/runs/{i}", body)
                details = summary.read_text()
                self.assertNotIn("@someone", details)
                self.assertNotIn("<img>", details)
                self.assertIn("src/task.py L1–1", details)
                for item in batch:
                    self.assertIn(item["key"] + " ·", details)
                    self.assertIn(item["body"].split(" @")[0] + " &#64;", details)
                    self.assertIn(item["body"][-20:], details)
                state = context.history(body)["state"]
                self.assertEqual(len(state["findings"]), 49 + i)
                self.assertIn(f"run {i}", state["findings"][-1]["body"])
            self.assertIn("review-overflow", body)
            self.assertIn("run 1", state["findings"][0]["body"])
            self.event["comment"]["id"] += 1
            rev, metadata = self.collect()
            packet = context.delivery_files(self.api, rev, metadata)
            appendix = []
            with patch.dict(os.environ, GITHUB_RUN_ID="3"):
                fields, approved, adverse = run.payload(
                    rev, PR, packet, sample_result(), "4", approvals=True, appendix=appendix,
                )
            self.assertFalse(appendix)
            # A later complete pass evaluates the current revision independently.
            self.assertFalse(context.history(fields["body"])["state"]["findings"])
            self.assertTrue(approved)
            self.assertFalse(adverse)

    def test_withdrawal_during_file_download_blocks_delivery(self):
        from test_verdict import sample_result

        _, metadata = self.collect()
        result = sample_result()
        bundle = {"fingerprint": run.fingerprint(metadata, result), "result": result}
        pages = self.api.pages

        def change(path):
            if path == "pulls/3/files":
                self.api.rows["issues/3/comments"].append(dict(
                    id=210, user=OWNER, body="I withdraw my confirmation.",
                    author_association="MEMBER",
                    html_url=f"https://github.com/{context.REPOSITORY}/pull/3#issuecomment-210",
                ))
            return pages(path)

        self.api.pages = change
        with self.assertRaisesRegex(context.Skip, "changed before submission"):
            run.deliver(self.api, self.event, BOT, bundle, self.fail)

    def test_outage_and_write_scope(self):
        with (
            patch.dict(os.environ, REVIEW_TOKEN="test"),
            patch("transport.request") as req,
        ):
            req.side_effect = TimeoutError
            fields = {"commit_id": HEAD, "comments": [], "body": "OK"}
            with self.assertRaises(TimeoutError):
                transport.publish(3, fields, approve=True)
            self.assertEqual(req.call_count, 1)
            self.assertEqual(req.call_args.args[-1]["event"], "APPROVE")
            req.side_effect = None
            transport.publish(3, {"commit_id": HEAD, "comments": [], "body": "OK"})
            self.assertEqual(req.call_args.args[-1]["event"], "COMMENT")
            with self.assertRaises(ValueError):
                transport.publish(
                    3,
                    {
                        "commit_id": HEAD,
                        "comments": [],
                        "body": "OK",
                        "event": "APPROVE",
                    },
                )

    def test_large_changes_need_no_patch_download_before_analysis(self):
        self.api.rows.pop("pulls/3/files")
        self.api.pr["body"] = "x" * 60_000
        self.api.rows["issues/3/comments"] = [
            dict(id=i, body="y" * 60_000, html_url=f"https://example.org/{i}", user=AUTHOR)
            for i in range(1, 8)
        ]
        revision, metadata = self.collect()
        self.assertNotIn("files", metadata)
        self.assertGreater(len(json.dumps(metadata)), 320_000)
        self.api.rows["pulls/3/files"] = [dict(FILE, patch="@@ -1 +1 @@\n-old\n+" + "z" * 400_000)]
        ready = context.delivery_files(self.api, revision, metadata)
        self.assertGreater(len(ready["files"][0]["patch"]), 400_000)
        self.assertNotIn("files", metadata)

    def test_diff_hunks(self):
        data = "@@ -1,2 +1,2 @@\n---literal\n+++literal\n ok\n@@ -10 +10 @@\n-old\n+new\n\\ No newline at end of file"
        self.assertEqual(right_hunks(data), [(1, 3, {1}), (10, 11, {10})])
        self.assertFalse(right_hunks(data.split("+new")[0]))
        self.assertFalse(right_hunks(None))
        findings = [
            {
                "path": FILE["filename"],
                "start_line": start,
                "line": end,
                "body": "Question",
            }
            for start, end in [(1, 1), (1, 10), (2, 2)]
        ]
        fields, elsewhere = prepare(
            Revision.from_pr(PR),
            PR,
            [{**FILE, "patch": data}],
            {"summary": "Check", "findings": findings},
        )
        self.assertEqual(fields["comments"][0]["line"], 1)
        self.assertEqual(elsewhere, findings[1:])

    def test_inline_deferred_and_summary_findings_are_each_delivered_once(self):
        from test_verdict import finding, sample_result

        result = sample_result()
        inline = dict(finding("INFO", FILE["filename"]), line=6, start_line=6)
        deferred = dict(inline, key="deferred", severity="WARNING", start_line=10,
                        line=12, body="Missing coverage on the failure path.")
        result["findings"] = [
            inline, deferred, dict(finding("INFO", ""), key="overall", body="Check the related guide."),
        ]
        revision, packet = self.collect()
        packet = context.delivery_files(self.api, revision, packet)
        fields, approved, adverse = run.payload(revision, PR, packet, result, "1", approvals=True)
        self.assertTrue(adverse)
        self.assertFalse(approved)
        self.assertEqual(len(fields["comments"]), 1)
        self.assertEqual(fields["comments"][0]["body"], "ℹ️ **INFO** " + inline["body"])
        summary = fields["body"].split("<details>")[0]
        self.assertNotIn(inline["body"], fields["body"])
        self.assertEqual(summary.count("Check the related guide."), 1)
        self.assertEqual(summary.count(deferred["body"]), 1)
        self.assertIn("\n\n----\n\n### Additional Findings (Could Not Be Attached Inline)", summary)
        self.assertIn("\n\n----\n\nResolve the WARNING or ERROR findings.", summary)
        self.assertIn("L10–12", summary)
        self.assertIn("⚠️ **WARNING**", summary)

    def test_cli_tests_and_docs_have_no_synthetic_code_findings(self):
        from test_verdict import cell, sample_result

        paths = ["cli/tests/routing.test.mjs", "cli/scripts/pack-smoke.mjs",
                 "docs/quickstart.mdx", "engineering/architecture/cli.md"]
        self.api.rows["pulls/3/files"] = [dict(FILE, filename=path) for path in paths]
        self.api.pr["changed_files"] = len(paths)
        revision, packet = self.collect()
        packet = context.delivery_files(self.api, revision, packet)
        result = sample_result()
        result["summary"] = "Checked routing assertions and installed command coverage."
        row = result["requirements"][0]
        row["live"] = cell("na", "Only tests and examples changed. Routing is unchanged.")
        fields, approved, adverse = run.payload(revision, self.api.pr, packet, result, "1", approvals=True)
        self.assertTrue(approved)
        self.assertFalse(adverse)
        self.assertFalse(fields["comments"])
        self.assertEqual(fields["body"].split("<details>")[0].strip(), result["summary"])
        self.assertNotIn("Human review required", fields["body"])
        self.assertIn("N/A", fields["body"])
        self.assertNotIn("⚠️", fields["body"])
        self.assertNotIn("Changes requested", fields["body"])
        # The reviewer reports a substantive gap as a finding, regardless of path.
        from test_verdict import finding
        row["live"] = cell("missing", "The installed CLI was not verified on this revision.")
        result["findings"] = [finding("WARNING", "")]
        check, approved, adverse = run.payload(revision, self.api.pr, packet, result, "2", approvals=True)
        self.assertTrue(adverse)
        self.assertFalse(approved)
        self.assertIn("Missing", check["body"])

    def test_repeated_info_stays_inline_even_when_the_review_can_approve(self):
        from test_verdict import finding, sample_result

        revision, metadata = self.collect()
        packet = context.delivery_files(self.api, revision, metadata)
        note = dict(finding("INFO", FILE["filename"]), start_line=6, line=6)
        result = dict(sample_result(), findings=[note])
        for request in ("first", "next"):
            fields, approved, adverse = run.payload(
                revision, PR, packet, result, request, approvals=True,
            )
            self.assertTrue(approved)
            self.assertFalse(adverse)
            comment, = fields["comments"]
            self.assertEqual(comment["line"], 6)
            self.assertIn(note["body"], comment["body"])
            self.assertNotIn(note["body"], fields["body"])
            packet["previous"] = context.history(fields["body"])["state"]

    def test_confirmed_decision_gets_one_review_thread(self):
        from test_verdict import sample_result

        result = sample_result()
        result["requirements"][0].update(change="changed", decision_key="timeout")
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
        result["decisions"] = [choice]
        revision, packet = self.collect()
        packet = context.delivery_files(self.api, revision, packet)
        first, _, _ = run.payload(revision, PR, packet, result, "1")
        self.assertEqual(len(first["comments"]), 1, first["body"][:260])
        self.assertIn("I confirm P1.", first["comments"][0]["body"])
        self.assertNotIn("I confirm P1.", first["body"])
        packet["previous"] = context.history(first["body"])["state"]
        again, _, _ = run.payload(revision, PR, packet, result, "2")
        self.assertFalse(again["comments"])
        # A reclassification has its own label even when the wording is unchanged.
        architecture = dict(
            result, decisions=[dict(choice, kind="architecture")],
            requirements=[dict(result["requirements"][0], change="architecture")],
        )
        corrected, _, _ = run.payload(revision, PR, packet, architecture, "5")
        self.assertEqual(len(corrected["comments"]), 1)
        self.assertIn("I confirm A1.", corrected["comments"][0]["body"])
        self.assertNotIn("I confirm A1.", corrected["body"])
        self.api.rows["pulls/3/comments"] = [
            dict(id=123, user=dict(login=BOT, type="Bot"), body=first["comments"][0]["body"]),
            dict(
                id=124, user=OWNER, author_association="MEMBER", in_reply_to_id=123,
                performed_via_github_app={"id": 4}, body="I confirm P1.",
                html_url=f"https://github.com/{context.REPOSITORY}/pull/3#discussion_r124",
            ),
        ]
        revision, packet = self.collect()
        packet = context.delivery_files(self.api, revision, packet)
        packet["previous"] = context.history(first["body"])["state"]
        question, answer = packet["comments"]
        self.assertEqual(question["id"], answer["in_reply_to_id"])
        self.assertIn("Should Timeout", question["body"])
        self.assertFalse(question["maintainer"])
        self.assertTrue(answer["maintainer"])
        choice.update(confirmation_quote="I confirm P1.", confirmation_comment_id=124, confirmation_kind="inline")
        done, _, _ = run.payload(revision, PR, packet, result, "3")
        self.assertIn("Confirmed by owner", done["body"])
        self.assertFalse(done["comments"])
        packet["previous"] = context.history(done["body"])["state"]
        # The reviewer marks the changed default as unconfirmed on this pass.
        choice.update(after="Configurable timeout, default 10 seconds",
                      confirmation_quote="", confirmation_comment_id=0, confirmation_kind="")
        changed, _, _ = run.payload(revision, PR, packet, result, "4")
        self.assertNotIn("Confirmed by owner", changed["body"])
        self.assertEqual(len(changed["comments"]), 1)

    def test_manual_comment_replay_and_distinct_request(self):
        event = command()
        rev, data = self.collect(event)
        data = context.delivery_files(self.api, rev, data)
        fields, _, _ = run.payload(rev, PR, data, {}, context.trigger_id(event))
        self.api.rows["pulls/3/reviews"].append(
            {
                **fields,
                "state": "COMMENTED",
                "id": 9,
                "user": {"login": BOT, "type": "Bot"},
            }
        )
        self.api.event_id = "new-run"
        with self.assertRaises(context.Skip):
            self.collect(event)
        event["comment"]["id"] += 1
        self.assertEqual(self.collect(event)[1]["prior_review_id"], 9)

    def test_push_at_delivery(self):
        _, packet = self.collect()

        def publish(number, fields):
            self.api.pr["head"]["sha"] = "d" * 40
            return {"id": 6, "commit_id": HEAD, "state": "COMMENTED"}

        with self.assertRaisesRegex(context.Skip, "superseded"):
            run.deliver(
                self.api,
                self.event,
                BOT,
                {"result": {}, "fingerprint": run.fingerprint(packet)},
                publish,
            )

    def test_cited_check_must_still_match(self):
        _, packet = self.collect()
        url = "https://github.com/struct-dot-ai/logbox/actions/runs/123/job/456"
        row = {"url": url, "conclusion": "success"}
        packet["checks"] = [row]
        cited = {"summary": url + "#step:4:2"}
        before = run.fingerprint(packet, cited)
        other = run.fingerprint(packet, {})
        row["conclusion"] = "failure"
        self.assertNotEqual(before, run.fingerprint(packet, cited))
        self.assertEqual(other, run.fingerprint(packet, {}))

    def test_reply_bound_to_the_question_and_app(self):
        notes = self.api.rows["pulls/3/comments"]
        for i, login in enumerate([BOT, BOT, "unrelated[bot]"], 1):
            notes.append(
                {
                    "id": i,
                    "user": {"type": "Bot", "id": i + 50, "login": login},
                    "body": f"<!-- decision-v1:{str(i) * 64} -->",
                    "html_url": f"https://github.com/{context.REPOSITORY}/pull/3#discussion_r{i}",
                }
            )
            notes.append(
                {
                    "id": 10 + i,
                    "user": OWNER,
                    "body": "I confirm P1.",
                    "in_reply_to_id": i,
                    "html_url": f"https://github.com/{context.REPOSITORY}/pull/3#discussion_r{10 + i}",
                    "author_association": "MEMBER",
                }
            )
        _, packet = self.collect()
        replies = [n for n in packet["comments"] if n["maintainer"]]
        self.assertEqual(
            [n["decision_hash"] for n in replies], ["1" * 64, "2" * 64, ""]
        )

    def test_cross_channel_same_numeric_id_collects_cleanly(self):
        self.api.rows["issues/3/comments"].append(dict(
            id=50, user=OWNER, body="Issue comment",
            html_url=f"https://github.com/{context.REPOSITORY}/pull/3#issuecomment-50",
        ))
        self.api.rows["pulls/3/comments"].append(dict(
            id=50, user=OWNER, body="Inline comment",
            html_url=f"https://github.com/{context.REPOSITORY}/pull/3#discussion_r50",
        ))
        self.api.rows["pulls/3/reviews"].append(dict(
            id=50, user=OWNER, body="Review body", state="COMMENTED",
            html_url=f"https://github.com/{context.REPOSITORY}/pull/3#pullrequestreview-50",
        ))
        _, packet = self.collect()
        self.assertEqual(
            {(c["kind"], c["id"]) for c in packet["comments"]},
            {("issue", 50), ("inline", 50), ("review", 50)},
        )
