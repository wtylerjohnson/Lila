# Seller evidence review | Draft for operator testing

## Use the feature

From **AE plays**, choose the account executive and pursuit and select
**Review an email or transcript**. Use one message or a relevant portion
of a conversation. Check the client, seller and pursuit at the top.

1. Paste text or choose one EML, UTF-8 TXT, VTT or SRT file. Provide the
   original date unless it is present in the email header.
2. Select **Find updates**. Read the cited passage, speaker, date and scope.
   Two statements in one sentence can support separate choices. Check
   organizations against the actual participants. For a meeting described
   only as “next week”, enter a confirmed calendar date or skip it.
3. Approve, reject or skip each suggestion. **Preview changes** shows
   the current and proposed action and ask, as well as other changed
   pursuits for the selected seller. Team labels identify facts shared
   with other sellers on the same decision. No judgement is saved yet.
4. **Edit choices** returns to the excerpts. **Save review** commits
   the confirmed choices together. A changed run, feedback revision,
   session or day invalidates a pending review. Reopen from AE plays.
5. Withdraw an incorrect approved fact from **Feedback history**.
   For a mistaken rejection or a corrected observation, use the manual
   feedback form. A skipped suggestion can be reviewed again on import.

This is local, rule-based extraction from a selected source. It does not
monitor inboxes or authorize outreach. It cannot guarantee full recall,
authenticate a speaker or determine whether the operator chose the right
pursuit. Registration is a seller observation and does not prove purchase
authority. Keep reviewed excerpts and their history in private storage.
An approved passage is saved in full even if it also supports a rejected
suggestion. No rejected passage is stored separately.

Manual v1 records remain readable. The first saved source review for a
scope writes a v2 record. To roll back, stop the new server and keep the
private v2 file intact. An older checkout needs the pre-upgrade v1 copy
in its own isolated review directory. Never overwrite active history.

## Verification record

December 21, 2026. Owner Codex. Work AE-INTAKE-065. Development checkout
of `wtylerjohnson/Lila`, branch `codex/ae-pursuit-memory`. Base
`62634143babf02fa94b32140f507d16e6abb479f`. Implementation
`8bb63704d11768d726e6a0058024ad5953abcb4c`. Tested source tree
`e779e1a154a18042bee358d0511ef36a69f28da7`.

Kickoff used LILA-WEEKEND-2026-09-11-v1, SHA-256
`71a4c7c11ee575596357e5e0fcfb66a75d2c855b4761040042732c8cad26bfc5`.
This extends the scoped review in AE-PURSUITS-064. The seven historical
repairs and frozen benchmark inputs remain separate. Acceptance included
source fidelity, explicit choice, replay safety, preview and save agreement,
duplicate suppression and unchanged assessment permissions.

| Check | Result |
| --- | --- |
| Seven final feature test files | 197 passed including the earlier 62 |
| Static checks | Ruff lint and formatting passed on 15 Python modules and tests. Git whitespace check passed. |
| Browser | Chromium with local Flask and a synthetic assessment, at 1320, 375 and 320 pixels. Confirmed the missing-date hold, preview, revision, mixed choices, save and an EML containing two facts. |
| Private historical replay | Five short excerpts. One yielded two updates, another yielded an undated meeting and three yielded no suggestion. Small illustrative check only. |
| Offline regression during development | 6,391 passed, 20 failed, 10 errors, 62 skipped, 26 subtests passed |
| Two findings absent from both earlier runs | Explicit no-bid statement fixed, cloning-dialog browser timeout. Both passed when rerun on final code. |

The full run collected 164 feature tests before the final changes. The
197-case run and the browser check were repeated on the final feature
code. The entire suite was not repeated after the last edits. The other
28 nonpassing cases also failed on the clean control. Ten errors depend
on absent SAM and Insignary fixtures. Seven failures involve dictionary
behavior, three involve missing marks, one needs saved evidence packs
for seal coverage and seven are workstation browser failures. No release
or fresh customer acceptance run took place.

In the repository test environment, run the focused tests with Bash.

```bash
python -m pytest -q tests/test_pursuit_{extract,inputs,intake,intake_ui,plays,review,source}.py
```

Synthetic fixture file hashes for this build follow. Private excerpts
and customer identifiers are excluded.

```
a1fc83031ed04d9a80766e82a7425bc62113ba693922bac3bea963b4fab91422  tests/test_pursuit_source.py
05051004d2b3d57b5d9425be45cf566b06bbd77f79ef2ab018238ec266a00eae  tests/test_pursuit_extract.py
ba13b1d03db1e2ab32599e9a7d55bb1c809c93df8f773b53136530cf6263fd8c  tests/test_pursuit_intake.py
79840d5fb2cfcc18d557f63616d2fb9c7e0c19043cbad420b4af2a3fde31880e  tests/test_pursuit_intake_ui.py
```

Next owner is the LILA operator with Codex in an isolated checkout on
the operating machine. Run against a private copy of previously reviewed
pursuits, compare actions with the later seller response and report
false recommendations and missed opportunities separately. Keep unknowns
out of win counts. Resolve regression environment gaps before release.
