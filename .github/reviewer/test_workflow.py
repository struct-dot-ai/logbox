"""Rehearse review job handoffs with local Git objects and no network access."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import run
import status
from source import prepare_source
from test_review import Service, command
from test_verdict import file, finding, sample_result


GUIDE = "docs/self-hosting/backups-and-upgrades.md"
SMOKE = "image/tests/smoke.sh"
LOCK = "crates/struct-telemetry/src/lock.rs"
PYTHON_GUIDE = "docs/observability/instrumentation/python.mdx"
POLLER = "sdks/python/src/struct_sdk/_observations/poller.py"
SITE = "docs/help/faq.mdx"
RELEASE = "docs/changelog/python-sdk.mdx"
RULES = "engineering/product/python-observations.md"


class Workflow(unittest.TestCase):
    def test_request_lifecycle(self):
        workflow = (Path(__file__).resolve().parents[1] / "workflows/struct-review.yml").read_text()
        begin, rest = workflow.split("\n  progress:\n")
        progress, rest = rest.split("\n  feedback:\n")
        feedback, finish = rest.split("\n  finish:\n")
        for job in (progress, feedback):
            self.assertIn("needs: begin\n", job)
            self.assertIn("needs.begin.outputs.target", job)
        self.assertIn("needs: [begin, progress, feedback]", finish)
        for ref in ("begin.outputs.target", "begin.outputs.reaction", "progress.outputs.check",
                    "feedback.outputs.skip_code", "feedback.outputs.review_state"):
            self.assertIn("needs." + ref, finish)
        # PR reactions and labels failed with an issues-only write token.
        for job in (begin, finish):
            self.assertIn("      pull-requests: write", job)
            self.assertIn("      issues: write", job)
        self.assertNotIn("pull-requests: write", progress)
        self.assertNotIn("issues: write", progress)
        for job in (begin, progress, finish):
            self.assertNotIn("contents: write", job)
            self.assertIn("persist-credentials: false", job)
            self.assertIn("ref: ${{ github.sha }}", job)
            self.assertNotIn("secrets.", job)
            self.assertNotIn("environment: struct-review", job)
        # The analysis job inherits read-only workflow permissions. Only
        # delivery mints a separate narrowly scoped App token after validation.
        self.assertNotIn(": write", begin.split("jobs:", 1)[0])
        self.assertNotIn("permissions:", feedback)
        self.assertLess(feedback.index("run.py validate"), feedback.index("permission-pull-requests: write"))
        self.assertIn("environment: struct-review", feedback)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def git(*args):
                return subprocess.check_output(
                    ["git", "-c", "user.name=Test", "-c", "user.email=test@users.noreply.github.com",
                     "-c", "commit.gpgSign=false", *args], cwd=root, text=True,
                ).strip()

            git("init", "-q", "-b", "main")
            git("commit", "--allow-empty", "-qm", "event")
            event_sha = git("rev-parse", "HEAD")
            git("switch", "-qc", "proposal")
            path = root / "cli/test.ts"
            path.parent.mkdir()
            path.write_text("new\n")
            git("add", "cli")
            git("commit", "-qm", "proposal")
            head = git("rev-parse", "HEAD")
            git("update-ref", "refs/remotes/pr/head", head)
            git("switch", "-q", "main")
            git("commit", "--allow-empty", "-qm", "queued advance")
            base = git("rev-parse", "HEAD")
            for case in ("fresh", "push", "lost-check", "cancel", "unrelated-cached",
                         "unrelated-refreshed", "overlap", "push-after-analysis"):
                with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp:
                    self.rehearse(Path(tmp), root, event_sha, base, head, case)

            # The GitHub PR diff can shrink when main incorporates an ancestor
            # between checkout and file collection. The pinned diff still counts.
            git("switch", "--detach", "-q", base)
            path.parent.mkdir(exist_ok=True)
            path.write_text("line\n" * 1000)
            git("add", "cli")
            git("commit", "-qm", "ancestor")
            ancestor = git("rev-parse", "HEAD")
            with path.open("a") as out:
                out.write("new\n")
            git("commit", "-qam", "one more line")
            large = git("rev-parse", "HEAD")
            git("update-ref", "refs/remotes/pr/head", large)
            git("switch", "--detach", "-q", base)
            with tempfile.TemporaryDirectory() as tmp:
                self.rehearse(Path(tmp), root, event_sha, base, large, "smaller-live-diff", advance=ancestor)

            with tempfile.TemporaryDirectory() as tmp:
                self.rehearse(Path(tmp), root, event_sha, base, large, "missing-live-path", advance=ancestor)

            with tempfile.TemporaryDirectory() as tmp:
                self.rehearse(Path(tmp), root, event_sha, base, large, "missing-decision-path", advance=ancestor)

            # Advance main across shared consumers, including engineering rules.
            # Each fixture exercises both cached and refreshed GitHub base SHAs.
            for reviewed, changed in (
                (GUIDE, SMOKE), (SMOKE, GUIDE), (GUIDE, LOCK), (LOCK, GUIDE),
                (PYTHON_GUIDE, POLLER), (POLLER, PYTHON_GUIDE), (POLLER, SITE), (SITE, POLLER),
                (RULES, POLLER), (POLLER, RULES), (RELEASE, POLLER), (POLLER, RELEASE),
            ):
                git("switch", "--detach", "-q", event_sha)
                fixture = {
                    RELEASE: "## Unpublished\n\nObservations poll https://old.example.invalid.\n",
                    POLLER: 'DEFAULT_API_URL = "https://old.example.invalid"\n',
                } if RELEASE in (reviewed, changed) else {}
                if fixture:
                    for name, text in fixture.items():
                        (root / name).parent.mkdir(parents=True, exist_ok=True)
                        (root / name).write_text(text)
                    git("add", *fixture)
                    git("commit", "-qm", "document default")
                common = git("rev-parse", "HEAD")
                path = root / reviewed
                path.parent.mkdir(parents=True, exist_ok=True)
                content = "---\ncovers:\n  - sdks/python/**\n---\n" if reviewed == RULES else "new\n"
                path.write_text(fixture.get(reviewed, content).replace("old.example", "new.example"))
                git("add", reviewed)
                git("commit", "-qm", "proposal")
                head = git("rev-parse", "HEAD")
                git("update-ref", "refs/remotes/pr/head", head)
                pinned = common if fixture else base
                git("switch", "--detach", "-q", pinned)
                other = root / changed
                other.parent.mkdir(parents=True, exist_ok=True)
                other.write_text(fixture.get(changed, "changed recovery command\n")
                                 .replace("old.example", "other.example"))
                git("add", changed)
                git("commit", "-qm", "updated commands")
                advance = git("rev-parse", "HEAD")
                self.assertEqual(git("merge-base", advance, head), git("merge-base", pinned, head))
                git("switch", "--detach", "-q", pinned)
                pair = "site" if SITE in (reviewed, changed) else "related"
                for case in (pair + "-cached", pair + "-refreshed"):
                    with self.subTest(case=case, path=reviewed), tempfile.TemporaryDirectory() as tmp:
                        self.rehearse(Path(tmp), root, common, pinned, head, case, reviewed, changed, advance)

    def rehearse(self, tmp, root, event_sha, base, head, case,
                 reviewed="cli/test.ts", changed=None, advance=None):
        api = Service()
        api.base = api.main = base
        api.pr["base"]["sha"] = base
        api.pr["head"]["sha"] = head
        api.rows["pulls/3/files"] = [dict(file(reviewed), status="added", deletions=0,
                                         patch="@@ -0,0 +1 @@\n+new")]
        smaller = case in ("smaller-live-diff", "missing-live-path", "missing-decision-path")
        if smaller:
            api.pr["base"]["sha"] = advance
        if case in ("missing-live-path", "missing-decision-path"):
            api.rows["pulls/3/files"][0]["filename"] = "cli/different.ts"
        if case == "missing-decision-path":
            api.rows["pulls/3/reviews"].append(dict(
                id=7, user=dict(login="example[bot]", type="Bot"), commit_id=head,
                state="APPROVED", body="",
            ))
        if RELEASE in (reviewed, changed):
            patch_text = subprocess.check_output(
                ["git", "diff", f"{base}...{head}", "--", reviewed], cwd=root, text=True,
            )
            api.rows["pulls/3/files"] = [dict(file(reviewed), patch=patch_text[patch_text.index("@@"):])]
        event = command()
        event["comment"]["body"] = "/review"
        (tmp / "event").write_text(json.dumps(event))
        output = tmp / "outputs"
        env = dict(GITHUB_EVENT_NAME="issue_comment", GITHUB_SHA=event_sha,
                   GITHUB_EVENT_PATH=str(tmp / "event"), GITHUB_OUTPUT=str(output),
                   GITHUB_RUN_ATTEMPT="1", GITHUB_RUN_ID="100", RUNNER_TEMP=str(tmp),
                   GH_TOKEN="fixture")
        calls = []

        def record(method, path, **data):
            calls.append((method, path, data))
            if method == "GET":
                self.assertIn(f"commits/{head}/check-runs", path)
                return {"check_runs": [
                    dict(app={"id": 15368}, name="PR Review", head_sha=head, id=i,
                         details_url=f"https://github.com/struct-dot-ai/logbox/actions/runs/{i}")
                    for i in (99, 100)
                ]}
            return {"id": 100 if path == "check-runs" else 71}

        def stage(entry, name, **values):
            output.write_text("")
            with patch.dict(os.environ, {**env, **values}, clear=True):
                entry(name)
            return dict(line.split("=", 1) for line in output.read_text().splitlines())

        with patch("status.GitHub", return_value=api), patch("status.change", side_effect=record), \
                patch("run.GitHub", return_value=api), patch("transport.request") as publish:
            start = stage(status.main, "begin")
            self.assertEqual(start, {"target": head, "reaction": "71"})
            self.assertEqual(calls[0][2], {"content": "eyes"})
            check = stage(status.main, "progress", TARGET=start["target"])
            self.assertEqual(calls[1][2]["head_sha"], head)
            if case == "lost-check":
                check.clear()
            if case in ("push", "lost-check"):
                api.pr["head"]["sha"] = "f" * 40
            outcome = {}
            if case != "cancel":
                mode = "approve" if smaller else "feedback"
                settings = dict(STRUCT_REVIEW_MODE=mode,
                                APP_SLUG="example", REVIEW_BASE=base)
                outcome = stage(run.entrypoint, "collect", REVIEW_HEAD=start["target"], **settings)
                if outcome.get("eligible"):
                    prepare_source(root, tmp)
                    self.assertEqual(json.loads((tmp / "pr.json").read_text())["base_sha"], base)
                    result = sample_result(base, head)
                    if case == "missing-live-path":
                        result["findings"] = [finding("INFO", reviewed)]
                    if case == "missing-decision-path":
                        result["decisions"] = [dict(
                            key="timeout", kind="product", title="Timeout",
                            before="Fixed", after="Configurable", confirmation_comment_id=0,
                            confirmation_kind="", confirmation_quote="", path=reviewed, line=1,
                        )]
                        result["requirements"][0].update(change="changed", decision_key="timeout")
                    (tmp / "codex-output.json").write_text(json.dumps(result))
                    stage(run.entrypoint, "validate", **settings)
                    if case != "fresh":
                        api.main = advance or "e" * 40
                        if case.endswith("-refreshed"):
                            api.pr["base"]["sha"] = api.main
                        if case == "push-after-analysis":
                            api.pr["head"]["sha"] = "f" * 40
                        api.rows.pop("pulls/3/files")
                    state = "CHANGES_REQUESTED" if case == "missing-decision-path" else "COMMENTED"
                    publish.return_value = dict(id=8, commit_id=head, state=state)
                    outcome = stage(run.entrypoint, "deliver", REVIEW_TOKEN="fixture",
                                    ISSUED_APP_SLUG="example", **settings)
            stage(status.main, "finish", TARGET=start["target"], COMMENT_ID="80",
                  CHECK_ID=check.get("check", ""), REACTION_ID=start["reaction"],
                  BEGIN_RESULT="success", JOB_RESULT="cancelled" if case == "cancel" else "success",
                  REVIEW_STATE=outcome.get("review_state", ""), SKIP_CODE=outcome.get("skip_code", ""))
            delivered = case not in ("push", "lost-check", "cancel")
            self.assertIn(("DELETE", "issues/comments/80/reactions/71", {}), calls)
            self.assertEqual([p for m, p, _ in calls if m == "PATCH"], ["check-runs/100"])
            self.assertEqual([v["conclusion"] for m, _, v in calls if m == "PATCH"],
                             ["success" if delivered else "cancelled"])
            if delivered:
                publish.assert_called_once()
                fields = publish.call_args.args[-1]
                expected = "REQUEST_CHANGES" if case == "missing-decision-path" else "COMMENT"
                self.assertEqual((fields["commit_id"], fields["event"]), (head, expected))
                if case == "missing-decision-path":
                    self.assertIn("I confirm P1.", fields["body"])
                    self.assertIn("| Behavior verified |", fields["body"])
                    self.assertFalse(fields["comments"])
                self.assertIn(base, fields["body"])
                if case == "smaller-live-diff":
                    self.assertIn("The PR snapshot is incomplete", fields["body"])
                if case == "missing-live-path":
                    self.assertIn(result["findings"][0]["body"], fields["body"])
                    self.assertIn("cli/test.ts L1", fields["body"])
                    self.assertFalse(fields["comments"])
                self.assertEqual("The PR head changed" in fields["body"], case == "push-after-analysis")
                self.assertEqual(calls[-1][2], {"content": "+1"})
            else:
                publish.assert_not_called()
                self.assertEqual(calls[-1][:2], ("POST", "issues/3/comments"))
                reason = "cancelled" if case == "cancel" else "head"
                for expected in (status.REASONS[reason], "#issuecomment-80", "actions/runs/100"):
                    self.assertIn(expected, calls[-1][2]["body"])
            print(f"Review rehearsal {case} {reviewed} vs {changed} delivered={delivered} check=100 eyes=cleared")
