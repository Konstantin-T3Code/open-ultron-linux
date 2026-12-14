"""Tests für die Mail-Tools. Läuft mit: uv run python -m unittest discover -s tests -p "test_mail.py"

Alles läuft in einem temporären HOME mit eigenem Thunderbird-Profil. Fixtures liegen in tests/fixtures/mail/
und werden kopiert, nie verändert. Thunderbird wird nie gestartet (subprocess.Popen ist gemockt).
"""

from __future__ import annotations

import os
import random
import shutil
import stat
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from ultron import tools_mail
from ultron.tools_mail import (
    NOT_SET_UP,
    account_name,
    body_text,
    clean_body,
    compose_argv,
    html_to_text,
    mail_check,
    mail_draft,
    mail_read,
    mail_search,
    mail_send_confirmed,
)

FIXTURES = Path(__file__).parent / "fixtures" / "mail"
VIENNA = ZoneInfo("Europe/Vienna")
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=VIENNA)  # Sonntag


class MailTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / "home"
        self.home.mkdir()
        env = mock.patch.dict(os.environ, {"HOME": str(self.home), "TZ": "Europe/Vienna"})
        env.start()
        self.addCleanup(env.stop)
        now = mock.patch.object(tools_mail, "local_now", return_value=NOW)
        now.start()
        self.addCleanup(now.stop)

    def make_profile(self, root: str = ".thunderbird", name: str = "abc123.default-release") -> Path:
        base = self.home / root
        profile = base / "Profiles" / name
        profile.mkdir(parents=True)
        (base / "profiles.ini").write_text(
            "[General]\nStartWithLastProfile=1\n\n"
            "[Profile0]\nName=default\nIsRelative=1\n"
            f"Path=Profiles/{name}\nDefault=1\n",
            encoding="utf-8",
        )
        return profile

    def install_gmail(self, profile: Path) -> Path:
        target = profile / "ImapMail" / "imap.gmail.com"
        target.mkdir(parents=True)
        shutil.copy(FIXTURES / "gmail-INBOX.mbox", target / "INBOX")
        return target / "INBOX"

    def install_outlook(self, profile: Path) -> Path:
        target = profile / "ImapMail" / "outlook.office365.com" / "INBOX"
        shutil.copytree(FIXTURES / "outlook-INBOX", target)
        return target


class NotSetUpTests(MailTestCase):
    def test_no_thunderbird_at_all(self) -> None:
        with mock.patch.object(tools_mail.subprocess, "Popen") as popen:
            self.assertEqual(mail_check(), NOT_SET_UP)
            self.assertEqual(mail_read("Anna"), NOT_SET_UP)
            self.assertEqual(mail_search("Anna"), NOT_SET_UP)
            self.assertEqual(mail_draft("anna@example.com", "Hallo", "Text"), NOT_SET_UP)
            popen.assert_not_called()

    def test_profile_without_accounts(self) -> None:
        self.make_profile()
        self.assertEqual(mail_check(), "Ich finde noch kein Mailkonto in Thunderbird.")

    def test_legacy_mozilla_path_is_found(self) -> None:
        profile = self.make_profile(root=".mozilla/thunderbird")
        self.install_gmail(profile)
        self.assertIn("in Gmail", mail_check())

    def test_installs_ini_default_wins(self) -> None:
        base = self.home / ".thunderbird"
        old = base / "Profiles" / "old.default"
        new = base / "Profiles" / "new.default-release"
        old.mkdir(parents=True)
        new.mkdir(parents=True)
        (base / "profiles.ini").write_text(
            "[Profile0]\nIsRelative=1\nPath=Profiles/old.default\nDefault=1\n\n"
            "[Profile1]\nIsRelative=1\nPath=Profiles/new.default-release\n",
            encoding="utf-8",
        )
        (base / "installs.ini").write_text(
            "[4F96D1932A9F858E]\nDefault=Profiles/new.default-release\nLocked=1\n",
            encoding="utf-8",
        )
        self.assertEqual(tools_mail.profile_dir(), new)

    def test_account_names(self) -> None:
        cases = {
            "imap.gmail.com": "Gmail",
            "pop.gmail.com": "Gmail",
            "imap-mail.outlook.com": "Outlook",
            "outlook.office365.com": "Outlook",
            "outlook.office365.com-1": "Outlook",
            "imap.firma-beispiel.at": "firma-beispiel.at",
            "pop3.example.org": "example.org",
        }
        for server, expected in cases.items():
            with self.subTest(server=server):
                self.assertEqual(account_name(server), expected)


class GmailMboxTests(MailTestCase):
    """Fixture-Posteingang mit 3 ungelesenen und 2 gelesenen Mails, läuft im mailbox- und im Tail-Pfad."""

    def setUp(self) -> None:
        super().setUp()
        self.profile = self.make_profile()
        self.mbox = self.install_gmail(self.profile)

    def each_mode(self):
        # 10**9: kleine Datei → mailbox. 0: Tail-Reader.
        for threshold in (10**9, 0):
            with mock.patch.object(tools_mail, "SMALL_MBOX_BYTES", threshold):
                yield threshold

    def test_check_counts_unread_and_lists_newest_first(self) -> None:
        for mode in self.each_mode():
            self.assertEqual(
                mail_check(),
                "Du hast 3 ungelesene Mails in Gmail: "
                "von Carla Chef zum Thema Meeting morgen, "
                "von info@example.net ohne Betreff, "
                "von Bob Builder zum Thema Rechnung 4711.",
            )

    def test_check_limit_reports_rest(self) -> None:
        for mode in self.each_mode():
            self.assertEqual(
                mail_check("gmail", limit=1),
                "Du hast 3 ungelesene Mails in Gmail: von Carla Chef zum Thema Meeting morgen. Dazu 2 weitere.",
            )

    def test_unknown_account_lists_known_ones(self) -> None:
        self.assertEqual(mail_check("outlook"), "Ich kenne kein Konto »outlook«. Vorhanden: Gmail.")

    def test_read_strips_quote_and_signature(self) -> None:
        for mode in self.each_mode():
            self.assertEqual(
                mail_read("anna"),
                "Von Anna Müller aus Gmail, am Montag, 7. Dezember um 09:00 Uhr. "
                "Betreff: Angebot für Muster. "
                "Inhalt: Hallo Max, anbei das Angebot für Muster. Viele Grüße Anna",
            )

    def test_read_html_only_message_without_attachment(self) -> None:
        for mode in self.each_mode():
            text = mail_read("rechnung")
            self.assertEqual(
                text,
                "Von Bob Builder aus Gmail, am Donnerstag, 10. Dezember um 14:30 Uhr. "
                "Betreff: Rechnung 4711. "
                "Inhalt: Hallo Max, Rechnung 4711 ist fällig. Gruß Bob",
            )
            self.assertNotIn("rechnung.pdf", text)
            self.assertNotIn("JVBER", text)
            self.assertNotIn("color", text)

    def test_read_finds_read_messages_and_drops_signature(self) -> None:
        for mode in self.each_mode():
            self.assertEqual(
                mail_read("newsletter"),
                "Von Newsletter aus Gmail, am Mittwoch, 9. Dezember um 07:00 Uhr. "
                "Betreff: Wochenrückblick. Inhalt: Dieser Newsletter ist schon gelesen.",
            )
            text = mail_read("Carla")
            self.assertEqual(
                text,
                "Von Carla Chef aus Gmail, gestern um 18:15 Uhr. "
                "Betreff: Meeting morgen. Inhalt: Können wir morgen um 10 Uhr telefonieren? Gruß Carla",
            )

    def test_read_without_match_and_bad_query(self) -> None:
        self.assertEqual(mail_read("zzz-nicht-da"), "Keine Mail zu »zzz-nicht-da« gefunden.")
        self.assertEqual(mail_read("   "), "Fehler: Suchbegriff fehlt.")
        self.assertTrue(mail_read("x" * 500).startswith("Fehler: Suchbegriff zu lang"))

    def test_search_respects_days(self) -> None:
        for mode in self.each_mode():
            self.assertEqual(
                mail_search("Muster", days=14),
                "Ich habe 1 Mail zu »Muster« gefunden. Die neuesten: "
                "Von Anna Müller, Montag, 7. Dezember: Angebot für Muster.",
            )
            self.assertEqual(
                mail_search("Muster", days=3),
                "Keine Mails zu »Muster« in den letzten 3 Tagen gefunden.",
            )

    def test_search_matches_address_and_counts_all(self) -> None:
        for mode in self.each_mode():
            self.assertEqual(
                mail_search("example.net", days=14, limit=5),
                "Ich habe 2 Mails zu »example.net« gefunden. Die neuesten: "
                "Von info@example.net, Freitag, 11. Dezember: ohne Betreff. "
                "Von Newsletter, Mittwoch, 9. Dezember: Wochenrückblick.",
            )

    def test_arrival_order_differs_from_header_dates(self):
        with self.mbox.open("ab") as fh:
            fh.write(b"\nFrom old@example.com Sun Nov 1 08:00:00 2026\n"
                     b"From: Anna <old@example.com>\nSubject: Muster alt\n"
                     b"Date: Sun, 01 Nov 2026 08:00:00 +0100\n\nOld message\n")
        self.assertIn("Angebot", mail_read("anna"))
        self.assertIn("Angebot", mail_search("Muster", days=14))

    def test_fixture_is_never_modified(self) -> None:
        before = self.mbox.read_bytes()
        mtime = self.mbox.stat().st_mtime_ns
        mail_check()
        mail_read("anna")
        mail_search("example")
        self.assertEqual(self.mbox.read_bytes(), before)
        self.assertEqual(self.mbox.stat().st_mtime_ns, mtime)


class MaildirTests(MailTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.profile = self.make_profile()
        self.install_outlook(self.profile)

    def test_maildir_unread_uses_new_and_missing_seen_flag(self) -> None:
        self.assertEqual(
            mail_check("outlook"),
            "Du hast 2 ungelesene Mails in Outlook: "
            "von Frau Berger zum Thema Vertrag, von Dana Dorn zum Thema Termin Freitag.",
        )

    def test_maildir_read_message(self) -> None:
        self.assertEqual(
            mail_read("erik"),
            "Von Erik aus Outlook, am Mittwoch, 9. Dezember um 11:00 Uhr. "
            "Betreff: Newsletter Outlook. Inhalt: Schon gelesen.",
        )
        self.assertEqual(
            mail_read("dana"),
            "Von Dana Dorn aus Outlook, am Freitag, 11. Dezember um 09:00 Uhr. "
            "Betreff: Termin Freitag. Inhalt: Passt dir Freitag um 9 Uhr?",
        )

    def test_gmail_and_outlook_together(self) -> None:
        self.install_gmail(self.profile)
        self.assertEqual(
            mail_check(),
            "Du hast 5 ungelesene Mails (3 in Gmail, 2 in Outlook): "
            "von Carla Chef zum Thema Meeting morgen, "
            "von Frau Berger zum Thema Vertrag, "
            "von info@example.net ohne Betreff, "
            "von Dana Dorn zum Thema Termin Freitag, "
            "von Bob Builder zum Thema Rechnung 4711.",
        )
        self.assertEqual(mail_check("outlook"), "Du hast 2 ungelesene Mails in Outlook: "
                         "von Frau Berger zum Thema Vertrag, von Dana Dorn zum Thema Termin Freitag.")


class TailReaderTests(MailTestCase):
    def write_mbox(self, path: Path, count: int, body_size) -> list[str]:
        """Schreibt `count` Mails. Gibt die Betreffs in Dateireihenfolge zurück."""
        subjects = []
        parts = []
        for i in range(count):
            subject = f"Nachricht {i:05d}"
            subjects.append(subject)
            size = body_size(i)
            parts.append(
                f"\nFrom test@example.com Mon Dec  7 09:00:00 2026\n"
                f"From: Test <test@example.com>\nSubject: {subject}\n"
                f"Date: Mon, 07 Dec 2026 09:00:00 +0100\n"
                f"Content-Type: text/plain; charset=utf-8\n\n"
                f"{'abcdefghij ' * (size // 11)}\n"
            )
        path.write_bytes("".join(parts).encode("utf-8"))
        return subjects

    def test_tail_matches_mailbox_across_tiny_blocks(self) -> None:
        path = Path(self._tmp.name) / "tiny.mbox"
        rng = random.Random(7)
        subjects = self.write_mbox(path, 120, lambda i: rng.randint(0, 900))
        expected = list(reversed(subjects))
        with mock.patch.object(tools_mail, "CHUNK_BYTES", 257):
            tail = [self.subject_of(raw) for raw in tools_mail._mbox_tail(path, 10**9)]
        small = [self.subject_of(raw) for raw in tools_mail._mbox_small(path, 10**9)]
        self.assertEqual(tail, expected)
        self.assertEqual(small, expected)

    def test_chunk_start_in_middle_of_line(self):
        path = Path(self._tmp.name) / "split.mbox"
        suffix = b"From inside the body\n"
        path.write_bytes(b"From envelope\nSubject: Test\n\nA line with " + suffix)
        with mock.patch.object(tools_mail, "CHUNK_BYTES", len(suffix)):
            self.assertEqual(list(tools_mail._mbox_tail(path, 500)),
                             [b"Subject: Test\n\nA line with " + suffix])

    def test_tail_stops_at_budget_and_keeps_newest(self) -> None:
        path = Path(self._tmp.name) / "budget.mbox"
        subjects = self.write_mbox(path, 200, lambda i: 300)
        with mock.patch.object(tools_mail, "CHUNK_BYTES", 1024):
            got = [self.subject_of(raw) for raw in tools_mail._mbox_tail(path, 4096)]
        self.assertTrue(got)
        self.assertLess(len(got), len(subjects))
        self.assertEqual(got, list(reversed(subjects))[: len(got)])

    def test_large_synthetic_mbox_20mb(self) -> None:
        profile = self.make_profile()
        target = profile / "ImapMail" / "imap.gmail.com"
        target.mkdir(parents=True)
        path = target / "INBOX"
        count = 10_000
        unread_from = count - 4
        parts = []
        for i in range(count):
            status = "0000" if i >= unread_from else "0001"
            parts.append(
                f"\nFrom gross@example.com Mon Dec  7 09:00:00 2026\n"
                f"X-Mozilla-Status: {status}\n"
                f"From: Test <t@example.com>\nSubject: Nachricht {i:05d}\n"
                f"Date: Mon, 07 Dec 2026 09:00:00 +0100\n\n"
                f"{'Lorem ipsum dolor sit amet. ' * 70}\n"
            )
        path.write_bytes("".join(parts).encode("utf-8"))
        self.assertGreater(path.stat().st_size, 20 * 1024 * 1024 - 1)

        started = time.monotonic()
        result = mail_check()
        elapsed = time.monotonic() - started

        self.assertEqual(
            result,
            "Du hast 4 ungelesene Mails in Gmail: "
            "von Test zum Thema Nachricht 09999, von Test zum Thema Nachricht 09998, "
            "von Test zum Thema Nachricht 09997, von Test zum Thema Nachricht 09996.",
        )
        self.assertLess(elapsed, 30, "mail_check auf 20 MB dauert zu lange")
        self.assertIn("Nachricht 09990", mail_read("nachricht 09990"))

    @staticmethod
    def subject_of(raw: bytes) -> str:
        for line in raw.split(b"\n"):
            if line.startswith(b"Subject: "):
                return line[len(b"Subject: "):].decode("utf-8")
        return ""


class ComposeTests(MailTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.make_profile()

    def test_compose_argv_quotes_nasty_input(self) -> None:
        argv = compose_argv(
            ["a@example.com", "c@example.org"],
            "Hi, Bob's \"plan\"\nnext \\ line",
            Path("/tmp/example/.cache/ultron/mail-drafts/abc.txt"),
        )
        self.assertEqual(
            argv,
            [
                "thunderbird",
                "-compose",
                ("to='a@example.com,c@example.org',subject='Hi, Bob’s \"plan\" next / line',"
                 "message='/tmp/example/.cache/ultron/mail-drafts/abc.txt'"),
            ],
        )

    def test_draft_opens_compose_with_body_file(self) -> None:
        body = "Zeile 1\r\n\r\nZeile 2 mit 'Quote', und Komma\n"
        with mock.patch.object(tools_mail.subprocess, "Popen") as popen:
            result = mail_draft("anna@example.com, bob@example.org", "Hi, Bob's\nplan", body)

        self.assertEqual(result, "Entwurf ist in Thunderbird geöffnet. Prüf ihn und klick auf Senden.")
        popen.assert_called_once()
        argv = popen.call_args.args[0]
        self.assertEqual(argv[:2], ["thunderbird", "-compose"])
        self.assertTrue(argv[2].startswith("to='anna@example.com,bob@example.org',subject='Hi, Bob’s plan',message='"))
        path = Path(argv[2].split("message='", 1)[1].rstrip("'"))
        self.assertTrue(path.is_file())
        self.assertEqual(path.read_text(encoding="utf-8"), "Zeile 1\n\nZeile 2 mit 'Quote', und Komma")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_draft_rejects_bad_input_without_launch(self) -> None:
        cases = {
            "anna@@example.com": ("Hallo", "Text"),
            "anna@example.com, nope": ("Hallo", "Text"),
            ", ".join(f"u{i}@example.com" for i in range(6)): ("Hallo", "Text"),
            "anna@example.com": ("", "Text"),
            "anna@example.com ": ("x" * 300, "Text"),
            "": ("Hallo", "Text"),
        }
        with mock.patch.object(tools_mail.subprocess, "Popen") as popen:
            for to, (subject, body) in cases.items():
                with self.subTest(to=to[:30], subject=subject[:10]):
                    self.assertTrue(mail_draft(to, subject, body).startswith("Fehler:"))
            self.assertTrue(mail_draft("anna@example.com", "Hallo", "x" * 10_001).startswith("Fehler:"))
            popen.assert_not_called()

    def test_draft_missing_binary(self) -> None:
        with mock.patch.object(tools_mail.subprocess, "Popen", side_effect=FileNotFoundError):
            self.assertEqual(mail_draft("anna@example.com", "Hallo", "Text"), "Fehler: Thunderbird nicht gefunden.")

    def test_send_is_only_a_stub(self) -> None:
        self.assertEqual(mail_send_confirmed(), "Senden per Sprache kommt bald.")


class TextTests(unittest.TestCase):
    def test_clean_body_cuts_quotes_and_signature(self) -> None:
        self.assertEqual(clean_body("Hallo\n> zitat\n\nAm 1.1.2026 schrieb X:\n> alt"), "Hallo")
        self.assertEqual(clean_body("Text\n-- \nSig\nmehr"), "Text")
        self.assertEqual(clean_body("Erst\n-----Original Message-----\nDann"), "Erst")

    def test_html_to_text_skips_head_and_style(self) -> None:
        html = "<html><head><title>T</title><style>x{}</style></head><body><p>A &amp; B</p><div>C</div></body></html>"
        self.assertEqual(" ".join(html_to_text(html).split()), "A & B C")

    def test_attached_messages_are_not_body_text(self):
        raw = (b"Content-Type: multipart/mixed; boundary=b\n\n"
               b"--b\nContent-Type: message/rfc822\nContent-Disposition: attachment\n\n"
               b"Subject: attached\nContent-Type: text/plain\n\nPrivate\n"
               b"--b\nContent-Type: text/html\n\n<p>Visible</p>\n--b--\n")
        self.assertEqual(body_text(raw), "Visible")

    def test_body_prefers_plain_and_ignores_attachments(self) -> None:
        raw = (
            b"Content-Type: multipart/mixed; boundary=b\n\n"
            b"--b\nContent-Type: application/octet-stream\nContent-Disposition: attachment; filename=x.txt\n\n"
            b"GEHEIM\n--b\nContent-Type: text/plain; charset=utf-8\n\nSichtbar\n--b--\n"
        )
        self.assertEqual(body_text(raw), "Sichtbar")


if __name__ == "__main__":
    unittest.main()


class DeletedFlagTest(unittest.TestCase):
    def test_expunged_flag_detected(self):
        from ultron import tools_mail
        raw = b"From - x\nX-Mozilla-Status: 0009\nSubject: weg\n\nbody\n"
        self.assertTrue(tools_mail._mbox_deleted(raw))
        self.assertFalse(tools_mail._mbox_deleted(b"X-Mozilla-Status: 0001\nSubject: da\n\nbody\n"))
