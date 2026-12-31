"""Exercise the review policy through to the GitHub receipt using synthetic data."""

import unittest
from unittest.mock import patch

import run
from findings import Revision
from test_review import BOT, PR, command
from test_verdict import HEAD, file, finding, sample_result, snapshot

JOB = "https://github.com/struct-dot-ai/logbox/actions/runs/123/job/456"


class Delivery(unittest.TestCase):
    def submit(self, *, enabled=True, result=None, receipt=None, **changes):
        changes.setdefault("checks", [{"name": "Build & Test", "app_id": 15368,
                                      "url": "https://example.org/check", "conclusion": "success"},
                                     {"name": "parity / Python SDK (3.12)", "app_id": 15368,
                                      "url": JOB, "conclusion": "success"}])
        packet = snapshot(number=3, **changes)
        if result is None:
            result = sample_result()
            result["requirements"][0]["tests"]["detail"] += " Passed in " + JOB
        bundle = {"fingerprint": run.fingerprint(packet, result), "result": result}
        submitted = []

        class API:
            def get(self, path):
                raise AssertionError(f"Unexpected policy lookup: {path}")

        def send(number, fields, *, approve=False, supersede=False):
            self.assertEqual(fields["commit_id"], HEAD)
            self.assertNotIn("event", fields)
            self.assertNotIn("Feedback only", fields["body"])
            self.assertNotIn("\nApproved\n", fields["body"])
            submitted.append("superseded" if supersede else approve)
            return {"state": receipt or ("APPROVED" if approve else "CHANGES_REQUESTED" if supersede else "COMMENTED"),
                    "commit_id": HEAD, "id": 20}

        current = dict(PR, changed_files=len(packet["files"]))
        with patch("run.delivery_files", return_value=packet), \
                patch("run.review_context", return_value=(Revision.from_pr(current), packet)), \
                patch("run.current_pr", return_value=current):
            self.assertEqual(run.deliver(API(), command(), BOT, bundle, send,
                                         approvals=enabled), 20)
        self.assertEqual(len(submitted), 1)
        return submitted[0]

    def test_approval_reason_is_visible_before_collapsed_verification(self):
        def render(**changes):
            packet = snapshot(number=3, **changes)
            fields, approved, adverse = run.payload(
                Revision.from_pr(PR), PR, packet, sample_result(), "request", approvals=True,
            )
            self.assertFalse(adverse)
            lead, details = fields["body"].split("<details>")
            self.assertIn("| Behavior verified |", details)
            return approved, lead.strip()

        summary = sample_result()["summary"]
        self.assertEqual(render(files=[file(lines=999)]), (True, summary))
        self.assertEqual(render(files=[file(lines=1000)]), (
            False, summary + "\n\n----\n\nNo blocking findings, but 1001 changed lines is above the "
            "1000-line limit for automated approval. A human reviewer must approve this PR.",
        ))
        for change, reason in (
            (dict(trusted=False), "External contributions require independent human review."),
            (dict(files=[dict(file(), patch=None)]), "A file diff is missing or incomplete."),
            (dict(incomplete=True), "The PR snapshot is incomplete."),
        ):
            with self.subTest(reason=reason):
                approved, lead = render(**change)
                self.assertFalse(approved)
                self.assertIn("\n\n----\n\n" + reason, lead)
                self.assertNotIn("No blocking findings", lead)

    def test_size_and_warning_both_visible_without_claiming_a_clean_review(self):
        result = dict(sample_result(), findings=[finding()])
        fields, approved, adverse = run.payload(
            Revision.from_pr(PR), PR, snapshot(number=3, files=[file(lines=1000)]),
            result, "request", approvals=True,
        )
        lead = fields["body"].split("<details>")[0]
        self.assertFalse(approved)
        self.assertTrue(adverse)
        self.assertEqual(len(fields["comments"]), 1)
        self.assertIn("Resolve the WARNING or ERROR findings.", lead)
        self.assertIn("1001 changed lines", lead)
        self.assertNotIn("No blocking findings", lead)

    def test_approval_requires_enabled_mode_and_verified_receipt(self):
        self.assertTrue(self.submit())
        self.assertFalse(self.submit(enabled=False))
        with self.assertRaisesRegex(ValueError, "receipt"):
            self.submit(receipt="COMMENTED")

    def test_manifest_uses_finding_severity(self):
        path = "cli/package.json"
        result = sample_result()
        result["requirements"][0]["tests"]["detail"] += " Passed locally at this revision."
        self.assertTrue(self.submit(files=[file(path)], result=result))
        for level in ("WARNING", "ERROR"):
            result["findings"] = [finding(level, path)]
            self.assertFalse(self.submit(files=[file(path)], result=result))

    def test_cli_review_uses_findings_instead_of_word_matching(self):
        from test_verdict import cell
        result = sample_result()
        result["requirements"] = [
            dict(result["requirements"][0], key=key, change="non_behavioral",
                 tests=cell("pass", description + " " + JOB),
                 live=cell("na", "The change only explains and tests existing behavior."))
            for key, description in (
                ("help", "Both profiles assert the filter names. The description reports five "
                 "contract tests, 969 CLI tests and 49 installed-package tests passing with zero skips."),
                ("adapter", "Deep equality shows the offline report did not change under either "
                 "filter. 969 CLI tests and 49 installed-package tests passing with zero skips."),
            )
        ]
        files = [file("cli/README.md"), file("cli/src/observability/register.ts"),
                 file("cli/tests/profiles.test.mjs")]
        for job in ("cli", "installed package"):
            with self.subTest(job=job):
                checks = [dict(name=job, app_id=15368, url=JOB, conclusion="success")]
                self.assertTrue(self.submit(files=files, result=result, checks=checks))
        result["findings"] = [finding("INFO", "")]
        self.assertTrue(self.submit(files=files, result=result))
        for level in ("WARNING", "ERROR"):
            result["findings"] = [dict(finding(level, ""), body="The absent assertion needs coverage.")]
            self.assertFalse(self.submit(files=files, result=result))

    def test_prose_cannot_grant_or_withhold_approval(self):
        result = sample_result()
        for detail in ("Skipped inputs are rejected.", "Does not retry failed writes.",
                       "Zero errors.", "All checks passed."):
            result["requirements"][0]["tests"]["detail"] = detail
            self.assertTrue(self.submit(result=result, checks=[]))
            self.assertFalse(self.submit(result=dict(result, findings=[finding()]), checks=[]))

    def test_table_is_explanatory_and_current_findings_control_delivery(self):
        from test_verdict import cell
        for field in ("tests", "live", "product", "change"):
            with self.subTest(field=field):
                result = sample_result()
                row = result["requirements"][0]
                row[field] = "unclear" if field == "change" else cell("missing", "Requires follow-up.")
                self.assertTrue(self.submit(result=result))
                result["findings"] = [finding("INFO", "")]
                self.assertTrue(self.submit(result=result))
                result["findings"] = [finding("WARNING", "")]
                self.assertEqual(self.submit(result=result, prior_approval=True), "superseded")

    def test_later_warning_replaces_an_approval_on_the_same_commit(self):
        self.assertEqual(self.submit(prior_approval=True, result=dict(
            sample_result(), findings=[finding()])), "superseded")
        # Even after switching to feedback mode, an adverse review supersedes
        # an earlier approval from this App on the same commit.
        self.assertEqual(self.submit(enabled=False, prior_approval=True, result=dict(
            sample_result(), findings=[finding()])), "superseded")
        # Without a prior approval on this commit, feedback mode still comments.
        self.assertFalse(self.submit(enabled=False, prior_approval=False, result=dict(
            sample_result(), findings=[finding()])))

    def test_incomplete_review_preserves_blocking_finding(self):
        result = dict(sample_result(), complete=False, findings=[finding("ERROR")])
        self.assertEqual(self.submit(prior_approval=True, result=result), "superseded")
        self.assertFalse(self.submit(result=result))

    def test_justified_na_does_not_supersede_approval(self):
        result = sample_result()
        result["requirements"][0]["live"] = {
            "status": "na", "detail": "Only assertions for the existing route have changed.",
        }
        packet = dict(result=result, files=[file("cli/tests/routes.test.mjs")])
        self.assertIs(self.submit(**packet, prior_approval=True), True)

    def test_head_change_before_approval_only_comments_on_the_old_commit(self):
        packet = snapshot(number=3, checks=[{"name": "Build & Test", "app_id": 15368,
                                          "url": "", "conclusion": "success"},
                                         {"name": "sdk / native-and-python", "app_id": 15368,
                                          "url": JOB, "conclusion": "success"}])
        result = sample_result()
        result["requirements"][0]["tests"]["detail"] += " Passed in " + JOB
        bundle = {"fingerprint": run.fingerprint(packet, result), "result": result}
        newer = dict(PR, head=dict(PR["head"], sha="c" * 40))
        with patch("run.delivery_files", return_value=packet), \
                patch("run.review_context", return_value=(Revision.from_pr(PR), packet)), \
                patch("run.current_pr", side_effect=[PR, newer, newer]), \
                patch("run.GitHub") as api:
            def send(number, fields):
                self.assertEqual(fields["commit_id"], HEAD)
                self.assertIn("The PR head changed", fields["body"])
                return dict(id=7, state="COMMENTED", commit_id=HEAD)

            self.assertEqual(run.deliver(api, command(), BOT, bundle, send, approvals=True), 7)

    def test_revalidate_after_rendering(self):
        from test_review import Service

        for case in ("push", "role", "push-with-withdrawal", "push-with-failed-check"):
            with self.subTest(case=case):
                api = Service()
                job = dict(url=JOB, conclusion="success")
                api.checks = lambda head: [job.copy()] if head == HEAD else self.fail("Wrong checks")
                event = command()
                rev, metadata = run.review_context(api, event, BOT)
                original = run.capture(api, rev, metadata), metadata
                result = sample_result()
                result["requirements"][0]["tests"]["detail"] += " Passed in " + JOB
                bundle = dict(result=result, fingerprint=run.fingerprint(metadata, result))
                render = run.payload

                def change(*args, **kwargs):
                    fields = render(*args, **kwargs)
                    if case == "role":
                        api.roles["owner"] = "write"
                    else:
                        api.pr["head"]["sha"] = "c" * 40
                        if case == "push-with-withdrawal":
                            api.pr["body"] = "I withdraw my earlier confirmation"
                        if case == "push-with-failed-check":
                            job["conclusion"] = "failure"
                    return fields

                def send(number, fields):
                    self.assertEqual(fields["commit_id"], HEAD)
                    self.assertIn("The PR head changed", fields["body"])
                    return dict(id=7, state="COMMENTED", commit_id=HEAD)

                with patch("run.payload", side_effect=change):
                    if case == "push":
                        self.assertEqual(run.deliver(api, event, BOT, bundle, send,
                                                     approvals=True, snapshot=original), 7)
                    else:
                        with self.assertRaises(run.Skip):
                            run.deliver(api, event, BOT, bundle, self.fail, approvals=True, snapshot=original)

    def test_clean_review_can_precede_ci_and_thread_resolution(self):
        from test_verdict import cell
        result = sample_result()
        result["requirements"][0].update(
            change="non_behavioral", live=cell("na", "Only documentation changed."),
            tests=cell("na", "No runnable change to the page."),
            code=cell("na", "Only prose in an architecture guide changed."),
        )
        for checks in ([], [{"name": "Build & Test", "app_id": 15368, "conclusion": None, "url": ""}]):
            self.assertTrue(self.submit(
                result=result, checks=checks, threads=[{"isResolved": False}],
                files=[file("docs/guide.mdx"), file("engineering/architecture/cli.md")],
            ))

    def test_ineligible_requests_only_comment(self):
        for change in (
            dict(trusted=False), dict(incomplete=True),
            dict(files=[file(lines=1000)]),
            dict(result=dict(sample_result(), findings=[finding()])),
            dict(result=dict(sample_result(), complete=False)),
            dict(result=dict(sample_result(), event="APPROVE")),
        ):
            with self.subTest(keys=list(change)):
                self.assertFalse(self.submit(**change))

    def test_revalidate_authority_and_cited_job_after_file_pagination(self):
        for case in ("unchanged", "unrelated", "cited", "requester", "confirmer"):
            with self.subTest(case=case):
                self.check_delivery_after_pagination(case)

    def check_delivery_after_pagination(self, case):
        from test_review import AUTHOR, Service
        from test_verdict import REPO, STEP

        job = dict(name="sdk / native-and-python", app_id=15368, conclusion="success",
                   url=STEP.split("#")[0])
        other = dict(job, url=job["url"] + "0", conclusion=None)

        class API(Service):
            def checks(self, head):
                if head != HEAD:
                    raise AssertionError("Wrong check revision")
                return [job.copy(), other.copy()]

            def pages(self, path):
                if path == "pulls/3/files":
                    if case == "cited":
                        job["conclusion"] = "failure"
                    elif case == "unrelated":
                        other["conclusion"] = "success"
                    elif case in ("requester", "confirmer"):
                        self.roles["owner" if case == "requester" else "alex"] = "write"
                return super().pages(path)

        api = API()
        api.pr["body"] = snapshot()["description"]
        api.roles["alex"] = "maintain"
        api.rows["pulls/3/files"] = [file()]
        proposal = "The SDK shuts down within five seconds"
        quote = f"I confirm {proposal}."
        api.rows["issues/3/comments"].append(dict(
            id=124, user=AUTHOR, body=quote, author_association="MEMBER",
            html_url=f"https://github.com/{REPO}/pull/3#issuecomment-124",
            performed_via_github_app={"id": 4},
        ))
        result = sample_result()
        requirement = result["requirements"][0]
        requirement.update(change="changed", decision_key="timeout")
        requirement["tests"]["detail"] = f"Shutdown test passed. {STEP}"
        result["decisions"] = [dict(
            key="timeout", kind="product", title="Shutdown deadline",
            before="Unbounded shutdown", after=proposal, confirmation_comment_id=124,
            confirmation_kind="issue", confirmation_quote=quote, path=file()["filename"], line=1,
        )]
        event = command()
        _, metadata = run.review_context(api, event, BOT)
        bundle = dict(result=result, fingerprint=run.fingerprint(metadata, result))
        submissions, receipts = [], []

        def send(number, fields, *, approve=False):
            submissions.append(approve)
            return dict(id=77, state="APPROVED" if approve else "COMMENTED", commit_id=HEAD)

        args = (api, event, BOT, bundle, send)
        if case in ("unchanged", "unrelated"):
            run.deliver(*args, approvals=True, receipt=receipts.append)
            self.assertEqual((submissions, receipts), ([True], ["APPROVED"]))
        else:
            with self.assertRaises(run.Skip):
                run.deliver(*args, approvals=True, receipt=receipts.append)
            self.assertEqual((submissions, receipts), ([], []))

    def test_queued_request_sees_preceding_approval_and_supersedes_it(self):
        self.check_queued_review(omit_rule=False)

    def test_rekeyed_requirement_cannot_hide_new_error_after_approval(self):
        self.check_queued_review(omit_rule=True)

    def check_queued_review(self, *, omit_rule):
        from context import history
        from test_review import Service

        api = Service()
        api.pr["body"] = snapshot()["description"]
        api.rows["pulls/3/files"] = [file()]
        first, second = command(), command()
        second["comment"]["id"] += 1
        reviews = api.rows["pulls/3/reviews"]

        def collect(event, findings, *, replace=False):
            _, data = run.review_context(api, event, BOT)
            result = dict(sample_result(), findings=findings)
            if replace:
                result["requirements"][0]["key"] = "replacement"
            result["requirements"][0]["tests"]["detail"] += " Passed locally at this revision."
            return {"fingerprint": run.fingerprint(data, result), "result": result}

        inline = []

        def send(number, fields, *, approve=False, supersede=False):
            inline.extend(fields["comments"])
            state = "APPROVED" if approve else "CHANGES_REQUESTED" if supersede else "COMMENTED"
            receipt = dict(user=dict(login=BOT, type="Bot"), commit_id=HEAD, body=fields["body"],
                           state=state, id=50 + len(reviews))
            reviews.append(receipt)
            return receipt

        pending = collect(first, [])
        premature = collect(second, [finding()])
        run.deliver(api, first, BOT, pending, send, approvals=True)
        self.assertEqual(reviews[0]["state"], "APPROVED")
        # Even a response assembled ahead of the first receipt cannot
        # overwrite it. The actual queued job collects after that receipt.
        with self.assertRaises(run.Skip):
            run.deliver(api, second, BOT, premature, send, approvals=True)
        issue = finding("ERROR" if omit_rule else "WARNING")
        fresh = collect(second, [issue], replace=omit_rule)
        run.deliver(api, second, BOT, fresh, send, approvals=True)
        self.assertEqual([r["state"] for r in reviews], ["APPROVED", "CHANGES_REQUESTED"])
        if omit_rule:
            body = reviews[-1]["body"]
            state = history(body)["state"]
            self.assertEqual(state["requirements"][0]["key"], "replacement")
            self.assertEqual(state["findings"], [issue])
            self.assertEqual(len(inline), 1)
            self.assertIn(issue["body"], inline[0]["body"])
            self.assertNotIn(issue["body"], body)
