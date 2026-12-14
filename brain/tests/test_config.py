import os
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from ultron import brain, config, tools_common, tools_kanban, tools_vault


class ConfigTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "config.toml"

    def test_defaults_disable_private_notes(self):
        defaults = config.load(self.path)
        self.assertIn("You are Ultron", brain.persona(defaults))
        self.assertNotIn("Address the user", brain.persona(defaults))
        with patch.dict(os.environ, {}, clear=True), patch.dict(config.settings, defaults):
            for result in (tools_vault.vault_search("hello"), tools_vault.vault_overview(),
                           tools_vault.vault_append("a.md", "text")):
                self.assertIn("vault_path", result)
            os.environ["HOME"] = str(self.path.parent)
            self.assertIn("leer", tools_kanban.kanban_list())
            self.assertIn("Hinzugefügt", tools_kanban.kanban_add("Ohne Vault"))
            self.assertEqual(tools_common.board_path(), self.path.parent / ".local/share/ultron/board.md")

    def test_readme_defaults_match_installed_config(self):
        readme = Path(__file__).resolve().parents[2] / "README.md"
        example = readme.read_text().split("```toml\n", 1)[1].split("```", 1)[0]
        self.assertEqual(tomllib.loads(example), tomllib.loads(config.DEFAULTS))

    def test_persona(self):
        self.path.write_text('assistant_name="Nova"\nuser_name="Alex"\naddress="Captain"\nlanguages=["English"]')
        prompt = brain.persona(config.load(self.path))
        for value in ("Nova", "Alex", "Captain", "speaks, English."):
            self.assertIn(value, prompt)

    def test_invalid_languages_fall_back(self):
        self.path.write_text('languages="English"')
        with self.assertLogs(level="WARNING"):
            self.assertEqual(config.load(self.path)["languages"], ["German", "English"])

    def test_board_and_overrides(self):
        with patch.dict(config.settings, vault_path="/notes", board_path="Tasks.md"), patch.dict(os.environ, {}, clear=True):
            self.assertEqual(tools_common.board_path(), Path("/notes/Tasks.md"))
            os.environ["ULTRON_VAULT"] = "/other"
            self.assertEqual(tools_common.board_path(), Path("/other/Tasks.md"))
            os.environ["ULTRON_BOARD"] = "/board.md"
            self.assertEqual(tools_common.board_path(), Path("/board.md"))
