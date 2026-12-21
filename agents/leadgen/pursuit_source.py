"""Local seller messages and captions for review. No URLs or files are opened."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from html import unescape
from html.parser import HTMLParser

MAX_BYTES = 500_000
MAX_CHARS = 100_000
_INVALID = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ufffd]")
_TYPES = {"eml", "txt", "vtt", "srt"}


@dataclass(frozen=True)
class Source:
    text: str
    medium: str
    label: str = ""
    observed_on: date | None = None


def _plain(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if _INVALID.search(text):
        raise ValueError("Use plain text without binary or control characters.")
    return text


class _VisibleBody(HTMLParser):
    """Read visible prose only. Never interpret links, images or scripts."""

    _omit = frozenset(
        [
            "head",
            "style",
            "script",
            "noscript",
            "template",
            "svg",
            "form",
            "iframe",
            "object",
            "blockquote",
            "title",
        ]
    )
    _void = frozenset(
        [
            "area",
            "base",
            "br",
            "col",
            "embed",
            "hr",
            "img",
            "input",
            "link",
            "meta",
            "param",
            "source",
            "track",
            "wbr",
        ]
    )
    _block = frozenset(
        [
            "p",
            "div",
            "br",
            "section",
            "article",
            "li",
            "tr",
            "td",
            "hr",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "pre",
        ]
    )
    _hidden = re.compile(
        r"display:none|visibility:hidden|mso-hide:all|(?:opacity|font-size|max-height):0(?:px|pt|em|%)?(?![.\d])"
    )

    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = []
        self.reply = False

    def handle_starttag(self, tag, attrs):
        if self.reply:
            return
        values = {k: (v or "").strip().lower() for k, v in attrs}
        markers = values.get("id", "") + " " + values.get("class", "")
        if "divrplyfwdmsg" in markers or "appendonsend" in markers:
            self.reply = True
            return
        if tag in self._block and not self.hidden:
            self.parts.append("\n")
        if tag in self._void:
            return
        if (
            self.hidden
            or tag in self._omit
            or "hidden" in values
            or values.get("aria-hidden") == "true"
            or self._hidden.search("".join(values.get("style", "").split()))
            or re.search(
                r"gmail_quote|gmail_signature|yahoo_quoted|protonmail_quote|hidden|preheader|tracking",
                markers,
            )
        ):
            self.hidden.append(tag)

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
        elif tag in self._block:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden and not self.reply:
            self.parts.append(data.replace("\n", " ").replace("\r", " "))

    def text(self):
        lines = (" ".join(line.split()) for line in "".join(self.parts).splitlines())
        return "\n".join(line for line in lines if line)


def _body(part: EmailMessage) -> EmailMessage | None:
    """Only the main body is eligible, never forwarded messages or named parts."""
    if (
        part.get_content_disposition() not in {None, "inline"}
        or part.get_filename() is not None
    ):
        return None
    mime = part.get_content_type()
    if mime in {"text/plain", "text/html"}:
        return part
    if part.get_content_maintype() != "multipart":
        return None
    if mime == "multipart/alternative":
        options = [
            body for sub in part.iter_parts() if (body := _body(sub)) is not None
        ]
        return next(
            (b for b in options if b.get_content_type() == "text/plain"),
            next(iter(options), None),
        )
    if mime in {"multipart/related", "multipart/mixed", "multipart/signed"}:
        start = part.get_param("start") if mime == "multipart/related" else None
        for child in part.iter_parts():
            if not start or child.get("Content-ID") == start:
                return _body(child)
    return None


def _email(data: bytes) -> Source:
    message = BytesParser(policy=policy.default.clone(raise_on_defect=True)).parsebytes(
        data
    )
    headers = ("Subject", "Date", "From")
    if not any(k in message for k in headers) or any(
        len(message.get_all(k, ())) > 1 for k in headers
    ):
        raise ValueError
    body = _body(message)
    if body is None:
        raise ValueError
    if body.get("Content-Transfer-Encoding", "7bit").strip().lower() not in {
        "7bit",
        "8bit",
        "base64",
        "quoted-printable",
    }:
        raise ValueError
    charset = body.get_content_charset("utf-8").lower()
    if not re.fullmatch(
        r"(?:utf-?8|(?:us-)?ascii|(?:windows-|cp)125[0-8]|iso-?8859-?\d{1,2}|latin-?1)",
        charset,
    ):
        raise ValueError
    text = _plain(body.get_payload(decode=True).decode(charset))
    if body.get_content_type() == "text/html":
        parser = _VisibleBody()
        parser.feed(text)
        parser.close()
        text = parser.text()
    # The review applies to one message. Embedded history has a different source.
    lines = []
    for line in text.splitlines():
        if re.match(
            r"^\s*(?:On .+ wrote:\s*$|-{2,}\s*(?:Original Message|Forwarded message)|Begin forwarded message:|From:\s|--\s*$)",
            line,
            re.IGNORECASE,
        ):
            break
        if not line.lstrip().startswith(">"):
            lines.append(line)
    sender = message.get("From")
    author = ""
    if sender and sender.addresses:
        address = sender.addresses[0]
        author = address.display_name or address.addr_spec
    subject = str(message.get("Subject", ""))
    label = " · ".join(filter(None, (author[:72], subject)))
    sent = message["Date"].datetime if message["Date"] else None
    if message.get("Date") is not None and sent is None:
        raise ValueError
    return Source("\n".join(lines), "email", label, sent.date() if sent else None)


_STAMP = r"(?:\d{2,3}:)?[0-5]\d:[0-5]\d[.,]\d{3}"
_CUE = re.compile(rf"({_STAMP})[ \t]+-->[ \t]+({_STAMP})(?:[ \t]+.*)?")
_VOICE = re.compile(r"<v(?:\.[^\s<>]+)?[ \t]+([^<>]{1,160})>", re.IGNORECASE)


_SPEAKER = re.compile(r"(?:[-–] |[^\W\d_][\w .'-]{0,55}:\s)")
_ACTIVE_TAG = re.compile(
    r"<(?:script|style|iframe|object|template|svg)\b", re.IGNORECASE
)


def _stamp(raw: str) -> str:
    stamp = raw.replace(",", ".")
    return ("00:" if stamp.count(":") == 1 else "") + stamp


def _captions(text: str, *, vtt: bool) -> str:
    blocks = re.split(r"\n[ \t]*\n", text.strip())
    if vtt:
        if not re.match(r"^WEBVTT(?:[ \t\n]|$)", blocks[0]):
            raise ValueError
        blocks = blocks[1:]
    output = []
    for block in blocks:
        lines = block.strip().splitlines()
        if not lines or (
            vtt and re.match(r"^(?:NOTE|STYLE|REGION)(?:[ \t]|$)", lines[0])
        ):
            continue
        if "-->" not in lines[0]:
            lines = lines[1:]  # cue identifier
        cue = _CUE.fullmatch(lines[0]) if len(lines) > 1 else None
        if not cue or any("-->" in line for line in lines[1:]):
            raise ValueError
        start, end = map(_stamp, cue.groups())
        if start.zfill(13) >= end.zfill(13):
            raise ValueError
        # Keep wrapped captions together but preserve distinct speakers.
        words = " ".join(
            ("\n" if _SPEAKER.match(line.strip()) else "") + line.strip()
            for line in lines[1:]
        )
        if _ACTIVE_TAG.search(words):
            raise ValueError
        words = _VOICE.sub(r"\n\1: ", words)
        for line in words.splitlines():
            utterance = " ".join(unescape(re.sub(r"<[^<>]*>", "", line)).split())
            if utterance:
                output.append(f"[{start[:-4]}] {utterance}")
    return "\n".join(output)


def read_source(data: bytes, *, filename: str) -> Source:
    """Parse bounded bytes as untrusted text. Metadata is for operator review."""
    if not isinstance(data, bytes) or not data or len(data) > MAX_BYTES:
        raise ValueError("Choose a nonempty file up to 500,000 bytes.")
    name = re.split(r"[/\\]", filename)[-1] if isinstance(filename, str) else ""
    suffix = name.rpartition(".")[2].lower()
    if "." not in name or suffix not in _TYPES:
        raise ValueError("Use an EML, TXT, VTT or SRT file.")
    try:
        if suffix == "eml":
            source = _email(data)
        else:
            text = _plain(data.decode("utf-8-sig"))
            if suffix != "txt":
                text = _captions(text, vtt=suffix == "vtt")
            source = Source(text, "transcript", name)
        text = _plain(source.text)
        label = " ".join(_plain(source.label).split())[:150]
    except Exception:  # noqa: BLE001 - avoid disclosing private parser inputs
        # Parser and codec exceptions may contain full, private source passages.
        raise ValueError(
            "Could not read this file. Export a standard email or UTF-8 transcript."
        ) from None
    if not text.strip():
        raise ValueError("No readable message or captions found.")
    if len(text) > MAX_CHARS:
        raise ValueError("Use an excerpt of up to 100,000 characters.")
    return Source(text, source.medium, label, source.observed_on)
