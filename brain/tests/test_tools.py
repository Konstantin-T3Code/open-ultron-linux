"""Tests für den Ultron-Tools-Server. Läuft mit: uv run python -m unittest discover -s tests

Alle Dateizugriffe gehen in ein temporäres Verzeichnis (ULTRON_VAULT / ULTRON_BOARD),
nie in den echten Vault. Subprocess-Aufrufe werden gemockt.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from ultron import tools_kanban, tools_reminders, tools_time, tools_vault
from ultron.tools_common import board_path, vault_root

VIENNA = ZoneInfo("Europe/Vienna")
FIXED_NOW = datetime(2026, 12, 13, 19, 56, tzinfo=VIENNA)

SETTINGS = '%% kanban:settings\n{"kanban-plugin":"board","list-collapse":[false,false,false]}\n%%'
BOARD_HEAD = "---\nkanban-plugin: board\n---\n\nVorwort, das bleiben muss.\n\n"


class TempEnvCase(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(mock.patch.dict("ultron.config.settings", user_name="Alex"))
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "vault"
        self.root.mkdir()
        self.board = self.root / "Ultron" / "Board.md"
        self._env = mock.patch.dict(
            os.environ, {"ULTRON_VAULT": str(self.root), "ULTRON_BOARD": str(self.board)}
        )
        self._env.start()

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def write_board(self, text: str) -> None:
        self.board.parent.mkdir(parents=True, exist_ok=True)
        self.board.write_text(text, encoding="utf-8")


class VaultTests(TempEnvCase):
    def setUp(self) -> None:
        super().setUp()
        self.write("Map.md", "---\ntype: hub\n---\n# Kontext\n\n## 02 · Technik & Interview\n")
        self.write("Technik/Ultron.md", "---\ntype: wissen\nbereich: Technik\naktualisiert: 2026-01-01\n---\n# Ultron\n\nEigener Sprachassistent.\n")
        self.write("Ideen/Idee.md", "---\ntype: idee\n---\n# Eine Idee\n\nGedanke über Cafés.\n")
        self.write(".obsidian/versteckt.md", "Cafés im Geheimordner\n")
        self.write(".trash/weg.md", "Cafés im Papierkorb\n")
        self.secret_outside = Path(self._tmp.name) / "geheim.md"
        self.secret_outside.write_text("nicht lesen\n", encoding="utf-8")

    def test_read_rejects_traversal_absolute_and_non_md(self) -> None:
        for bad in ["../geheim.md", "Technik/../../geheim.md", str(self.secret_outside), "/etc/passwd"]:
            with self.subTest(path=bad):
                self.assertTrue(tools_vault.vault_read(bad).startswith("Fehler"))
        self.assertTrue(tools_vault.vault_read("Technik/Ultron.txt").startswith("Fehler"))
        self.assertNotIn("nicht lesen", tools_vault.vault_read("../geheim.md"))

    def test_read_rejects_symlink_leaving_vault(self) -> None:
        link = self.root / "link.md"
        os.symlink(self.secret_outside, link)
        self.assertTrue(tools_vault.vault_read("link.md").startswith("Fehler"))

    def test_read_returns_note_and_truncates(self) -> None:
        self.assertIn("Eigener Sprachassistent.", tools_vault.vault_read("Technik/Ultron.md"))
        self.write("Lang.md", "x" * 7000)
        out = tools_vault.vault_read("Lang.md")
        self.assertIn("gekürzt", out)
        self.assertLess(len(out), 6200)

    def test_overview_reads_map(self) -> None:
        self.assertIn("## 02", tools_vault.vault_overview())

    def test_search_case_insensitive_and_skips_hidden_dirs(self) -> None:
        out = tools_vault.vault_search("CAFÉS")
        self.assertIn("Ideen/Idee.md", out)
        self.assertNotIn("versteckt", out)
        self.assertNotIn("Papierkorb", out)

    def test_search_limit_and_empty_query(self) -> None:
        self.write("Ideen/A.md", "# A\nUltron\n")
        self.write("Ideen/B.md", "# B\nUltron\n")
        out = tools_vault.vault_search("ultron", limit=1)
        self.assertIn("1 Treffer", out)
        self.assertTrue(tools_vault.vault_search("  ").startswith("Fehler"))

    def test_append_to_existing_bumps_aktualisiert(self) -> None:
        with mock.patch.object(tools_vault, "local_now", return_value=FIXED_NOW):
            out = tools_vault.vault_append("Technik/Ultron.md", "Board ist dazugekommen.")
        self.assertIn("Ergänzt", out)
        text = (self.root / "Technik/Ultron.md").read_text(encoding="utf-8")
        self.assertIn("aktualisiert: 2026-12-13", text)
        self.assertTrue(text.endswith("- (2026-12-13) Board ist dazugekommen.\n"))

    def test_append_creates_new_technik_note_with_frontmatter(self) -> None:
        with mock.patch.object(tools_vault, "local_now", return_value=FIXED_NOW):
            out = tools_vault.vault_append("Technik/Wake-Word", "Porcupine oder Vosk testen.")
        self.assertIn("angelegt", out)
        text = (self.root / "Technik/Wake-Word.md").read_text(encoding="utf-8")
        self.assertIn("type: wissen\nbereich: Technik\naktualisiert: 2026-12-13", text)
        self.assertIn("# Wake-Word", text)
        self.assertIn("- (2026-12-13) Porcupine oder Vosk testen.", text)

    def test_append_creates_idea_with_idea_frontmatter(self) -> None:
        with mock.patch.object(tools_vault, "local_now", return_value=FIXED_NOW):
            tools_vault.vault_append("Ideen/Neue Idee.md", "Kurz skizziert.")
        text = (self.root / "Ideen/Neue Idee.md").read_text(encoding="utf-8")
        self.assertIn("type: idee\nstatus: Gedanke", text)
        self.assertIn("von: Alex\ndatum: 2026-12-13", text)
        self.assertIn("tags:\n  - idee", text)

    def test_append_new_note_only_under_ideen_or_technik(self) -> None:
        out = tools_vault.vault_append("Startup/Geheim.md", "Text")
        self.assertTrue(out.startswith("Fehler"))
        self.assertFalse((self.root / "Startup/Geheim.md").exists())

    def test_canonical_folder_cannot_overwrite_existing_note_or_board(self):
        existing = self.root / "Ideen/Idee.md"
        before = existing.read_bytes()
        self.assertIn("Ergänzt", tools_vault.vault_append("ideen/Idee", "Ergänzung"))
        self.assertTrue(existing.read_bytes().startswith(before))
        with mock.patch.dict(os.environ, ULTRON_BOARD=str(existing)):
            self.assertIn("Fehler", tools_vault.vault_append("ideen/Idee", "Blockiert"))
        self.assertNotIn("Blockiert", existing.read_text())

    def test_reject_internal_traversal_and_redirects(self):
        secret = self.write("settings.txt", "private")
        (self.root / "link.md").symlink_to(secret)
        (self.root / "Ideen/other").symlink_to(self.root)
        for path in ["Ideen/../New.md", "Ideen/other/New.md", "link.md", "Ideen/A\n# B.md"]:
            self.assertIn("Fehler", tools_vault.vault_append(path, "Test"))
        self.assertIn("Fehler", tools_vault.vault_read("link.md"))
        self.assertEqual(secret.read_text(), "private")
        self.assertFalse((self.root / "New.md").exists())

    def test_append_rejects_traversal(self) -> None:
        self.assertTrue(tools_vault.vault_append("../evil.md", "x").startswith("Fehler"))
        self.assertTrue(tools_vault.vault_append("Technik/../../evil.md", "x").startswith("Fehler"))
        self.assertFalse((Path(self._tmp.name) / "evil.md").exists())

    def test_append_refuses_secrets(self) -> None:
        for text in [
            "password: hunter2",
            "Mein Passwort ist geheim",
            "api key vergessen",
            "token abcdefghijklmnopqrstuvwxyz0123456789ABCD",
        ]:
            with self.subTest(text=text):
                self.assertTrue(tools_vault.vault_append("Technik/Ultron.md", text).startswith("Fehler"))

    def test_append_refuses_board_file(self) -> None:
        self.write_board("---\nkanban-plugin: board\n---\n")
        out = tools_vault.vault_append("Ultron/Board.md", "Notiz")
        self.assertTrue(out.startswith("Fehler"))

    def test_vault_root_is_env_configurable(self) -> None:
        self.assertEqual(vault_root(), self.root)
        self.assertEqual(board_path(), self.board)


class KanbanTests(TempEnvCase):
    def lines(self) -> list[str]:
        return self.board.read_text(encoding="utf-8").split("\n")

    def test_relative_board_cannot_escape(self):
        outside = Path(self._tmp.name) / "outside.md"
        (self.root / "board.md").symlink_to(outside)
        for name in ["../outside.md", "board.md", ".obsidian/private.md"]:
            with mock.patch.dict(os.environ, ULTRON_BOARD=name):
                self.assertIn("Fehler", tools_kanban.kanban_add("Test"))
        self.assertFalse(outside.exists())

    def test_crlf_and_completed_column(self):
        self.write_board("## Aufgaben\r\n\r\n## In Bearbeitung\r\n\r\n## Fertig\r\n\r\n- [ ] Alt\r\n")
        tools_kanban.kanban_add("Neu", "Fertig")
        tools_kanban.kanban_done("Alt")
        self.assertEqual(
            self.board.read_bytes(),
            b"## Aufgaben\r\n\r\n## In Bearbeitung\r\n\r\n## Fertig\r\n\r\n- [x] Alt\r\n- [x] Neu\r\n",
        )
        self.assertIn("Fehler", tools_kanban.kanban_add("Test @{2026-02-31}"))

    def test_add_creates_board_from_template(self) -> None:
        out = tools_kanban.kanban_add("Bitwarden-CLI anmelden")
        self.assertIn("Hinzugefügt zu Aufgaben", out)
        text = self.board.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\nkanban-plugin: board\n---\n"))
        self.assertIn("## Aufgaben\n\n- [ ] Bitwarden-CLI anmelden\n", text)
        self.assertIn("## In Bearbeitung", text)
        self.assertIn("## Fertig", text)
        self.assertIn(SETTINGS, text)

    def test_add_with_due_and_duplicate_check(self) -> None:
        tools_kanban.kanban_add("Steuer machen", due="2026-12-20")
        self.assertIn("- [ ] Steuer machen @{2026-12-20}", self.board.read_text(encoding="utf-8"))
        self.assertIn("Gibt es schon", tools_kanban.kanban_add("steuer MACHEN"))

    def test_add_rejects_bad_due_and_unknown_column(self) -> None:
        self.assertTrue(tools_kanban.kanban_add("X", due="31.12.2026").startswith("Fehler"))
        self.assertTrue(tools_kanban.kanban_add("X", column="Irgendwo").startswith("Fehler"))
        self.assertTrue(tools_kanban.kanban_add("   ").startswith("Fehler"))

    def test_add_column_case_insensitive(self) -> None:
        tools_kanban.kanban_add("Startup-Call", column="in bearbeitung")
        self.assertIn("## In Bearbeitung\n\n- [ ] Startup-Call\n", self.board.read_text(encoding="utf-8"))

    def test_move_and_fuzzy_match(self) -> None:
        tools_kanban.kanban_add("Gmail und Outlook in Thunderbird einrichten")
        out = tools_kanban.kanban_move("thunderbird", "In Bearbeitung")
        self.assertIn("Verschoben nach In Bearbeitung", out)
        text = self.board.read_text(encoding="utf-8")
        self.assertIn("## In Bearbeitung\n\n- [ ] Gmail und Outlook in Thunderbird einrichten\n", text)
        self.assertNotIn("## Aufgaben\n\n- [ ] Gmail", text)

    def test_stale_board_edit_cannot_erase_another_update(self):
        self.write_board("## Aufgaben\n")
        original = tools_kanban._load()
        self.write_board("## Aufgaben\n- [ ] Other edit\n")
        with mock.patch.object(tools_kanban, "_load", return_value=original):
            self.assertIn("Fehler", tools_kanban.kanban_add("Stale edit"))
        self.assertEqual(self.board.read_text(), "## Aufgaben\n- [ ] Other edit\n")

    def test_indented_task_details_follow_move(self):
        self.write_board(
            "## Aufgaben\n- [ ] Plan\n  Details\n  - Subtask\n\n## In Bearbeitung\n\n## Fertig\n\n"
        )
        tools_kanban.kanban_add("Another")
        tools_kanban.kanban_move("Plan", "In Bearbeitung")
        self.assertIn("## In Bearbeitung\n\n- [ ] Plan\n  Details\n  - Subtask\n", self.board.read_text())
        self.assertEqual(self.board.read_text().count("Details"), 1)

    def test_move_same_column_is_noop(self) -> None:
        tools_kanban.kanban_add("Wake-Word testen")
        self.assertIn("schon in Aufgaben", tools_kanban.kanban_move("wake-word", "Aufgaben"))
        # Alter Name als Alias: gleiche Spalte, also keine Änderung.
        self.assertIn("schon in Aufgaben", tools_kanban.kanban_move("wake-word", "Backlog"))

    def test_ambiguity_returns_candidates_not_guess(self) -> None:
        tools_kanban.kanban_add("Bitwarden-CLI anmelden")
        tools_kanban.kanban_add("Bitwarden-Tresor aufräumen")
        before = self.board.read_text(encoding="utf-8")
        out = tools_kanban.kanban_done("bitwarden")
        self.assertIn("Mehrdeutig", out)
        self.assertIn("Bitwarden-CLI anmelden", out)
        self.assertIn("Bitwarden-Tresor aufräumen", out)
        self.assertEqual(before, self.board.read_text(encoding="utf-8"))

    def test_exact_text_resolves_ambiguity(self) -> None:
        tools_kanban.kanban_add("Test")
        tools_kanban.kanban_add("Test der Lautstärke")
        self.assertIn("Erledigt: Test", tools_kanban.kanban_done("Test"))

    def test_done_moves_and_checks(self) -> None:
        tools_kanban.kanban_add("Wake-Word „Ultron“ testen")
        self.assertIn("Erledigt", tools_kanban.kanban_done("wake-word"))
        text = self.board.read_text(encoding="utf-8")
        self.assertIn("## Fertig\n\n- [x] Wake-Word „Ultron“ testen", text)
        self.assertIn("Schon erledigt", tools_kanban.kanban_done("Wake-Word"))

    def test_remove_and_not_found(self) -> None:
        tools_kanban.kanban_add("Weg damit")
        self.assertIn("Entfernt", tools_kanban.kanban_remove("weg damit"))
        self.assertNotIn("Weg damit", self.board.read_text(encoding="utf-8"))
        self.assertIn("Keine Aufgabe", tools_kanban.kanban_remove("gibt es nicht"))

    def test_other_content_preserved_exactly(self) -> None:
        body = (
            BOARD_HEAD
            + "## Aufgaben\n\n- [ ] Alpha\n- [ ] Beta @{2026-12-30}\n\n"
            + "## In Bearbeitung\n\n- [ ] Gamma\n\n"
            + "## Fertig\n\n- [x] Delta\n\n" + SETTINGS + "\n"
        )
        self.write_board(body)
        tools_kanban.kanban_move("Alpha", "In Bearbeitung")
        tools_kanban.kanban_done("Gamma")
        tools_kanban.kanban_remove("Beta")
        tools_kanban.kanban_add("Epsilon", column="Heute")  # alter Name -> Aufgaben
        after = self.board.read_text(encoding="utf-8")
        # Frontmatter, Vorwort und Einstellungsblock bleiben byte-genau erhalten.
        self.assertTrue(after.startswith("---\nkanban-plugin: board\n---\n\nVorwort, das bleiben muss.\n\n"))
        self.assertTrue(after.endswith(SETTINGS + "\n"))
        # Alle Überschriften bleiben in derselben Reihenfolge.
        headers = [ln for ln in after.split("\n") if ln.startswith("## ")]
        self.assertEqual(headers, ["## Aufgaben", "## In Bearbeitung", "## Fertig"])
        # Inhalt der Spalten nach den Operationen.
        self.assertIn("## Aufgaben\n\n- [ ] Epsilon\n", after)
        self.assertIn("## In Bearbeitung\n\n- [ ] Alpha\n", after)
        self.assertIn("- [x] Gamma", after)
        self.assertIn("- [x] Delta", after)
        self.assertNotIn("Beta", after)

    def test_list_and_column_filter(self) -> None:
        tools_kanban.kanban_add("Eins")
        tools_kanban.kanban_add("Zwei", due="2026-12-20")
        out = tools_kanban.kanban_list()
        self.assertIn("Aufgaben (2):", out)
        self.assertIn("- Zwei (fällig 2026-12-20)", out)
        only = tools_kanban.kanban_list("aufgaben")
        self.assertIn("Eins", only)
        self.assertIn("Fertig (leer)", out)
        self.assertTrue(tools_kanban.kanban_list("Nope").startswith("Fehler"))

    def test_list_without_board(self) -> None:
        self.assertIn("leer", tools_kanban.kanban_list())

    def test_next_priority(self) -> None:
        self.write_board(
            BOARD_HEAD
            + "## Aufgaben\n\n- [ ] Später @{2026-12-30}\n- [ ] Früh @{2026-12-15}\n- [ ] Ohne Datum\n\n"
            + "## In Bearbeitung\n\n- [ ] Laufend\n\n## Fertig\n\n- [x] Erledigt schon\n\n" + SETTINGS + "\n"
        )
        self.assertIn("Als Nächstes: Laufend", tools_kanban.kanban_next())
        tools_kanban.kanban_move("Laufend", "Aufgaben")
        self.assertIn("Als Nächstes: Früh (fällig 2026-12-15)", tools_kanban.kanban_next())
        tools_kanban.kanban_done("Früh")
        tools_kanban.kanban_done("Später")
        self.assertIn("Als Nächstes: Ohne Datum", tools_kanban.kanban_next())
        tools_kanban.kanban_done("Ohne Datum")
        self.assertIn("Als Nächstes: Laufend", tools_kanban.kanban_next())
        tools_kanban.kanban_done("Laufend")
        self.assertIn("Nichts offen", tools_kanban.kanban_next())

    def test_add_with_relative_due(self) -> None:
        with mock.patch.object(tools_kanban, "local_now", return_value=FIXED_NOW):
            out = tools_kanban.kanban_add("Morgen-Aufgabe", due="morgen")
        self.assertIn("2026-12-14", out)


LEGACY_BOARD = (
    "---\nkanban-plugin: board\n---\n\nVorwort, das bleiben muss.\n\n"
    "## Backlog\n\n- [ ] Alpha\n  Details zu Alpha\n- [ ] Beta @{2026-12-30}\n\n"
    "## Heute\n\n- [ ] Gamma\n\n"
    "## In Arbeit\n\n- [ ] Delta\n\n"
    "## Erledigt\n\n- [x] Epsilon\n\n"
    '%% kanban:settings\n{"kanban-plugin":"board","list-collapse":[true,false,false,true]}\n%%\n'
)


class MigrationTests(TempEnvCase):
    def test_legacy_board_becomes_three_columns(self) -> None:
        self.write_board(LEGACY_BOARD)
        tools_kanban.kanban_list()  # Laden löst die Umstellung aus
        self.assertEqual(
            self.board.read_text(encoding="utf-8"),
            "---\nkanban-plugin: board\n---\n\nVorwort, das bleiben muss.\n\n"
            "## Aufgaben\n\n- [ ] Alpha\n  Details zu Alpha\n- [ ] Beta @{2026-12-30}\n- [ ] Gamma\n\n"
            "## In Bearbeitung\n\n- [ ] Delta\n\n"
            "## Fertig\n\n- [x] Epsilon\n\n"
            '%% kanban:settings\n{"kanban-plugin":"board","list-collapse":[true,false,true]}\n%%\n',
        )

    def test_migration_keeps_every_card_order_and_checkbox(self) -> None:
        self.write_board(LEGACY_BOARD)
        before = [ln for ln in LEGACY_BOARD.split("\n") if ln.startswith("- [") or ln.startswith("  ")]
        tools_kanban.kanban_list()
        after = [ln for ln in self.board.read_text(encoding="utf-8").split("\n") if ln.startswith("- [") or ln.startswith("  ")]
        self.assertEqual(before, after)
        self.assertIn("- [x] Epsilon", after)

    def test_migration_is_idempotent(self) -> None:
        self.write_board(LEGACY_BOARD)
        self.assertTrue(tools_kanban.migrate_board())
        once = self.board.read_bytes()
        self.assertFalse(tools_kanban.migrate_board())
        self.assertEqual(self.board.read_bytes(), once)
        tools_kanban.kanban_list()
        self.assertEqual(self.board.read_bytes(), once)

    def test_migrated_board_still_works(self) -> None:
        self.write_board(LEGACY_BOARD)
        self.assertIn("Erledigt: Alpha", tools_kanban.kanban_done("Alpha"))
        text = self.board.read_text(encoding="utf-8")
        self.assertIn("## Fertig\n\n- [x] Epsilon\n- [x] Alpha", text)
        self.assertNotIn("Backlog", text)

    def test_crlf_legacy_board_keeps_crlf(self) -> None:
        self.write_board("## Backlog\r\n\r\n- [ ] A\r\n\r\n## Erledigt\r\n\r\n- [x] B\r\n")
        tools_kanban.kanban_list()
        data = self.board.read_bytes()
        self.assertNotIn(b"Backlog", data)
        self.assertEqual(data.count(b"\n"), data.count(b"\r\n"))
        self.assertIn(b"## Aufgaben\r\n\r\n- [ ] A\r\n\r\n## In Bearbeitung", data)
        self.assertIn(b"## Fertig\r\n\r\n- [x] B\r\n", data)

    def test_unknown_column_is_merged_into_aufgaben(self) -> None:
        self.write_board("## Später\n\n- [ ] Irgendwann\n\n## Fertig\n")
        tools_kanban.kanban_list()
        text = self.board.read_text(encoding="utf-8")
        self.assertIn("## Aufgaben\n\n- [ ] Irgendwann\n", text)
        self.assertNotIn("Später", text)

    def test_broken_settings_block_is_left_alone(self) -> None:
        broken = "## Backlog\n\n- [ ] A\n\n%% kanban:settings\n{kaputt\n%%\n"
        self.write_board(broken)
        self.assertFalse(tools_kanban.migrate_board())
        self.assertEqual(self.board.read_text(encoding="utf-8"), broken)

    def test_aliases_map_old_names_to_new_columns(self) -> None:
        for old, new in [("Backlog", "Aufgaben"), ("heute", "Aufgaben"),
                         ("IN ARBEIT", "In Bearbeitung"), ("Erledigt", "Fertig")]:
            with self.subTest(old=old):
                out = tools_kanban.kanban_add(f"Task {old}", column=old)
                self.assertIn(f"Hinzugefügt zu {new}", out)
        text = self.board.read_text(encoding="utf-8")
        self.assertIn("- [x] Task Erledigt", text)
        self.assertIn("## Aufgaben\n\n- [ ] Task Backlog\n- [ ] Task heute", text)
        self.assertTrue(tools_kanban.kanban_list("Erledigt").startswith("Fertig"))

    def test_move_accepts_old_names(self) -> None:
        tools_kanban.kanban_add("Wechsel")
        tools_kanban.kanban_move("Wechsel", "In Arbeit")
        self.assertIn("## In Bearbeitung\n\n- [ ] Wechsel\n", self.board.read_text(encoding="utf-8"))
        self.assertIn("Verschoben nach Aufgaben", tools_kanban.kanban_move("Wechsel", "Heute"))
        self.assertIn("## Aufgaben\n\n- [ ] Wechsel\n", self.board.read_text(encoding="utf-8"))


class ReminderTests(TempEnvCase):
    def completed(self, rc: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(args=[], returncode=rc, stdout=stdout, stderr=stderr)

    def test_dst_and_offset(self):
        now = datetime(2026, 3, 29, 1, 30, tzinfo=VIENNA)
        with self.assertRaises(ValueError):
            tools_reminders.target_from_at("02:30", now)
        for at in ("03:30", "2026-03-29T01:30:00Z"):
            target = tools_reminders.target_from_at(at, now)
            self.assertEqual(tools_reminders.minutes_until(target, now), 60)
        with mock.patch.object(tools_reminders, "local_now", return_value=now), \
                mock.patch.object(tools_reminders, "_run", return_value=self.completed()):
            self.assertIn("03:30", tools_reminders.reminder_set("Tee", in_minutes=60))

    def test_real_omarchy_time_field(self):
        self.assertEqual(tools_reminders._entry_text({"message": "Tee", "at": 12345, "atTime": "8:15"}),
                         "8:15: Tee")

    def test_hhmm_today_or_tomorrow(self) -> None:
        self.assertEqual(
            tools_reminders.target_from_at("20:30", FIXED_NOW),
            datetime(2026, 12, 13, 20, 30, tzinfo=VIENNA),
        )
        self.assertEqual(
            tools_reminders.target_from_at("07:15", FIXED_NOW),
            datetime(2026, 12, 14, 7, 15, tzinfo=VIENNA),
        )

    def test_iso_and_past_iso(self) -> None:
        self.assertEqual(
            tools_reminders.target_from_at("2026-12-14T08:00", FIXED_NOW),
            datetime(2026, 12, 14, 8, 0, tzinfo=VIENNA),
        )
        with self.assertRaises(ValueError):
            tools_reminders.target_from_at("2026-12-01T08:00", FIXED_NOW)
        with self.assertRaises(ValueError):
            tools_reminders.target_from_at("25:00", FIXED_NOW)
        with self.assertRaises(ValueError):
            tools_reminders.target_from_at("kaffee", FIXED_NOW)

    def test_minutes_round_up_and_min_one(self) -> None:
        self.assertEqual(tools_reminders.minutes_until(FIXED_NOW.replace(minute=57, second=0), FIXED_NOW), 1)
        self.assertEqual(tools_reminders.minutes_until(FIXED_NOW.replace(minute=58, second=30), FIXED_NOW), 3)
        self.assertEqual(tools_reminders.minutes_until(FIXED_NOW, FIXED_NOW), 1)

    def test_reminder_set_in_minutes_uses_argv_list(self) -> None:
        with mock.patch.object(tools_reminders, "local_now", return_value=FIXED_NOW), mock.patch.object(
            tools_reminders.subprocess, "run", return_value=self.completed()
        ) as run:
            out = tools_reminders.reminder_set("Tee trinken", in_minutes=15)
        args, kwargs = run.call_args
        self.assertEqual(args[0], ["omarchy", "reminder", "15", "Tee trinken"])
        self.assertNotIn("shell", kwargs)
        self.assertIn("20:11 Uhr (in 15 Min)", out)

    def test_reminder_set_at_converts_and_confirms(self) -> None:
        with mock.patch.object(tools_reminders, "local_now", return_value=FIXED_NOW), mock.patch.object(
            tools_reminders.subprocess, "run", return_value=self.completed()
        ) as run:
            out = tools_reminders.reminder_set("Meeting", at="20:30")
        self.assertEqual(run.call_args[0][0], ["omarchy", "reminder", "34", "Meeting"])
        self.assertIn("20:30 Uhr (in 34 Min)", out)
        with mock.patch.object(tools_reminders, "local_now", return_value=FIXED_NOW), mock.patch.object(
            tools_reminders.subprocess, "run", return_value=self.completed()
        ):
            self.assertIn("morgen 07:15", tools_reminders.reminder_set("Früh", at="07:15"))

    def test_reminder_set_validation(self) -> None:
        with mock.patch.object(tools_reminders.subprocess, "run") as run:
            self.assertTrue(tools_reminders.reminder_set("x").startswith("Fehler"))
            self.assertTrue(tools_reminders.reminder_set("x", in_minutes=5, at="10:00").startswith("Fehler"))
            self.assertTrue(tools_reminders.reminder_set("x", in_minutes=0).startswith("Fehler"))
            self.assertTrue(tools_reminders.reminder_set("x", in_minutes=10**6).startswith("Fehler"))
            self.assertTrue(tools_reminders.reminder_set("", in_minutes=5).startswith("Fehler"))
            self.assertTrue(tools_reminders.reminder_set("-rf", in_minutes=5).startswith("Fehler"))
            run.assert_not_called()

    def test_reminder_set_reports_omarchy_failure(self) -> None:
        with mock.patch.object(tools_reminders, "local_now", return_value=FIXED_NOW), mock.patch.object(
            tools_reminders.subprocess, "run", return_value=self.completed(1, "", "kaputt")
        ):
            self.assertIn("kaputt", tools_reminders.reminder_set("x", in_minutes=5))

    def test_reminder_missing_binary(self) -> None:
        with mock.patch.object(tools_reminders.subprocess, "run", side_effect=FileNotFoundError):
            self.assertIn("nicht gefunden", tools_reminders.reminder_list())

    def test_reminder_list_parses_json(self) -> None:
        payload = '{"count":1,"active":true,"reminders":[{"message":"Tee","time":"20:11"}]}'
        with mock.patch.object(tools_reminders.subprocess, "run", return_value=self.completed(0, payload)) as run:
            out = tools_reminders.reminder_list()
        self.assertEqual(run.call_args[0][0], ["omarchy", "reminder", "show", "--json"])
        self.assertIn("1 Erinnerung", out)
        self.assertIn("20:11: Tee", out)

    def test_reminder_list_empty_and_clear(self) -> None:
        with mock.patch.object(tools_reminders.subprocess, "run", return_value=self.completed(0, '{"count":0,"reminders":[]}')):
            self.assertEqual(tools_reminders.reminder_list(), "Keine Erinnerungen aktiv.")
        with mock.patch.object(tools_reminders.subprocess, "run", return_value=self.completed(0)) as run:
            self.assertIn("gelöscht", tools_reminders.reminder_clear())
        self.assertEqual(run.call_args[0][0], ["omarchy", "reminder", "clear"])


class TimeTests(TempEnvCase):
    def test_now_format(self) -> None:
        with mock.patch.dict(os.environ, {"TZ": ""}):
            out = tools_time.now()
        self.assertRegex(out, r"^(Montag|Dienstag|Mittwoch|Donnerstag|Freitag|Samstag|Sonntag), \d{2}\.\d{2}\.\d{4}, \d{2}:\d{2} Uhr \(")

    def test_time_report_rejects_bad_period(self) -> None:
        self.assertTrue(tools_time.time_report("monat").startswith("Fehler"))

    def test_time_report_success_and_failure(self) -> None:
        ok = subprocess.CompletedProcess(args=[], returncode=0, stdout="Heute: 3h\n", stderr="")
        with mock.patch.object(tools_time.subprocess, "run", return_value=ok) as run:
            self.assertEqual(tools_time.time_report("week"), "Heute: 3h")
        cmd = run.call_args[0][0]
        self.assertIn("ultron.timereport", cmd)
        self.assertEqual(cmd[cmd.index("--period") + 1], "week")
        self.assertIn("--short", cmd)
        bad = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="boom")
        with mock.patch.object(tools_time.subprocess, "run", return_value=bad):
            self.assertEqual(tools_time.time_report(), tools_time.NOT_AVAILABLE)
        with mock.patch.object(tools_time.subprocess, "run", side_effect=FileNotFoundError):
            self.assertEqual(tools_time.time_report(), tools_time.NOT_AVAILABLE)


if __name__ == "__main__":
    unittest.main()
