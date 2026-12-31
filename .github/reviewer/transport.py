"""HTTP clients with fixed service origins, no redirects and no credential logging."""

import http.client
import json
import os
import ssl
from pathlib import Path

from context import REPOSITORY
from verdict import SCHEMA, validate


class HTTPFailure(RuntimeError):
    """Keep only the numeric status. Never log remote messages or service names."""

    def __init__(self, status):
        if type(status) is not int or not 100 <= status <= 599:
            raise ValueError("Invalid HTTP status")
        self.status = status
        super().__init__(f"HTTP {status}")


MAX_RESPONSE_BYTES = 16_000_000


def request(host, path, headers, body=None, *, timeout=45):
    conn = http.client.HTTPSConnection(
        host, timeout=timeout, context=ssl.create_default_context()
    )
    try:
        data = json.dumps(body).encode() if body is not None else None
        conn.request(
            "POST" if data else "GET",
            path,
            body=data,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "Struct-Review",
                **headers,
            },
        )
        response = conn.getresponse()
        if response.status not in (200, 201):
            raise HTTPFailure(response.status)
        raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError("Response too large")
        return json.loads(raw)
    finally:
        conn.close()


class GitHub:
    def __init__(self, base, event_id, token):
        self.base = base
        self.event_id = event_id
        self.headers = {
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def get(self, path):
        return request("api.github.com", f"/repos/{REPOSITORY}/{path}", self.headers)

    def pages(self, path):
        rows = []
        for page in range(1, 32):
            batch = self.get(f"{path}?per_page=100&page={page}")
            rows.extend(batch)
            if len(batch) < 100:
                return rows
        raise ValueError("Too many records for complete review")

    def checks(self, head):
        runs = []
        for page in range(1, 11):
            result = self.get(f"commits/{head}/check-runs?per_page=100&page={page}")
            runs.extend(
                {
                    "name": row["name"],
                    "app": row["app"]["slug"],
                    "app_id": row["app"]["id"],
                    "conclusion": row["conclusion"],
                    "url": row["html_url"],
                }
                for row in result["check_runs"]
                if row["head_sha"] == head
            )
            if len(result["check_runs"]) < 100:
                return runs
        raise ValueError("Too many check runs for complete review")

    def discussion(self, number):
        nodes = []
        cursor = None
        pr = None
        for _ in range(10):
            data = request(
                "api.github.com",
                "/graphql",
                self.headers,
                {
                    "query": """
            query ReviewThreads($number: Int!, $after: String) {
              repository(owner: "struct-dot-ai", name: "logbox") {
                pullRequest(number: $number) {
                  body lastEditedAt
                  editor { ... on User { databaseId } }
                  reviewThreads(first: 100, after: $after) {
                    pageInfo { hasNextPage endCursor }
                    nodes { isResolved isOutdated path line comments(first: 1) { nodes { databaseId } } }
                  }
                }
              }
            }
            """,
                    "variables": {"number": number, "after": cursor},
                },
            )
            if data.get("errors"):
                raise RuntimeError("Could not check review threads")
            pr = data["data"]["repository"]["pullRequest"]
            result = pr["reviewThreads"]
            nodes.extend(result["nodes"])
            if not result["pageInfo"]["hasNextPage"]:
                return nodes, pr
            cursor = result["pageInfo"].get("endCursor")
            if not cursor:
                raise RuntimeError("Could not paginate review threads")
        raise ValueError("Too many review threads for complete review")


def provider_schema(schema):
    # Enforce format and size bounds locally. The endpoint accepts only a JSON Schema subset.
    unsupported = {
        "maxLength",
        "minLength",
        "pattern",
        "minimum",
        "maximum",
        "maxItems",
        "minItems",
    }
    if isinstance(schema, dict):
        return {
            k: provider_schema(v) for k, v in schema.items() if k not in unsupported
        }
    if isinstance(schema, list):
        return [provider_schema(v) for v in schema]
    return schema


# Keep GitHub conversation and status data separate from source. The reviewer
# reads Git directly and can inspect these records independently.
RECORDS = ("comments", "threads", "previous", "checks")


def read_metadata(directory):
    metadata = json.loads((directory / "pr.json").read_text())
    for name in RECORDS:
        metadata[name] = json.loads((directory / f"{name}.json").read_text())
    return metadata


def write_inputs(metadata, directory):
    """Give the read-only reviewer the verified revision and its evidence."""
    root = Path(__file__).parent
    schema = json.loads((root / "schema.json").read_text())
    decision = schema["$defs"]["decision"]
    decision["properties"].update(path={"type": "string"}, line={"type": "integer"})
    decision["required"].extend(["path", "line"])
    (directory / "review-schema.json").write_text(json.dumps(provider_schema(schema)))
    (directory / "review-prompt.md").write_text((root / "prompt.md").read_text())
    header = metadata.copy()
    for name in RECORDS:
        (directory / f"{name}.json").write_text(json.dumps(header.pop(name), indent=2))
    (directory / "pr.json").write_text(json.dumps(header, indent=2))


def read_result(path, packet):
    if not path.is_file() or path.stat().st_size > MAX_RESPONSE_BYTES:
        raise ValueError("Missing or oversized review")
    result = json.loads(path.read_text())
    if not isinstance(result, dict) or any(
        result.get(key) != packet[key] for key in ("base_sha", "head_sha")
    ):
        raise ValueError("Model did not review the selected revision")
    # Decision anchors extend the local contract for inline placement only.
    checked = dict(result, decisions=[])
    if not isinstance(result.get("decisions"), list):
        raise ValueError("Missing decisions")
    for row in result["decisions"]:
        if not isinstance(row, dict):
            raise ValueError("Invalid decision")
        item = row.copy()
        validate(item.pop("path", None), {"type": "string", "maxLength": 512})
        validate(item.pop("line", None), {"type": "integer", "minimum": 0, "maximum": 10_000_000})
        checked["decisions"].append(item)
    validate(checked, SCHEMA)
    return result


def publish(number, fields, *, approve=False, supersede=False):
    # Only the trusted policy can select the event. Reject extra model fields.
    if (
        type(approve) is not bool
        or type(supersede) is not bool
        or (supersede and approve)
        or type(number) is not int
        or number < 1
        or set(fields) != {"commit_id", "body", "comments"}
    ):
        raise ValueError("Invalid review payload")
    return request(
        "api.github.com",
        f"/repos/{REPOSITORY}/pulls/{number}/reviews",
        {"Authorization": "Bearer " + os.environ["REVIEW_TOKEN"]},
        {**fields, "event": "APPROVE" if approve else "REQUEST_CHANGES" if supersede else "COMMENT"},
    )
