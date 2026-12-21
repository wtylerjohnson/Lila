# AE plays | Draft for operator testing

An operator can review one buying decision for a named seller, record
a correction with its source and date, and see the next action change.
The same decision keeps that correction when the assessment is rebuilt.
This change leaves the full assessment, Market Map, contact permissions,
client reports and release checks in place.

## Try the change

In an isolated development checkout with LILA's normal local dependencies,
start the Control Room with `python3 run_ui.py`. Choose the current client
workstation with a current Assess ledger. Open **AE plays** in the header.
A clean checkout alone has no private assessments.

1. Enter the seller's full name. This previews their plays. Choose **Assigned
   owner** to record ownership. Use consistent names for sellers and organizations.
2. On a test pursuit, record an upcoming meeting with an organization in
   **Requirement and evidence**, its date, source and context. Confirm the play
   uses that meeting when it is inside the decision window. Preview another AE
   and confirm the meeting does not transfer.
3. Record **Partner already registered**. The team now sees a question about
   uncovered work. A replacement supplier in the same assessment family must
   not override that correction.
4. Use **Feedback history** to withdraw the registration in the test record.
   Check that the previous play returns. **Copy draft** copies the agency,
   title, action and question. It excludes the private note and source.
5. Record actual outcomes separately. An accepted suggestion, an action taken
   and a decision-maker conversation are three different observations.

The first version accepts human-reviewed input only. It joins existing Assess
and Press relationships in memory. It does not import inboxes, create a new
graph service, infer bid participation, send outreach or modify saved reports.
The local view assumes one trusted operator. AE names select context and do
not authenticate users. It is unsuitable for public hosting. The original
client and scope must remain identifiable. A new decision identity does not
inherit a prior decision's registration.

To roll back, stop the development server and return to the prior checkout.
Keep the local review history private. No migration or cleanup is required.

## Verification record

December 21, 2026. Owner Codex. Work ID AE-PURSUITS-064. Isolated Linux
checkout of `wtylerjohnson/Lila` on `codex/ae-pursuit-memory`. Base
`560dc5354da15d860d6e23349e7a31395e8e1df5`. Implementation
`c8ccb7264dbd34687098455bcee8ae4374f3f76e`. The formatted tree before this
receipt is `49e3965065723fa560189e6fa09eb321c3f9d73e`. All four files
reformatted after the implementation commit have identical Python syntax trees.

The kickoff recorded plan LILA-WEEKEND-2026-09-11-v1, SHA-256
`71a4c7c11ee575596357e5e0fcfb66a75d2c855b4761040042732c8cad26bfc5`.
This is separate product work after the documented repair sequence.
No frozen benchmark inputs changed. Acceptance covered durable identity,
dated access, suppression of duplicate routes, insufficient contacts,
distinct outcomes, scope isolation, withdrawals and unchanged release behavior.

| Check | Result |
| --- | --- |
| Final feature suite | 62 passed, including real saved all-agency and DHS test assessments |
| Control Room | Server started on loopback. Current assessment exposed the link. Missing assessment withheld it. |
| Browser | Saved a dated meeting through Flask, observed the new play and withdrew it. Checked widths 1300, 375 and 320 pixels. |
| Static checks | Ruff lint and format passed on all seven new Python files. Git whitespace check passed. |
| Base offline suite | 6,226 passed, 21 failed, 10 errors, 62 skipped |
| Development offline suite | 6,287 passed, 19 failed, 10 errors, 62 skipped |

Both full runs also passed 26 subtests. They used Python 3.12, the repository
offline guard and headless Chromium. The full comparison used the initial
59 feature tests. The final focused run includes three additional regression
cases, a browser form correction and more specific route questions. The full
suite was not rerun after those changes. No live customer run, external
provider, approval or release was exercised.

The 10 errors in both runs came from the missing SAM sample (two collection
errors) and unavailable Insignary render (eight fixture errors). Eleven
failures in both runs concerned the dictionary-dependent name guard (seven),
client marks (three) and seal coverage without saved packs (one). The other
eight development failures were Chromium workstation tests. Seven also
failed on the base. The additional held-workstation timeout passed in
isolation. Browser variability still prevents a clean release result.

Run the focused checks from the repository root in the test environment.

```sh
python -m pytest tests/test_pursuit_inputs.py tests/test_pursuit_plays.py tests/test_pursuit_review.py -q
ruff check agents/leadgen/pursuit_*.py tests/test_pursuit_inputs.py tests/test_pursuit_plays.py tests/test_pursuit_review.py ui/pursuits.py
ruff format --check agents/leadgen/pursuit_*.py tests/test_pursuit_inputs.py tests/test_pursuit_plays.py tests/test_pursuit_review.py ui/pursuits.py
```

## Next Codex task for the operating checkout

Work on a separate local branch based on this draft. Use existing private
assessment records to evaluate whether a seller would act on the play.
For each dated review, reconstruct what was known before the conversation,
produce the initial play, add only the verified seller correction and rebuild.
Compare the proposed person, introduction path, single ask and stop condition
with the later seller response. Separate decisions that were already known,
newly actionable, blocked or unresolved. Do not count unanswered cases as wins.
Keep names, notes and records local. Turn reproducible failures into synthetic
regression tests. Preserve every existing release gate. Report the paired
results and remaining failures before proposing a merge.
