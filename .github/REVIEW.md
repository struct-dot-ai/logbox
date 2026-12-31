# How reviews work

**A maintainer reviews each PR and decides when to merge.** Mark the PR ready and
request a maintainer through GitHub. Keep drafts for work in progress.

Struct Review can submit an approving review through its GitHub App when
`STRUCT_REVIEW_MODE` is set to `approve`. Check GitHub's merge requirements
separately. Every path in `logbox` is listed in [`CODEOWNERS`](CODEOWNERS), so
an approval from a listed human code owner is always required before merge.

## What reviewers check

Use the review policy and any documentation mappings from the base branch. Record both
the base and head SHAs. Read the three-dot diff, relevant existing docs and tests,
proposed docs, PR description, discussion and earlier findings. Follow the affected code
beyond the changed lines. Check correctness, regressions, privacy, compatibility,
concurrency, resource limits and failure handling.

Derive the behavior and architectural constraints independently. Compare the old and new
behavior even if code, tests and docs all change together.

| Change | Review response |
| --- | --- |
| Refactor preserving behavior | Check that the same guarantees still hold. |
| Fix restoring a documented guarantee | Check the regression case. No new decision is needed. |
| Added, changed or removed behavior, including a default | Describe the before and after. Seek confirmation of the product choice. |
| Significant change in architecture | Identify which component takes responsibility and which guarantees change. Seek confirmation. |
| Unclear intent or a material behavior with no documentation | Identify the gap and ask a focused question in an open thread. |

Versioned Markdown describes current behavior and constraints. Reuse accurate user guides
and update affected docs, examples and test references. Git and PR discussion
preserve the rationale. Contributors need no separate decision record or special PR fields.

## Confirm a decision

Check each changed rule on every review. Look for an explicit statement by a human
with **Maintain or Admin** access in the PR description or discussion. Use natural
language. One reply can explicitly confirm several choices. For example

> I confirm the collector flush interval defaults to 500ms.

This includes the PR author. Authorship alone grants no authority to confirm a choice.
If confirmation is missing, ask one focused question in an open thread. A plain-language reply is
enough. For example, if the reviewer asks whether a new flush-interval flag should also
change the default, a maintainer could reply

> Yes, keep the 500ms default and allow the override.

When the summary labels the decision P1, a short reply like “I confirm P1.” also works.

Check the commenter's identity and maintainer authority using trusted GitHub account and
repository permissions. Link the reply in the next review summary. A resolved thread,
authorship, an unrelated reply or an agent's assertion cannot confirm intent. If authority
or meaning is unclear, ask for independent human review. Keep the confirmation across
revisions unless the decision changes materially. Then ask again about the changed choice.
Confirming intent never counts as an independent review or a required code-owner approval.

## Read and respond to feedback

The reviewer reads the [verification evidence](VERIFYING.md) and test assertions.
Contributor code runs separately from the reviewer and its credentials. A passing suite
alone cannot show which scenario ran.

Start with a one to three sentence summary. Attach each actionable finding to the
changed line. Keep findings that cannot be attached in the summary. Put the
decision record, evidence and review scope in a collapsed **Verification** section
of the same review. GitHub shows the actual review state. For each affected requirement,
compare product docs, architecture docs, implementation, tests and runtime evidence.
Link the supporting material. Mark accurate unchanged docs and cases where a check does
not apply.

| Finding | How to respond |
| --- | --- |
| ERROR | Fix a demonstrated defect or unsafe disclosure before merge. |
| WARNING | Address a likely problem, inaccurate docs, unconfirmed choice or missing evidence. |
| INFO | Consider the suggestion. It does not block review. |

When evidence is missing, the reviewer should describe the scenario, inputs, environment
and observable pass condition. For example, a passing unit test on valid input leaves an
open question about malformed or concurrent input.

> **WARNING** Pipe a synthetic multi-line stream with invalid UTF-8 bytes through the
> built `logbox collect` binary and query the session with `logbox logs`. Show that the
> collector does not panic and subsequent valid lines are stored.

Reply in the same thread with the fix or new evidence and identify the revision.
If you disagree, explain the competing interpretation with a link or counterexample and
ask a maintainer to decide. Resolve the thread after addressing the concern.

Review is opt-in for every PR, including a maintainer's own branch. Opening a PR,
marking it ready or pushing commits does not request feedback. For each pass,
ask someone with Maintain or Admin access to post a new top-level PR comment containing only
`/review`. Initial authorization selects the head. To target a particular revision,
use `/review <full-head-sha>` with its 40-character commit ID. A push before
analysis starts requires a new request. Once analysis starts, a push to the PR
leaves the feedback on the reviewed commit and prevents approval of the new one.
The first runner tries to add 👀 after checking the requester. If GitHub denies
the reaction, look for a run link or the PR Review check. If a maintainer's
request becomes stale or the review is interrupted, check the linked run in
the status comment. Merges into main during analysis leave the review pinned
to its original comparison, even when the same files change.

A maintainer can also authorize an App to post the command as their GitHub user.
The requester must still have Maintain or Admin access at collection and delivery.
Bot accounts cannot request a review or confirm intent. A maintainer may authorize
an App to relay their explicit human confirmation as their GitHub user. The same
identity, role and decision checks apply regardless of the client used.

The next pass should revisit
open findings, link relevant replies, update the table and clear findings addressed by
new evidence. Attach remaining findings inline where the current diff allows.
In the collapsed verification table, use **Behavior verified** to describe each
observable change or guarantee the review checked.
Recheck the head before posting. A push makes the old verdict stale. Review the latest
revision before relying on the result.

## Before merging

Check for the App's feedback on the current commit. A skipped request can also produce a
green workflow run. The verdict, required
[Build & Test](workflows/ci.yml), human approvals, [code-owner review](CODEOWNERS) and
conversation resolution are separate. Obtain human code-owner approval before merging.
Check each requirement on the current PR before a maintainer merges it.

The [approval policy](PR_REVIEW_POLICY.md) describes the controls. The reviewer reports
missing evidence and unclear intent as warnings or errors. Delivery uses finding
severity, including summary findings, and checks decision confirmations.
Changes from trusted contributors with at most 1,000 counted additions and deletions
can qualify when `STRUCT_REVIEW_MODE` is `approve`. Only prose under the top-level
`docs/` directory is excluded. Both sides of a rename or copy must qualify. Count
scripts, executable documentation and moved code. Review the entire diff regardless of
size.
The bot may approve before CI finishes, while discussions remain open or when
a code owner must also approve. Evaluate each concern against the current revision.
External submissions, bot-opened PRs, warnings, errors, unclear intent, missing
proof and incomplete reviews prevent approval. After a push, verify that the approval
names the current commit.
