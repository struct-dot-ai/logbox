"""Check the review progress indicators without posting to GitHub."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import call, patch

import status
from test_review import AUTHOR, BASE, HEAD, Service, command


class Progress(unittest.TestCase):
    @patch("status.subprocess.run")
    def test_failed_write_reports_only_status(self, command):
        for error, suffix in (("gh: private detail (HTTP 403)", " (HTTP 403)"),
                              ("private detail", "")):
            command.return_value = subprocess.CompletedProcess([], 1, "", error)
            with self.assertRaises(RuntimeError) as exc:
                status.change("POST", "issues/3/comments", body="example")
            self.assertEqual(str(exc.exception), "GitHub could not update issues/3/comments" + suffix)

    @patch("status.change")
    def test_only_authorized_requests_create_checks(self, change):
        api = Service()
        for request in (command(AUTHOR), command(AUTHOR, head="c" * 40)):
            self.assertEqual(status.begin(api, request, "url"), {})
        change.assert_not_called()
        self.assertEqual(status.begin(api, command(head="c" * 40), "url"), {})
        change.assert_called_once()
        self.assertEqual(change.call_args.args, ("POST", "issues/3/comments"))
        self.assertIn("no longer the PR head", change.call_args.kwargs["body"])
        change.reset_mock()
        api.main = "d" * 40  # Unrelated pushes before startup require no extra runner.
        change.side_effect = [{"id": 7}]
        self.assertEqual(status.begin(api, command(), "url"),
                         {"head": HEAD, "reaction": 7})
        change.assert_has_calls([
            call("POST", "issues/comments/80/reactions", content="eyes"),
        ])

    @patch("status.change")
    def test_review_receipt_drives_completion(self, change):
        for result, state, expected in (
            ("success", "APPROVED", "success"),
            ("success", "COMMENTED", "success"),
            ("success", "CHANGES_REQUESTED", "success"),
            ("success", "", "cancelled"),
            ("cancelled", "", "cancelled"),
            ("cancelled", "APPROVED", "cancelled"),
            ("skipped", "COMMENTED", "cancelled"),
            ("failure", "APPROVED", "failure"),
            ("failure", "", "failure"),
        ):
            with self.subTest(result=result, state=state):
                change.reset_mock()
                status.finish(3, "url", dict(CHECK_ID="6", COMMENT_ID="80", REACTION_ID="7",
                                            REVIEW_STATE=state, JOB_RESULT=result))
                change.assert_any_call("PATCH", "check-runs/6", status="completed", conclusion=expected)
                change.assert_any_call("DELETE", "issues/comments/80/reactions/7")
                calls = change.call_args_list
                self.assertEqual(call("POST", "issues/3/labels", labels=["ai-approved"]) in calls,
                                 expected == "success" and state == "APPROVED")
                self.assertEqual(call("POST", "issues/comments/80/reactions", content="+1") in calls,
                                 expected == "success")
                self.assertEqual(any(c.args[1] == "issues/3/comments" for c in calls),
                                 expected != "success")

    @patch("status.change")
    def test_denied_eyes_links_the_run_without_stopping_analysis(self, change):
        for fallback in ({}, RuntimeError("HTTP 403")):
            change.reset_mock()
            change.side_effect = [RuntimeError("HTTP 403"), fallback]
            self.assertEqual(status.begin(Service(), command(), "run-url"), {"head": HEAD})
            self.assertEqual(change.call_args.args, ("POST", "issues/3/comments"))
            body = change.call_args.kwargs["body"]
            for item in ("#issuecomment-80", HEAD[:12], "run-url", "<!-- struct-review-status -->"):
                self.assertIn(item, body)

    @patch("status.change")
    def test_denied_thumbs_up_cannot_undo_delivery(self, change):
        change.side_effect = [{}, {}, RuntimeError("HTTP 403")]
        status.finish(3, "url", dict(CHECK_ID="6", COMMENT_ID="80", REACTION_ID="7",
                                     REVIEW_STATE="COMMENTED", JOB_RESULT="success"))
        change.assert_has_calls([
            call("PATCH", "check-runs/6", status="completed", conclusion="success"),
            call("DELETE", "issues/comments/80/reactions/7"),
            call("POST", "issues/comments/80/reactions", content="+1"),
        ])

    @patch("status.change")
    def test_skip_links_request_and_never_echoes_inputs(self, change):
        for code in (*status.REASONS, "untrusted text"):
            with self.subTest(code=code):
                change.reset_mock()
                status.finish(3, "url", dict(CHECK_ID="6", COMMENT_ID="80", REACTION_ID="7",
                                            REVIEW_STATE="", JOB_RESULT="success", SKIP_CODE=code))
                post = change.call_args
                self.assertEqual(post.args, ("POST", "issues/3/comments"))
                body = post.kwargs["body"]
                self.assertIn("#issuecomment-80", body)
                self.assertIn(status.REASONS.get(code, "No review receipt"), body)
                self.assertNotIn("untrusted text", body)

    @patch("status.change")
    def test_three_requests_finalize_their_own_check_and_reaction(self, change):
        for comment, result in ((81, "cancelled"), (80, "success"), (82, "success")):
            change.reset_mock()
            status.finish(3, "url", dict(CHECK_ID=str(comment), COMMENT_ID=str(comment),
                                        REACTION_ID="7", JOB_RESULT=result,
                                        REVIEW_STATE="COMMENTED" if result == "success" else ""))
            change.assert_any_call("PATCH", f"check-runs/{comment}", status="completed", conclusion=result)
            change.assert_any_call("DELETE", f"issues/comments/{comment}/reactions/7")
            if result == "cancelled":
                self.assertIn("superseded", change.call_args.kwargs["body"])
            else:
                change.assert_any_call("POST", f"issues/comments/{comment}/reactions", content="+1")


class ProcessTrial(unittest.TestCase):
    def test_workflow_handoff_and_interruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            event, output, calls = (root / name for name in ("event", "output", "calls"))
            fixture = root / "gh"
            fixture.write_text(f"#!{sys.executable}\n" + """
import json, os, sys
assert sys.argv[1:3] == ["api", "-X"]
method, path = sys.argv[3:5]
assert os.environ["GH_TOKEN"] == "fixture"
assert "REVIEW_TOKEN" not in os.environ
data = json.load(sys.stdin)
with open(os.environ["CALLS"], "a") as log:
    print(json.dumps([method, path, data]), file=log)
if method == "POST" and path.endswith("/check-runs") and os.environ.get("FAIL_CREATE"):
    sys.exit(1)
if method == "PATCH" and os.environ.get("FAIL_PATCH"):
    sys.exit(1)
if method == "GET" and "check-runs" in path:
    if os.environ.get("RECOVERY") == "error":
        sys.exit(1)
    print(json.dumps({"check_runs": [
        dict(id=n, app=dict(id=15368), head_sha=os.environ["TARGET"], name="PR Review",
             details_url="https://github.com/struct-dot-ai/logbox/actions/runs/" + str(n))
        for n in ([99] if os.environ.get("RECOVERY") == "missing" else [99, 100])]}))
elif method == "GET" and os.environ.get("MANY_EYES") and path.endswith("&page=1"):
    print(json.dumps([dict(id=i, user=dict(login=f"reader-{i}")) for i in range(200, 300)]))
elif method == "GET":
    print(json.dumps([dict(id=71, user=dict(login="github-actions[bot]")),
                      dict(id=72, user=dict(login="owner"))]))
else:
    print(json.dumps({"id": 100 if path.endswith("check-runs") else 71}))
""")
            fixture.chmod(0o700)
            env = dict(PATH=tmp, GH_TOKEN="fixture", GITHUB_RUN_ATTEMPT="1",
                       GITHUB_EVENT_PATH=str(event), GITHUB_SHA=BASE, GITHUB_RUN_ID="100",
                       GITHUB_OUTPUT=str(output), CALLS=str(calls), COMMENT_ID="80")
            # Run the real entry point and gh subprocess. Stub reads only.
            driver = """
from test_review import Service
import os, runpy, sys, transport
def service(*args):
    api = Service()
    if os.environ.get("PERMISSION_ERROR"):
        def unavailable(path):
            assert path == "collaborators/owner/permission"
            if os.environ["PERMISSION_ERROR"] == "timeout":
                raise TimeoutError("permission read timeout")
            raise transport.HTTPFailure(int(os.environ["PERMISSION_ERROR"]))
        api.get = unavailable
    if os.environ.get("REVOKED"):
        api.roles["owner"] = "read"
    if sys.argv[1] == "finish":
        api.pr["head"]["sha"] = "c" * 40
    return api
transport.GitHub = service
runpy.run_module("status", run_name="__main__")
"""

            def run(stage, **values):
                subprocess.run([sys.executable, "-B", "-c", driver, stage],
                               env={**env, **values}, cwd=Path(__file__).parent, check=True,
                               stderr=subprocess.PIPE)

            event.write_text(json.dumps(command(AUTHOR)))
            run("begin")
            self.assertFalse(output.exists() or calls.exists())
            event.write_text(json.dumps(command(head="c" * 40)))
            run("begin")
            self.assertFalse(output.exists())
            notice, = [json.loads(line) for line in calls.read_text().splitlines()]
            self.assertIn("Review skipped", notice[2]["body"])
            bare = command()
            bare["comment"]["body"] = "/review"
            event.write_text(json.dumps(bare))
            calls.write_text("")
            run("finish", TARGET="", CHECK_ID="", REACTION_ID="", BEGIN_RESULT="cancelled",
                JOB_RESULT="skipped", REVIEW_STATE="")
            writes = [json.loads(line) for line in calls.read_text().splitlines()]
            self.assertEqual([m for m, _, _ in writes], ["GET", "DELETE", "POST"])
            self.assertIn("superseded", writes[-1][2]["body"])
            calls.write_text("")
            run("finish", TARGET="", CHECK_ID="", REACTION_ID="", BEGIN_RESULT="cancelled",
                JOB_RESULT="skipped", REVIEW_STATE="", REVOKED="yes")
            writes = [json.loads(line) for line in calls.read_text().splitlines()]
            self.assertEqual([m for m, _, _ in writes], ["GET", "DELETE"])
            self.assertTrue(writes[-1][1].endswith("issues/comments/80/reactions/71"))
            print("Cancelled startup after access loss removed only the owned reaction")
            for error in ("403", "503", "timeout"):
                calls.write_text("")
                with self.assertRaises(subprocess.CalledProcessError) as failure:
                    run("finish", TARGET="", CHECK_ID="", REACTION_ID="", BEGIN_RESULT="cancelled",
                        JOB_RESULT="skipped", REVIEW_STATE="", PERMISSION_ERROR=error)
                self.assertIn(error, failure.exception.stderr.decode())
                writes = [json.loads(line) for line in calls.read_text().splitlines()]
                self.assertEqual([m for m, _, _ in writes], ["GET", "DELETE"])
                self.assertTrue(writes[-1][1].endswith("issues/comments/80/reactions/71"))
                print(f"Permission read {error} propagated after owned reaction cleanup only")
            # The first runner persists the original target before check allocation.
            run("begin")
            recorded = output.read_text().splitlines()
            self.assertEqual(recorded, ["target=" + HEAD, "reaction=71"])
            calls.write_text("")
            with self.assertRaises(subprocess.CalledProcessError):
                run("progress", TARGET=HEAD, FAIL_CREATE="yes")
            self.assertEqual(output.read_text().splitlines(), recorded)
            create, = [json.loads(line) for line in calls.read_text().splitlines()]
            self.assertEqual(create[:2], ["POST", "repos/struct-dot-ai/logbox/check-runs"])
            for recovery in ("missing", "error"):
                with self.subTest(failed_start=recovery):
                    calls.write_text("")
                    params = dict(TARGET=HEAD, CHECK_ID="", REACTION_ID="", BEGIN_RESULT="failure",
                                  JOB_RESULT="skipped", REVIEW_STATE="", RECOVERY=recovery)
                    if recovery == "error":
                        with self.assertRaises(subprocess.CalledProcessError):
                            run("finish", **params)
                    else:
                        run("finish", **params)
                    writes = [json.loads(line) for line in calls.read_text().splitlines()]
                    self.assertEqual([m for m, _, _ in writes], ["GET", "GET", "DELETE", "POST"])
                    self.assertIn(f"commits/{HEAD}/check-runs", writes[0][1])
                    self.assertTrue(writes[2][1].endswith("/comments/80/reactions/71"))
                    self.assertTrue(writes[3][1].endswith("/issues/3/comments"))
                    self.assertIn("review failed", writes[3][2]["body"])
                    self.assertTrue(writes[3][2]["body"].endswith("<!-- struct-review-status -->"))
                    self.assertIn("actions/runs/100", writes[3][2]["body"])

            run("progress", TARGET=HEAD)
            lines = output.read_text().splitlines()
            self.assertEqual(lines, recorded + ["check=100"])
            for saved, result, receipt in (
                (1, "cancelled", ""), (2, "cancelled", ""), (3, "failure", ""),
                (3, "success", "APPROVED"), (3, "success", "COMMENTED"),
                (3, "success", "CHANGES_REQUESTED"),
            ):
                # Losing the check runner's outputs cannot lose the original
                # bare request target, even after another push.
                step = dict(line.split("=", 1) for line in lines[:saved])
                calls.write_text("")
                run("finish", TARGET=step["target"], CHECK_ID=step.get("check", ""),
                    REACTION_ID=step.get("reaction", ""), REVIEW_STATE=receipt, JOB_RESULT=result)
                writes = [json.loads(line) for line in calls.read_text().splitlines()]
                patches = [(p, data["conclusion"]) for m, p, data in writes if m == "PATCH"]
                expected = "success" if receipt else "failure" if result == "failure" else "cancelled"
                if saved < 3:
                    self.assertIn(f"commits/{HEAD}/check-runs", writes[0][1])
                self.assertEqual(patches, [("repos/struct-dot-ai/logbox/check-runs/100", expected)])
                self.assertEqual([p.split("issues/")[-1] for m, p, _ in writes if m == "DELETE"],
                                 ["comments/80/reactions/71"])
                self.assertEqual(any(d.get("content") == "+1" for _, _, d in writes), bool(receipt))
                self.assertEqual(any(d.get("labels") for _, _, d in writes), receipt == "APPROVED")
                self.assertFalse(any("/reviews" in p for _, p, _ in writes))

            # The bot follows a full page of human reactions on this comment.
            calls.write_text("")
            run("finish", TARGET=HEAD, CHECK_ID="100", REACTION_ID="", MANY_EYES="yes",
                REVIEW_STATE="COMMENTED", JOB_RESULT="success")
            writes = [json.loads(line) for line in calls.read_text().splitlines()]
            reactions = "repos/struct-dot-ai/logbox/issues/comments/80/reactions"
            self.assertEqual(writes, [
                ["PATCH", "repos/struct-dot-ai/logbox/check-runs/100",
                 {"status": "completed", "conclusion": "success"}],
                ["GET", reactions + "?content=eyes&per_page=100&page=1", {}],
                ["GET", reactions + "?content=eyes&per_page=100&page=2", {}],
                ["DELETE", reactions + "/71", {}],
                ["POST", reactions, {"content": "+1"}],
            ])

            # A skipped review can recover only the check associated with its run.
            for startup in ("failure", "cancelled", "success"):
                with self.subTest(startup=startup):
                    calls.write_text("")
                    run("finish", TARGET=HEAD, CHECK_ID="", REACTION_ID="", BEGIN_RESULT=startup,
                        JOB_RESULT="skipped", REVIEW_STATE="")
                    writes = [json.loads(line) for line in calls.read_text().splitlines()]
                    methods = [m for m, _, _ in writes]
                    self.assertEqual(methods, ["GET", "PATCH", "GET", "DELETE", "POST"])
                    self.assertTrue(writes[1][1].endswith("/check-runs/100"))
                    self.assertEqual(writes[1][2]["conclusion"],
                                     "failure" if startup == "failure" else "cancelled")
                    self.assertTrue(writes[3][1].endswith("/comments/80/reactions/71"))
                    if startup == "failure":
                        self.assertTrue(writes[-1][1].endswith("/issues/3/comments"))
                        self.assertIn("review failed", writes[-1][2]["body"])

            for recovery in ("error", "missing"):
                with self.subTest(recovery=recovery):
                    calls.write_text("")
                    params = dict(TARGET=HEAD, CHECK_ID="", REACTION_ID="", RECOVERY=recovery,
                                  REVIEW_STATE="APPROVED", JOB_RESULT="success")
                    if recovery == "error":
                        with self.assertRaises(subprocess.CalledProcessError):
                            run("finish", **params)
                    else:
                        run("finish", **params)
                    writes = [json.loads(line) for line in calls.read_text().splitlines()]
                    expected = ["GET", "GET", "DELETE"]
                    if recovery == "missing":
                        # A verified delivery still counts if progress was never allocated.
                        expected.extend(["POST", "POST", "POST"])
                        self.assertEqual(writes[-1][2], {"content": "+1"})
                    self.assertEqual([m for m, _, _ in writes], expected)
                    self.assertIn(f"commits/{HEAD}/check-runs", writes[0][1])
                    self.assertIn("comments/80/reactions?content=eyes", writes[1][1])
                    self.assertTrue(writes[2][1].endswith("/comments/80/reactions/71"))

            calls.write_text("")
            with self.assertRaises(subprocess.CalledProcessError):
                run("finish", TARGET=HEAD, CHECK_ID="100", REACTION_ID="71",
                    REVIEW_STATE="APPROVED", JOB_RESULT="success", FAIL_PATCH="yes")
            writes = [json.loads(line) for line in calls.read_text().splitlines()]
            self.assertEqual([m for m, _, _ in writes], ["PATCH", "DELETE"])
            self.assertTrue(writes[-1][1].endswith("/comments/80/reactions/71"))
