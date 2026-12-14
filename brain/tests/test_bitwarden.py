"""Tests für ultron.tools_bitwarden. Läuft mit: uv run python -m unittest discover -s tests -p "test_bitwarden.py"

Alles ist gemockt: kein echtes `bw`, kein echtes `wl-copy`, keine echte Bestätigung, keine Benachrichtigung.
Die Sitzungsdatei liegt in einem temporären Verzeichnis.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ultron import tools_bitwarden as bw

PASSWORD = "Hunter2-PW-Secret-7731"
NOTE = "Notiz-Geheimnis-ABC"
TOKEN_URL = "https://example.test/cb?token=URL-TOKEN-SECRET-456"
SESSION = "SESSION-KEY-SECRET-998877"
FAKE_BW = "/fake/bin/bw"
FAKE_WL = "/fake/bin/wl-copy"

LOCKED = '{"serverUrl":"https://vault.example","lastSync":null,"userEmail":"k@example.test","status":"locked"}'
UNLOCKED = '{"serverUrl":"https://vault.example","status":"unlocked"}'
UNAUTH = '{"serverUrl":null,"lastSync":null,"status":"unauthenticated"}'


def _item(item_id: str, name: str, username: str | None = "demo", **extra) -> dict:
    """Eintrag wie `bw list items` ihn liefert, inklusive Felder, die nie herauskommen dürfen."""
    login = {"password": PASSWORD, "totp": "otpauth://secret", "uris": [{"uri": TOKEN_URL}]}
    if username is not None:
        login["username"] = username
    item = {"id": item_id, "name": name, "type": 1, "login": login, "notes": NOTE, "fields": [{"value": PASSWORD}]}
    item.update(extra)
    return item


class FakeBw:
    """Ersetzt subprocess.run. Antwortet anhand der Argumente und zeichnet alle Aufrufe auf."""

    def __init__(self, routes: dict[tuple, tuple[int, str] | Exception]) -> None:
        self.routes = routes
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, argv, **kwargs):
        argv = list(argv)
        self.calls.append((argv, kwargs))
        name = os.path.basename(argv[0])
        key = (name, *argv[1:])
        for prefix, answer in self.routes.items():
            if key[: len(prefix)] == prefix:
                if isinstance(answer, Exception):
                    raise answer
                rc, out = answer
                return subprocess.CompletedProcess(argv, rc, out, "")
        raise AssertionError(f"unerwarteter bw-Aufruf: {argv}")

    def bw_calls(self) -> list[list[str]]:
        return [argv for argv, _ in self.calls if os.path.basename(argv[0]) == "bw"]


class BitwardenTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.state_dir = Path(self._tmp.name) / "state"
        self.state_dir.mkdir()
        self.session_file = self.state_dir / "bw_session"
        patchers = [
            mock.patch.object(bw, "STATE_DIR", self.state_dir),
            mock.patch.object(bw, "SESSION_FILE", self.session_file),
            mock.patch("ultron.tools_bitwarden.shutil.which",
                       side_effect=lambda name: {"bw": FAKE_BW, "wl-copy": FAKE_WL}.get(name)),
            mock.patch.dict(os.environ, {}, clear=False),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("BW_SESSION", None)
        self.confirm = mock.patch("ultron.confirm.ask", return_value=True)
        self.ask = self.confirm.start()
        self.addCleanup(self.confirm.stop)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write_session(self, mode: int = 0o600, content: str = SESSION) -> None:
        self.session_file.write_text(content, encoding="utf-8")
        os.chmod(self.session_file, mode)

    def run_with(self, fake: FakeBw):
        return mock.patch("ultron.tools_bitwarden.subprocess.run", side_effect=fake)


class StatusTests(BitwardenTestCase):
    def test_not_logged_in(self) -> None:
        fake = FakeBw({("bw", "status"): (0, UNAUTH)})
        with self.run_with(fake):
            out = bw.bitwarden_status()
        self.assertIn("nicht angemeldet", out)
        self.assertIn("bw login", out)
        self.assertIn("ultron-bw-unlock", out)

    def test_locked(self) -> None:
        fake = FakeBw({("bw", "status"): (0, LOCKED)})
        with self.run_with(fake):
            out = bw.bitwarden_status()
        self.assertIn("gesperrt", out)
        self.assertIn("ultron-bw-unlock", out)
        self.assertNotIn("k@example.test", out, "E-Mail des Kontos darf nicht vorgelesen werden")

    def test_unlocked(self) -> None:
        fake = FakeBw({("bw", "status"): (0, UNLOCKED)})
        with self.run_with(fake):
            out = bw.bitwarden_status()
        self.assertIn("entsperrt", out)
        self.assertNotIn("bw login", out)

    def test_unknown_status_is_error(self) -> None:
        fake = FakeBw({("bw", "status"): (0, '{"status":"seltsam"}')})
        with self.run_with(fake):
            self.assertTrue(bw.bitwarden_status().startswith("Fehler"))

    def test_non_json_is_error(self) -> None:
        fake = FakeBw({("bw", "status"): (0, "kein json")})
        with self.run_with(fake):
            self.assertTrue(bw.bitwarden_status().startswith("Fehler"))

    def test_bw_missing(self) -> None:
        fake = FakeBw({("bw", "status"): FileNotFoundError("bw")})
        with self.run_with(fake):
            self.assertEqual(bw.bitwarden_status(), "Fehler: bw ist nicht installiert.")

    def test_bw_timeout(self) -> None:
        fake = FakeBw({("bw", "status"): subprocess.TimeoutExpired("bw", 15)})
        with self.run_with(fake):
            self.assertEqual(bw.bitwarden_status(), "Fehler: bw antwortet nicht.")

    def test_status_never_asks_for_confirmation(self) -> None:
        fake = FakeBw({("bw", "status"): (0, UNLOCKED)})
        with self.run_with(fake):
            bw.bitwarden_status()
        self.ask.assert_not_called()


class SessionTests(BitwardenTestCase):
    def test_session_passed_via_env_not_argv(self) -> None:
        self.write_session()
        fake = FakeBw({("bw", "status"): (0, UNLOCKED)})
        with self.run_with(fake):
            bw.bitwarden_status()
        argv, kwargs = fake.calls[0]
        self.assertEqual(kwargs["env"]["BW_SESSION"], SESSION)
        self.assertNotIn(SESSION, " ".join(argv))
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["timeout"], 15)

    def test_stale_env_session_is_removed_without_file(self) -> None:
        os.environ["BW_SESSION"] = "STALE-FROM-SHELL"
        fake = FakeBw({("bw", "status"): (0, LOCKED)})
        with self.run_with(fake):
            bw.bitwarden_status()
        self.assertNotIn("BW_SESSION", fake.calls[0][1]["env"])

    def test_reject_session_symlink(self):
        self.write_session()
        other = self.session_file.rename(self.state_dir / "other")
        self.session_file.symlink_to(other)
        fake = FakeBw({})
        with self.run_with(fake):
            self.assertTrue(bw.bitwarden_status().startswith("Fehler"))
        self.assertFalse(fake.calls)

    def test_session_file_with_open_permissions_is_refused(self) -> None:
        self.write_session(mode=0o644)
        fake = FakeBw({("bw", "status"): (0, UNLOCKED)})
        with self.run_with(fake):
            out = bw.bitwarden_status()
        self.assertTrue(out.startswith("Fehler"))
        self.assertIn("ultron-bw-unlock", out)
        self.assertEqual(fake.calls, [], "bw darf mit unsicherer Sitzungsdatei nicht aufgerufen werden")


class SearchTests(BitwardenTestCase):
    def test_denied_confirmation_makes_no_bw_call(self) -> None:
        self.ask.return_value = False
        fake = FakeBw({("bw", "status"): (0, UNLOCKED), ("bw", "list"): (0, "[]")})
        with self.run_with(fake):
            out = bw.bitwarden_search("github")
        self.assertEqual(out, bw.DENIED)
        self.assertEqual(fake.calls, [])

    def test_confirmation_title_and_detail(self) -> None:
        fake = FakeBw({("bw", "status"): (0, UNLOCKED), ("bw", "list"): (0, "[]")})
        with self.run_with(fake):
            bw.bitwarden_search("github")
        title, detail = self.ask.call_args.args
        self.assertEqual(title, "Bitwarden durchsuchen?")
        self.assertIn("github", detail)

    def test_output_has_names_and_usernames_only(self) -> None:
        items = [_item("1", "GitHub"), _item("2", "Mail", username=None)]
        fake = FakeBw({
            ("bw", "status"): (0, UNLOCKED),
            ("bw", "list", "items"): (0, json.dumps(items)),
        })
        with self.run_with(fake):
            out = bw.bitwarden_search("git")
        self.assertIn("GitHub (Benutzer: demo)", out)
        self.assertIn("Mail", out)
        for secret in (PASSWORD, NOTE, "URL-TOKEN-SECRET-456", "otpauth://secret", "example.test"):
            self.assertNotIn(secret, out)

    def test_no_secret_even_when_bw_output_is_fully_exposed(self) -> None:
        """Auch wenn bw Passwort, Notiz, Felder und URL liefert, taucht davon nichts im Ergebnis auf."""
        items = [_item(str(i), f"Eintrag {i}") for i in range(3)]
        fake = FakeBw({
            ("bw", "status"): (0, UNLOCKED),
            ("bw", "list", "items"): (0, json.dumps(items)),
        })
        with self.run_with(fake):
            out = bw.bitwarden_search("eintrag")
        for secret in (PASSWORD, NOTE, "URL-TOKEN-SECRET-456", "Hunter2"):
            self.assertNotIn(secret, out)
        self.assertNotIn(SESSION, out)

    def test_at_most_five_names(self) -> None:
        items = [_item(str(i), f"Konto{i}") for i in range(7)]
        fake = FakeBw({
            ("bw", "status"): (0, UNLOCKED),
            ("bw", "list", "items"): (0, json.dumps(items)),
        })
        with self.run_with(fake):
            out = bw.bitwarden_search("konto")
        self.assertIn("Konto4", out)
        self.assertNotIn("Konto5", out)
        self.assertIn("Weitere 2 nicht genannt", out)

    def test_no_results(self) -> None:
        fake = FakeBw({("bw", "status"): (0, UNLOCKED), ("bw", "list", "items"): (0, "[]")})
        with self.run_with(fake):
            self.assertEqual(bw.bitwarden_search("nichts"), "Keine Einträge gefunden für „nichts“.")

    def test_locked_vault_gives_hint_after_confirmation(self) -> None:
        fake = FakeBw({("bw", "status"): (0, LOCKED)})
        with self.run_with(fake):
            out = bw.bitwarden_search("github")
        self.assertIn("gesperrt", out)
        self.assertIn("ultron-bw-unlock", out)
        self.assertFalse(any(argv[1:2] == ["list"] for argv in fake.bw_calls()))

    def test_empty_query_rejected_without_bw_call(self) -> None:
        fake = FakeBw({})
        with self.run_with(fake):
            out = bw.bitwarden_search("   ")
        self.assertIn("Suchbegriff", out)
        self.assertEqual(fake.calls, [])
        self.ask.assert_not_called()

    def test_bw_exception_text_does_not_leak(self) -> None:
        fake = FakeBw({("bw", "status"): (0, UNLOCKED), ("bw", "list"): RuntimeError(f"leak {PASSWORD}")})
        with self.run_with(fake):
            out = bw.bitwarden_search("github")
        self.assertNotIn(PASSWORD, out)
        self.assertTrue(out.startswith("Fehler"))


class PickTests(unittest.TestCase):
    def test_single_substring_match(self) -> None:
        items = [_item("a", "GitHub Work")]
        self.assertEqual(bw._pick("github", items)["id"], "a")

    def test_exact_match_wins_over_substring(self) -> None:
        items = [_item("a", "GitHub"), _item("b", "GitHub Work")]
        self.assertEqual(bw._pick("github", items)["id"], "a")

    def test_ambiguous_lists_candidates(self) -> None:
        items = [_item("a", "GitHub Work"), _item("b", "GitHub Privat")]
        out = bw._pick("github", items)
        self.assertIsInstance(out, str)
        self.assertIn("GitHub Work", out)
        self.assertIn("GitHub Privat", out)
        self.assertIn("genauer", out)

    def test_no_match(self) -> None:
        self.assertIn("Kein Eintrag", bw._pick("xyz", [_item("a", "GitHub")]))


class TotpTests(BitwardenTestCase):
    def test_denied_makes_no_bw_call(self) -> None:
        self.ask.return_value = False
        fake = FakeBw({("bw", "status"): (0, UNLOCKED)})
        with self.run_with(fake):
            out = bw.bitwarden_totp("GitHub")
        self.assertEqual(out, bw.DENIED)
        self.assertEqual(fake.calls, [])

    def test_formats_digits_for_speech(self) -> None:
        items = [_item("abc", "GitHub")]
        fake = FakeBw({
            ("bw", "status"): (0, UNLOCKED),
            ("bw", "list", "items"): (0, json.dumps(items)),
            ("bw", "get", "totp"): (0, "123456\n"),
        })
        # 1_000_010 mod 30 = 20 -> 10 Sekunden bis zum nächsten Code
        with self.run_with(fake), mock.patch("ultron.tools_bitwarden.time.time", return_value=1_000_010.0):
            out = bw.bitwarden_totp("GitHub")
        self.assertEqual(out, "Der Code für GitHub ist 1 2 3 4 5 6. Er ist noch 10 Sekunden gültig.")
        totp_call = [argv for argv in fake.bw_calls() if argv[1:3] == ["get", "totp"]][0]
        self.assertEqual(totp_call[-1], "abc")

    def test_one_second_left_is_singular(self) -> None:
        items = [_item("abc", "GitHub")]
        fake = FakeBw({
            ("bw", "status"): (0, UNLOCKED),
            ("bw", "list", "items"): (0, json.dumps(items)),
            ("bw", "get", "totp"): (0, "654321"),
        })
        # 1_000_019 mod 30 = 29 -> noch 1 Sekunde
        with self.run_with(fake), mock.patch("ultron.tools_bitwarden.time.time", return_value=1_000_019.0):
            out = bw.bitwarden_totp("GitHub")
        self.assertIn("Er ist noch 1 Sekunde gültig.", out)

    def test_no_totp_configured(self) -> None:
        items = [_item("abc", "GitHub")]
        fake = FakeBw({
            ("bw", "status"): (0, UNLOCKED),
            ("bw", "list", "items"): (0, json.dumps(items)),
            ("bw", "get", "totp"): (1, ""),
        })
        with self.run_with(fake):
            self.assertEqual(bw.bitwarden_totp("GitHub"), "Für diesen Eintrag gibt es keinen Einmalcode.")

    def test_unexpected_output_is_not_spoken(self) -> None:
        items = [_item("abc", "GitHub")]
        fake = FakeBw({
            ("bw", "status"): (0, UNLOCKED),
            ("bw", "list", "items"): (0, json.dumps(items)),
            ("bw", "get", "totp"): (0, PASSWORD),
        })
        with self.run_with(fake):
            out = bw.bitwarden_totp("GitHub")
        self.assertTrue(out.startswith("Fehler"))
        self.assertNotIn(PASSWORD, out)

    def test_ambiguous_item_asks_for_more_specific_name(self) -> None:
        items = [_item("a", "GitHub Work"), _item("b", "GitHub Privat")]
        fake = FakeBw({
            ("bw", "status"): (0, UNLOCKED),
            ("bw", "list", "items"): (0, json.dumps(items)),
        })
        with self.run_with(fake):
            out = bw.bitwarden_totp("GitHub")
        self.assertIn("GitHub Work", out)
        self.assertIn("GitHub Privat", out)
        self.assertFalse(any(argv[1:3] == ["get", "totp"] for argv in fake.bw_calls()))


class CopyPasswordTests(BitwardenTestCase):
    def _copy_fake(self) -> FakeBw:
        return FakeBw({
            ("bw", "status"): (0, UNLOCKED),
            ("bw", "list", "items"): (0, json.dumps([_item("abc", "GitHub")])),
            ("bw", "get", "password"): (0, PASSWORD + "\n"),
        })

    def test_denied_makes_no_bw_or_clipboard_call(self) -> None:
        self.ask.return_value = False
        fake = self._copy_fake()
        with self.run_with(fake), mock.patch("ultron.tools_bitwarden.subprocess.Popen") as popen:
            out = bw.bitwarden_copy_password("GitHub")
        self.assertEqual(out, bw.DENIED)
        self.assertEqual(fake.calls, [])
        popen.assert_not_called()

    def test_clipboard_gets_password_via_stdin_only(self) -> None:
        fake = self._copy_fake()
        with self.run_with(fake), mock.patch.object(subprocess, "Popen") as popen, \
                mock.patch.object(bw.threading, "Thread") as thread:
            owner = popen.return_value
            owner.wait.side_effect = subprocess.TimeoutExpired("timeout", 0.25)
            out = bw.bitwarden_copy_password("GitHub")
        self.assertEqual(out, "Passwort ist für 30 Sekunden in der Zwischenablage.")
        owner.stdin.write.assert_called_once_with(PASSWORD.encode())
        self.assertEqual(popen.call_args.kwargs["stdin"], subprocess.PIPE)
        self.assertNotIn(PASSWORD, repr(popen.call_args))
        self.assertNotIn(PASSWORD, repr(fake.calls))
        argv = popen.call_args.args[0]
        self.assertEqual(argv, ["timeout", "--kill-after=1", "30", FAKE_WL, "--foreground", "--sensitive"])
        thread.assert_called_once_with(target=owner.wait, daemon=True)
        thread.return_value.start.assert_called_once()

    def test_password_never_in_return_value(self) -> None:
        with self.run_with(self._copy_fake()), mock.patch.object(subprocess, "Popen") as popen:
            popen.return_value.wait.return_value = 0
            out = bw.bitwarden_copy_password("GitHub")
        self.assertNotIn(PASSWORD, out)
        self.assertIn("30 Sekunden", out)

    def test_clipboard_failure_is_reported_without_secret(self) -> None:
        with self.run_with(self._copy_fake()), mock.patch.object(subprocess, "Popen") as popen:
            popen.return_value.wait.return_value = 1
            out = bw.bitwarden_copy_password("GitHub")
        self.assertTrue(out.startswith("Fehler"))
        self.assertNotIn(PASSWORD, out)
        popen.assert_called_once()

    def test_missing_wl_copy(self) -> None:
        fake = self._copy_fake()
        with mock.patch("ultron.tools_bitwarden.shutil.which",
                        side_effect=lambda name: FAKE_BW if name == "bw" else None), \
                self.run_with(fake):
            out = bw.bitwarden_copy_password("GitHub")
        self.assertEqual(out, "Fehler: wl-copy ist nicht installiert.")
        self.assertFalse(any(os.path.basename(argv[0]) == "wl-copy" for argv, _ in fake.calls))

    def test_get_password_failure_gives_no_clipboard(self) -> None:
        fake = FakeBw({
            ("bw", "status"): (0, UNLOCKED),
            ("bw", "list", "items"): (0, json.dumps([_item("abc", "GitHub")])),
            ("bw", "get", "password"): (1, ""),
        })
        with self.run_with(fake), mock.patch("ultron.tools_bitwarden.subprocess.Popen") as popen:
            out = bw.bitwarden_copy_password("GitHub")
        self.assertTrue(out.startswith("Fehler"))
        popen.assert_not_called()

    def test_exception_text_with_password_does_not_leak(self) -> None:
        fake = FakeBw({
            ("bw", "status"): (0, UNLOCKED),
            ("bw", "list", "items"): (0, json.dumps([_item("abc", "GitHub")])),
            ("bw", "get", "password"): RuntimeError(f"boom {PASSWORD}"),
        })
        with self.run_with(fake):
            out = bw.bitwarden_copy_password("GitHub")
        self.assertNotIn(PASSWORD, out)
        self.assertTrue(out.startswith("Fehler"))

    def test_ambiguous_item_does_not_fetch_password(self) -> None:
        fake = FakeBw({
            ("bw", "status"): (0, UNLOCKED),
            ("bw", "list", "items"): (0, json.dumps([_item("a", "Mail A"), _item("b", "Mail B")])),
        })
        with self.run_with(fake):
            out = bw.bitwarden_copy_password("Mail")
        self.assertIn("Mail A", out)
        self.assertIn("Mail B", out)
        self.assertFalse(any(argv[1:3] == ["get", "password"] for argv in fake.bw_calls()))

    def test_confirmation_mentions_clipboard_timeout(self) -> None:
        fake = self._copy_fake()
        with self.run_with(fake), mock.patch("ultron.tools_bitwarden.subprocess.Popen"):
            bw.bitwarden_copy_password("GitHub")
        title, detail = self.ask.call_args.args
        self.assertEqual(title, "Passwort kopieren?")
        self.assertIn("30 Sekunden", detail)


if __name__ == "__main__":
    unittest.main()
