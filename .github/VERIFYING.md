# Showing that a change works

Use a local candidate build and synthetic data. In the PR description's
`## Live verification` section (or a linked comment), explain how someone else
can repeat the check. Identify the commit SHA, relevant environment, commands,
and inputs. Compare the expected result with what you observed. Include a failure
case or boundary when relevant and say what remains unverified.

CI can supply evidence from a runtime or integration probe beyond unit tests.
Link its inputs, steps, and observed results; unit tests or a green job alone do
not qualify. For a change to docs, tests,
comments, or formatting alone, explain why runtime proof is unnecessary and say
what you checked (for example, `Live verification: not needed — docs only`).

## Pick the shortest useful example

| Change | What to show |
| --- | --- |
| Collector (`src/collector.rs`) | Pipe a synthetic stream (including edge cases such as rapid bursts, long lines, or EOF/SIGINT) through the built `logbox collect` binary and query the stored lines with `logbox logs` / `logbox stats`. |
| SQLite schema or queries (`src/db.rs`) | Run CLI queries (`logs`, `search`, `sessions`, `stats`) against a disposable database using a temporary `HOME`, including invalid inputs, pagination boundaries, and special SQL/LIKE characters. |
| Git metadata (`src/git.rs`) | Run `logbox collect` inside a real git repo and outside a git repo (detached HEAD, non-git dir) and verify `logbox sessions --json` fields. |
| MCP server (`src/server.rs`) | Launch `logbox serve` over stdio and send synthetic JSON-RPC tool requests (`list_logs`, `search_logs`, `list_sessions`, `session_stats`), showing valid and error responses. |
| Release or CI workflows (`.github/workflows/*`) | Run `actionlint` locally and link the CI run exercising the changed workflow step. Note tag-only release steps that cannot run on PRs. |
| Reviewer code (`.github/reviewer/*`) | Run the offline reviewer test suite and `mapper.py check`, report the test count and result, and when execution, GitHub API queries, or delivery change, run live or staging integration probes covering those paths and record any remaining verification limits explicitly. |

## Repository checks

From the repository root:

```sh
# Rust build, unit + integration tests, and clippy lint (required CI check: Build & Test)
cargo build
cargo test
cargo clippy -- -D warnings

# Line coverage check (CI threshold: >= 75%)
cargo llvm-cov --all-features

# Reviewer offline checks and unit tests (CI check: Reviewer Tests)
python3 -I .github/reviewer/mapper.py check --root .
python3 -B -m unittest discover -s .github/reviewer
```

CI (`.github/workflows/ci.yml`) runs `Build & Test` (required), `Coverage`, and
`Reviewer Tests` on pushes to `main`, pull requests, and `merge_group` builds.
`.github/workflows/release.yml` runs `dist plan` on pull requests and builds/publishes
release binaries and `@struct-ai/logbox` on version tag pushes.

## Share safe evidence

Use invented values. Remove credentials, tokens, private keys, real customer data,
and private logs. Inspect logs and screenshots before posting — this repository is
public.

If a reviewer identifies a gap, reply in the thread with the missing scenario,
result, and commit SHA, and explain which earlier evidence still applies. See
[REVIEW.md](REVIEW.md) for how to request another `/review` pass and resolve
disagreements.
