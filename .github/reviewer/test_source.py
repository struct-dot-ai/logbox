"""Read a real three-dot diff, keeping the proposed tree out of the checkout."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest

from unittest.mock import patch

import run
from source import StaleRevision, matches_comparison, prepare_source
from test_review import Service, command
from test_verdict import finding, sample_result


class GitReview(unittest.TestCase):
    def test_pinned_counts_include_both_rename_paths(self):
        row = dict(filename="new\tfile", previous_filename="old file", additions=0, deletions=0)
        stats = b"0\t0\t\0old file\0new\tfile\0"
        self.assertTrue(matches_comparison(stats, [row]))
        self.assertFalse(matches_comparison(stats, [dict(row, previous_filename="other")]))
        self.assertFalse(matches_comparison(stats, [dict(row, additions=1)]))
        self.assertFalse(matches_comparison(stats[:-10], [row]))

    def test_delivery_is_serialized_and_requires_a_current_checkout(self):
        workflow = (Path(__file__).resolve().parents[1] / "workflows/struct-review.yml").read_text()
        feedback = workflow.split("\n  feedback:\n", 1)[1].split("\n  finish:\n", 1)[0]
        self.assertIn("group: struct-review-feedback-${{ github.event.issue.number }}\n", feedback)
        self.assertIn("cancel-in-progress: false", feedback)
        self.assertEqual(feedback.count("if: steps.source.outputs.current == 'true'"), 4)

    def test_queued_workflow_checks_main_before_collection(self):
        workflow = (Path(__file__).resolve().parents[1] / "workflows/struct-review.yml").read_text()
        feedback = workflow.split("\n  feedback:\n", 1)[1].split("\n  finish:\n", 1)[0]
        self.assertEqual(feedback.count("REVIEW_BASE: ${{ steps.base.outputs.sha }}"), 2)
        self.assertIn("ref: ${{ steps.base.outputs.sha }}", feedback)
        self.assertIn("if: steps.policy.outputs.current == 'true'", feedback)
        policy = feedback.split("      - id: policy\n")[1].split("      - id: collect\n")[0]
        script = textwrap.dedent(policy.split("        run: |\n")[1])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / "result"

            def git(*args):
                return subprocess.check_output(["git", *args], cwd=root, text=True).strip()

            def check(event, expected):
                output.write_text("")
                subprocess.run(["bash", "-c", script], cwd=root, check=True,
                               env=dict(os.environ, GITHUB_SHA=event, GITHUB_OUTPUT=str(output)))
                self.assertEqual(output.read_text().strip(), expected)

            git("init", "-q")
            git("config", "user.name", "Reviewer")
            git("config", "user.email", "reviewer@users.noreply.github.com")
            git("commit", "--allow-empty", "-qm", "event")
            event = git("rev-parse", "HEAD")
            git("commit", "--allow-empty", "-qm", "unrelated merge")
            check(event, "current=true")
            advanced = git("rev-parse", "HEAD")
            git("switch", "--detach", "-q", event)
            check(advanced, "skip_code=workflow")
            git("switch", "--detach", "-q", advanced)
            path = root / ".github/workflows/struct-review.yml"
            path.parent.mkdir(parents=True)
            path.write_text("changed")
            git("add", ".github")
            git("commit", "-qm", "updated workflow")
            check(event, "skip_code=workflow")

    def test_fetch_authentication_is_scoped_to_the_git_command(self):
        workflow = (Path(__file__).resolve().parents[1] / "workflows/struct-review.yml").read_text()
        feedback = workflow.split("\n  feedback:\n", 1)[1].split("\n  finish:\n", 1)[0]
        checkout, rest = feedback.split("      - name: Fetch the proposed commit", 1)
        fetch, rest = rest.split("      - id: source", 1)
        self.assertIn("persist-credentials: false", checkout)
        self.assertIn("if: steps.collect.outputs.eligible == 'true'", fetch)
        self.assertIn("GH_TOKEN: ${{ github.token }}", fetch)
        self.assertIn("git -c credential.helper= -c 'credential.https://github.com.helper=!gh auth git-credential'", fetch)
        self.assertIn('-c http.proactiveAuth=basic fetch --no-tags origin "+refs/pull/$PR_NUMBER/head:refs/remotes/pr/head"', fetch)
        self.assertNotIn("GH_TOKEN", rest.split("      - id: deliver", 1)[0])

    def test_azure_resource_requires_explicit_variable_and_fails_closed(self):
        workflow = (Path(__file__).resolve().parents[1] / "workflows/struct-review.yml").read_text()
        feedback = workflow.split("\n  feedback:\n", 1)[1].split("\n  finish:\n", 1)[0]
        self.assertIn("AZURE_RESOURCE: ${{ vars.STRUCT_REVIEW_AZURE_RESOURCE }}\n", feedback)
        self.assertIn(
            "responses-api-endpoint: https://${{ vars.STRUCT_REVIEW_AZURE_RESOURCE }}.openai.azure.com/openai/v1/responses\n",
            feedback,
        )
        source_step = feedback.split("      - id: source\n", 1)[1].split("      - name: Review trusted base", 1)[0]
        guard = textwrap.dedent(source_step.split("        run: |\n", 1)[1]).split("python3 ", 1)[0]
        for value, snippet in (
            ("", "must be configured"),
            ("bad.host", "valid Azure OpenAI resource name"),
        ):
            with self.subTest(value=value):
                result = subprocess.run(
                    ["bash", "-c", guard], capture_output=True, text=True,
                    env=dict(os.environ, AZURE_RESOURCE=value),
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(snippet, result.stderr)
        ok = subprocess.run(
            ["bash", "-c", guard], capture_output=True, text=True,
            env=dict(os.environ, AZURE_RESOURCE="example-azure-resource"),
        )
        self.assertEqual(ok.returncode, 0)

    def test_large_docs_changes_check_git_modes_and_both_blobs_at_delivery(self):
        from test_review import BOT
        from test_verdict import file, snapshot

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)

            def git(*args):
                return subprocess.check_output(
                    ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                     "-c", "commit.gpgSign=false", *args], cwd=root
                ).decode().strip()

            git("init", "-q", "-b", "main")
            docs = root / "docs"
            docs.mkdir()
            old = {
                "plain.md": "", "active.mdx": "export const example = 1\n",
                "new.mdx": "", "mode.txt": "", "script.md": "#!/bin/sh\n",
                "directive.rst": ".. raw:: html\n", "old.md": "import Widget from './widget'\n",
            }
            for name, prefix in old.items():
                (docs / name).write_text(prefix + "context\n" * 8 + "old\n")
            code = "".join(f"value_{i} = {i}\n" for i in range(1999))
            (root / "code.py").write_text(code + "old\n")
            git("add", ".")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            git("switch", "-qc", "proposal")
            for name, prefix in old.items():
                if name == "new.mdx":
                    prefix = "{runExample()}\n"
                if name == "old.md":
                    (docs / name).unlink()
                    name, prefix = "moved.md", ""
                (docs / name).write_text(prefix + "context\n" * 8 + "new\n" * 1000)
            (root / "code.py").unlink()
            (docs / "code.md").write_text(code + "new\n")
            (docs / "mode.txt").chmod(0o755)
            git("add", "-A")
            git("update-index", "--chmod=+x", "docs/mode.txt")
            git("commit", "-qm", "change pages")
            head = git("rev-parse", "HEAD")
            git("switch", "-q", "main")

            api = Service()
            api.base = api.main = base
            api.pr["base"]["sha"] = base
            api.pr["head"]["sha"] = head
            api.pr["body"] = snapshot(head_sha=head)["description"]
            event = command(head=head)
            diff = git("diff", "-M", "-U0", base, head, "--", "code.py", "docs/code.md")
            self.assertIn("rename from code.py\n", diff)
            self.assertIn("rename to docs/code.md\n", diff)
            for name in (*old, "code.py"):
                with self.subTest(name=name), patch("run.Path.cwd", return_value=root):
                    change = file(f"docs/{name}", 1000)
                    if name == "old.md":
                        change.update(status="renamed", filename="docs/moved.md",
                                      previous_filename="docs/old.md")
                    if name == "code.py":
                        change = dict(file("docs/code.md"), status="renamed",
                                      previous_filename="code.py", patch="@@" + diff.split("\n@@", 1)[1])
                    api.rows["pulls/3/files"] = [change]
                    _, packet = run.review_context(api, event, BOT)
                    result = sample_result(base, head)
                    result["requirements"][0]["tests"]["detail"] += " Passed locally."
                    bundle = dict(result=result, fingerprint=run.fingerprint(packet, result))
                    expected = name == "plain.md"

                    def send(number, fields, *, approve=False):
                        self.assertEqual(approve, expected)
                        if not expected:
                            charged = {"code.py": 2000, "old.md": 1008}.get(name, 1001)
                            self.assertIn(f"{charged} changed lines", fields["body"])
                        return dict(id=1, commit_id=head, state="APPROVED" if approve else "COMMENTED")

                    run.deliver(api, event, BOT, bundle, send, approvals=True)
            self.assertEqual(git("rev-parse", "HEAD"), base)
            self.assertFalse(git("status", "--porcelain"))

    def test_large_divergent_review(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            root = directory / "repo"
            root.mkdir()

            def git(*args):
                return subprocess.check_output(
                    ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                     "-c", "commit.gpgSign=false", *args], cwd=root
                )

            git("init", "-q", "-b", "main")
            page = root / "engineering/product/task.md"
            page.parent.mkdir(parents=True)
            page.write_text("---\ncovers:\n  - src/*\n---\n# Task\nA prior guarantee.\n")
            git("add", ".")
            git("commit", "-qm", "base")
            git("switch", "-qc", "proposal")
            page.unlink()
            (root / "src").mkdir()
            path = "src/large file.txt"
            (root / path).write_text("contents\n" * 50000 + "last line\n")
            git("add", "-A")
            git("commit", "-qm", "proposal")
            git("update-ref", "refs/remotes/pr/head", "HEAD")
            head = git("rev-parse", "HEAD").decode().strip()
            git("switch", "-q", "main")
            (root / "unrelated").write_text("base only")
            git("add", ".")
            git("commit", "-qm", "unrelated")
            base = git("rev-parse", "HEAD").decode().strip()

            def bind(left, right):
                (directory / "pr.json").write_text(json.dumps({"base_sha": left, "head_sha": right}))
                prepare_source(root, directory)

            for left, right in ((head, head), (base, base)):
                with self.assertRaises(StaleRevision):
                    bind(left, right)
            bind(base, head)
            mapping = json.loads((directory / "mapping.json").read_text())
            self.assertEqual(mapping[path], ["engineering/product/task.md"])
            self.assertNotIn("unrelated", mapping)
            prompt = (directory / "review-prompt.md").read_text()
            self.assertIn(f"{base}...{head}", prompt)
            self.assertNotIn("last line", prompt)
            diff = git("diff", "--no-ext-diff", "--no-textconv", f"{base}...{head}", "--")
            self.assertGreater(len(diff), 320_000)
            self.assertIn(b"+last line", diff)
            self.assertNotIn(b"base only", diff)
            self.assertTrue(page.is_file())
            self.assertFalse((root / path).exists())
            self.assertFalse(git("status", "--porcelain"))

            # Exercise all workflow stages with real Git objects and synthetic
            # provider output. Keep the original hunks when the PR moves.
            api = Service()
            api.base = api.main = base
            api.pr["base"]["sha"] = base
            api.pr["head"]["sha"] = head
            api.pr["changed_files"] = 2
            api.rows["pulls/3/files"] = [
                dict(filename=path, status="added", additions=50001, deletions=0,
                     patch="@@ -0,0 +1,50001 @@\n" + "+contents\n" * 50000 + "+last line"),
                dict(filename="engineering/product/task.md", status="removed",
                     additions=0, deletions=6, patch=None),
            ]
            event = directory / "event.json"
            event.write_text(json.dumps(command(head=head)))
            output = directory / "out"
            env = dict(STRUCT_REVIEW_MODE="feedback", GITHUB_EVENT_NAME="issue_comment",
                       GITHUB_RUN_ATTEMPT="1", APP_SLUG="example", ISSUED_APP_SLUG="example",
                       GITHUB_EVENT_PATH=str(event), GITHUB_SHA=base, GITHUB_RUN_ID="100",
                       RUNNER_TEMP=temp, GITHUB_OUTPUT=str(output), REVIEW_HEAD=head)
            with patch.dict(os.environ, env, clear=True), patch("run.GitHub", return_value=api), \
                    patch("transport.request") as send:
                os.environ["REVIEW_HEAD"] = base
                with self.assertRaises(run.Skip):
                    run.main("collect")
                os.environ["REVIEW_HEAD"] = head
                run.main("collect")
                prepare_source(root, directory)
                result = sample_result(base, head)
                result["findings"] = [dict(finding("INFO", path), start_line=50001, line=50001)]
                result["decisions"] = [dict(
                    key="include-end", kind="product", title="Include the last line",
                    before="Skip the last line", after="Include the last line",
                    confirmation_comment_id=0, confirmation_kind="", confirmation_quote="", path=path, line=50000,
                )]
                result["requirements"][0].update(change="changed", decision_key="include-end")
                (directory / "codex-output.json").write_text(json.dumps(result))
                run.main("validate")
                send.assert_not_called()
                send.return_value = dict(id=30, state="COMMENTED", commit_id=head)
                os.environ["REVIEW_TOKEN"] = "synthetic"
                original = api.pr["body"]
                api.pr["body"] = "Changed after validation"
                with self.assertRaises(run.Skip):
                    run.main("deliver")
                api.pr["body"] = original
                api.pr["head"]["sha"] = base
                send.assert_not_called()
                run.main("deliver")
                stale = send.call_args.args[-1]
                self.assertEqual((stale["event"], stale["commit_id"]), ("COMMENT", head))
                self.assertFalse(stale["comments"])
                self.assertIn("The PR head changed", stale["body"])
                self.assertIn("L50001", stale["body"])
                self.assertIn("I confirm P1.", stale["body"])
                api.rows["pulls/3/reviews"].append(dict(
                    send.return_value, body=stale["body"], user=dict(login="example[bot]", type="Bot"),
                ))
                api.pr["head"]["sha"] = head
                with self.assertRaisesRegex(run.Skip, "already delivered"):
                    run.main("deliver")
                send.assert_called_once()

                # Independently render an ordinary request with no prior reviews.
                api.rows["pulls/3/reviews"].clear()
                fresh = command(head=head)
                fresh["comment"]["id"] += 1
                event.write_text(json.dumps(fresh))
                run.main("collect")
                prepare_source(root, directory)
                run.main("validate")
                run.main("deliver")
                self.assertEqual(send.call_count, 2)
                fields = send.call_args.args[-1]
                self.assertEqual((fields["event"], fields["commit_id"]), ("COMMENT", head))
                self.assertEqual(fields["comments"][0]["line"], 50001)
                self.assertIn("INFO", fields["comments"][0]["body"])
                self.assertIn("I confirm P1.", fields["comments"][1]["body"])
                self.assertIn("| Behavior verified |", fields["body"])
                self.assertIn("<details>", fields["body"])
                self.assertIn("review_state=COMMENTED", output.read_text())
