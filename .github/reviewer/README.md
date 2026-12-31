# Running Struct Review

The [workflow](../workflows/struct-review.yml) uses a read-only Codex Action with
the Azure OpenAI Responses API. The reviewer reads the three-dot diff and follows source references directly in Git.
A separate policy validates the output and decides whether the GitHub App may
approve. The reviewer cannot merge. See the [review policy](../REVIEW.md).

The first and final jobs use the workflow token with issue and pull request
write permissions for reactions, labels and status comments. The check job
uses checks write and contents read. The final job can also close the check.
All three run only trusted workflow code on separate runners without environment
credentials. The analysis job retains read-only
workflow permissions. The first runner checks the requester, selects the head
and tries to add 👀 to the command. If GitHub denies the reaction, it tries
to post a short acknowledgment linking the run. GitHub can queue this first
runner. Once it finishes,
the **PR Review** check and analysis can start in parallel. Cleanup uses the
selected head even if the check runner loses its outputs after a push.
An authorized stale request gets a short reason and a run link. Cleanup also
reports failure, cancellation or skipped delivery. Unrelated comments and requests
from unauthorized users stay silent.
If the progress reaction ID is lost, cleanup searches the triggering comment's
eyes reactions across pages and removes only the workflow bot's reaction.
A thumbs up records delivery, including feedback-only reviews. Only a verified
approval adds `ai-approved`. The label records history and can outlive an approval.
Always inspect the review receipt on the current commit.

## Rehearse without credentials

From the repository root run Python 3.11 or newer.

```sh
python3 -I .github/reviewer/mapper.py check --root .
python3 -B -m unittest discover -s .github/reviewer
python3 -B .github/reviewer/test_trial.py
```

The last command prints two [example reviews](examples.md). It uses synthetic GitHub
records and model results. A maintainer answers the versioned question, supplies the
missing observation and requests another review. The second review links to that reply
and updates the matrix. Both reviews remain comments.

## Maintainer setup

By default, the workflow wires directly to the existing organization-level
credentials already shared with `struct-dot-ai/logbox`:

- Organization secrets: `PR_REVIEW_GH_APP_CLIENT_ID`, `PR_REVIEW_GH_APP_PRIVATE_KEY`,
  and `AZURE_OPENAI_KEY`.
- Organization variable: `PR_REVIEW_BOT` (e.g. `struct-review[bot]`; the runtime
  normalizes a trailing `[bot]` suffix to the App slug).
- Required Azure OpenAI resource variable: `STRUCT_REVIEW_AZURE_RESOURCE` (set at
  the organization, repository, or `struct-review` environment level; must point
  to an approved Azure OpenAI resource with a deployment named `gpt-6.1-sol`).
  The workflow fails closed before running Codex if this variable is unset or
  invalid.

To isolate credentials into a repository environment matching `struct-dot-ai/struct`,
optionally configure the `struct-review` environment (restricted to branch `main`):

1. On the organization installation page verify the **Struct Review** App can access
   only the intended repositories. Select `logbox` and verify metadata read and
   pull requests write. The workflow requests a token for `logbox` only and only
   after analysis. Delivery uses the REST reviews API. The App needs no webhook
   receiver, Actions write, contents write, merge, administration, or organization
   access.
2. Restrict the `struct-review` environment to `main`. Optionally override the
   organization credentials with environment variables `STRUCT_REVIEW_CLIENT_ID`,
   `STRUCT_REVIEW_APP_SLUG` (without `[bot]`), and `STRUCT_REVIEW_AZURE_RESOURCE`,
   plus environment secrets `STRUCT_REVIEW_PRIVATE_KEY` and
   `STRUCT_REVIEW_AZURE_KEY`. Actions logs are public and can include Codex's
   commands, excerpts and final output. Use public repository evidence only and
   keep private evidence and credentials out of prompts.
3. Control review mode with the repository variable `STRUCT_REVIEW_MODE`:
   - unset (default): runs in `feedback` mode (posts structured reviews and
     findings as comments without submitting `APPROVE`).
   - `feedback`: comments only, except a later WARNING/ERROR verdict still
     supersedes an existing `APPROVED` review from this App on the same commit
     with `CHANGES_REQUESTED`.
   - `approve`: allows eligible automated approvals (human code-owner approval
     remains mandatory via `CODEOWNERS`).
   - any other value (for example `off` or `disabled`): disables the workflow.

## Verify event delivery

The workflow uses only new PR comments. Keep GitHub's default restrictions on
`pull_request_target`. Opening a PR, marking it ready and pushing commits never request a
review. Unrelated comments may appear as skipped workflow runs. The collector checks
the requester's current repository role before analysis. A maintainer or admin can
request one pass with a new top-level `/review` comment. The initial authorization job selects
the current head. A push before analysis starts invalidates a queued request.
Each pass collects prior review receipts after the preceding pass finishes.
To target only a specific revision, use `/review <full-head-sha>` with its 40 lowercase
hex digits. Both forms bind the review to the collected base and head. A push during
analysis limits delivery to a comment on the reviewed commit. Approving fork CI
does not request a review.

Use a disposable branch and synthetic input. Check the Actions run, App identity, comment
on the intended SHA, evidence matrix and actual PR review state after each case.

| Case | Expected outcome |
| --- | --- |
| Open a ready PR to main or push another commit | No review requested |
| Maintainer or admin requests the current head directly or via an App acting as that user | One review for the base and head pair |
| Draft, bot requester, unrelated comment, stale event or replay | No paid review |
| External contributor, fork or PR opened by a GitHub App | Wait for a maintainer or admin to comment `/review`. Require human review |
| Abbreviated SHA or push before a pinned request starts | Skip before analysis |
| Update a product or architecture rule | Ask about each changed rule without maintainer confirmation. An otherwise eligible review can approve after confirmation. |
| Edit a default and its docs and tests together | A focused question with the old and new behavior |
| Maintainer or admin, including the author, explicitly confirms directly or through an authorized App acting as their user and requests another review | Link only a matching reply. A changed decision needs a new confirmation |
| Missing runtime result | Request the exact scenario. Recheck the observation for this revision after a fresh request |
| Push during analysis | Post feedback on the reviewed commit with locations in the body. Request a new pass for approval |
| Provider outage, incomplete review or missing permissions | Human review required. Inspect the failed step, correct the problem, then request a fresh review |

The analysis runner pins main when it starts. A workflow change or a rewrite
before startup still requires a new request. Once analysis starts, every merge
into main leaves the original comparison intact, including changes to the same
component. CI selection has no role in deciding whether to deliver a review.
The review identifies both commits. A new PR head can only receive an approval
from a review of that head.

The runner reads the PR through GitHub APIs and inspects Git objects read-only.
Contributor code must never run in this job. The collector checks repository
roles using the read-only workflow token. Verify collaborator
permission lookup and GraphQL thread access during setup. A run can skip before
delivery. Check the delivery step and GitHub receipt rather than relying on the job color.
The GitHub job group coalesces duplicate triggers. A push while queued
requires a new request. Delivery rechecks the requester and PR state. A closed,
retargeted or draft PR receives no review.

The workflow checks out the trusted base and fetches the proposed commit into
a separate ref. The fetch step uses the job's read-only token through a GitHub
credential helper for that command alone. It stores no credentials in Git configuration.
The next step verifies both SHAs before review. Codex reads Git directly
and uses separate files for the PR description, discussion, checks, previous
decisions and documentation paths. No source or diff is bundled into these files.
The reviewer must inspect the entire change, even above the approval threshold.
For the 1,000-line approval limit, count additions and deletions once per file.
Only prose under the top-level `docs/` directory can be excluded. When the total
exceeds the limit, delivery checks the paths, Git modes and raw blobs at the merge
base and head. Both sides of a rename or copy must qualify. A candidate must be a
regular non-executable `.md`, `.mdx`, `.rst` or `.txt` file. Count scripts, moved
code and pages with signs of executable content such as shebangs, imports, exports,
markup, expressions or active directives. This conservative check can count prose
containing code examples. Inspect all content for risks regardless of the count.

Collection saves GitHub's hunks separately for placement and completeness on
the original revision. Git compares paths, rename sources and line counts with
the pinned diff. A mismatch keeps the feedback and withholds approval.
Delivery uses the original locations even as main moves. Missing
patches prevent approval. If GitHub cannot return the full list of files, the reviewer reports findings in the summary and cannot approve.
Findings and decision questions share a limit of 40 inline comments per review.
The reviewer keeps additional findings and questions with their locations in
the review body or the linked Actions run summary. Placement alone does not affect
severity. If the rendered report exceeds 32,000 bytes, the reviewer links the
full report in the run summary and withholds approval. A complete review evaluates
earlier findings again and places current findings inline, including repeats.
The reviewer reads original questions, replies and prior reviews. It interprets
natural language. Delivery verifies the cited text, account and current role.
The **Behavior verified** table explains coverage. Report material gaps as
findings. Incomplete reviews preserve earlier
decisions and record new blockers. Oversized incomplete reports preserve
all finding text and locations in the run summary, including informational notes.
If a complete review exceeds the history budget, the report preserves informational
notes and their locations while the history keeps decisions, requirements and open
blockers. Oversized reports require human review.
Review the details before the run expires. If the details become unavailable, request another
full review and verify every outstanding blocker before resolving the hold.
A CI link needs a matching successful job on this head and an observation. The reviewer
does not download arbitrary logs or run reproductions. Follow [VERIFYING.md](../VERIFYING.md)
for independent execution.

The reviewer compares observations, including measurements and units, to the
expected outcome and reports missing or contradictory evidence as a warning
or error. The delivery step uses finding severity across inline and summary
comments. It does not parse prose for pass phrases or infer coverage from job names.

## Approval safeguards

Keep independent review, code-owner review, conversation resolution, stale review
dismissal and `Build & Test` enabled on main. Dismissing stale reviews protects
the interval after the last API read. Audit these settings separately with an
account that can read effective rules.

```sh
gh api repos/struct-dot-ai/logbox/rules/branches/main | python3 .github/reviewer/rollout.py
```

The audit is independent of review delivery. GitHub enforces the configured
merge rules. The reviewer comments on ineligible changes. If this App
already approved the same commit, a later adverse verdict requests changes so the
older approval cannot stand. A failed API
request stops delivery. A green workflow alone never counts as an approval. Confirm
the App's `APPROVED` receipt names the current head. Human review remains mandatory for
protected changes. No contributor code or model output selects the GitHub event.

To request a pass from a maintainer account, replace 10 with the PR number.

```sh
repo=struct-dot-ai/logbox
number=10
gh pr comment "$number" -R "$repo" --body "/review"
```
