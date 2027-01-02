"""Small source trees exercise the checker without Git, third-party packages or builds."""

import json
import subprocess
import sys
import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory

from mapper import check, map_changes

PRODUCT = "engineering/product/intake.md"
ARCH = "engineering/architecture/queue.md"
SOURCE = "crates/intake/src/lib.rs"
TEST = "crates/intake/tests/limits.rs"
CITATION = f"Verified by: [limit test](../../{TEST}#rejects_large_body)"
GAP = "Verified by: Gap — No test simulates two simultaneous requests."
SCRIPT = Path(__file__).with_name("mapper.py").resolve()


def page(pattern="crates/intake/**", rule="INTAKE-1", evidence=CITATION):
    return f"""---
covers:
  - {pattern}
---
# Intake

## {rule} — Request limits

Reject an oversized body.

{evidence}
"""


def write(root, path, content):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(content, encoding="utf-8")


class MapperTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name) / "base"
        self.head = Path(temp.name) / "head"
        write(self.base, SOURCE, "pub(crate) async fn submit() {}")
        write(self.base, TEST, "#[test]\nfn rejects_large_body() {}")
        write(self.base, PRODUCT, page())

    def test_base_mapping_survives_head_removal_and_redirection(self):
        write(self.base, ARCH, page("crates/*/src/**", "QUEUE-2", GAP))
        write(self.head, PRODUCT, page("other/**", evidence=GAP))
        write(self.head, "other/a.py", "")
        check(self.head)
        paths = [SOURCE, "crates/intake/src/new.rs", "crates/intake/deleted.rs", "other/a.py"]
        with chdir(self.head):
            self.assertEqual(
                map_changes(self.base, paths),
                {SOURCE: [ARCH, PRODUCT], paths[1]: [ARCH, PRODUCT], paths[2]: [PRODUCT], paths[3]: []},
            )
            self.assertEqual(map_changes(self.head, [SOURCE]), {SOURCE: []})

    def test_cited_files_map_from_base_even_when_head_drops_evidence(self):
        renamed = "tests/renamed.rs"
        write(self.base, PRODUCT, page(SOURCE))
        write(self.base, ARCH, page(SOURCE, "QUEUE-2", f"Verified by: [limits](../../{TEST})"))
        write(self.head, PRODUCT, page(SOURCE, evidence=GAP))
        check(self.base)
        paths = [TEST, renamed, SOURCE]
        with chdir(self.head):
            self.assertEqual(
                map_changes(self.base, paths),
                {TEST: [ARCH, PRODUCT], renamed: [], SOURCE: [ARCH, PRODUCT]},
            )
            self.assertEqual(map_changes(self.head, [TEST]), {TEST: []})

    def test_map_supplemental_links_exactly_once_without_reading_targets(self):
        extra = "tests/extra cases.rs"
        sample = "[more](../../tests/extra%20cases.rs#cold_start)"
        examples = f"<!-- {CITATION} -->\n~~~md\n{CITATION}\n~~~\n`[test](../../{TEST})`"
        write(self.base, PRODUCT, page(SOURCE, evidence=GAP) + sample + "\n" + examples)
        write(self.base, ARCH, page(rule="QUEUE-2"))
        # Old names and deleted files must work even with only the base pages available.
        (self.base / TEST).unlink()
        self.assertEqual(
            map_changes(self.base, [extra, TEST, "tests/extra.rs"]),
            {extra: [PRODUCT], TEST: [ARCH], "tests/extra.rs": []},
        )

    def test_contract_and_moved_guide_select_only_their_own_pages(self):
        fixture = "contracts/sil/config/full/descriptor.json"
        guide = "docs/observability/instrumentation/python.mdx"
        old = "external-" + guide
        write(self.base, fixture, "{}")
        write(self.base, old, "# Guide")
        write(self.base, PRODUCT, page(guide))
        write(self.base, ARCH, page("contracts/sil/config/**", "QUEUE-2", GAP))
        check(self.base)
        self.assertEqual(
            map_changes(self.base, [fixture, guide, old]),
            {fixture: [ARCH], guide: [PRODUCT], old: [PRODUCT]},
        )
        write(self.base, PRODUCT, page(guide) + f"\n[Guide](../../{guide})")
        with self.assertRaisesRegex(ValueError, "missing file"):
            check(self.base)

    def test_segment_boundaries_case_and_overlapping_globs(self):
        write(self.base, PRODUCT, page("crates/*/src/**/a?.rs\n  - crates/intake/src/a1.rs"))
        matched = ["crates/intake/src/a1.rs", "crates/x/src/y/z/a2.rs"]
        missed = ["crates/x/y/src/a1.rs", "crates/x/src/a22.rs", "crates/x/src/A2.rs", "a2.rs"]
        expected = {name: [PRODUCT] for name in matched}
        expected.update({name: [] for name in missed})
        self.assertEqual(map_changes(self.base, matched + missed), expected)
        self.assertEqual(map_changes(self.base, []), {})

    def test_no_pages_and_unusual_filenames(self):
        paths = ["unmapped", "../escape", "/outside", "crates/intake", "crates/intake/../../x"]
        self.assertEqual(map_changes(self.base, paths), {p: [] for p in paths})
        odd = "crates/intake/space and\nnewline"
        self.assertEqual(map_changes(self.base, [odd]), {odd: [PRODUCT]})
        (self.base / PRODUCT).unlink()
        self.assertEqual(map_changes(self.base, [SOURCE]), {SOURCE: []})
        check(self.base)

    def test_docs_layouts(self):
        paths = ["docs/guide.mdx", "external-docs/guide.mdx"]
        for path in paths:
            with self.subTest(path=path):
                write(self.base, path, "# Sending data")
                write(self.base, PRODUCT, page(path) + f"\n[Guide](../../{path}#sending-data)")
                check(self.base)
                self.assertEqual(map_changes(self.base, paths), {p: [PRODUCT] for p in paths})
                (self.base / path).unlink()
                with self.assertRaisesRegex(ValueError, "matches no file"):
                    check(self.base)

    def test_frontmatter_errors_fail_mapping_too(self):
        for replacement in (
            "",
            " - bad",
            '  - "quoted"',
            "  - ../x",
            "  - /absolute",
            "  - src//x",
            "  - src/./x",
            "  - x # comment",
            "other:",
            "  - a\\b",
        ):
            write(self.base, PRODUCT, page().replace("  - crates/intake/**", replacement))
            with self.subTest(entry=replacement), self.assertRaisesRegex(ValueError, "covers"):
                map_changes(self.base, [SOURCE])
        for text in ("# Page", "---\ncovers:\n---", "---\ncovers:\n  - src/**"):
            write(self.base, PRODUCT, text)
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "covers"):
                check(self.base)

    def test_every_pattern_needs_a_file(self):
        for pattern in ("missing/**", "crates/intake", "target/**", SOURCE + "/**", "crates/*.rs"):
            write(self.base, "target/build.txt", "artifact")
            write(self.base, PRODUCT, page(SOURCE + "\n  - " + pattern))
            with (
                self.subTest(pattern=pattern),
                self.assertRaisesRegex(ValueError, "intake.md:4: covers"),
            ):
                check(self.base)

    def test_rules_need_distinct_ids_a_body_and_their_own_evidence(self):
        for version in (
            page(rule="wrong-1"),
            page() + "\n### OTHER-2 — Misspelled heading",
            page() + "\n  ## OTHER-2 — Indented heading",
            page(rule="CODE"),
            page(rule="CODE-a"),
            page().replace(" — ", " - "),
            page().replace("Request limits", ""),
            page().replace("Reject an oversized body.", ""),
            page(evidence=""),
            page() + "\n## OTHER-2 — Timeout\n\nReturn an error.",
            page(evidence="") + f"\n## OTHER-2 — Timeout\nFail.\n{GAP}",
        ):
            write(self.base, PRODUCT, version)
            with self.subTest(version=version), self.assertRaises(ValueError):
                check(self.base)
        write(self.base, PRODUCT, page())
        write(self.base, ARCH, page())
        with self.assertRaisesRegex(ValueError, "duplicate INTAKE-1"):
            check(self.base)

    def test_multiple_evidence_lines_or_explicit_gap(self):
        write(self.base, PRODUCT, page() + f"\nVerified by: [implementation](../../{SOURCE}#submit)")
        write(self.base, ARCH, page(SOURCE, "SDK-TS-42", GAP))
        check(self.base)
        write(self.base, PRODUCT, page(evidence=f"Verified by: [file](../../{TEST})"))
        check(self.base)

    def test_reject_bad_evidence(self):
        for value in (
            "Gap —",
            "Gap — ...",
            "Gap - missing",
            "see tests",
            "[ ](../../" + TEST + ")",
            "[docs](intake.md)",
            "[outside](https://example.org/test)",
            "[missing](../../absent.rs)",
            "[directory](../../crates/intake/src)",
            f"[symbol](../../{TEST}#rejects)",
            f"[empty](../../{TEST}#)",
        ):
            write(self.base, PRODUCT, page(evidence="Verified by: " + value))
            with self.subTest(value=value), self.assertRaises(ValueError):
                check(self.base)

    def test_reject_renamed_test_despite_comment_and_call(self):
        write(
            self.base,
            TEST,
            "// fn rejects_large_body() {}\nfn rejects_large_body_later() {\n rejects_large_body();\n}",
        )
        with self.assertRaisesRegex(ValueError, "unknown symbol 'rejects_large_body'"):
            check(self.base)

    def test_named_tests_must_belong_to_the_same_rule(self):
        target = "sdks/python/tests/test_core.py"
        write(self.base, target, "raise RuntimeError()\ndef test_double_init_is_noop(): pass")
        named = "See the test `test_double_init_is_noop`.\n\n"
        citation = f"Verified by: [SDK tests](../../{target})"
        text = page(SOURCE, evidence=named + citation)
        write(self.base, PRODUCT, text)
        check(self.base)
        write(self.base, PRODUCT, text + f"\n## SDK-2 — Other rule\n\n{named}{CITATION}")
        with self.assertRaisesRegex(ValueError, "unknown symbol 'test_double_init_is_noop'"):
            check(self.base)
        write(self.base, PRODUCT, text)
        write(self.base, target, "# def test_double_init_is_noop(): pass\ndef test_renamed(): pass")
        with self.assertRaisesRegex(ValueError, "unknown symbol 'test_double_init_is_noop'"):
            check(self.base)

    def test_wrapped_names_can_use_supplemental_links_and_skip_examples(self):
        text = page(
            SOURCE,
            evidence=(
                f"See `submit` in [admission](../../{SOURCE}) and\n`rejects_large_body`.\n\n"
                "Use `limit` for the threshold.\n\n"
                "~~~md\nSee `example`.\n~~~\n"
                f"Verified by: [tests](../../{TEST})"
            ),
        )
        write(self.base, PRODUCT, text)
        check(self.base)
        write(self.base, PRODUCT, text.replace("rejects_large_body", "old_name"))
        with self.assertRaisesRegex(ValueError, "unknown symbol 'old_name'"):
            check(self.base)

    def test_parameterized_test_titles_are_checked_literally(self):
        target = "sdks/node/test/loader.test.ts"
        write(
            self.base,
            target,
            "it.each([1, 2])('rule for %j', () => {});\n"
            "it(\"reader's timeout\", () => {});\n"
            "it.skipIf(skip).each(['off'] as const)(\n  'runtime (%s)', () => {});",
        )
        text = page(
            SOURCE,
            evidence=(
                "See the test `rule for %j` and `runtime (%s)`.\n\n"
                f"Verified by: [tests](../../{target})"
            ),
        )
        write(self.base, PRODUCT, text)
        check(self.base)
        for stale in ("runtime (%d)", "reader"):
            write(self.base, PRODUCT, text.replace("runtime (%s)", stale))
            with self.subTest(stale=stale), self.assertRaisesRegex(ValueError, "unknown symbol"):
                check(self.base)

    def test_sdk_symbols_without_execution(self):
        examples = {
            "tests/async.rs": ("test_send", "#[tokio::test] async fn test_send() {}"),
            "tests/check.py": ("test_send", "raise RuntimeError()\nasync def test_send(): pass"),
            "src/exporter.ts": ("flush", "export async function flush() {}"),
            "test/client.test.ts": ("stops%20once", "it('stops once', () => {});"),
            "test/client.rb": ("test_stop", "def test_stop\nend"),
            "tests/ready.sh": ("ready", "ready() { exit 1; }"),
        }
        for path, (anchor, source) in examples.items():
            with self.subTest(path=path):
                write(self.base, path, source)
                write(self.base, PRODUCT, page(evidence=f"Verified by: [test](../../{path}#{anchor})"))
                check(self.base)

    def test_cross_links_and_rule_references(self):
        write(self.base, ARCH, page(SOURCE, "QUEUE-2", GAP))
        link = "../architecture/queue.md"
        write(
            self.base, PRODUCT, page() + f"\n[QUEUE-2]({link}#queue-2--request-limits) [here](#intake-1)"
        )
        check(self.base)
        for ref in (
            f"[QUEUE-3]({link}#queue-2)",
            f"[missing]({link}#queue-3)",
            "[here](#lost)",
            "[broken](missing.md)",
            "[broken](missing",
            "[outside](../../../file)",
            "[outside](../../%2e%2e/file)",
            "[absolute](/docs/file.mdx)",
        ):
            write(self.base, PRODUCT, page() + "\n" + ref)
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                check(self.base)

    def test_check_index_links_but_ignore_the_format_example(self):
        write(
            self.base,
            "engineering/README.md",
            "[Intake](product/intake.md)\n```md\n[example](fake.md)\n```",
        )
        check(self.base)
        write(self.base, "engineering/README.md", "[Intake](product/renamed.md)")
        with self.assertRaisesRegex(ValueError, "README.md:1: missing file"):
            check(self.base)

    def test_examples_do_not_create_rules_links_or_evidence(self):
        sample = "\n~~~md\n## INTAKE-1 — Example\n[missing](bad)\n" + CITATION + "\n~~~\n"
        sample += "<!--\n" + CITATION + "\n-->\n`[example](bad)`\n[Web](https://example.org)"
        write(self.base, PRODUCT, page() + sample)
        check(self.base)
        write(self.base, PRODUCT, page(evidence=sample))
        with self.assertRaisesRegex(ValueError, "missing Verified by"):
            check(self.base)

    def test_source_and_page_symlinks_are_not_followed(self):
        target = self.base / TEST
        target.unlink()
        target.symlink_to(self.base / SOURCE)
        with self.assertRaisesRegex(ValueError, "missing file"):
            check(self.base)
        write(self.head, PRODUCT, page(evidence=GAP))
        (self.base / PRODUCT).unlink()
        (self.base / PRODUCT).symlink_to(self.head / PRODUCT)
        with self.assertRaisesRegex(ValueError, "regular file"):
            map_changes(self.base, [SOURCE])

    def test_cli_json_and_exit_status(self):
        command = [sys.executable, "-I", str(SCRIPT)]
        result = subprocess.check_output(
            command + ["map", "--root", str(self.base), "--", SOURCE, "--x"]
        )
        self.assertEqual(json.loads(result), {SOURCE: [PRODUCT], "--x": []})
        subprocess.run(command + ["check"], cwd=self.base, check=True, capture_output=True)
        write(self.base, PRODUCT, page("missing"))
        error = subprocess.run(
            command + ["check", "--root", str(self.base)], capture_output=True, text=True, check=False
        )
        self.assertNotEqual(error.returncode, 0)
        self.assertIn("intake.md:3", error.stderr)


if __name__ == "__main__":
    unittest.main()
