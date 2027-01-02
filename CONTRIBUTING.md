# Contributing to logbox

Thanks for your interest in contributing to logbox!

Start with a small, reproducible example of the problem using synthetic data
and a local environment.

## Development setup

```bash
git clone https://github.com/struct-dot-ai/logbox.git
cd logbox
cargo build
cargo test
```

## Running tests

```bash
# Unit tests + integration tests
cargo test

# Lint
cargo clippy -- -D warnings

# With coverage
cargo llvm-cov --all-features
```

## Project structure

```
src/
├── main.rs          # CLI entry point (clap subcommands)
├── db.rs            # SQLite schema, queries
├── collector.rs     # stdin reader → SQLite writer → stdout echo
├── git.rs           # Git branch/repo/sha detection
└── server.rs        # MCP server (rmcp tool definitions)
tests/
└── integration.rs   # End-to-end CLI and MCP tests
```

## Making and submitting changes

1. Fork the repo and create a branch.
2. Keep the change focused — one feature or fix per PR. Add a regression test
   for bug fixes, exercise failure paths as well as happy paths, and update
   affected docs or examples in the same PR.
3. Run `cargo test` and `cargo clippy -- -D warnings` (CI enforces both plus at
   least 75% line coverage).
4. Open a pull request against `main`.

## Before you push

- Check that your commit email and co-author credits are suitable for
  publication. You can use the noreply address in
  [GitHub email settings](https://github.com/settings/emails).
- Keep private ticket references, credentials, customer data, and private logs
  out of branches, commits, PR descriptions, and screenshots. This repository
  is public.

## Asking for review

- Open a draft PR while work is in progress. When ready, mark the PR ready for
  review and request a maintainer.
- Describe what changed, why, how to reproduce or verify it locally, what you
  expected, what you observed, and any limits. For changes without runtime
  impact, a brief explanation and the checks you ran are enough.
- Reply in the relevant review thread with the fix, evidence, or reason you
  disagree. For a change in product intent or significant architecture, a
  maintainer with Maintain or Admin access must explicitly confirm the choice
  in the PR description or discussion.
- A human maintainer reviews every PR and decides when to merge. See
  [`.github/PR_REVIEW_POLICY.md`](.github/PR_REVIEW_POLICY.md) for how
  automated reviews and `/review` work.

## Reporting issues

Open an issue on GitHub with:
- What you expected
- What happened
- Steps to reproduce using synthetic data

For suspected security vulnerabilities, do not open a public issue — follow
[SECURITY.md](SECURITY.md) instead.
