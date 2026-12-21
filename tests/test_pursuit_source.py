"""AE-INTAKE-065. Source import yields untrusted plain text for local review."""

from dataclasses import FrozenInstanceError
from datetime import date
from email.message import EmailMessage

import pytest

from agents.leadgen.pursuit_source import Source, read_source


def _message():
    mail = EmailMessage()
    mail["From"] = "Taylor Example <taylor@example.org>"
    mail["Subject"] = "Meeting with Example Supplier"
    mail["Date"] = "Tue, 15 Dec 2026 23:45:00 -0700"
    return mail


def test_text_preserves_line_positions_and_ignores_directories():
    body = "\ufeffTaylor: Opening\r\n\r\n  Our update.\r"
    source = read_source(body.encode(), filename=r"C:\private\review.TXT")
    assert source == Source(
        "Taylor: Opening\n\n  Our update.\n", "transcript", "review.TXT"
    )
    with pytest.raises(FrozenInstanceError):
        source.text = "changed"


def test_mime_uses_plain_body_and_sender_local_day():
    mail = _message()
    mail.set_content(
        "We’re meeting Tuesday.\n> Earlier reply\nOn Monday, Sam wrote:\nOld content",
        cte="base64",
    )
    mail.add_alternative("<p>Alternative</p>", subtype="html")
    mail.add_attachment("Private attachment", filename="private.txt")
    mail.add_attachment(_message())
    source = read_source(mail.as_bytes(), filename="current.EML")
    assert source == Source(
        "We’re meeting Tuesday.",
        "email",
        "Taylor Example · Meeting with Example Supplier",
        date(2026, 12, 15),
    )


def test_email_without_date_does_not_invent_one():
    raw = b"From: seller@example.org\r\nSubject: =?utf-8?q?A=26B?=\r\n\r\nCurrent reply.\r\n---------- Forwarded message ----------\r\nOld email."
    assert read_source(raw, filename="reply.eml") == Source(
        "Current reply.", "email", "seller@example.org · A&B"
    )


def test_html_only_body_excludes_hidden_material_tracking_and_older_replies():
    mail = _message()
    mail.set_content(
        """
        <head><title>Hidden</title><style>Known</style></head>
        <p>We have a <b>registered partner</b> &amp; a delivery plan.</p>
        <div hidden><span>Old</span></div><div aria-hidden="true">Old</div>
        <div style="display: none !important">Old</div>
        <div style="visibility: hidden">Old</div>
        <div class="gmail_quote">Old</div>
        <div class="preheader">Old</div>
        <span style="font-size:0px">Old</span>
        <blockquote>Earlier reply</blockquote><script>Internal text</script>
        <img src="https://example.org/tracking" alt="Do not copy">
        <a href="https://example.org/link">See draft</a><br>Thanks.
        <div id="divRplyFwdMsg">Old:</div><p>Old</p>
    """,
        subtype="html",
    )
    source = read_source(mail.as_bytes(), filename="body.eml")
    assert (
        source.text
        == "We have a registered partner & a delivery plan.\nSee draft\nThanks."
    )


@pytest.mark.parametrize("disposition", ["inline", "attachment"])
def test_file_part_cannot_supply_email_body(disposition):
    mail = _message()
    mail.set_content("This is not the reply.")
    mail.add_header("Content-Disposition", disposition, filename="attached.txt")
    with pytest.raises(ValueError, match="Could not read"):
        read_source(mail.as_bytes(), filename="attachment.eml")


def test_caption_timestamp_and_speaker_survive_but_metadata_does_not():
    raw = b"""WEBVTT

NOTE Older context

STYLE
::cue { color: red }

cue#1
01:12.100 --> 01:18.999 align:start
<v Taylor>I am training Example Supplier
next week.</v><v.alt Sam>Thanks!</v>

00:02:03.000 --> 00:02:05.000
<b>Sam:</b> I know A &amp; B.
"""
    assert read_source(raw, filename="call.vtt").text == (
        "[00:01:12] Taylor: I am training Example Supplier next week.\n"
        "[00:01:12] Sam: Thanks!\n[00:02:03] Sam: I know A & B."
    )


def test_srt_preserves_wrapped_question():
    raw = b"1\r\n00:00:09,500 --> 00:00:10,800\r\nTaylor: Have we\r\nregistered a partner?\r\n"
    assert (
        read_source(raw, filename="call.srt").text
        == "[00:00:09] Taylor: Have we registered a partner?"
    )


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("private.txt", b"private\x00"),
        ("private.txt", "private\u202e".encode()),
        ("private.txt", b"private\xff"),
        ("private.txt", b"\t\n"),
        ("private.pdf", b"private"),
        ("private.eml", b"private"),
        (
            "private.eml",
            b"Subject: private\nContent-Type: text/plain; charset=garbage\n\nprivate",
        ),
        (
            "private.eml",
            b"From: private\nContent-Type: application/octet-stream\n\nprivate",
        ),
        (
            "private.eml",
            b"Subject: private\nContent-Type: text/html\n\n<blockquote>private</blockquote>",
        ),
        ("private.vtt", b"00:00:03.000 --> 00:00:06.000\nprivate"),
        ("private.srt", b"1\n00:03:00,000 --> 00:02:59,000\nprivate"),
        ("private.srt", b"1\n00:03:00,000 --> 00:03:99,000\nprivate"),
    ],
)
def test_unreadable_content_rejected_without_echoing_private_values(filename, data):
    with pytest.raises(ValueError) as exc:
        read_source(data, filename=filename)
    assert "private" not in str(exc.value)


def test_limits_are_distinct_and_large_body_is_not_silently_truncated():
    source = read_source(("é" * 100_000).encode(), filename="n" * 160 + ".txt")
    assert len(source.text) == 100_000
    assert len(source.label) == 150
    with pytest.raises(ValueError, match="100,000"):
        read_source(b"x" * 100_001, filename="long.txt")
    with pytest.raises(ValueError, match="500,000"):
        read_source(b"x" * 500_001, filename="long.txt")


def test_srt_distinct_speaker_lines_remain_separate():
    raw = b"1\n00:00:09,000 --> 00:00:10,500\nTaylor: When?\nSam: Tomorrow."
    assert read_source(raw, filename="call.srt").text.splitlines() == [
        "[00:00:09] Taylor: When?",
        "[00:00:09] Sam: Tomorrow.",
    ]


@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("private.eml", b"Subject: private\nDate: garbage\n\nprivate"),
        (
            "private.eml",
            b"Subject: private\nContent-Transfer-Encoding: unknown\n\nprivate",
        ),
        (
            "private.eml",
            b"Subject: private\nFrom: a@example.org\nFrom: b@example.org\n\nprivate",
        ),
        (
            "private.vtt",
            b"WEBVTT\n\n00:00:01.000 --> 00:00:09.000\n<script>private</script>",
        ),
    ],
)
def test_malformed_headers_and_active_caption_markup_rejected(filename, data):
    with pytest.raises(ValueError, match="Could not read"):
        read_source(data, filename=filename)
