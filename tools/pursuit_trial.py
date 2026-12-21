"""Run the isolated, synthetic AE meeting trial with python -m tools.pursuit_trial."""

from datetime import date, timedelta

from agents.assess.contracts import AssessScope
from agents.leadgen.pursuit_inputs import Contact, Decision
from agents.leadgen.pursuit_memory import Memory, Observation, digest

CLIENT = "Harbor Systems"
AE = "Jordan Lee"
ORGANIZATION = "Summit Integration"
SCOPE = digest(AssessScope().model_dump(mode="json"))
RUN_ID = "synthetic-meeting-trial"


def scenario(today: date) -> tuple[tuple[Decision, ...], Memory]:
    """Build a fresh, fictional book. The example.org references are placeholders."""

    def decision(
        slug, title, agency, days, requirement, contact, ask, *, prime=ORGANIZATION
    ):
        return Decision(
            id=digest([RUN_ID, CLIENT, SCOPE, agency, slug]),
            title=title,
            agency=agency,
            subject_id=slug,
            status="Buying decision",
            requirement=requirement,
            ask=ask,
            routes=(prime,),
            contacts=(
                Contact(
                    contact, prime, ask, f"https://example.org/trial/{slug}/contact"
                ),
            ),
            evidence=(f"https://example.org/trial/{slug}/requirement",),
            deadline=today + timedelta(days=days),
        )

    dispatch = decision(
        "dispatch",
        "Port dispatch console replacement",
        "Bay Port Authority",
        4,
        "The port needs six dispatch consoles that retain the existing radio gateway.",
        "Mira Chen",
        "Who can confirm the radio gateway interface before we price the six consoles?",
    )
    failover = decision(
        "failover",
        "Two-site failover test",
        "Valley Emergency Services",
        8,
        "The backup site must take over dispatch within 30 seconds during a live test.",
        "Eli Ward",
        "Who can schedule a live test of the 30-second failover between the two sites?",
    )
    expansion = decision(
        "expansion",
        "Training lab expansion",
        "Ridge Transit Bureau",
        12,
        "The lab plans to add four seats to its installed Harbor console system.",
        "Nora Bell",
        "Can the installed controller support four more training seats without an upgrade?",
    )
    coverage = decision(
        "coverage",
        "Field installation coverage",
        "Lake District Operations",
        17,
        "Two field offices need crews for simultaneous installations over one weekend.",
        "Sam Rivera",
        "Can Summit reserve two installation crews for the same weekend?",
    )
    protected = decision(
        "recording",
        "Call recorder refresh",
        "Pine Regional Dispatch",
        5,
        "The control room needs a recorder that retains calls for 90 days.",
        "Alex Reed",
        "Which recorder meets the 90-day retention requirement?",
    )
    competing = decision(
        "headsets",
        "Dispatch headset replacement",
        "East Valley Transit",
        7,
        "The depot needs 20 headsets compatible with its existing consoles.",
        "Taylor Ross",
        "Which console model must the 20 headsets support?",
    )
    closing = decision(
        "power",
        "Backup power installation",
        "Grove County Services",
        0,
        "The dispatch room needs two hours of backup power.",
        "Casey Kim",
        "What load must the batteries sustain for two hours?",
    )
    unrelated = decision(
        "paging",
        "Depot paging upgrade",
        "West Basin Rail",
        10,
        "Three depots need new paging amplifiers.",
        "Jamie Hill",
        "Which depot will pilot the new amplifier?",
        prime="Prairie Audio",
    )
    rows = (
        dispatch,
        failover,
        expansion,
        coverage,
        protected,
        competing,
        closing,
        unrelated,
    )
    book = Memory(client=CLIENT, scope=SCOPE)

    def record(row, kind, source, note, *, ae=AE, **fields):
        return book.record(
            Observation(
                kind=kind,
                observed_on=today - timedelta(days=1),
                source=source,
                note=note,
                **fields,
            ),
            ae=ae,
            agency=row.agency,
            decision_id=row.id,
            run_id=RUN_ID,
            today=today,
        )

    book = record(
        dispatch,
        "meeting",
        "Trial calendar",
        "Summit confirmed a joint project review.",
        organization=ORGANIZATION,
        expires_on=today,
    )
    book = record(
        protected,
        "registered",
        "Trial partner register",
        "Cedar Communications holds the registration for the recorder refresh.",
    )
    book = record(
        competing,
        "assign",
        "Trial territory review",
        "Morgan Ellis owns the headset replacement.",
        ae="Morgan Ellis",
    )
    for row in (dispatch, failover):
        book = record(
            row, "assign", "Trial territory review", f"{AE} owns this decision."
        )
    # A route suggestion is visible in the brief but cannot establish access.
    book = record(
        unrelated,
        "route",
        "Trial pipeline review",
        "Jordan proposed Summit for paging. Only Prairie Audio appears in the assessment.",
        organization=ORGANIZATION,
    )
    return rows, book


def main() -> None:
    from ui.pursuit_trial import create_app

    create_app().run(
        host="127.0.0.1", port=8322, debug=False, use_reloader=False, load_dotenv=False
    )


if __name__ == "__main__":
    main()
