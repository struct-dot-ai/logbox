# Example feedback

Synthetic input and output. The accounts, paths, links, measurements and commits are illustrative.

Shutdown now accepts a timeout override.

- ⚠️ **WARNING** Verify the installed SDK with a delayed receiver.

----

Resolve the WARNING or ERROR findings. A maintainer must confirm P1.

<details><summary>Verification</summary>

Reviewed `bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb` against `aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa`.

| Decision | Before | After | Confirmation |
| --- | --- | --- | --- |
| P1 · Timeout | Fixed at five seconds | Configurable timeout, default 5 seconds | Pending |

| Behavior verified | Product docs | Architecture docs | Code | Tests | Live evidence |
| --- | --- | --- | --- | --- | --- |
| Bound shutdown by the default deadline (P1) · changed | Updated · The shutdown guide documents the override and default. | N/A · No change to deadline ownership. | Covered · src/task.py uses the supplied timeout when set. | Pass · test\_shutdown\_deadline asserts the elapsed time. | ⚠️ Missing · Install this SDK and delay the receiver for ten seconds. Check that shutdown without an override returns within five seconds. |

</details>

Inline question on the changed line

⚠️ **WARNING** **P1** · Should Timeout change from “Fixed at five seconds” to “Configurable timeout, default 5 seconds”? A maintainer, including the PR author, can reply “I confirm P1.”

Shutdown now accepts a timeout override.

----

Automated approvals are disabled for this review.

<details><summary>Verification</summary>

Reviewed `bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb` against `aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa`.

| Decision | Before | After | Confirmation |
| --- | --- | --- | --- |
| P1 · Timeout | Fixed at five seconds | Configurable timeout, default 5 seconds | [Confirmed by owner](https://example.org/pull/3#discussion_r31) |

| Behavior verified | Product docs | Architecture docs | Code | Tests | Live evidence |
| --- | --- | --- | --- | --- | --- |
| Bound shutdown by the default deadline (P1) · changed | Updated · The shutdown guide documents the override and default. | N/A · No change to deadline ownership. | Covered · src/task.py uses the supplied timeout when set. | Pass · test\_shutdown\_deadline asserts the elapsed time. | Pass · Source: description &#124; Head: bbbbbbbbbbbb &#124; Scenario: Installed SDK shutdown with a delayed receiver &#124; Expected: shutdown within five seconds &#124; Observed: Shutdown took 4.99 seconds and the receiver recorded one flush. |

### Re-review
- Bound shutdown by the default deadline (P1) · live evidence reassessed.

</details>
