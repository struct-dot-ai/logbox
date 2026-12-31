# Automated pull request approvals

A standard change may receive an approval from Struct Review when
`STRUCT_REVIEW_MODE` is set to `approve`. A human decides whether to merge and
performs releases. **Every path in this repository is listed in
[`CODEOWNERS`](CODEOWNERS)**, so a listed human code owner must approve every PR
before it can merge regardless of the bot's verdict.

## Classification

The trusted workflow on `main` uses the current pull request files and repository
roles. The author cannot mark a change as standard. All of these conditions must
hold for automated approval eligibility:

- The contributor has Write, Maintain, or Admin access and proposes a branch in
  this repository. Only a human with **Maintain or Admin** access can request a
  review with `/review`. Bot-opened PRs and fork PRs receive comments but never
  an automated approval.
- Allow at most 1,000 additions plus deletions. Exclude only verified prose under
  the repository's top-level `docs/` directory in Markdown, MDX, reStructuredText,
  or plain text. For renames and copies, both paths and both versions must qualify.
  Count scripts, executable documentation, and code moved into or out of `docs/`.
  Review the entire diff. A missing patch prevents approval.
- For each changed product or architecture rule, check current maintainer
  confirmation in the description or discussion. An author with Maintain or Admin
  access may confirm intent. Require explicit human confirmation. An authorized
  App may relay it as that maintainer's GitHub user. Ask once per missing choice,
  inline where possible.
- [Review](REVIEW.md) and [verification](VERIFYING.md) must establish clear intent,
  adequate evidence, and no warnings or errors. Assess open discussions on their
  merits. Informational notes are allowed. A filename or ownership rule alone never
  withholds a bot approval; GitHub enforces human code-owner approval separately.
  Trusted code selects the review event.

## Enforcement and evidence

The [workflow](workflows/struct-review.yml) checks the requester's identity and
permissions and pins the base and head at collection. A merge into `main` during
analysis leaves the comparison unchanged. Before posting, the reviewer rechecks
authority, cited evidence, the target branch, and the current PR head. A push
during analysis limits the result to feedback on the original commit.
[Eligibility](reviewer/verdict.py) and [delivery](reviewer/run.py) are separate
from the model. For a complete eligible review, delivery checks current WARNING
and ERROR findings, including those outside the diff. The reviewer interprets
natural language in the full discussion, including earlier bot questions. Delivery
verifies the source and current maintainer authority for each cited confirmation.
Missing or unverifiable confirmation produces a warning. The reviewer must report
every material evidence gap or unclear choice as a finding. The collapsed
verification table explains the evidence. Its cells, earlier findings, and open
thread status do not independently select the verdict. Each complete pass
reassesses the diff.

[Audit main protections](reviewer/rollout.py) separately. GitHub enforces
configured CI (`Build & Test`), conversation resolution, stale review dismissal,
squash merge queue, and code-owner requirements at merge. A later adverse review
supersedes an earlier approval of the same commit by requesting changes. Missing
permissions, incomplete review, or an outage cannot grant approval.

Search for `label:ai-approved` to find previously approved PRs. A successful
`PR Review` check or a thumbs-up reaction indicates delivery. Only a verified
`APPROVED` review receipt establishes approval. For each change use the PR's
review history to verify the App account, approved commit, review verdict,
verification table, and human code-owner approval. Check the current head and
required checks before merging. A workflow success or an older approval alone is
insufficient. The Actions run and the merge commit provide the execution and
integration records. Cited Actions tests must match a successful relevant job on
the reviewed head. Local results can also establish coverage. A pending check or
missing protection alone cannot produce a request for changes.

Follow the [operator guide](reviewer/README.md) to configure `STRUCT_REVIEW_MODE`
(`feedback` by default, `approve` to enable approvals, `off` to disable) or
request another review.

## Quarterly review

At least quarterly, maintainers review the line threshold, protected paths, and
effective rules, count human and automated approvals, and examine exceptions,
reverts, and incidents associated with automated review. Sample merged PRs against
their reviewed revisions and supporting evidence. Record the period, reviewers,
results, and follow-up owners in the organization's compliance records.
