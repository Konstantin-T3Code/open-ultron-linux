"""Mail-Tools: liest Thunderbirds lokale Postfächer (mbox und Maildir) und öffnet Entwürfe in Thunderbird.

Thunderbird übernimmt OAuth und die Konten. Ultron liest nur die lokalen Dateien und sendet nie selbst:
`mail_draft` öffnet ein Compose-Fenster, der Mensch klickt auf Senden.
"""

from __future__ import annotations

import configparser
import mailbox
import os
import re
import subprocess
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path

from ultron.tools_common import WEEKDAYS_DE, local_now, local_tz

NOT_SET_UP = "Thunderbird ist noch nicht eingerichtet."
THUNDERBIRD = "thunderbird"

CHUNK_BYTES = 5 * 1024 * 1024  # Rückwärts-Lesen: Größe eines Blocks am Dateiende
SMALL_MBOX_BYTES = 5 * 1024 * 1024  # bis hier liest `mailbox` die Datei komplett
CHECK_SCAN_BYTES = 32 * 1024 * 1024  # wie weit zurück mail_check ungelesene Mails zählt
SEARCH_SCAN_BYTES = 64 * 1024 * 1024  # wie weit zurück Suche und Lesen gehen
BODY_SPOKEN_MAX = 600
QUERY_MAX = 100
SUBJECT_MAX = 200
DRAFT_BODY_MAX = 10000
DRAFT_RECIPIENTS_MAX = 5
DRAFT_KEEP_S = 7 * 24 * 3600
ALL_ACCOUNTS = {"", "alle", "alles", "all", "beide"}
MONTHS_DE = [
    "Januar", "Februar", "März", "April", "Mai", "Juni",
    "Juli", "August", "September", "Oktober", "November", "Dezember",
]

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
FROM_RE = re.compile(rb"(?m)^From ")
BLANK_RE = re.compile(rb"\r?\n\r?\n")
QUOTE_INTRO_RE = re.compile(r"^(am|on)\s.*\b(schrieb|wrote)\b.*:$", re.IGNORECASE)
ORIGINAL_RE = re.compile(r"^-+\s*(original message|ursprüngliche nachricht)\s*-+$", re.IGNORECASE)


@dataclass(frozen=True)
class Inbox:
    """Posteingang eines Kontos: mbox-Datei oder Maildir-Ordner."""

    account: str
    path: Path
    maildir: bool


@dataclass(frozen=True)
class Mail:
    account: str
    raw: bytes
    read: bool
    sender: str  # Anzeigename, sonst Adresse
    address: str
    subject: str
    date: datetime | None


# --- Profil und Konten ---------------------------------------------------------------------


def profile_dir() -> Path | None:
    """Aktives Thunderbird-Profil (neuer ~/.thunderbird, älter ~/.mozilla/thunderbird) oder None."""
    home = Path.home()
    for root in (home / ".thunderbird", home / ".mozilla" / "thunderbird"):
        found = _pick_profile(root)
        if found is not None:
            return found
    return None


def _read_ini(path: Path) -> configparser.ConfigParser | None:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read(path, encoding="utf-8")
    except (configparser.Error, OSError, UnicodeDecodeError):
        return None
    return parser


def _pick_profile(root: Path) -> Path | None:
    """Reihenfolge: installs.ini-Default, [Install]-Default, Profil mit Default=1, erstes Profil."""
    profiles_ini = root / "profiles.ini"
    if not profiles_ini.is_file():
        return None
    profiles = _read_ini(profiles_ini)
    if profiles is None:
        return None
    candidates: list[Path] = []
    installs = _read_ini(root / "installs.ini") if (root / "installs.ini").is_file() else None
    if installs is not None:
        for section in installs.sections():
            if installs[section].get("Default"):
                candidates.append(root / installs[section]["Default"])
    for section in profiles.sections():
        if section.startswith("Install") and profiles[section].get("Default"):
            candidates.append(root / profiles[section]["Default"])
    named = [s for s in profiles.sections() if s.startswith("Profile")]
    for section in named:
        if profiles[section].get("Default") == "1":
            candidates.append(_profile_path(root, profiles[section]))
    for section in named:
        candidates.append(_profile_path(root, profiles[section]))
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return None


def _profile_path(root: Path, section: configparser.SectionProxy) -> Path:
    value = Path(section.get("Path", "")).expanduser()
    relative = section.get("IsRelative", "1") == "1"
    return root / value if relative else value


def account_name(server: str) -> str:
    """Freundlicher Kontoname aus dem Servernamen-Ordner (z. B. imap.gmail.com -> Gmail)."""
    host = re.sub(r"-\d+$", "", server.strip().lower())
    if host.endswith(("gmail.com", "googlemail.com")):
        return "Gmail"
    if host.endswith(("outlook.com", "office365.com", "live.com", "hotmail.com")):
        return "Outlook"
    for prefix in ("imap.", "pop3.", "pop.", "mail."):
        if host.startswith(prefix):
            host = host[len(prefix):]
            break
    return host or server


def _inbox_in(server_dir: Path, account: str) -> Inbox | None:
    for entry in server_dir.iterdir():
        if entry.name.upper() != "INBOX":
            continue
        if entry.is_file():
            return Inbox(account, entry, maildir=False)
        if entry.is_dir() and ((entry / "cur").is_dir() or (entry / "new").is_dir()):
            return Inbox(account, entry, maildir=True)
    return None


def find_inboxes(profile: Path) -> list[Inbox]:
    """Posteingänge aller Konten. Pro Kontoname gewinnt der erste Fund (IMAP vor POP)."""
    found: list[Inbox] = []
    seen: set[str] = set()
    for base in ("ImapMail", "Mail"):
        base_dir = profile / base
        if not base_dir.is_dir():
            continue
        for server_dir in sorted(base_dir.iterdir()):
            if not server_dir.is_dir() or server_dir.name.startswith(".") or server_dir.name == "Local Folders":
                continue
            name = account_name(server_dir.name)
            if name in seen:
                continue
            inbox = _inbox_in(server_dir, name)
            if inbox is not None:
                seen.add(name)
                found.append(inbox)
    return found


def _accounts() -> tuple[list[Inbox], str | None]:
    profile = profile_dir()
    if profile is None:
        return [], NOT_SET_UP
    inboxes = find_inboxes(profile)
    if not inboxes:
        return [], "Ich finde noch kein Mailkonto in Thunderbird."
    return inboxes, None


def _select(inboxes: list[Inbox], account: str) -> tuple[list[Inbox], str | None]:
    key = (account or "").strip().casefold()[:50]
    if key in ALL_ACCOUNTS:
        return inboxes, None
    chosen = [i for i in inboxes if key in i.account.casefold()]
    if chosen:
        return chosen, None
    names = ", ".join(sorted({i.account for i in inboxes}))
    return [], f"Ich kenne kein Konto »{key}«. Vorhanden: {names}."


# --- Lesen der Postfächer ------------------------------------------------------------------


def _mbox_small(path: Path, budget: int) -> Iterator[bytes]:
    box = mailbox.mbox(str(path), create=False)
    try:
        used = 0
        for key in reversed(box.keys()):
            handle = box.get_file(key)
            try:
                raw = handle.read()
            finally:
                handle.close()
            used += len(raw)
            if used > budget:
                return
            yield raw
    finally:
        box.close()


def _envelope_stripped(segment: bytes) -> bytes:
    newline = segment.find(b"\n")
    return segment[newline + 1:] if newline >= 0 else b""


def _mbox_tail(path: Path, budget: int) -> Iterator[bytes]:
    """Liest mbox rückwärts in Blöcken, neueste Mail zuerst. Teilweise gelesene Mails bleiben im Übertrag."""
    end = path.stat().st_size
    carry = b""
    scanned = 0
    with open(path, "rb") as fh:
        while end > 0 and scanned < budget:
            start = max(0, end - min(CHUNK_BYTES, budget - scanned))
            # A chunk may begin in the middle of a line containing "From ".
            fh.seek(max(0, start - 1))
            at_line_start = start == 0 or fh.read(1) == b"\n"
            block = fh.read(end - start)
            scanned += len(block)
            data = block + carry
            starts = [m.start() for m in FROM_RE.finditer(data) if m.start() or at_line_start]
            if starts:
                bounds = starts + [len(data)]
                for i in range(len(starts) - 1, -1, -1):
                    yield _envelope_stripped(data[bounds[i]:bounds[i + 1]])
                # Alles vor der ersten Kopfzeile gehört zu einer Mail, die im früheren Block beginnt.
                carry = b"" if start == 0 else data[:starts[0]]
            else:
                carry = data
            end = start


def _mbox_raw(path: Path, budget: int) -> Iterator[bytes]:
    if path.stat().st_size <= SMALL_MBOX_BYTES:
        yield from _mbox_small(path, budget)
    else:
        yield from _mbox_tail(path, budget)


def _maildir_seen(name: str) -> bool:
    flags = name.split(":2,", 1)[1] if ":2," in name else ""
    return "S" in flags


def _maildir_raw(path: Path, budget: int) -> Iterator[tuple[bytes, bool]]:
    entries: list[tuple[Path, bool]] = []
    for sub in ("new", "cur"):
        folder = path / sub
        if folder.is_dir():
            entries += [(entry, sub == "new") for entry in folder.iterdir() if entry.is_file()]
    entries.sort(key=lambda e: e[0].stat().st_mtime, reverse=True)
    used = 0
    for entry, is_new in entries:
        try:
            with entry.open("rb") as fh:
                size = os.fstat(fh.fileno()).st_size
                if size > budget - used:
                    return
                raw = fh.read(size)
        except FileNotFoundError:  # Thunderbird can move new messages into cur.
            continue
        used += len(raw)
        if used > budget:
            return
        yield raw, (not is_new) and _maildir_seen(entry.name)


def _header_block(raw: bytes) -> bytes:
    found = BLANK_RE.search(raw)
    return raw[: found.start()] if found else raw


def _mbox_read(headers) -> bool:
    status = headers.get("X-Mozilla-Status")
    if status is not None:
        try:
            return bool(int(str(status).strip(), 16) & 0x0001)
        except ValueError:
            return False
    old = headers.get("Status")
    return old is not None and "R" in str(old)


def _mbox_deleted(raw: bytes) -> bool:
    """Thunderbird markiert gelöschte Mails (bis zum Komprimieren) mit dem Bit 0x0008."""
    found = re.search(rb"(?im)^X-Mozilla-Status:\s*([0-9a-f]{1,4})\s*$", _header_block(raw))
    return bool(found and int(found.group(1), 16) & 0x0008)


def _sender(headers) -> tuple[str, str]:
    value = headers.get("from")
    if value is None:
        return "", ""
    addresses = getattr(value, "addresses", None) or ()
    if addresses:
        first = addresses[0]
        return (first.display_name or "").strip(), (first.addr_spec or "").strip()
    parsed = getaddresses([str(value)])
    if parsed and (parsed[0][0] or parsed[0][1]):
        return parsed[0][0].strip(), parsed[0][1].strip()
    return str(value).strip(), ""


def _date(headers) -> datetime | None:
    value = headers.get("date")
    if value is None:
        return None
    try:
        parsed = parsedate_to_datetime(str(value))
    except (TypeError, ValueError, IndexError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _make_mail(account: str, raw: bytes, read: bool | None) -> Mail:
    head = _header_block(raw)
    headers = BytesParser(policy=policy.default).parsebytes(head + b"\n\n", headersonly=True)
    sender, address = _sender(headers)
    subject_value = headers.get("subject")
    subject = " ".join(str(subject_value).split()) if subject_value is not None else ""
    return Mail(
        account=account,
        raw=raw,
        read=_mbox_read(headers) if read is None else read,
        sender=sender or address,
        address=address,
        subject=subject,
        date=_date(headers),
    )


def _iter_inbox(inbox: Inbox, budget: int) -> Iterator[Mail]:
    """Mails eines Postfachs, neueste zuerst."""
    if inbox.maildir:
        for raw, read in _maildir_raw(inbox.path, budget):
            yield _make_mail(inbox.account, raw, read)
    else:
        for raw in _mbox_raw(inbox.path, budget):
            if _mbox_deleted(raw):
                continue
            yield _make_mail(inbox.account, raw, None)


# --- Text aufbereiten ----------------------------------------------------------------------


class _HTMLText(HTMLParser):
    BLOCK = frozenset({"p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "blockquote"})
    SKIP = frozenset({"script", "style", "head", "title"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(markup: str) -> str:
    parser = _HTMLText()
    parser.feed(markup)
    parser.close()
    return "".join(parser.parts)


def _is_attachment(part) -> bool:
    return part.get_content_disposition() == "attachment" or part.get_filename() is not None


def _first_part(message, content_type: str) -> str | None:
    if _is_attachment(message):
        return None
    if message.is_multipart():
        for child in message.iter_parts():
            content = _first_part(child, content_type)
            if content is not None:
                return content
        return None
    if message.get_content_type() == content_type:
        part = message
        try:
            content = part.get_content()
        except (LookupError, ValueError, KeyError, UnicodeDecodeError):
            payload = part.get_payload(decode=True) or b""
            content = payload.decode("utf-8", "replace")
        if isinstance(content, str):
            return content
    return None


def clean_body(text: str) -> str:
    """Entfernt Zitate, Signatur und Antwort-Kopfzeilen; liefert einen Absatzstrom in einer Zeile."""
    kept: list[str] = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        stripped = line.strip()
        if line.rstrip() == "--":
            break
        if QUOTE_INTRO_RE.match(stripped) or ORIGINAL_RE.match(stripped):
            break
        if stripped.startswith(">"):
            continue
        kept.append(line)
    return " ".join(" ".join(kept).split())


def body_text(raw: bytes) -> str:
    """Lesbarer Text einer Mail: text/plain, sonst HTML als Text. Anhänge werden nie gelesen."""
    message = BytesParser(policy=policy.default).parsebytes(raw)
    plain = _first_part(message, "text/plain")
    if plain is not None:
        return clean_body(plain)
    markup = _first_part(message, "text/html")
    return clean_body(html_to_text(markup)) if markup else ""


def _truncate(text: str, limit: int = BODY_SPOKEN_MAX) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    space = cut.rfind(" ")
    if space > limit // 2:
        cut = cut[:space]
    return cut.rstrip(" ,;:") + " ..."


def _sentence(text: str) -> str:
    text = text.strip()
    return text if not text or text[-1] in ".!?…" else text + "."


def _count_phrase(n: int) -> str:
    return "1 ungelesene Mail" if n == 1 else f"{n} ungelesene Mails"


def _day_words(local: datetime, now: datetime) -> str:
    if local.date() == now.date():
        return "heute"
    if local.date() == (now - timedelta(days=1)).date():
        return "gestern"
    text = f"{WEEKDAYS_DE[local.weekday()]}, {local.day}. {MONTHS_DE[local.month - 1]}"
    return text if local.year == now.year else f"{text} {local.year}"


def _when_phrase(date: datetime | None, now: datetime) -> str:
    if date is None:
        return ""
    local = date.astimezone(local_tz())
    day = _day_words(local, now)
    if day in ("heute", "gestern"):
        return f"{day} um {local:%H:%M} Uhr"
    return f"am {day} um {local:%H:%M} Uhr"


def _ts(mail: Mail) -> float:
    return mail.date.timestamp() if mail.date else 0.0


def _clamp(value, low: int, high: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _clean_query(query: str) -> tuple[str, list[str]]:
    text = " ".join((query or "").split())
    if not text:
        raise ValueError("Suchbegriff fehlt.")
    if len(text) > QUERY_MAX:
        raise ValueError(f"Suchbegriff zu lang (max. {QUERY_MAX} Zeichen).")
    return text, text.casefold().split()


def _matches(mail: Mail, tokens: list[str]) -> bool:
    haystack = f"{mail.sender} {mail.address} {mail.subject}".casefold()
    return all(token in haystack for token in tokens)


def _mail_item(mail: Mail) -> str:
    if mail.subject:
        return f"von {mail.sender} zum Thema {mail.subject}"
    return f"von {mail.sender} ohne Betreff"


def _describe(mail: Mail, now: datetime) -> str:
    when = _when_phrase(mail.date, now)
    head = f"Von {mail.sender} aus {mail.account}" + (f", {when}" if when else "")
    parts = [_sentence(head), _sentence(f"Betreff: {mail.subject or 'ohne Betreff'}")]
    body = body_text(mail.raw)
    parts.append(f"Inhalt: {_truncate(body)}" if body else "Der Text ist leer.")
    return " ".join(parts)


# --- Tools ---------------------------------------------------------------------------------


def mail_check(account: str = "alle", limit: int = 5) -> str:
    """Zählt ungelesene Mails im Posteingang und nennt die neuesten Absender und Betreffs.

    `account`: "alle" (Standard) oder ein Kontoname wie "Gmail" oder "Outlook".
    """
    max_items = _clamp(limit, 1, 10, 5)
    inboxes, err = _accounts()
    if err:
        return err
    selected, err = _select(inboxes, account)
    if err:
        return err

    counts: dict[str, int] = {}
    unread: list[Mail] = []
    failed: list[str] = []
    for inbox in selected:
        mine: list[Mail] = []
        try:
            for mail in _iter_inbox(inbox, CHECK_SCAN_BYTES):
                if not mail.read:
                    mine.append(replace(mail, raw=b""))
        except (OSError, ValueError):
            failed.append(inbox.account)
        counts[inbox.account] = len(mine)
        unread.extend(mine)

    # Dateireihenfolge ist Eingangsreihenfolge, nicht Datum: deshalb nach Datum sortieren.
    unread.sort(key=_ts, reverse=True)
    newest = unread[:max_items]
    total = sum(counts.values())
    nonzero = [(name, n) for name, n in counts.items() if n]
    if total == 0:
        scope = f" in {selected[0].account}" if len(selected) == 1 else ""
        text = f"Du hast keine ungelesenen Mails{scope}."
    elif len(nonzero) == 1:
        text = f"Du hast {_count_phrase(total)} in {nonzero[0][0]}"
        text += ": " + ", ".join(_mail_item(m) for m in newest) if newest else ""
        text += "."
    else:
        breakdown = ", ".join(f"{n} in {name}" for name, n in nonzero)
        text = f"Du hast {_count_phrase(total)} ({breakdown})"
        text += ": " + ", ".join(_mail_item(m) for m in newest) if newest else ""
        text += "."
    remaining = total - len(newest)
    if total and remaining > 0:
        text += f" Dazu {remaining} weitere."
    if failed:
        text += f" {', '.join(sorted(set(failed)))} konnte ich nicht lesen."
    return text


def mail_read(query: str) -> str:
    """Liest die neueste Mail, deren Absender oder Betreff den Suchbegriff enthält.

    Liefert Absender, Datum, Betreff und den Anfang des Textes (ohne Anhänge).
    """
    try:
        text, tokens = _clean_query(query)
    except ValueError as exc:
        return f"Fehler: {exc}"
    inboxes, err = _accounts()
    if err:
        return err

    best: Mail | None = None
    failed: list[str] = []
    for inbox in inboxes:
        try:
            for mail in _iter_inbox(inbox, SEARCH_SCAN_BYTES):
                if _matches(mail, tokens):
                    if best is None or _ts(mail) > _ts(best):
                        best = mail
        except (OSError, ValueError):
            failed.append(inbox.account)
    if best is None:
        note = f" {', '.join(sorted(set(failed)))} konnte ich nicht lesen." if failed else ""
        return f"Keine Mail zu »{text}« gefunden.{note}"
    return _describe(best, local_now())


def mail_search(query: str, days: int = 14, limit: int = 5) -> str:
    """Sucht Mails der letzten `days` Tage (Absender oder Betreff) und nennt die neuesten."""
    try:
        text, tokens = _clean_query(query)
    except ValueError as exc:
        return f"Fehler: {exc}"
    span = _clamp(days, 1, 90, 14)
    max_items = _clamp(limit, 1, 10, 5)
    inboxes, err = _accounts()
    if err:
        return err

    now = local_now()
    cutoff = now - timedelta(days=span)
    found: list[Mail] = []
    failed: list[str] = []
    for inbox in inboxes:
        try:
            for mail in _iter_inbox(inbox, SEARCH_SCAN_BYTES):
                if mail.date is not None and mail.date < cutoff:
                    continue
                if _matches(mail, tokens):
                    found.append(replace(mail, raw=b""))
        except (OSError, ValueError):
            failed.append(inbox.account)
    note = f" {', '.join(sorted(set(failed)))} konnte ich nicht lesen." if failed else ""
    if not found:
        return f"Keine Mails zu »{text}« in den letzten {span} Tagen gefunden.{note}"

    found.sort(key=_ts, reverse=True)
    shown = found[:max_items]
    head = f"Ich habe {len(found)} {'Mail' if len(found) == 1 else 'Mails'} zu »{text}« gefunden."
    items = []
    for mail in shown:
        local = mail.date.astimezone(local_tz()) if mail.date else None
        day = _day_words(local, now) if local else "Datum unbekannt"
        items.append(_sentence(f"Von {mail.sender}, {day}: {mail.subject or 'ohne Betreff'}"))
    more = len(found) - len(shown)
    tail = f" Dazu {more} weitere." if more > 0 else ""
    return f"{head} Die neuesten: {' '.join(items)}{tail}{note}"


def _recipients(to: str) -> list[str]:
    raw = (to or "").strip()
    parts = [p.strip() for p in re.split(r"[,;]", raw) if p.strip()]
    if not parts:
        raise ValueError("Empfänger fehlt.")
    if len(parts) > DRAFT_RECIPIENTS_MAX:
        raise ValueError(f"Zu viele Empfänger (max. {DRAFT_RECIPIENTS_MAX}).")
    for address in parts:
        if len(address) > 254 or not EMAIL_RE.fullmatch(address):
            raise ValueError(f"Diese E-Mail-Adresse verstehe ich nicht: {address[:80]}")
    return parts


def _tb_value(value: str) -> str:
    """Wert für Thunderbirds -compose: in einfache Anführungszeichen, ohne Zeilenumbruch,
    ohne ' und \\ (die würden den Wert zerlegen)."""
    cleaned = value.replace("\r", " ").replace("\n", " ")
    return cleaned.replace("\\", "/").replace("'", "’")


def compose_argv(recipients: list[str], subject: str, body_path: Path) -> list[str]:
    """Argumentliste für `thunderbird -compose`. Kein Shell-Aufruf."""
    fields = [
        f"to='{','.join(_tb_value(r) for r in recipients)}'",
        f"subject='{_tb_value(subject)}'",
        f"message='{_tb_value(str(body_path))}'",
    ]
    return [THUNDERBIRD, "-compose", ",".join(fields)]


def _draft_dir() -> Path:
    return Path.home() / ".cache" / "ultron" / "mail-drafts"


def _write_draft(body: str) -> Path:
    folder = _draft_dir()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    cutoff = time.time() - DRAFT_KEEP_S
    for old in folder.glob("*.txt"):
        try:
            if old.stat().st_mtime < cutoff:
                old.unlink()
        except OSError:
            pass
    path = folder / f"{uuid.uuid4().hex}.txt"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
        handle.write(body)
    return path


def mail_draft(to: str, subject: str, body: str) -> str:
    """Öffnet in Thunderbird ein Entwurfsfenster. Es wird NIE automatisch gesendet."""
    try:
        recipients = _recipients(to)
    except ValueError as exc:
        return f"Fehler: {exc}"
    clean_subject = " ".join((subject or "").split())
    if not clean_subject:
        return "Fehler: Betreff fehlt."
    if len(clean_subject) > SUBJECT_MAX:
        return f"Fehler: Betreff zu lang (max. {SUBJECT_MAX} Zeichen)."
    text = (body or "").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if len(text) > DRAFT_BODY_MAX:
        return f"Fehler: Text zu lang (max. {DRAFT_BODY_MAX} Zeichen)."
    if profile_dir() is None:
        return NOT_SET_UP

    body_path = _write_draft(text)
    if any(ch in str(body_path) for ch in "',\\\n"):
        return "Fehler: Der Entwurfs-Ordner hat Zeichen, die Thunderbird nicht verträgt."
    argv = compose_argv(recipients, clean_subject, body_path)
    try:
        subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except FileNotFoundError:
        return "Fehler: Thunderbird nicht gefunden."
    except OSError:
        return "Fehler: Thunderbird konnte nicht gestartet werden."
    return "Entwurf ist in Thunderbird geöffnet. Prüf ihn und klick auf Senden."


def mail_send_confirmed() -> str:
    """Platzhalter für späteres Senden nach Bestätigung. Sendet bewusst nichts."""
    return "Senden per Sprache kommt bald."
