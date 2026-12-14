import json
import os
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ultron import board_server as server, config, tools_kanban as kanban
from ultron.tools_common import board_path


class BoardStorageTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.data = self.home / "data"
        self.vault = self.home / "vault"
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), XDG_DATA_HOME=str(self.data),
                                     ULTRON_BOARD="", ULTRON_VAULT=""))
        self.enterContext(patch.dict(config.settings, board_path="", vault_path=str(self.vault)))
        self.path = self.data / "ultron/board.md"

    def test_import_migrates_destination_only(self):
        legacy = self.vault / "Ultron/Board.md"
        legacy.parent.mkdir(parents=True)
        source = b"## Backlog\r\n\r\n- [ ] A\r\n\r\n## Erledigt\r\n\r\n- [x] B\r\n"
        legacy.write_bytes(source)
        before = legacy.stat().st_mtime_ns
        config.settings["board_path"] = "Ultron/Board.md"
        self.assertEqual(board_path(), self.path)
        self.assertTrue(kanban.migrate_board())
        self.assertIn(b"## Aufgaben\r\n\r\n- [ ] A", self.path.read_bytes())
        self.assertIn(b"## Fertig\r\n\r\n- [x] B", self.path.read_bytes())
        kanban.kanban_remove("A")
        self.assertFalse(kanban.migrate_board())
        self.assertNotIn("- [ ] A", self.path.read_text())
        self.assertEqual(legacy.read_bytes(), source)
        self.assertEqual(legacy.stat().st_mtime_ns, before)

    def test_paths_and_port(self):
        config.settings["vault_path"] = ""
        for value in ("~/custom.md", str(self.home / "custom.md")):
            config.settings["board_path"] = value
            self.assertEqual(board_path(), self.home / "custom.md")
        path = self.home / "config.toml"
        path.write_text("board_port = 8811")
        self.assertEqual(config.load(path)["board_port"], 8811)
        for value in ("0", "65536", "true", "1.5"):
            path.write_text("board_port = " + value)
            with self.assertLogs(level="WARNING"):
                self.assertEqual(config.load(path)["board_port"], 7655)

    def test_no_symlinks_directories_or_fifos(self):
        target = self.home / "private"
        target.write_text("## Backlog\n- [ ] Secret")
        self.path.parent.mkdir(parents=True)
        self.path.symlink_to(target)
        self.assertIn("Fehler", kanban.kanban_list())
        self.assertIn("Fehler", kanban.kanban_add("X"))
        self.assertEqual(target.read_text(), "## Backlog\n- [ ] Secret")
        self.path.unlink()
        os.mkfifo(self.path)
        self.assertIn("Fehler", kanban.kanban_list())
        self.path.unlink()
        self.path.mkdir()
        self.assertIn("Fehler", kanban.kanban_add("X"))
        link = self.home / "link"
        link.symlink_to(self.data)
        config.settings["board_path"] = str(link / "new.md")
        self.assertIn("Fehler", kanban.kanban_add("X"))
        self.assertFalse((self.data / "new.md").exists())

    def test_no_import_through_symlink(self):
        target = self.home / "private"
        target.write_text("## Backlog\n- [ ] Secret")
        legacy = self.vault / "Ultron/Board.md"
        legacy.parent.mkdir(parents=True)
        legacy.symlink_to(target)
        self.assertIn("leer", kanban.kanban_list())
        self.assertFalse(self.path.exists())


class BoardServerTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, ULTRON_BOARD=str(self.home / "board.md"), ULTRON_VAULT=""))
        self.server = self.enterContext(server.create_server(0))
        self.port = self.server.server_port
        self.enterContext(patch.dict(config.settings, board_port=self.port, vault_path=""))
        thread = threading.Thread(target=self.server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.port}"
        self.headers = {"Origin": self.url, "X-Ultron": "1", "Content-Type": "application/json"}

    def request(self, method, path, body=None, headers=None, status=200):
        client = HTTPConnection("127.0.0.1", self.port, timeout=2)
        try:
            client.request(method, path, body, headers or {})
            response = client.getresponse()
            result = response.read()
            self.assertEqual(response.status, status, result)
            self.assertIsNone(response.getheader("Access-Control-Allow-Origin"))
            return response, result
        finally:
            client.close()

    def post(self, action, status=200, **data):
        return self.request("POST", "/api/" + action, json.dumps(data), self.headers, status)

    def cards(self, index):
        return json.loads(self.request("GET", "/api/board")[1])["columns"][index]["cards"]

    def test_page_and_actions(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.assertIn(b"<title>Ultron Board</title>", self.request("GET", "/")[1])
        self.assertEqual(self.cards(0), [])
        self.post("add", text="Brief @{2026-12-24}")
        first = self.cards(0)[0]
        self.assertEqual(first["due"], "2026-12-24")
        self.assertEqual(first["text"], "Brief")
        self.post("edit", id=first["id"], text="Brief schreiben @{2026-12-25}")
        self.post("move", id=self.cards(0)[0]["id"], column="In Bearbeitung", position=0)
        self.post("done", id=self.cards(1)[0]["id"])
        done = self.cards(2)[0]
        self.assertTrue(done["checked"])
        self.assertEqual(done["due"], "2026-12-25")
        self.assertIn("Brief schreiben", kanban.kanban_list("Fertig"))
        self.post("move", id=done["id"], column="Aufgaben")
        self.assertFalse(self.cards(0)[0]["checked"])
        self.post("delete", id=self.cards(0)[0]["id"])
        self.assertEqual(self.cards(0), [])

    def test_move_within_column_and_preserve_continuation(self):
        board_path().write_text("## Aufgaben\n\n- [ ] A\n  Notiz\n- [ ] B\n- [ ] C\n")
        self.post("move", id=self.cards(0)[0]["id"], column="Aufgaben", position=1)
        self.assertEqual([it["text"] for it in self.cards(0)], ["B", "A", "C"])
        self.assertIn("- [ ] A\n  Notiz\n- [ ] C", board_path().read_text())
        self.post("move", id=self.cards(0)[2]["id"], column="Aufgaben", position=0)
        self.assertEqual([it["text"] for it in self.cards(0)], ["C", "B", "A"])
        self.post("move", id=self.cards(0)[0]["id"], column="Fertig", position=0)
        self.assertTrue(self.cards(2)[0]["checked"])

    def test_poll_and_stale_id_after_voice_edit(self):
        self.post("add", text="A")
        card = self.cards(0)[0]
        response, _ = self.request("GET", "/api/board")
        headers = {"If-None-Match": response.getheader("ETag")}
        self.request("GET", "/api/board", headers=headers, status=304)
        kanban.kanban_remove("A")
        kanban.kanban_add("B")
        self.request("GET", "/api/board", headers=headers)
        self.post("delete", id=card["id"], status=409)
        self.assertEqual(self.cards(0)[0]["text"], "B")

    def test_reject_foreign_requests_and_bad_payloads(self):
        self.request("GET", "/", headers={"Host": f"localhost:{self.port}"})
        for host in ("evil.com", "localhost", "127.0.0.1:1"):
            self.request("GET", "/api/board", headers={"Host": host}, status=403)
        for key, value, status in (
            ("Host", "evil.com", 403), ("Origin", "https://evil.com", 403),
            ("Origin", "null", 403), ("Origin", f"http://localhost:{self.port}", 403),
            ("X-Ultron", None, 403), ("X-Ultron", "0", 403),
            ("Content-Type", None, 415), ("Content-Type", "text/plain", 415),
            ("Transfer-Encoding", "chunked", 400), ("Content-Length", "-1", 400),
        ):
            headers = dict(self.headers)
            if value is None:
                headers.pop(key)
            else:
                headers[key] = value
            self.request("POST", "/api/add", '{"text":"X"}', headers, status)
        self.request("POST", "/api/add", "x" * (server.MAX_BODY + 1), self.headers, 413)
        for invalid in ("[", "null", "[]", '{"text": ["a"]}', '{"text":"\\ud800"}'):
            self.request("POST", "/api/add", invalid, self.headers, 400)
        for text in ("", "X" * 301, "X @{2026-02-31}"):
            self.post("add", text=text, status=400)
        self.assertFalse(board_path().exists())

    def test_launch_and_busy_port(self):
        with patch.object(server.shutil, "which", return_value="/bin/omarchy-launch-webapp"), \
                patch.object(server.subprocess, "Popen") as launch:
            self.assertIn("geöffnet", kanban.kanban_open())
            self.assertEqual(launch.call_args.args[0], ["/bin/omarchy-launch-webapp", self.url + "/"])
        with self.assertLogs(server.logger, "WARNING"):
            self.assertIsNone(server.start_board())

    def test_foreground_fallback(self):
        with patch.object(server, "_reachable", return_value=False), \
                patch.object(server, "create_server") as create, \
                patch.object(server.shutil, "which", return_value=None), \
                patch.object(server.subprocess, "Popen") as launch:
            self.assertIn("nicht erreichbar", kanban.kanban_open())
            create.assert_not_called()
            temporary = create.return_value.__enter__.return_value
            temporary.serve_forever.side_effect = KeyboardInterrupt
            server.open_board(foreground=True)
            create.assert_called_once_with(self.port)
            temporary.serve_forever.assert_called_once()
            self.assertEqual(launch.call_args.args[0], ["xdg-open", self.url + "/"])
