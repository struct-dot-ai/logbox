"""Offline review fixtures. Run unittest discovery from the repository root."""

import copy
import json
import unittest

from verdict import evaluate

BASE = "a" * 40
HEAD = "b" * 40
PATH = "sdks/python/src/export.py"
REPO = "struct-dot-ai/logbox"
STEP = f"https://github.com/{REPO}/actions/runs/123/job/456#step:3:1"
OBSERVATION = "Shutdown took 4.99 seconds and the receiver recorded one flush."
NATURAL = "Yes, keep the five-second default and allow the override."


def cell(status, detail):
    return {"status": status, "detail": detail}


def live_detail(head=HEAD, source="description", observed=OBSERVATION):
    return (
        f"Source: {source} | Head: {head} | Scenario: Installed SDK shutdown with a delayed receiver "
        f"| Expected: shutdown within five seconds | Observed: {observed}"
    )


def sample_result(base_sha=BASE, head_sha=HEAD):
    return {
        "base_sha": base_sha,
        "head_sha": head_sha,
        "summary": "The shutdown refactor preserves the five-second deadline.",
        "complete": True,
        "decisions": [],
        "requirements": [
            {
                "key": "default-timeout",
                "title": "Bound shutdown by the default deadline",
                "change": "preserved",
                "decision_key": "",
                "product": cell("accurate", "docs/export.md states the five-second default."),
                "architecture": cell("na", "No change to deadline ownership."),
                "code": cell("covered", f"{PATH} retains the timeout in shutdown()."),
                "tests": cell("pass", "test_shutdown_deadline asserts the elapsed time."),
                "live": cell("pass", live_detail(head_sha)),
            }
        ],
        "findings": [],
        "resolved": [],
    }


def file(path=PATH, lines=1):
    return {
        "filename": path,
        "status": "modified",
        "additions": lines,
        "deletions": 1,
        "patch": f"@@ -1 +1,{lines} @@\n-old\n" + "\n".join(["+new"] * lines),
    }


def snapshot(**changes):
    return {
        "repository": REPO,
        "number": 42,
        "author": "contributor",
        "trusted": True,
        "base_sha": BASE,
        "head_sha": HEAD,
        "files": [file()],
        "description": f"Installed {changes.get('head_sha', HEAD)}. {OBSERVATION}",
        "checks": [],
        "threads": [],
        "comments": [],
        "previous": {},
        **changes,
    }


def reply(text, number=123, **changes):
    return {
        "id": number,
        "author": "maintainer",
        "body": text,
        "maintainer": True,
        "url": f"https://github.com/{REPO}/pull/42#issuecomment-{number}",
        **changes,
    }


def finding(severity="WARNING", path=PATH):
    return {
        "key": "late-flush",
        "severity": severity,
        "path": path,
        "start_line": int(bool(path)),
        "line": int(bool(path)),
        "body": "Flush may outlast the timeout when the receiver stalls.",
    }


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.result = sample_result()
        self.row = self.result["requirements"][0]

    def test_routine_review_is_only_a_recommendation(self):
        for change in ("preserved", "restored"):
            self.row["change"] = change
            before = copy.deepcopy(self.result)
            output = evaluate(self.result, snapshot())
            self.assertEqual(output["verdict"], "APPROVE")
            self.assertEqual(output["findings"], [])
            for expected in (
                BASE,
                HEAD,
                "| Behavior verified | Product docs |",
                "Architecture docs",
                "Live evidence",
                "<details><summary>Verification</summary>",
                "4.99 seconds",
            ):
                self.assertIn(expected, output["summary"])
            self.assertNotIn("| Decision |", output["summary"])
            self.assertEqual(self.result, before)
            self.assertEqual(output, evaluate(before, snapshot()))

    def test_eligibility_does_not_come_from_the_model(self):
        for change in (
            {"trusted": False},
            {"draft": True},
            {"incomplete": True},
            {"current_head_sha": "c" * 40},
            {"current_base_sha": "c" * 40},
            {"changed_files": 2},
            {"files": []},
            {"files": [file(), file()]},
            {"files": [dict(file(), patch=None)]},
            {"files": [dict(file(), deletions=8)]},
        ):
            with self.subTest(change=change):
                self.assertEqual(evaluate(self.result, snapshot(**change))["verdict"], "COMMENT")

    def test_app_author_gets_a_review_but_never_an_approval(self):
        for issues, verdict in (([], "COMMENT"), ([finding()], "REQUEST_CHANGES")):
            with self.subTest(verdict=verdict):
                output = evaluate(dict(self.result, findings=issues),
                                  snapshot(author="example-sync[bot]", trusted=False))
                self.assertEqual(output["verdict"], verdict)
                self.assertNotIn("Incomplete", output["summary"])
                self.assertIn("A human reviewer must approve this PR.", output["summary"])
                self.assertNotIn("example-sync", json.dumps(output))
        for claim in ({"trusted": True}, {"trusted": False, "maintainer_description": True}):
            with self.subTest(claim=claim):
                output = evaluate(self.result, snapshot(author="example-sync[bot]", **claim))
                self.assertEqual(output["verdict"], "COMMENT")
                self.assertIn("Incomplete", output["summary"])

    def test_no_bot_app_can_be_trusted_or_confirm(self):
        for app in ("struct-cli-contract-sync[bot]", "dependabot[bot]"):
            with self.subTest(app=app):
                self.assertEqual(evaluate(self.result, snapshot(author=app, trusted=False))["verdict"], "COMMENT")
                for claim in ({"trusted": True}, {"trusted": False, "maintainer_description": True}):
                    output = evaluate(self.result, snapshot(author=app, **claim))
                    self.assertEqual(output["verdict"], "COMMENT")
                    self.assertIn("Incomplete", output["summary"])

    def test_author_must_be_one_github_login(self):
        for accepted, authors in (
            (True, ("contributor", "a" * 39, "sync[bot]", "a" * 39 + "[bot]")),
            (False, ("", "[bot]", "-sync[bot]", "a" * 40 + "[bot]", "sync[bot][bot]", "sync[Bot]",
                     "sync[app]", "sync[bot", "sync [bot]", "sync[bot] ", "sync[bot]\n", "sync\n[bot]",
                     "sync[bot]x", "@sync[bot]", "sync[bot](https://example.org)", None)),
        ):
            for author in authors:
                with self.subTest(author=author):
                    output = evaluate(self.result, snapshot(author=author, trusted=False))
                    self.assertEqual("Incomplete" not in output["summary"], accepted)

    def test_truncated_hunk_blocks_but_rekeyed_requirement_does_not(self):
        truncated = dict(file(), patch="@@ -1,2 +1,2 @@\n-old\n+new")
        self.assertEqual(evaluate(self.result, snapshot(files=[truncated]))["verdict"], "COMMENT")
        old = evaluate(self.result, snapshot())["state"]
        self.row["key"] = "unrelated"
        missing = evaluate(self.result, snapshot(previous=old))
        self.assertEqual(missing["verdict"], "APPROVE")
        self.assertEqual(missing["state"]["requirements"][0]["key"], "unrelated")

    def test_owned_paths_allow_bot_review_beside_code_owner_review(self):
        for path in (
            ".github/workflows/check.yml",
            "engineering/README.md",
            "AGENTS.md",
            ".husky/pre-commit",
            "turbo.json",
            "pnpm-workspace.yaml",
            ".github/CODEOWNERS",
            "image/Dockerfile",
            "bin/entrypoint.sh",
            "src/.env.test",
            "x.key",
            "x.p12",
            "x.pem",
            "x.pfx",
            "migrations/one.sql",
            "cli/src/auth/login.rs",
            "crates/struct-credentials/src/lib.rs",
        ):
            for item in (file(path), dict(file(), status="renamed", previous_filename=path)):
                with self.subTest(path=path):
                    data = snapshot(files=[item], moved_lines={item["filename"]: 2})
                    self.assertEqual(evaluate(self.result, data)["verdict"], "APPROVE")

    def test_path_labels_alone_do_not_withhold_approval(self):
        for path in ("cli/package.json", "src/oauth.ts", "scripts/publish.py",
                     "docs/runner.py", "engineering/product/server.md"):
            with self.subTest(path=path):
                self.assertEqual(evaluate(self.result, snapshot(files=[file(path)]))["verdict"], "APPROVE")

    def test_moved_lines_floor_and_missing_measurement(self):
        for status in ("renamed", "copied"):
            move = dict(file("docs/moved.md"), status=status, previous_filename="src/old.py")
            for size, expected in ((1000, "APPROVE"), (1001, "COMMENT"), (None, "COMMENT")):
                with self.subTest(status=status, size=size):
                    measured = {} if size is None else {move["filename"]: size}
                    data = snapshot(files=[move], moved_lines=measured)
                    self.assertEqual(evaluate(self.result, data)["verdict"], expected)
            move.update(additions=501, deletions=500,
                        patch="@@ -1,500 +1,501 @@\n" + "-old\n" * 500 + "+new\n" * 501)
            data = snapshot(files=[move], moved_lines={move["filename"]: 900})
            self.assertIn("1001 changed lines", evaluate(self.result, data)["summary"])

    def test_mixed_paths_exclude_verified_prose_only(self):
        for lines, expected in ((999, "APPROVE"), (1000, "COMMENT")):
            files = [file(lines=lines), file("docs/page.md", 1400)]
            data = snapshot(files=files, prose_files=["docs/page.md"])
            self.assertEqual(evaluate(self.result, data)["verdict"], expected)
            self.assertEqual(evaluate(self.result, snapshot(files=files))["verdict"], "COMMENT")

    def test_threshold_checks_both_paths_and_never_ignores_findings(self):
        for change, verdict in (
            (file("cli/package.json", 999), "APPROVE"),
            (file("cli/package.json", 1000), "COMMENT"),
            (file("docs/script.js", 999), "APPROVE"),
            (file("docs/script.js", 1000), "COMMENT"),
            (dict(file("docs/moved.rs", 1200), status="renamed", previous_filename="src/lib.rs"), "COMMENT"),
            (dict(file("docs/moved.md", 1200), status="renamed", previous_filename="src/lib.rs"), "COMMENT"),
            (dict(file("docs/moved.md", 1200), status="renamed", previous_filename="docs/run.sh"), "COMMENT"),
            (dict(file("docs/moved.md", 1200), status="copied", previous_filename="src/old.md"), "COMMENT"),
            (dict(file("docs/moved.md", 1200), status="renamed", previous_filename="docs/old.rst"), "APPROVE"),
            (dict(file("src/new.md", 1200), status="renamed", previous_filename="docs/old.md"), "COMMENT"),
            (dict(file("src/lib.rs", 1200), status="renamed", previous_filename="docs/moved.rs"), "COMMENT"),
            (file("engineering/product/cli.md", 1200), "COMMENT"),
            (file("external-docs/guide.md", 1200), "COMMENT"),
        ):
            with self.subTest(path=change["filename"], count=change["additions"]):
                # A regular text blob alone cannot exempt a script or a move.
                data = snapshot(files=[change], prose_files=[change["filename"]])
                self.assertEqual(evaluate(self.result, data)["verdict"], verdict)
                for level in ("WARNING", "ERROR"):
                    result = dict(self.result, findings=[finding(level, change["filename"])])
                    self.assertEqual(evaluate(result, data)["verdict"], "REQUEST_CHANGES")

    def test_non_documentation_lines_count(self):
        for path, lines, verdict in (
            (PATH, 999, "APPROVE"),
            (PATH, 1000, "COMMENT"),
            ("docs/prose.md", 999, "APPROVE"),
            ("docs/prose.md", 1000, "APPROVE"),
            ("docs/generated/list.md", 1000, "APPROVE"),
            ("docs/prose.mdx", 1000, "APPROVE"),
            ("docs/credentials.mdx", 1300, "APPROVE"),
            ("nested/docs/guide.md", 1300, "COMMENT"),
            ("engineering/architecture/cli.md", 1300, "COMMENT"),
            ("docs/runner.js", 1000, "COMMENT"),
            ("docs/runner.py", 1000, "COMMENT"),
            ("docs/notes.txt", 1000, "APPROVE"),
            ("docs/guide.rst", 1000, "APPROVE"),
            ("src/generated.rs", 1000, "COMMENT"),
        ):
            with self.subTest(path=path):
                output = evaluate(self.result, snapshot(files=[file(path, lines)], prose_files=[path]))
                self.assertEqual(output["verdict"], verdict)

    def test_inconclusive_or_malformed_results_are_not_actionable(self):
        for bad in (
            None,
            {},
            ["ok"],
            dict(self.result, verdict="APPROVE"),
            dict(self.result, complete=False),
            dict(self.result, routine=1),
            dict(self.result, base_sha="c" * 40),
            dict(self.result, head_sha="c" * 40),
            dict(self.result, requirements=[]),
            dict(self.result, summary="  "),
            dict(self.result, summary="<!-- fake -->"),
            dict(self.result, summary="x" * 2000),
            dict(self.result, risks=["safe"]),
            dict(self.result, findings=[finding("PASS")]),
            dict(self.result, findings=[dict(finding(), start_line=True)]),
            dict(self.result, findings=[dict(finding(), path="")]),
            dict(self.result, requirements=[self.row, self.row]),
            dict(self.result, requirements=[dict(self.row, live=cell("ok", "a green job"))]),
        ):
            with self.subTest(bad=bad):
                response = evaluate(bad, snapshot())
                self.assertEqual(response["verdict"], "COMMENT")
                self.assertFalse(response["findings"])
                self.assertIn("Incomplete", response["summary"])

    def test_classification_alone_is_not_a_finding(self):
        for change in ("new", "changed", "removed", "architecture"):
            self.row["change"] = change
            self.assertEqual(evaluate(self.result, snapshot())["verdict"], "APPROVE")

    def test_missing_inputs_block_but_thread_state_alone_does_not(self):
        for key in ("description", "checks", "threads"):
            packet = snapshot()
            del packet[key]
            self.assertEqual(evaluate(self.result, packet)["verdict"], "COMMENT")
        packet = snapshot(threads=[{"isResolved": False, "isOutdated": True}])
        packet["omitted_files"] = [PATH]
        self.assertEqual(evaluate(self.result, packet)["verdict"], "APPROVE")
        with_finding = dict(self.result, findings=[finding()])
        self.assertEqual(evaluate(with_finding, packet)["verdict"], "REQUEST_CHANGES")
        packet["threads"][0]["isResolved"] = True
        self.assertEqual(evaluate(self.result, packet)["verdict"], "APPROVE")

    def test_verification_gaps_and_current_findings_on_rereview(self):
        self.row["live"] = cell("missing", "Measure shutdown with a delayed receiver.")
        issue = dict(finding("WARNING"), body="Measure shutdown with a delayed receiver.")
        first = evaluate(dict(self.result, findings=[issue]), snapshot())
        self.assertEqual(first["verdict"], "REQUEST_CHANGES")
        self.assertEqual(first["state"]["requirements"][0]["gaps"], ["live"])
        self.assertIn("Measure shutdown", first["summary"])
        self.row["live"] = cell("pass", "On the installed build the receiver flushed within 4.99s.")
        second = evaluate(self.result, snapshot(previous=first["state"]))
        self.assertEqual(second["verdict"], "APPROVE")
        self.assertIn("live evidence reassessed", second["summary"])
        self.assertFalse(second["state"]["requirements"][0]["gaps"])

    def test_source_links_only_render_in_this_repository(self):
        self.row["live"] = cell("pass", f"Installed CLI output from {STEP}")
        self.assertIn(f"[source]({STEP})", evaluate(self.result, snapshot())["summary"])
        foreign = STEP.replace(REPO, "elsewhere/other")
        self.row["live"] = cell("pass", f"Installed CLI output from {foreign}")
        self.assertNotIn(f"[source]({foreign})", evaluate(self.result, snapshot())["summary"])

    def test_docs_only_explains_runtime_exemption(self):
        self.row.update(
            change="non_behavioral",
            code=cell("na", "Only prose changed."),
            live=cell("na", "No changes to the runtime."),
            tests=cell("pass", "Checked links in the guide."),
        )
        self.assertEqual(
            evaluate(self.result, snapshot(files=[file("docs/export.md")]))["verdict"], "APPROVE"
        )

    def test_moved_code_is_reviewed_even_under_docs(self):
        move = dict(file("docs/guide.mdx"), status="renamed", previous_filename="src/old.py")
        packet = snapshot(files=[move], moved_lines={"docs/guide.mdx": 1001})
        self.assertEqual(evaluate(self.result, packet)["verdict"], "COMMENT")

    def test_summary_only_and_inline_severities(self):
        for severity in ("INFO", "WARNING", "ERROR"):
            for path in ("", PATH):
                self.result["findings"] = [finding(severity, path)]
                output = evaluate(self.result, snapshot())
                self.assertEqual(output["verdict"], "APPROVE" if severity == "INFO" else "REQUEST_CHANGES")
                self.assertEqual(f"**{severity}**" in output["summary"], not path)
                self.assertEqual(len(output["findings"]), int(bool(path)))
                if path:
                    comment = output["findings"][0]
                    self.assertEqual(set(comment), {"path", "start_line", "line", "body"})
                    self.assertIn(f"**{severity}**", comment["body"])

    def test_large_incomplete_results_cannot_silently_lose_blockers(self):
        for count in (17, 50):
            findings = [dict(finding("ERROR"), key=f"problem-{i}", body="x" * 1250)
                        for i in range(count)]
            partial = dict(self.result, complete=False, findings=findings)
            response = evaluate(partial, snapshot(prior_approval=True))
            self.assertEqual(response["verdict"], "REQUEST_CHANGES")
            self.assertLessEqual(len(response["summary"].encode()), 32000)
            old = response["state"]
            self.assertEqual([f["key"] for f in old["findings"]], [f["key"] for f in findings])
            again = evaluate(self.result, snapshot(previous=old))
            self.assertEqual(again["verdict"], "APPROVE")
            if count == 50:
                more = dict(self.result, complete=False, findings=[finding()])
                over = evaluate(more, snapshot(previous=old))
                self.assertEqual(over["verdict"], "REQUEST_CHANGES")
                self.assertIn("review-overflow", over["summary"])
                again = evaluate(self.result, snapshot(previous=over["state"]))
                self.assertEqual(again["verdict"], "APPROVE")

    def test_current_review_replaces_history_without_requiring_prior_identifiers(self):
        old = evaluate(dict(sample_result(), findings=[finding()]), snapshot())["state"]
        self.assertEqual(evaluate(self.result, snapshot(previous=old))["verdict"], "APPROVE")
        partial = evaluate(dict(self.result, complete=False), snapshot(previous=old))
        self.assertEqual(partial["verdict"], "REQUEST_CHANGES")
        self.assertEqual(partial["state"], old)

    def test_current_error_survives_changed_decision_set(self):
        decision = dict(key="deadline", kind="product", title="Deadline", before="Fixed at 5s",
                        after="Configurable timeout", confirmation_comment_id=0,
                        confirmation_kind="", confirmation_quote="")
        first = dict(sample_result(), decisions=[decision], findings=[finding()])
        first["requirements"][0].update(change="changed", decision_key="deadline")
        old = evaluate(first, snapshot())["state"]
        self.assertEqual(old["decisions"][0]["id"], "P1")
        issue = dict(finding("ERROR"), key="new-error")
        result = dict(self.result, findings=[issue], resolved=[
            dict(key="late-flush", verified=True, evidence="A later test exercises the stalled receiver."),
        ])
        output = evaluate(result, snapshot(previous=old))
        self.assertEqual(len(output["findings"]), 1)
        self.assertEqual(output["verdict"], "REQUEST_CHANGES")
        self.assertEqual(output["state"]["findings"], [issue])

    def test_compact_info_history_preserves_the_prior_rule_and_error(self):
        self.row.update(change="changed", decision_key="deadline")
        self.result["decisions"] = [dict(
            key="deadline", kind="product", title="Deadline", before="Fixed at 5s",
            after="Configurable timeout", confirmation_comment_id=0,
            confirmation_kind="", confirmation_quote="",
        )]
        old = evaluate(dict(self.result, findings=[finding("ERROR")]), snapshot())["state"]
        self.assertEqual(old["decisions"][0]["id"], "P1")
        self.result["findings"] = [finding("ERROR")] + [
            dict(finding("INFO"), key=f"note-{i}", body="x" * 1250) for i in range(1, 50)
        ]
        output = evaluate(self.result, snapshot(previous=old))
        self.assertEqual(output["verdict"], "REQUEST_CHANGES")
        self.assertEqual(output["state"], old)
        self.assertIn("note-49", output["details"])
        self.assertIn(finding("ERROR")["body"], output["details"])

    def test_invalid_matrix_cannot_hide_a_valid_warning(self):
        issue = dict(finding(), key=self.row["key"])
        response = evaluate(dict(self.result, findings=[issue]), snapshot())
        self.assertEqual(response["verdict"], "REQUEST_CHANGES")
        self.assertIn("Incomplete", response["summary"])

    def test_partial_reviews_retain_blockers_until_a_complete_pass(self):
        resolution = [{"key": "late-flush", "verified": True, "evidence": "test_stalled_receiver now asserts the deadline."}]
        for summary_only in (True, False):
            for level in ("WARNING", "ERROR"):
                result = dict(self.result, complete=summary_only, findings=[finding(level)])
                first = evaluate(result, snapshot(summary_only=summary_only))
                self.assertEqual(first["verdict"], "REQUEST_CHANGES")
                self.assertEqual(first["state"]["requirements"], [])
                self.assertEqual(first["state"]["decisions"], [])
                prior = snapshot(previous=first["state"])
                partial = evaluate(dict(self.result, complete=False, resolved=resolution), prior)
                self.assertEqual(partial["state"], first["state"])
                for current in ([], [finding("INFO")]):
                    again = evaluate(dict(self.result, findings=current), prior)
                    self.assertEqual(again["verdict"], "APPROVE")
                    self.assertEqual(again["state"]["findings"], current)
                done = evaluate(dict(self.result, resolved=resolution), prior)
                self.assertEqual(done["verdict"], "APPROVE")

    def test_partial_review_retains_prior_findings_and_requirements(self):
        old = evaluate(dict(self.result, findings=[finding("INFO")]), snapshot())["state"]
        result = dict(self.result, complete=False, findings=[finding("ERROR")])
        state = evaluate(result, snapshot(previous=old))["state"]
        self.assertEqual(state["requirements"], old["requirements"])
        self.assertEqual(state["findings"], [finding("ERROR")])
        self.assertEqual(evaluate(self.result, snapshot(previous=state))["verdict"], "APPROVE")

    def test_complete_rereview_places_each_remaining_finding_inline(self):
        self.result["findings"] = [finding()]
        old = evaluate(self.result, snapshot())["state"]
        for current in ([finding()], [], [finding("INFO")]):
            output = evaluate(dict(self.result, findings=current), snapshot(previous=old))
            self.assertEqual(len(output["findings"]), len(current))
            self.assertNotIn("(revisited)", output["summary"])
            if current:
                self.assertNotIn(current[0]["body"], output["summary"])
            expected = "REQUEST_CHANGES" if current == [finding()] else "APPROVE"
            self.assertEqual(output["verdict"], expected)
        resolved = [{"key": "late-flush", "verified": True, "evidence": "test_stalled_receiver now asserts the deadline."}]
        output = evaluate(dict(self.result, findings=[], resolved=resolved), snapshot(previous=old))
        self.assertIn("Resolved late-flush", output["summary"])
        self.assertEqual(output["verdict"], "APPROVE")
        self.assertFalse(output["state"]["findings"])

    def test_safe_rendering_and_scoped_history(self):
        url = f"https://github.com/{REPO}/actions/runs/123"
        self.row["title"] = "A | B\n@everyone <b> **APPROVE**"
        self.row["tests"]["detail"] = f"Receiver assertion {url}"
        output = evaluate(self.result, snapshot())
        self.assertIn(url, output["summary"])
        for token in ("@everyone", "<b>", "A | B", "**APPROVE**"):
            self.assertNotIn(token, output["summary"])
        state = json.loads(json.dumps(output["state"]))
        self.assertEqual(evaluate(None, snapshot(previous=state))["state"], state)
        for broken in ({"issued": {}}, dict(state, repository="different/project"), dict(state, number=43)):
            self.assertEqual(evaluate(self.result, snapshot(previous=broken))["verdict"], "COMMENT")


class ConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.result = sample_result()
        self.decision = {
            "key": "custom-timeout",
            "kind": "product",
            "title": "Shutdown timeout",
            "before": "Fixed at five seconds",
            "after": "Configurable timeout, default 5 seconds",
            "confirmation_comment_id": 0,
            "confirmation_kind": "",
            "confirmation_quote": "",
        }
        self.result["decisions"] = [self.decision]
        self.result["requirements"][0].update(change="changed", decision_key="custom-timeout")
        self.first = evaluate(self.result, snapshot())

    def review(self, comment, previous=None, *, quote=None, others=()):
        kind = comment.get("kind", "issue")
        self.decision.update(
            confirmation_comment_id=comment["id"],
            confirmation_kind=kind,
            confirmation_quote=comment["body"] if quote is None else quote,
        )
        return evaluate(
            self.result, snapshot(previous=previous or self.first["state"], comments=[comment, *others])
        )

    def test_ask_once_then_accept_both_explicit_forms(self):
        self.assertEqual(self.first["verdict"], "REQUEST_CHANGES")
        self.assertEqual(self.first["summary"].count("I confirm P1."), 1)
        pending = evaluate(self.result, snapshot(previous=self.first["state"]))
        self.assertEqual(pending["verdict"], "REQUEST_CHANGES")
        self.assertNotIn("I confirm P1.", pending["summary"])
        for text in ("I confirm P1.", NATURAL):
            with self.subTest(text=text):
                output = self.review(reply(text), pending["state"])
                self.assertEqual(output["verdict"], "APPROVE")
                self.assertIn(f"[Confirmed by maintainer]({reply(text)['url']})", output["summary"])
                self.assertNotIn(text, json.dumps(output["state"]))
                self.assertEqual(output["state"]["decisions"][0]["confirmation_comment_id"], 123)

    def test_consolidated_verbatim_confirmations(self):
        first = "Remove routine warnings; unclear intent prevents approval."
        second = "Only verified receipts count; labels never grant approval."
        q1, q2 = f"I confirm {first}", f"I confirm {second}"
        note = reply(f"**P1**\n\n{q1}\n\n**P2**\n\n{q2}")
        self.decision.update(after=first)
        self.result["decisions"].append(dict(
            self.decision, key="receipt", after=second,
            confirmation_comment_id=123, confirmation_kind="issue", confirmation_quote=q2,
        ))
        output = self.review(note, quote=q1)
        self.assertEqual(output["verdict"], "APPROVE", output["summary"])
        self.assertEqual(
            [d["confirmation_comment_id"] for d in output["state"]["decisions"]],
            [123, 123],
        )

    def test_link_to_earlier_decision_and_separate_exact_confirmation(self):
        first = reply("I confirm P1.")
        prior = self.review(first)["state"]
        proposal = "Only verified receipts count, never labels."
        quote = f"I confirm {proposal}"
        self.result["decisions"].append(dict(
            self.decision, key="receipt", after=proposal,
            confirmation_comment_id=124, confirmation_kind="issue", confirmation_quote=quote,
        ))
        body = f"P1 was confirmed earlier.\r\n\r\n**P2**\r\n\r\n{quote}"
        answer = self.review(first, prior, others=[reply(body, 124)])
        self.assertEqual(answer["verdict"], "APPROVE", answer["summary"])
    def test_natural_language_and_one_source_for_several_choices(self):
        self.result["decisions"].append(dict(
            self.decision, key="retry", title="Retry", after="Use two attempts",
            confirmation_comment_id=123, confirmation_kind="issue", confirmation_quote="Ship both as described.",
        ))
        note = reply("Ship both as described.")
        result = self.review(note)
        self.assertEqual(result["verdict"], "APPROVE")
        self.assertEqual(result["summary"].count("Confirmed by maintainer"), 2)

    def test_maintainer_author_can_confirm_but_cannot_self_approve(self):
        for kind, label, change in (("product", "P1", "changed"), ("architecture", "A1", "architecture")):
            with self.subTest(kind=kind):
                self.decision.update(kind=kind, confirmation_comment_id=0, confirmation_kind="", confirmation_quote="")
                self.result["requirements"][0].update(
                    change=change, architecture=cell("accurate", "docs/design.md describes deadline ownership.")
                )
                pending = evaluate(self.result, snapshot())
                self.assertEqual(pending["verdict"], "REQUEST_CHANGES")
                note = reply(f"I confirm {label}.", author="contributor")
                confirmed = self.review(note, pending["state"])
                self.assertIn("Confirmed by contributor", confirmed["summary"])
                self.assertNotIn("Human review required", confirmed["summary"])
                self.assertEqual(confirmed["verdict"], "APPROVE")
                revoked = self.review(dict(note, maintainer=False), confirmed["state"])
                self.assertEqual(revoked["verdict"], "REQUEST_CHANGES")

    def test_description_and_comment_on_first_review_and_rereview(self):
        quote = "I confirm Configurable timeout, default 5 seconds."
        self.decision.update(confirmation_quote=quote)
        body = f"Change summary\n{quote}\n"
        packet = snapshot(maintainer_description=True)
        packet["description"] += "\n" + body
        for _ in range(2):
            outcome = evaluate(self.result, packet)
            self.assertEqual(outcome["verdict"], "APPROVE", outcome["summary"])
            self.assertIn("Confirmed by contributor in description", outcome["summary"])
            packet["previous"] = outcome["state"]
        for extra in (dict(description="Edited"), dict(maintainer_description=False)):
            self.assertEqual(evaluate(self.result, dict(packet, **extra))["verdict"], "REQUEST_CHANGES")
        self.decision.update(confirmation_comment_id=123, confirmation_kind="issue")
        self.assertEqual(evaluate(self.result, snapshot(comments=[reply(body)]))["verdict"], "APPROVE")

    def test_association_authority_and_comment_integrity(self):
        for changes in (
            {"author": "Contributor", "maintainer": False},
            {"author": "review[bot]"},
            {"maintainer": False},
            {"maintainer": "true"},
            {"url": reply("", 888)["url"]},
            {"url": reply("")["url"].replace("42#", "24#")},
            {"url": "https://example.org/pull/42#issuecomment-123"},
        ):
            self.assertEqual(self.review(reply(NATURAL, **changes))["verdict"], "REQUEST_CHANGES")
        self.assertEqual(self.review(reply(NATURAL), quote="Yes")["verdict"], "REQUEST_CHANGES")
        self.assertEqual(self.review(reply("I confirm P1."), quote=NATURAL)["verdict"], "REQUEST_CHANGES")
        # Human maintainer logins ending in "bot" (authenticated by context.role) are accepted.
        self.assertEqual(self.review(reply(NATURAL, author="talbot"))["verdict"], "APPROVE")

    def test_reviewer_reassesses_confirmation_after_a_push(self):
        note = reply("That default and the override work for me.")
        previous = self.review(note)["state"]
        head = "c" * 40
        self.result.update(head_sha=head)
        self.result["requirements"][0]["live"] = cell("pass", live_detail(head))
        packet = snapshot(previous=previous, head_sha=head, comments=[note])
        self.assertEqual(evaluate(self.result, packet)["verdict"], "APPROVE")
        # A later withdrawal changes the reviewer's assessment. Do not import
        # a confirmation from history, even when the first reply is still there.
        packet["comments"].append(reply("I withdraw my confirmation.", 125))
        self.decision.update(confirmation_comment_id=0, confirmation_kind="", confirmation_quote="")
        self.assertEqual(evaluate(self.result, packet)["verdict"], "REQUEST_CHANGES")

    def test_reclassified_decision_uses_a_fresh_label(self):
        self.decision.update(kind="architecture")
        self.result["requirements"][0].update(change="architecture")
        pending = evaluate(self.result, snapshot(previous=self.first["state"]))
        self.assertEqual(pending["verdict"], "REQUEST_CHANGES")
        self.assertIn("I confirm A1.", pending["summary"])
        confirmed = self.review(reply(NATURAL))
        self.assertEqual(confirmed["verdict"], "APPROVE")
        self.assertEqual(confirmed["state"]["decisions"][0]["id"], "A1")

    def test_decision_ids_stay_local_stable_and_independent(self):
        architecture = dict(
            self.decision,
            key="deadline",
            kind="architecture",
            title="Deadline owner",
            before="Each exporter",
            after="One deadline shared by exporters",
        )
        product = dict(self.decision, key="another-choice", title="Other choice")
        self.result["decisions"] = [architecture, product, self.decision]
        second = evaluate(self.result, snapshot(previous=self.first["state"]))
        ids = {d["key"]: d["id"] for d in second["state"]["decisions"]}
        self.assertEqual(ids, {"deadline": "A1", "custom-timeout": "P1", "another-choice": "P2"})
        self.assertEqual(self.review(reply(NATURAL), second["state"])["verdict"], "REQUEST_CHANGES")

    def test_earlier_review_is_evidence_when_the_choice_still_applies(self):
        note = reply("Keep the override.", kind="review", commit_id=BASE,
                     url=f"https://github.com/{REPO}/pull/42#pullrequestreview-123")
        self.assertIn("Confirmed by", self.review(note)["summary"])

    def test_cross_channel_id_collisions_stay_distinct_and_legacy_history_loads(self):
        issue_note = reply("Unrelated discussion.", 123, kind="issue",
                           url=f"https://github.com/{REPO}/pull/42#issuecomment-123")
        inline_note = reply("I confirm P1.", 123, kind="inline",
                            url=f"https://github.com/{REPO}/pull/42#discussion_r123")
        review_note = reply("Needs follow-up.", 123, kind="review",
                            url=f"https://github.com/{REPO}/pull/42#pullrequestreview-123")
        # Legacy history without confirmation_kind remains valid.
        legacy_state = copy.deepcopy(self.first["state"])
        del legacy_state["decisions"][0]["confirmation_kind"]
        # Citing the inline channel resolves to inline_note even with identical ID 123 in issue/review.
        approved = self.review(inline_note, legacy_state, others=(issue_note, review_note))
        self.assertEqual(approved["verdict"], "APPROVE")
        self.assertIn("#discussion_r123", approved["summary"])
        self.assertEqual(approved["state"]["decisions"][0]["confirmation_kind"], "inline")
        # Citing the wrong channel (issue) with inline's quote must not match.
        self.decision.update(confirmation_comment_id=123, confirmation_kind="issue", confirmation_quote="I confirm P1.")
        wrong = evaluate(self.result, snapshot(previous=legacy_state, comments=[issue_note, inline_note, review_note]))
        self.assertEqual(wrong["verdict"], "REQUEST_CHANGES")


if __name__ == "__main__":
    unittest.main()
