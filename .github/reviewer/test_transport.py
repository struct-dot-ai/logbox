"""Check the reviewer wire format with synthetic files only."""

import io
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import run
import transport
from test_verdict import sample_result


class ResponseTests(unittest.TestCase):
    def test_codex_inputs(self):
        packet = dict.fromkeys(transport.RECORDS, [])
        packet["title"] = "Sample change"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            transport.write_inputs(packet, root)
            self.assertEqual(transport.read_metadata(root), packet)
            self.assertEqual(json.loads((root / "pr.json").read_text()), {"title": "Sample change"})
            self.assertIn("Struct Review", (root / "review-prompt.md").read_text())
            schema = json.loads((root / "review-schema.json").read_text())
            self.check_schema(schema)
            decision = schema["$defs"]["decision"]
            self.assertIn("path", decision["required"])
            self.assertIn("line", decision["required"])

    def test_requires_complete_matching_revision(self):
        packet = {"base_sha": "a" * 40, "head_sha": "b" * 40}
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "output.json"
            with self.assertRaises(ValueError):
                transport.read_result(path, packet)
            for value in ("", "[]", "null", "{}", json.dumps(dict(packet, head_sha="c" * 40)),
                          json.dumps(dict(packet, base_sha="d" * 40))):
                path.write_text(value)
                with self.assertRaises(ValueError):
                    transport.read_result(path, packet)
            for result in (packet, dict(sample_result(), summary="s" * 1201),
                           dict(sample_result(), decisions=[{"line": -1, "path": ""}])):
                path.write_text(json.dumps(result))
                with self.assertRaises(ValueError):
                    transport.read_result(path, packet)
            path.write_text(json.dumps(sample_result()))
            self.assertEqual(transport.read_result(path, packet), sample_result())

    def check_schema(self, schema):
        if isinstance(schema, dict):
            self.assertFalse(set(schema).intersection({
                "maxLength", "minLength", "pattern", "minimum", "maximum",
                "maxItems", "minItems",
            }))
            if schema.get("type") == "object":
                self.assertIs(schema["additionalProperties"], False)
                self.assertEqual(set(schema["properties"]), set(schema["required"]))
            for child in schema.values():
                self.check_schema(child)
        elif isinstance(schema, list):
            for child in schema:
                self.check_schema(child)

    def test_http_failure_keeps_only_status(self):
        with patch("transport.http.client.HTTPSConnection") as connect:
            response = connect.return_value.getresponse.return_value
            response.status = 400
            with self.assertRaises(transport.HTTPFailure) as failure:
                transport.request("example.invalid", "/example", {})
            self.assertEqual(str(failure.exception), "HTTP 400")
            response.read.assert_not_called()
            connect.return_value.close.assert_called_once()

    def test_size_limit_includes_trailing_bytes(self):
        with (
            patch("transport.MAX_RESPONSE_BYTES", 2),
            patch("transport.http.client.HTTPSConnection") as connect,
        ):
            response = connect.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = b"{}"
            self.assertEqual(transport.request("example.invalid", "/", {}), {})
            response.read.return_value = b"{} "
            with self.assertRaisesRegex(ValueError, "too large"):
                transport.request("example.invalid", "/", {})
            response.read.assert_called_with(3)

    def test_entrypoint_emits_only_status(self):
        failure = transport.HTTPFailure(429)
        failure.args = ("example service detail",)
        with (
            patch("run.main", side_effect=failure),
            patch("sys.stderr", new_callable=io.StringIO) as output,
            self.assertRaises(SystemExit) as result,
        ):
            run.entrypoint("validate")
        self.assertEqual(result.exception.code, 1)
        self.assertEqual(
            output.getvalue(),
            "Review could not complete (HTTP 429). Human review required.\n",
        )

    def test_discussion_paginates_review_threads_and_bounds_pages(self):
        api = transport.GitHub("a" * 40, "100", "token")

        def page(nodes, has_next, cursor=None):
            return {
                "data": {
                    "repository": {
                        "pullRequest": {
                            "body": "PR body",
                            "lastEditedAt": None,
                            "editor": None,
                            "reviewThreads": {
                                "pageInfo": {"hasNextPage": has_next, "endCursor": cursor},
                                "nodes": nodes,
                            },
                        }
                    }
                }
            }

        with patch(
            "transport.request",
            side_effect=[
                page([{"isResolved": True}], True, "cur-1"),
                page([{"isResolved": False}], False, None),
            ],
        ) as req:
            threads, meta = api.discussion(8)
            self.assertEqual(len(threads), 2)
            self.assertEqual(meta["body"], "PR body")
            self.assertEqual(
                [c.args[3]["variables"]["after"] for c in req.call_args_list],
                [None, "cur-1"],
            )
        with patch("transport.request", return_value=page([{"isResolved": True}], True, "cur")):
            with self.assertRaisesRegex(ValueError, "Too many review threads"):
                api.discussion(8)
