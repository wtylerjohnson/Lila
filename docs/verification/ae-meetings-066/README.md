# AE meeting briefs and follow-ups | Draft for operator testing

## Try the local rehearsal

Use the LILA development environment with the repository on the feature
branch. Run the following command from its root.

```bash
python -m tools.pursuit_trial
```

Open [the local trial](http://127.0.0.1:8322/) while the process is running.
This is a loopback-only Flask development server. It uses the real forms
with eight fictional decisions, a fixed UTC day and a disposable store.
The example sources are placeholders. Use sample notes only.

1. Jordan Lee is meeting Summit Integration. Review the three priority
   questions, the fourth available question and the four reasons for
   holding other pursuits. Expand the first requirement and its sources.
2. Choose **Record answer** on the dispatch consoles. Select the
   decision-maker conversation. Enter a sample response and a concrete
   commitment to obtain the gateway specification. Use tomorrow as the
   due date and save. The other questions remain available.
3. Open **View updated play**. Check the follow-up and select
   **Mark complete**. The play now requests an outcome. The action
   contributes no additional buying advancement.
4. Use **Feedback history** to withdraw the completion, then the answer.
   Return to the brief. The question is open again.
5. Record confirmed partner registration. Switch to a second AE. The
   protection applies to that pursuit across sellers. The first seller's
   private answer and meeting access do not follow the switch.
6. Stop the server with Ctrl+C. Restart to get a new synthetic book.

## Use with a private copy of a current workstation

Open **AE plays** and select the account executive. Enter an upcoming
meeting manually or approve a dated meeting in **Review an email or
transcript**. Open the organization and date in **Meeting briefs**.
Confirm that the organization's assessed role, owner, buyer requirement
and timing support the question. Keep the discussion to one ask per
pursuit. On or after the session, record one answer at a time. Every
commitment needs both a task and date. The operator enters these facts.

A proposed organization alone can no longer produce a meeting
introduction. A pre-existing play regression now checks both the hold
on a proposed replacement and the introduction after the assessment
establishes the link. Seller notes cannot override a Watch or Hold.
The assessment and release approvals remain unchanged.

Read the [meeting conventions](../../CONVENTIONS.md#ae-meeting-briefs-and-follow-ups-ae-meetings-066)
for eligibility, ranking, ownership changes, task holds and storage.
Same-day sessions for the same AE and organization within one scope are
grouped. Past agendas are reconstructed for up to 30 days. They are not
a frozen record of what was actually asked. Saved answers retain their
specific question. Selection of an AE is a local operator control. This
feature does not provide user authentication, a shared cloud workspace,
calendar or CRM sync, or permission to send messages.

## Verification record

December 21, 2026. AE-MEETINGS-066. Owner Codex. Development checkout of
`wtylerjohnson/Lila` on `codex/ae-pursuit-memory`. Base
`0f7268a3ca24638c9f5ab7cac9c13add0ad89274`. Implementation
`1e58470b8df2916a78feb70f977414b50f19fad5`. Tested source tree
`d22cf1103d74f9101ccbf42df9d844403ae2d40d`.

Kickoff used LILA-WEEKEND-2026-09-11-v1, SHA-256
`71a4c7c11ee575596357e5e0fcfb66a75d2c855b4761040042732c8cad26bfc5`.
This extends AE-PURSUITS-064 and AE-INTAKE-065. The seven historical
repairs and frozen benchmark files remain separate.

| Check | Result |
| --- | --- |
| Twelve AE test files | 281 passed, including 84 new cases |
| Static checks | Ruff lint and format passed on 25 Python files. Git whitespace check passed. |
| Native browser flow | Chromium on the local application with a synthetic current assessment. Reviewed a transcript, supplied a missing date, revised and saved choices, opened the brief, answered a question and completed the commitment. The assessment was unchanged. |
| Trial and private replay | Local CLI returned HTTP 200. Verified the question clipboard, print layout, corrected answers, stale forms, team registration and reset. Checked widths of 1320, 375 and 320 pixels. |
| Additional synthetic exercise | 200 pursuits and 201 initial events. Both views agreed on 40 eligible and 160 held. Saved 40 answers. Completed 20 tasks. The remaining 20 were held after expiry. |
| Private historical example | One reconstructed agenda, two manually entered holds, five illustrative outcomes and three completion paths. Private inputs are excluded. No customer outcome was measured. |
| Final offline regression | 6,515 passed, 13 failed, 10 errors, 62 skipped, 26 subtests passed |

The final full run included all 281 passing AE cases. On the clean main
control at `560dc5354da15d860d6e23349e7a31395e8e1df5`, 22 of the 23
nonpassing cases also failed or errored. Ten errors require absent SAM or
Insignary fixtures. Seven failures involve dictionary behavior, three
involve missing client marks and one needs saved packs for seal coverage.
Two workstation tests timed out waiting for the early workstation view.
The 320-pixel case had passed on the clean control. All 52 workstation
tests passed on a separate rerun using the same final source and font
configuration. The reason for the intermittent timeouts remains open.

The initial development run overlapped a form signature change and had
two trial handler errors. The complete run above used the finished code
and includes both passing tests. An additional private replay checked
the two earlier sets of ten transitions with card source locators
supplied for the stricter evidence check. These replays exercise inputs
selected by an operator. They do not establish predictive accuracy.

### Reproduce the checks

Use Bash in an offline LILA test environment with Chromium and the
repository's Git history available. The Linux verification used an
installed headless shell and a process-local Fontconfig file allowing
Liberation, DejaVu and the installed artifact fonts. The default font
configuration had previously crashed the headless browser. No global
font settings were changed.

```bash
export LILA_SUITE_STRICT=1 LILA_SUITE_OFFLINE=1
export PYTHONPATH="$PWD/docs/verification/step7-followups-053/offline_guard:$PWD"
python -m pytest tests/test_pursuit_{debrief,extract,inputs,intake,intake_ui,meeting_ui,meetings,plays,review,source,trial,trial_web}.py -q --tb=short -p no:cacheprovider
python -m pytest tests/ -q --tb=short --continue-on-collection-errors -p no:cacheprovider
python -m pytest tests/test_workstations_ui.py -q --tb=short -p no:cacheprovider
```

Synthetic fixture hashes follow.

```
5d93f6f0f945e8d49b998d4f21c9647517b94577b1cac9accb9eee2d1aefeb45  tests/test_pursuit_debrief.py
42bcbade09da17742be24f52652b7cd0f92756b422213da3a4aa67d269bf0892  tests/test_pursuit_meeting_ui.py
0f00f17ae8d2ae4b42fd6712a3c2373c6821ce040b576bea3b3263febe68b7d3  tests/test_pursuit_meetings.py
b0ec3ec4be523248b7f61693e3752a2022d4051a34aba3ff7843c20e56de086b  tests/test_pursuit_plays.py
f7a600f720831a6bc045a90bea0e92b8fdae9d288de39ecbc7b45503fec99657  tests/test_pursuit_trial.py
a8e759a2ef0aa7ab7647c5e724c3213682a24fbbdd1538b294113e24632b9ca8  tests/test_pursuit_trial_web.py
ee175ca60c21465825a4d772bfeac82645f4063893547d921a8b63ce2adc5830  tools/pursuit_trial.py
```

## Rollback and release limits

Stop the development server. Keep the full private v3 history and its
backups intact. Use a separate checkout and a pre-upgrade copy of the
review directory to test an older revision. A v1 or v2 reader cannot
read the upgraded file. Never overwrite the working review directory.

The operating checkout, main branch, credentials and outbound systems
were untouched. No fresh commercial release or customer acceptance
test took place. Before rollout, verify the missing regression inputs
and compare the questions with dated customer responses in a private
copy. Track incorrect introductions, missed routes and genuine buying
advancements separately. Leave unknown results unscored.
