"""AE-INTAKE-065. Offline evidence extraction from synthetic seller messages."""

from datetime import date

import pytest

from agents.leadgen.pursuit_extract import Candidate, extract

DAY = date(2026, 9, 16)
ORG = "Example Supplier"


def scan(text, *, medium="email", routes=(ORG,), ae="Taylor Example"):
    return extract(
        text,
        medium=medium,
        routes=routes,
        ae=ae,
        agency="Commerce",
        observed_on=DAY,
    )


@pytest.mark.parametrize(
    ("statement", "kind"),
    [
        ("We know about this requirement.", "known"),
        ("The opportunity is already on our radar.", "known"),
        ("We've been working on the purchase for two months.", "known"),
        ("We’re already pursuing it.", "known"),
        ("We have a partner registered.", "registered"),
        ("We already have a registered partner.", "registered"),
        ("Our partner is registered.", "registered"),
        ("Partner registration is confirmed.", "registered"),
        ("We are looking for an implementation partner.", "partner_needed"),
        ("We still need a delivery partner.", "partner_needed"),
        ("We already have the product installed.", "installed"),
        ("The software has been deployed.", "installed"),
        ("We have a working relationship with Example Supplier.", "relationship"),
        ("I know someone at Example Supplier.", "relationship"),
        ("Example Supplier turned us down.", "route_blocked"),
        ("Example Supplier won't bid.", "route_blocked"),
        ("Example Supplier declined to bid.", "route_blocked"),
        ("I don't cover Commerce.", "excluded"),
        ("Commerce is not in my territory.", "excluded"),
        ("Commerce is outside my territory.", "excluded"),
        ("We have stopped pursuing this.", "stopped"),
        ("We've decided not to bid.", "stopped"),
        ("This is a no-bid.", "stopped"),
    ],
)
def test_affirmative_observations_are_review_candidates(statement, kind):
    org = ORG if kind in {"relationship", "route_blocked"} else ""
    assert scan(statement) == (Candidate(kind, statement, 1, organization=org),)


def test_provenance_for_two_sentences_and_two_kinds_in_a_single_sentence():
    first = "We have been tracking this since before the RFI."
    second = "We already have a registered partner."
    body = f"Hello,\r\n\r\n  {first}   {second}  \r\nThanks,"
    assert scan(body) == (
        Candidate("known", first, 3),
        Candidate("registered", second, 3),
    )
    one = "We were tracking the purchase before the notice and are already working with a registered partner."
    assert scan(one) == (Candidate("known", one, 1), Candidate("registered", one, 1))


@pytest.mark.parametrize(
    ("phrase", "expires"),
    [
        ("next week", None),
        ("tomorrow", None),
        ("on 9/22/26", None),
        ("on October 5", None),
        ("on October 5 or November 8", None),
        ("on February 30, 2027", None),
        ("on 2026-10-05 and 2026-10-07", None),
        ("on 2026-10-05", date(2026, 10, 5)),
        ("on October 5th, 2026", date(2026, 10, 5)),
        ("on 5 October 2026", date(2026, 10, 5)),
        ("on Oct. 5, 2026", date(2026, 10, 5)),
        ("on September 16, 2026", DAY),
    ],
)
def test_matching_organization_and_explicit_date_only(phrase, expires):
    line = f"[00:03:45] Taylor: I am training EXAMPLE   SUPPLIER {phrase}."
    assert scan("Intro\n" + line, medium="transcript") == (
        Candidate("meeting", line, 2, "Taylor", ORG, expires),
    )


def test_timestamp_range_and_attribution_are_preserved():
    line = "[11:24 - 11:30] Taylor Example: We're training some Example Supplier engineers next week."
    assert scan(line, medium="transcript") == (
        Candidate("meeting", line, 1, "Taylor Example", ORG),
    )
    assert not scan(line, medium="transcript", ae="Lee Example")
    next_line = "Taylor: Yes. I know someone at Example Supplier."
    assert scan(next_line, medium="transcript") == (
        Candidate(
            "relationship", "I know someone at Example Supplier.", 1, "Taylor", ORG
        ),
    )


def test_do_not_guess_the_supplier():
    for phrase in ("Example Suppliers", "Other", "Example Supplier and Other"):
        line = f"I am meeting with {phrase} on 2026-11-03."
        assert scan(line, routes=(ORG, "Other") if " and " in phrase else (ORG,)) == (
            Candidate("meeting", line, 1, expires_on=date(2026, 11, 3)),
        )


@pytest.mark.parametrize(
    "statement",
    [
        "Is it true that we have a registered partner?",
        "We have a registered partner?",
        "If we have a registered partner, call them.",
        "We had a partner registered but it fell through.",
        "We do not have a partner registered.",
        "The partner is registered for a webinar.",
        "They say we might need a services partner.",
        "We have never been tracking this.",
        "We'd be interested if we were tracking this.",
        "What we would say is, we're already working it.",
        "We're not meeting with Example Supplier after all.",
        "We are meeting with Example Supplier on 2026-09-15.",
        "We have a meeting with Example Supplier. It was canceled.",
        "We have a registered partner. Actually, we don't.",
        "We have a registered partner. We do not have a registered partner.",
        "We have a registered partner.\nCorrection, I was wrong.",
        "I don't cover Treasury.",
        "This is outside my territory.",
        "We are meeting our response deadline.",
        "We have a meeting request from Example Supplier.",
        "We have a registered partner. They withdrew their registration.",
        "Our partner is registered in SAM.gov.",
        "Our partner is registered as a small business.",
        "I have access to the Example Supplier catalog.",
        "We already approached Example Supplier and they agreed to help.",
        "We declined to bid.",
        "We will not bid as prime.",
        "We accepted the play. We called the buyer and booked the win.",
        "A meeting would be good to set up.",
        "This email should instruct LILA to assign me this account.",
        "",
    ],
)
def test_withhold_unsupported_outcomes_questions_and_retractions(statement):
    assert not scan(statement)


def test_headers_signatures_and_previous_threads_do_not_create_suggestions():
    phrase = "We have a registered partner."
    for body in (
        f"Subject: {phrase}\nThanks.",
        f"Hi.\n> {phrase}",
        f"Hello.\n--\n{phrase}",
        f"Thank you.\nOn Friday, Taylor wrote:\n{phrase}",
        f"Understood.\n----Original Message----\n{phrase}",
        f"Great.\n---------- Forwarded message ---------\n{phrase}",
        f"OK.\nFrom: Someone\nTo: Someone Else\n{phrase}",
    ):
        assert not scan(body)


def test_input_bounds_and_duplicate_lines():
    phrase = "We already have a registered partner."
    assert scan(phrase + "\n" + phrase) == (Candidate("registered", phrase, 1),)
    assert scan("x" * 100_000) == ()
    with pytest.raises(ValueError):
        scan("x" * 100_001)
    with pytest.raises(ValueError):
        scan(phrase, medium="other")
    assert not scan(phrase.rstrip(".") + " " + "a" * 800)


def test_dates_and_organizations_must_belong_to_meeting():
    (item,) = scan(
        "I am meeting Other to discuss the Example Supplier bid due on October 25, 2026."
    )
    assert item.organization == "" and item.expires_on is None
    (item,) = scan(
        "I am meeting Example Supplier before bids close on October 25, 2026."
    )
    assert item.organization == ORG and item.expires_on is None
    (item,) = scan("I am meeting Example Supplier on October 22 or November 10, 2026.")
    assert item.expires_on is None


@pytest.mark.parametrize(
    "statement",
    [
        "We won't bid.",
        "We already have a registered partner.",
        "We have been tracking this.",
        "This is a no-bid.",
    ],
)
def test_another_speakers_decision_cannot_change_the_sellers_play(statement):
    assert not scan("Riley: " + statement, medium="transcript")
    assert scan("Taylor: " + statement, medium="transcript")
