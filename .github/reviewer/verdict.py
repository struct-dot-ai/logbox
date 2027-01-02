"""Offline review policy. The caller supplies a trusted snapshot and checks it again before posting."""

import hashlib
import html
import json
import re
import unicodedata
from pathlib import Path

SCHEMA = json.loads(Path(__file__).with_name("schema.json").read_text(encoding="utf-8"))
DEFS = SCHEMA["$defs"]
LEVELS = {"INFO": "ℹ️ **INFO**", "WARNING": "⚠️ **WARNING**", "ERROR": "❌ **ERROR**"}
CELLS = ("product", "architecture", "code", "tests", "live")
KINDS = {"product": "P", "architecture": "A"}
LOGIN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}")
REPO = re.compile(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_-][a-zA-Z0-9_.-]*")
COMMENT = re.compile(r"(issuecomment-|discussion_r|pullrequestreview-)([1-9][0-9]*)")
STREAMS = {"issuecomment-": "issue", "discussion_r": "inline", "pullrequestreview-": "review"}
STEP = re.compile(r"actions/runs/[1-9][0-9]*/(?:attempts/[1-9][0-9]*/)?job/[1-9][0-9]*#step:[0-9]+:[0-9]+")
URL = re.compile(r"https?://[^\s<>()]+", re.IGNORECASE)


def require(ok):
    if not ok:
        raise ValueError("Invalid review data")


def plain(value):
    require(type(value) is str)
    require(not any(unicodedata.category(c) in {"Cc", "Cf", "Cs"} and c not in "\n\r\t" for c in value))
    require("<!--" not in value and "-->" not in value)


def validate(value, spec):
    """Check the closed subset of JSON Schema used by the model contract."""
    if "$ref" in spec:
        spec = DEFS[spec["$ref"].split("/")[-1]]
    kind = spec["type"]
    require(
        type(value) is {"string": str, "integer": int, "boolean": bool, "array": list, "object": dict}[kind]
    )
    if kind == "object":
        require(value.keys() == spec["properties"].keys())
        for key, rule in spec["properties"].items():
            validate(value[key], rule)
    elif kind == "array":
        require(spec["minItems"] <= len(value) <= spec["maxItems"])
        for item in value:
            validate(item, spec["items"])
    elif kind == "integer":
        require(spec["minimum"] <= value <= spec["maximum"])
    elif kind == "string":
        require(len(value) <= spec.get("maxLength", 1300))
        plain(value)
        require(len(value.strip()) >= spec.get("minLength", 0))
        require("enum" not in spec or value in spec["enum"])
        require("pattern" not in spec or re.fullmatch(spec["pattern"], value))


def md(text):
    """Model prose is text, never raw Markdown, HTML, mentions or review markers."""
    text = html.escape(" ".join(text.split()), quote=False)
    text = re.sub(r"([\\`*_\[\]~])", r"\\\1", text)
    return text.replace("|", "&#124;").replace("@", "&#64;").replace("://", "&#58;//")


def evidence(text, repo):
    # Only construct clickable URLs inside this repository.
    def link(match):
        url = match[0]
        suffix = url.removeprefix(f"https://github.com/{repo}/")
        if ".." not in suffix and (
            STEP.fullmatch(suffix)
            or re.fullmatch(r"(blob|tree|commit|actions/runs|issues|pull)/[A-Za-z0-9_./#-]+", suffix)
        ):
            return f"[source]({url})"
        return "[unverified link omitted]"

    pieces = []
    start = 0
    for match in URL.finditer(text):
        pieces.extend([md(text[start : match.start()]), link(match)])
        start = match.end()
    return " ".join(p for p in [*pieces, md(text[start:])] if p)


def path_ok(path):
    plain(path)
    require(len(path) <= 512 and "\\" not in path and not set(path.split("/")) & {"", ".", ".."})
    require(not any(c in path for c in "\r\n\t"))


def complete_patch(patch, counts):
    # Count both sides of each hunk. A truncated context line can leave + and - totals intact.
    old = new = additions = deletions = 0
    for line in patch.rstrip("\n").split("\n"):
        header = re.fullmatch(r"@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@.*", line)
        if header:
            if old or new:
                return False
            old, new = int(header[1] or 1), int(header[2] or 1)
        elif line == r"\ No newline at end of file":
            continue
        elif line and line[0] in " +-":
            old -= line[0] != "+"
            new -= line[0] != "-"
            additions += line[0] == "+"
            deletions += line[0] == "-"
            if min(old, new) < 0:
                return False
        else:
            return False
    return old == new == 0 and (additions, deletions) == counts and sum(counts) > 0


PROSE = (".md", ".mdx", ".rst", ".txt")


def documentation_tree(path):
    return "docs" in path.split("/")[:-1] or path.startswith(
        ("external-docs/", "engineering/product/", "engineering/architecture/")
    )


def prose_paths(file):
    return all(path.startswith("docs/") and path.lower().endswith(PROSE)
               for path in (file["filename"], file.get("previous_filename", file["filename"])))


def eligibility(c):
    reasons = []
    if not c["trusted"]:
        reasons.append("External contributions require independent human review.")
    for key in ("draft", "incomplete"):
        require(type(c.get(key, False)) is bool)
        if c.get(key):
            reasons.append("The PR is a draft." if key == "draft" else "The PR snapshot is incomplete.")
    files = c["files"]
    require(type(files) is list and files)
    if len(files) >= 3000 or c.get("changed_files", len(files)) != len(files):
        reasons.append("GitHub may have returned an incomplete file list.")
    names = set()
    lines = 0
    for file in files:
        name = file["filename"]
        path_ok(name)
        require(name not in names)
        names.add(name)
        if file.get("status") not in {"added", "removed", "modified", "renamed", "copied"}:
            reasons.append("A changed file has an unknown status.")
        if "previous_filename" in file or file.get("status") in {"renamed", "copied"}:
            path_ok(file["previous_filename"])
        counts = file["additions"], file["deletions"]
        require(all(type(n) is int and n >= 0 for n in counts))
        patch = file.get("patch") or ""
        require(type(patch) is str)
        if not complete_patch(patch, counts) or file.get("changes", sum(counts)) != sum(counts):
            reasons.append("A file diff is missing or incomplete.")
        # Only verified prose is exempt. Count a rename or copy once if
        # either path or either Git object fails to qualify.
        if not prose_paths(file) or name not in c.get("prose_files", ()):
            charge = sum(counts)
            if "previous_filename" in file:
                footprint = c.get("moved_lines", {}).get(name)
                if type(footprint) is not int or footprint < 0:
                    reasons.append("The size of a moved file could not be verified.")
                else:
                    charge = max(charge, footprint)
            lines += charge
    return names, list(dict.fromkeys(reasons)), lines


def index(items):
    by_key = {item["key"]: item for item in items}
    require(len(by_key) == len(items))
    return by_key


def validate_context(c):
    """A GitHub App may open the PR, but App-opened PRs are never trusted and never confirm a choice."""
    require(type(c) is dict and REPO.fullmatch(c["repository"]))
    login = c["author"].removesuffix("[bot]")
    require(LOGIN.fullmatch(login))
    require(type(c["number"]) is int and c["number"] > 0 and type(c["trusted"]) is bool)
    if login != c["author"]:
        require(not c.get("maintainer_description") and not c["trusted"])
    for key in ("base_sha", "head_sha"):
        validate(c[key], DEFS["sha"])
        require(c.get("current_" + key, c[key]) == c[key])
    require(type(c["description"]) is str and type(c["checks"]) is list and type(c["threads"]) is list)
    require(c["base_sha"] != c["head_sha"] and type(c["comments"]) is list)


def watermarks(data):
    require(type(data) is dict)
    for stream, number in data.items():
        require(stream in STREAMS)
        require(type(number) is int and number > 0)


class HistoryOverflow(ValueError):
    """Validated review history exceeds the marker budget."""


def history(c):
    """State comes only from a prior trusted review of this PR, never the model."""
    old = c["previous"]
    require(type(old) is dict)
    if not old:
        return {}
    require(
        old.keys()
        == {
            "repository",
            "number",
            "head_sha",
            "base_sha",
            "decisions",
            "requirements",
            "findings",
            "issued",
            "seen",
        }
    )
    require(
        old["repository"] == c["repository"] and type(old["number"]) is int and old["number"] == c["number"]
    )
    require(type(old["requirements"]) is list and len(old["requirements"]) <= 30)
    # A first partial pass can establish blockers, never verified requirements.
    if not old["requirements"]:
        require(not old["decisions"] and any(f["severity"] != "INFO" for f in old["findings"]))
    require(type(old["decisions"]) is list and len(old["decisions"]) <= 20)
    for key in ("base_sha", "head_sha"):
        validate(old[key], DEFS["sha"])
    watermarks(old["seen"])
    require(old["issued"].keys() == {"P", "A"})
    require(all(type(n) is int and 0 <= n < 10**7 for n in old["issued"].values()))
    require(type(old["findings"]) is list)
    overflow = [f for f in old["findings"] if f["key"].startswith("review-overflow-")]
    validate(old["findings"], dict(SCHEMA["properties"]["findings"], maxItems=50 + bool(overflow)))
    ids = set()
    for d in old["decisions"]:
        # Accept earlier history markers written before confirmation_kind existed.
        normalized = dict(d)
        normalized.setdefault("confirmation_kind", "")
        validate(
            {k: normalized[k] for k in DEFS["decision"]["required"] if k != "confirmation_quote"}
            | {"confirmation_quote": ""},
            DEFS["decision"],
        )
        require(
            normalized.keys()
            == (set(DEFS["decision"]["required"]) - {"confirmation_quote"}) | {"id", "reply_hash"}
        )
        prefix = KINDS[d["kind"]]
        require(
            re.fullmatch(prefix + r"[1-9][0-9]*", d["id"]) and int(d["id"][1:]) <= old["issued"][prefix]
        )
        require(d["id"] not in ids)
        ids.add(d["id"])
        require(re.fullmatch("[a-f0-9]{64}" if d["confirmation_comment_id"] else "(?:description:[a-f0-9]{64})?", d["reply_hash"]))
    for row in old["requirements"]:
        require(row.keys() == {"key", "title", "change", "gaps"})
        for field in ("key", "title", "change"):
            validate(row[field], DEFS["requirement"]["properties"][field])
        require(type(row["gaps"]) is list and set(row["gaps"]) <= set(CELLS))
    index(old["decisions"] + old["requirements"] + old["findings"])
    if len(json.dumps(old)) > (21500 if overflow else 21000):
        raise HistoryOverflow
    return old


def replies(c, old):
    """Issue, review and inline replies use independent GitHub ID sequences."""
    prefix = f"https://github.com/{c['repository']}/pull/{c['number']}#"
    seen = dict(old.get("seen", {}))
    comments = {}
    ids = set()
    for comment in c["comments"]:
        number = comment["id"]
        require(type(number) is int and number > 0)
        url = comment["url"]
        match = COMMENT.fullmatch(url.removeprefix(prefix)) if url.startswith(prefix) else None
        if not match or str(number) != match[2]:
            continue
        stream = match[1]
        kind = STREAMS[stream]
        if "kind" in comment:
            require(comment["kind"] == kind)
        key = (kind, number)
        require(key not in ids)
        ids.add(key)
        seen[stream] = max(seen.get(stream, 0), number)
        author = comment["author"].casefold()
        if comment["maintainer"] is True and LOGIN.fullmatch(author):
            require(type(comment["body"]) is str)
            comments[key] = (stream, comment)
    return seen, comments


def decision_hash(item):
    fields = [item[key] for key in ("key", "kind", "title", "before", "after")]
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


def cited(source, quote):
    """Check provenance only. The reviewer interprets intent in full context."""
    return bool(quote.strip()) and (quote == source or quote in source.splitlines())


def decisions(result, old, state, comments, warnings, context):
    prior = index(old.get("decisions", []))
    issued = state["issued"]
    rows = []
    for item in sorted(result["decisions"], key=lambda d: d["key"]):
        require(item["before"].strip() != item["after"].strip())
        key, kind = item["key"], item["kind"]
        prefix = KINDS[kind]
        last = prior.get(key)
        if last and last["kind"] != kind:
            last = None
        if last:
            label = last["id"]
        else:
            issued[prefix] += 1
            label = f"{prefix}{issued[prefix]}"
        same = last and all(last[k] == item[k] for k in ("title", "before", "after"))
        number = item["confirmation_comment_id"]
        confirm_kind = item["confirmation_kind"]
        quote = item["confirmation_quote"]
        require((number == 0 and confirm_kind == "") or (number > 0 and bool(confirm_kind) and bool(quote.strip())))
        record = {**item, "id": label, "confirmation_comment_id": 0, "confirmation_kind": "", "reply_hash": ""}
        del record["confirmation_quote"]
        if not number and context.get("maintainer_description") is True:
            if cited(context["description"], quote):
                record["reply_hash"] = "description:" + hashlib.sha256(quote.encode()).hexdigest()
        elif (confirm_kind, number) in comments:
            _, reply = comments[(confirm_kind, number)]
            if cited(reply["body"], quote):
                record.update(
                    confirmation_comment_id=number,
                    confirmation_kind=confirm_kind,
                    reply_hash=hashlib.sha256(json.dumps(reply, sort_keys=True).encode()).hexdigest(),
                )
        state["decisions"].append(record)
        if record["confirmation_comment_id"]:
            confirmation = f"[Confirmed by {reply['author']}]({reply['url']})"
        elif record["reply_hash"]:
            url = f"https://github.com/{context['repository']}/pull/{context['number']}"
            confirmation = f"[Confirmed by {context['author']} in description]({url})"
        elif same and not last["reply_hash"]:
            confirmation = "Pending · awaiting the earlier confirmation"
            warnings.append(f"**{label}** · Still awaiting maintainer confirmation.")
        else:
            confirmation = "Pending"
            warnings.append(
                f"**{label}** · Should {md(item['title'])} change from “{md(item['before'])}” "
                f"to “{md(item['after'])}”? A maintainer, including the PR author, can reply “I confirm {label}.”"
            )
        rows.append(
            f"| {label} · {md(item['title'])} | {md(item['before'])} | {md(item['after'])} | {confirmation} |"
        )
    return rows


def evidence_gaps(row):
    return [field for field in CELLS if row[field]["status"] in {"missing", "fail"}]


def matrix(result, old, state, updates):
    """Explain each behavior. Substantive evidence gaps belong in findings."""
    repo = state["repository"]
    prior = index(old.get("requirements", []))
    by_key = index(state["decisions"])
    rows = []
    for row in result["requirements"]:
        key, change = row["key"], row["change"]
        title = md(row["title"])
        decision = by_key.get(row["decision_key"])
        if decision:
            title += f" ({decision['id']})"
        gaps, columns = evidence_gaps(row), []
        for field in CELLS:
            status, detail = row[field]["status"], row[field]["detail"]
            if field == "live":
                detail = detail.replace(state["head_sha"], state["head_sha"][:12])
            display = "N/A" if status == "na" else status.capitalize()
            columns.append(f"{'⚠️ ' if field in gaps else ''}{display} · {evidence(detail, repo)}")
        for field in prior.get(key, {}).get("gaps", []):
            if field not in gaps:
                updates.append(f"{title} · {field} evidence reassessed.")
        state["requirements"].append({"key": key, "title": row["title"], "change": change, "gaps": gaps})
        rows.append(f"| {title} · {change.replace('_', ' ')} | " + " | ".join(columns) + " |")
    return rows


def findings(result, state, names, updates):
    current = index(result["findings"])
    resolved = index(result["resolved"])
    inline, notes = [], []
    for key, item in current.items():
        path, start, end = (item[k] for k in ("path", "start_line", "line"))
        if path:
            path_ok(path)
            require(1 <= start <= end)
        else:
            require(start == end == 0)
        severity = item["severity"]
        body = f"{LEVELS[severity]} {evidence(item['body'], state['repository'])}"
        if path:
            require(path in names)
            inline.append({"path": path, "start_line": start, "line": end, "body": body})
        else:
            notes.append(body)
        state["findings"].append(item.copy())
    for key, item in resolved.items():
        if item["verified"]:
            updates.append(f"Resolved {md(key)} · {evidence(item['evidence'], state['repository'])}")
    return inline, notes


def finding_details(result, repo, *, blockers_only=False):
    """Render validated findings as inert text for the Actions job summary."""
    rows = []
    for item in result["findings"]:
        if blockers_only and item["severity"] == "INFO":
            continue
        path = md(item["path"]) or "General"
        location = f"{path} L{item['start_line']}–{item['line']}" if item["path"] else path
        rows.append(f"- {LEVELS[item['severity']]} {md(item['key'])} · {location} · "
                    + evidence(item["body"], repo))
    return "\n\n".join(rows)


def overflow_review(previous, context, result, run_id):
    """Keep an explicit unresolved hold even when no individual key will fit."""
    state = dict(previous) if previous else {
        **{key: context[key] for key in ("repository", "number", "base_sha", "head_sha")},
        "issued": {"P": 0, "A": 0}, "seen": {}, "decisions": [], "requirements": [],
    }
    retained = [f for f in state.get("findings", []) if not f["key"].startswith("review-overflow-")]
    keys = set(index(state["decisions"] + state["requirements"] + retained))
    key = next(f"review-overflow-{i}" for i in range(len(keys) + 1)
               if f"review-overflow-{i}" not in keys)
    state["findings"] = retained + [dict(
        key=key, severity="ERROR", path="", start_line=0, line=0,
        body=f"Check run {run_id} and earlier overflow reviews. Resolve all blockers with evidence.",
    )]
    history({**context, "previous": state})
    problems = [f["key"] for f in result["findings"] if f["severity"] != "INFO"]
    return {"state": state, "verdict": "REQUEST_CHANGES", "findings": [],
            "details": finding_details(result, context["repository"]),
            "summary": "## Struct Review · Incomplete\n\n----\n\nHuman review required. "
                       "Review history could not retain each new blocker. "
                       f"Resolve {key} with evidence for all prior and current blockers"
                       + (": " + ", ".join(problems) if problems else ".")}


def partial_review(result, context, previous, run_id):
    """Report established findings without resolving prior ones or granting approval."""
    reason = ("GitHub did not supply a complete file list for inline comments."
              if context.get("summary_only") else "Review coverage is incomplete.")
    lines = ["## Struct Review · Incomplete", "", md(result["summary"]), "", "----", "",
             reason + " Human review required."]
    # An incomplete pass cannot certify, retract or downgrade anything.
    # Keep prior decision IDs, requirement gaps and confirmation watermarks.
    pending = index(previous.get("findings", []))
    details = ""
    for item in result["findings"]:
        severity = item["severity"]
        if severity != "INFO":
            if pending.get(item["key"], {}).get("severity") != "ERROR":
                pending[item["key"]] = item.copy()
        location = f" · {md(item['path'])} L{item['line']}" if item["path"] else ""
        lines.append(f"- {LEVELS[severity]} {evidence(item['body'], context['repository'])}{location}")
    adverse = any(f["severity"] != "INFO" for f in pending.values())
    state = previous
    if adverse:
        state = dict(previous) if previous else {
            **{key: context[key] for key in ("repository", "number", "base_sha", "head_sha")},
            "issued": {"P": 0, "A": 0}, "seen": {}, "decisions": [], "requirements": [],
        }
        state["findings"] = list(pending.values())
        # Reserve space for earlier decisions. If retaining the full prose
        # would exceed the marker limit, keep every blocking key and level.
        if len(json.dumps(state)) > 21000 or len(state["findings"]) > 50:
            details = finding_details(result, context["repository"], blockers_only=True)
            current_keys = {f["key"] for f in result["findings"] if f["severity"] != "INFO"}
            # Keep the original reference when a subsequent pass omits an open item.
            state["findings"] = [
                dict(f, body=(f"See run {run_id} for this blocker." if f["key"] in current_keys
                              else f["body"] if f["body"].startswith("See run ")
                              else "Review this key in its original PR review."),
                     path="", start_line=0, line=0)
                for f in state["findings"] if f["severity"] != "INFO"
            ]
        history({**context, "previous": state})
    lines.extend(["", "<details><summary>Verification · incomplete</summary>", "",
                  f"Reviewed `{context['head_sha']}` against `{context['base_sha']}`.",
                  "Open warnings and errors carry forward to the next review.", "", "</details>"])
    summary = "\n".join(lines)
    if len(summary.encode()) > 32000:
        details = finding_details(result, context["repository"])
        summary = (f"## Struct Review · Incomplete\n\n----\n\n{reason} Human review required. "
                   "Findings exceed the comment size limit.")
        if adverse:
            summary += " Open blockers: " + ", ".join(
                f["key"] for f in state["findings"] if f["severity"] != "INFO"
            )
    return {"summary": summary, "findings": [], "state": state, "details": details,
            "verdict": "REQUEST_CHANGES" if adverse else "COMMENT"}


def evaluate(result, context, *, run_id=0):
    """Return a recommendation only. Never count this as a CI or human approval."""
    previous = {}
    validated = False
    try:
        validate_context(context)
        previous = history(context)
        validate(result, SCHEMA)
        require(all(result[k] == context[k] for k in ("base_sha", "head_sha")))
        for f in result["findings"]:
            if f["path"]:
                path_ok(f["path"])
                require(1 <= f["start_line"] <= f["line"])
            else:
                require(f["start_line"] == f["line"] == 0)
        validated = True
        if not result["complete"]:
            return partial_review(result, context, previous, run_id)
        if context.get("summary_only"):
            # With a complete Git review but no live anchors, keep questions,
            # findings and the matrix while withholding automated approval.
            if not context.get("pinned_paths"):
                return partial_review(result, context, previous, run_id)
            names = set(context["pinned_paths"])
            reasons = ["GitHub did not supply a complete file list for inline comments."]
            lines_changed = 0
        else:
            names, reasons, lines_changed = eligibility(context)
        oversized = lines_changed > 1000
        # History supplies context and stable display labels. Only this pass
        # determines which behaviors changed and which findings still apply.
        current = index(result["decisions"] + result["requirements"] + result["findings"])
        require(not current.keys() & index(result["resolved"]).keys())
        seen, comments = replies(context, previous)
        state = {key: context[key] for key in ("repository", "number", "base_sha", "head_sha")}
        state.update(
            issued=dict(previous.get("issued", {"P": 0, "A": 0})),
            seen=seen,
            decisions=[],
            requirements=[],
            findings=[],
        )
        warnings, updates = [], []
        choices = decisions(result, previous, state, comments, warnings, context)
        questions = list(warnings)
        rows = matrix(result, previous, state, updates)
        inline, notes = findings(result, state, names, updates)
        if context.get("summary_only"):
            for item in inline:
                notes.append(f"{item['body']} · {md(item['path'])} L{item['line']}")
            inline = []
        # Count every current finding before splitting inline and deferred feedback.
        blocked = warnings or any(f["severity"] != "INFO" for f in state["findings"])
        verdict = "REQUEST_CHANGES" if blocked else "COMMENT" if reasons or oversized else "APPROVE"
        # Preserve the full report even when INFO text cannot fit in the marker.
        compact = any(f["severity"] == "INFO" for f in state["findings"]) and (
            len(json.dumps(state)) > 21000 or len(state["findings"]) > 50
        )
        if compact:
            notes, inline = [], []
        # GitHub owns the review state. A policy hold must not masquerade
        # as a second set of code findings or a submitted change request.
        lines = [md(result["summary"])]
        if notes or questions:
            lines.extend(["", *[f"- {note}" for note in notes],
                          *[f"- {LEVELS['WARNING']} {q}" for q in questions]])
        # Explain the decision above the collapsed evidence. Only typed policy
        # inputs select the verdict. The model cannot supply an approval reason.
        explanation = []
        if blocked or reasons or oversized:
            if any(f["severity"] != "INFO" for f in state["findings"]):
                explanation.append("Resolve the WARNING or ERROR findings.")
            pending = [d["id"] for d in state["decisions"] if not d.get("reply_hash")]
            if pending:
                explanation.append("A maintainer must confirm " + ", ".join(pending) + ".")
            if oversized:
                prefix = "" if blocked or reasons else "No blocking findings, but "
                explanation.append(f"{prefix}{lines_changed} changed lines is above the 1000-line "
                                   "limit for automated approval.")
            explanation.extend(reasons)
            if reasons or oversized:
                explanation.append("A human reviewer must approve this PR.")
            lines.extend(["", "----", "", " ".join(explanation)])

        lines.extend([
            "",
            "<details><summary>Verification</summary>",
            "",
            f"Reviewed `{state['head_sha']}` against `{state['base_sha']}`.",
        ])
        if choices:
            lines += [
                "",
                "| Decision | Before | After | Confirmation |",
                "| --- | --- | --- | --- |",
                *choices,
            ]
        lines += [
            "",
            "| Behavior verified | Product docs | Architecture docs | Code | Tests | Live evidence |",
            "| --- | --- | --- | --- | --- | --- |",
            *rows,
        ]
        if updates:
            lines += ["", "### Re-review", *[f"- {update}" for update in updates]]
        lines += ["", "</details>"]
        summary = "\n".join(lines)
        if compact:
            summary += "\n\n### Findings\n\n" + finding_details(state, context["repository"])
            state["findings"] = [f for f in state["findings"] if f["severity"] != "INFO"]
        try:
            history({**context, "previous": state})
        except HistoryOverflow:
            # Preserve the existing per-finding recovery when possible.
            if not warnings and any(
                f["severity"] != "INFO" for f in result["findings"]
            ):
                raise
            if blocked:
                hold = overflow_review(previous, context, result, run_id)
                hold["details"] = summary
                hold["findings"] = inline
                return hold
            # Oversized evidence alone cannot grant approval.
            state, compact = previous, True
        if compact or len(summary.encode()) > 32000:
            # Keep the complete rendered evidence, findings and resolution history.
            # Never upgrade an oversized result to an approval.
            preview = [md(result["summary"]), "", "----", "", "Human review required. "
                       "The full review exceeds the comment or history limit. See the linked report."]
            if explanation:
                preview.append(" ".join(explanation))
            for question in warnings:
                entry = f"- {LEVELS['WARNING']} {question}"
                if len("\n".join([*preview, entry]).encode()) > 30000:
                    break
                preview.append(entry)
            return {"summary": "\n".join(preview), "details": summary,
                    "verdict": "REQUEST_CHANGES" if blocked else "COMMENT",
                    "findings": inline, "state": state, "explanation": " ".join(explanation)}
        return {"summary": summary, "verdict": verdict, "findings": inline, "state": state,
                "explanation": " ".join(explanation)}
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        if validated and any(f["severity"] != "INFO" for f in result["findings"]):
            # A malformed matrix must never discard separately validated
            # findings. Never consume resolutions from a partial pass.
            try:
                reserved = {
                    item["key"] for source in (previous, result)
                    for group in ("requirements", "decisions") for item in source.get(group, [])
                }
                require(not any(f["key"] in reserved for f in result["findings"]))
                return partial_review(result, context, previous, run_id)
            except ValueError:
                # A union beyond the supported key count or a collision
                # with a previous decision cannot be encoded safely.
                return overflow_review(previous, context, result, run_id)
        return {
            "summary": "## Struct Review · Incomplete\n\n----\n\nThe review data could not be verified. "
            "Please request a fresh review. Human review is required.",
            "verdict": "COMMENT",
            "findings": [],
            "state": previous,
        }
