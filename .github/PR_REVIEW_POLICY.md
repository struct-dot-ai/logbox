# AI pull request review

This repository has an AI reviewer, the **PR Review** workflow
([`workflows/pr-review.yml`](./workflows/pr-review.yml)). It is the same reviewer
Struct uses in its private monorepo, cut down and locked down for a public
repository. It reads a pull request, posts findings as review comments, and
approves when it finds nothing that blocks. **It never replaces a human:** every
path here is in [`CODEOWNERS`](./CODEOWNERS), so a listed maintainer must approve
every PR before it can merge.

## How to start a review

Comment `/review` on the pull request. Anything after it is passed to the
reviewer as a note, for example `/review check the retry logic`.

Nothing starts on its own. Opening a PR, pushing to it or marking it ready
does not run the reviewer; ask again with `/review` after new commits.

| Who comments `/review` | Same-repository branch | Branch from a fork |
|---|---|---|
| Owner, member or collaborator, or anyone with write access | Runs | Runs from a **conversation** comment. An inline review comment or review body does nothing, because GitHub gives those events on fork PRs no secrets. |
| A bot (any GitHub App, Capy included) | Runs, if the comment starts with `/review` | Refused. A maintainer must comment `/review`. |
| Anyone else | Refused | Refused |

"Owner, member or collaborator" is GitHub's `author_association` on the comment.
GitHub reports an organization member whose membership is private as
`CONTRIBUTOR`, so the workflow also accepts anyone whose permission on this
repository is write, maintain or admin. A bot is accepted only on a
same-repository branch, because pushing such a branch needs write access to this
repository; a bot's name says nothing about who is using it. If your `/review`
does nothing, open the run's **authorize** job: its notice says why.

## What the reviewer does

1. The **authorize** job checks the rules above. It has no secrets.
2. The **pr-review** job reacts with 👀, opens a `PR Review` check on the PR's
   latest commit, saves the PR's description, comments, reviews, commits and
   checks to files, and checks out the **base** branch.
3. Codex (`gpt-6.1-sol` on Struct's Azure OpenAI) reviews the three-dot diff
   between the base and the PR. It runs read-only, with no network and no GitHub
   token.
4. A final step posts the result as the review App
   (`review-monkey[bot]`). Each finding starts with ℹ️ **INFO**, ⚠️ **WARNING**
   or ❌ **ERROR**.

## When the bot approves

The bot posts an **APPROVE** review, and adds the `ai-approved` label, only when
all of these hold:

- no finding is a WARNING or ERROR (INFO notes ride along on the approval);
- at most 1,000 lines changed (additions plus deletions; files inside any
  `docs/` folder do not count);
- the PR's latest commit is still the one it reviewed;
- the PR's branch is in this repository, and its author is an owner, member or
  collaborator, has write access, or is a bot that pushed that branch.

Otherwise it posts the same findings as a comment. A fork or an outside
contributor's PR therefore never gets a bot approval, because its content could
have been written to steer the reviewer.

**The bot's approval is never enough to merge.** The `main` ruleset requires a
code-owner review, `CODEOWNERS` assigns every path to human maintainers, and
GitHub never counts an App's approval as a code-owner review. The monorepo
lists only sensitive paths in `CODEOWNERS` so the bot's approval counts for the
rest; this repository keeps every path owned because everything in it ships to
customers. The ruleset also dismisses approvals when new commits are pushed, and
requires every review conversation to be resolved before merge, so resolve the
bot's INFO comments too.

## Live verification

A PR that changes behavior should show the change running for real, or in the
closest simulation possible, beyond unit tests and CI. Add a
`## Live verification` section to the PR description with the method,
environment, steps and results. The reviewer reports a WARNING when that is
missing or does not cover what the diff changed, and an ERROR when the evidence
shows credentials, tokens or real customer data. For changes to documentation,
tests, comments or formatting only, write
`Live verification: not needed — <reason>`.

For this repository, CI runs `cargo build`, `cargo test` and
`cargo clippy -- -D warnings` (the required `Build & Test` check) and checks line
coverage stays at or above 75%. Live verification usually means running the
built `logbox` binary against a real dev server's output, or calling the MCP
server from a coding agent, and showing the result.

## Safety in a public repository

- **Forks never get secrets.** The workflow runs only on comments. A
  conversation comment runs this repository's default-branch copy of the
  workflow. An inline review comment or review body runs the PR's own copy, but
  on a fork PR GitHub gives that run no secrets and a read-only token, and the
  authorize job refuses it. The secrets are reachable only from a run the
  authorize job accepted.
- **Nothing from the PR is executed.** The job checks out the base branch, reads
  the PR as git objects, and installs or builds nothing. Codex loads its
  instruction files and config from the base branch, never from the PR.
- **Minimal tokens.** The default workflow token is read-only. The App's
  installation tokens are minted per run for this repository only, with
  `contents: read`, so the job cannot push. The read token and the first write
  token are revoked before Codex starts; the token that posts the review is
  minted after Codex exits. The Azure OpenAI key stays in the Codex action's
  proxy, which the reviewer cannot read.
- **Prompt injection is the remaining exposure.** The diff, description and
  comments are text the model reads, and anyone can write them. Crafted text
  could make the reviewer miss a problem, write a misleading summary, or post an
  odd comment as the bot. It cannot reach secrets, the network or the
  repository. The bot never approves a fork or outside contributor's PR, a
  human code owner must approve every PR, and approvals are dismissed on push.
  The reviewer is told to report instructions aimed at it as an ERROR.

## Setup and failures

Organization secrets, shared with this repository:
`PR_REVIEW_GH_APP_CLIENT_ID`, `PR_REVIEW_GH_APP_PRIVATE_KEY` (the review App)
and `AZURE_OPENAI_KEY`. The App needs repository permissions Pull requests,
Issues and Checks: write; Contents and Metadata: read. Contents: write is not
needed here: it only makes an App's approval count toward the required review,
and here a human code owner's approval is required anyway. The organization
variable `PR_REVIEW_BOT` holds the App's login, for example
`struct-review-monkey[bot]`; without it the workflow assumes
`review-monkey[bot]`.

| Symptom | Cause | Fix |
|---|---|---|
| `/review` does nothing | Commenter not accepted, or the comment is not on a PR | Read the authorize job's notice |
| "PR review failed" comment | Missing secret, Codex error or timeout (30 minutes) | Read the run log, fix, comment `/review` |
| "The PR head moved" | A push landed while the review started | Comment `/review` again |
| "Not approving: reviewed … but HEAD is now …" | A push landed during the review | Comment `/review` again |
