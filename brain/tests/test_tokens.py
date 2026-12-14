"""Tests für die Token-Auswertung. Läuft mit: uv run python -m unittest discover -s tests -p "test_tokens.py"

Alle Transkripte liegen in einem temporären Verzeichnis; der echte Cache (~/.cache/ultron) bleibt unberührt.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from ultron import tools_tokens as tt
from ultron.tools_tokens import Rec

VIENNA = ZoneInfo("Europe/Vienna")
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=VIENNA)  # Sonntag


def iso(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> str:
    """Lokale Wiener Zeit als UTC-ISO-Text, so wie Claude Code ihn schreibt."""
    local = datetime(year, month, day, hour, minute, tzinfo=VIENNA)
    return local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def claude_entry(ts: str, msg_id: str, model: str, usage: dict, *, session="sess-1", cwd="/x", req="req-1", sidechain=False):
    return {
        "type": "assistant",
        "timestamp": ts,
        "sessionId": session,
        "requestId": req,
        "cwd": cwd,
        "isSidechain": sidechain,
        "message": {"id": msg_id, "model": model, "role": "assistant", "content": "GEHEIM", "usage": usage},
    }


def usage(inp=0, out=0, cw=0, cr=0) -> dict:
    return {"input_tokens": inp, "output_tokens": out, "cache_creation_input_tokens": cw, "cache_read_input_tokens": cr}


def write_jsonl(path: Path, entries: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for entry in entries:
            fh.write(entry if isinstance(entry, str) else json.dumps(entry, ensure_ascii=False))
            fh.write("\n")


class TokenTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(mock.patch.object(tt, "project_dir", Path("/tmp/demo/.t3/projects/sample")))
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.claude = self.base / "claude" / "projects"
        self.codex = self.base / "codex" / "sessions"
        self.codex_archive = self.base / "codex" / "archived_sessions"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def report(self, period="today", detail="summary", now=NOW, cache=None, codex_roots=None):
        return tt.build_report(
            period,
            detail,
            now=now,
            claude_root=self.claude,
            codex_roots=codex_roots if codex_roots is not None else (self.codex, self.codex_archive),
            cache_path=cache,
        )


class DedupeTest(TokenTestCase):
    def test_same_message_and_request_counts_once_across_files(self):
        ts = iso(2026, 12, 13, 9, 0)
        entry = claude_entry(ts, "msg-1", "claude-haiku-5-5", usage(inp=10, out=5))
        # Streaming: gleiche Nachricht zweimal in derselben Datei, Sub-Agent mit gleicher ID in eigenem Ordner.
        write_jsonl(self.claude / "-tmp-demo--t3-projects-sample" / "s1.jsonl", [entry, entry])
        write_jsonl(
            self.claude / "-tmp-demo--t3-projects-sample" / "s1" / "subagents" / "agent-a.jsonl",
            [entry],
        )
        recs, files = tt.load_records(self.claude, (), None)
        self.assertEqual(files, 2)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0].inp, 10)
        self.assertEqual(recs[0].out, 5)

    def test_different_request_ids_are_kept(self):
        ts = iso(2026, 12, 13, 9, 0)
        a = claude_entry(ts, "msg-1", "claude-haiku-5-5", usage(out=5), req="req-a")
        b = claude_entry(ts, "msg-1", "claude-haiku-5-5", usage(out=7), req="req-b")
        write_jsonl(self.claude / "-tmp-demo--t3-projects-sample" / "s1.jsonl", [a, b])
        recs, _ = tt.load_records(self.claude, (), None)
        self.assertEqual(sum(r.out for r in recs), 12)

    def test_streaming_duplicate_keeps_largest_output(self):
        ts = iso(2026, 12, 13, 9, 0)
        early = claude_entry(ts, "msg-1", "claude-haiku-5-5", usage(inp=10, out=3))
        final = claude_entry(ts, "msg-1", "claude-haiku-5-5", usage(inp=10, out=40))
        write_jsonl(self.claude / "-tmp-demo--t3-projects-sample" / "s1.jsonl", [early, final])
        recs, _ = tt.load_records(self.claude, (), None)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0].out, 40)

    def test_non_assistant_lines_and_broken_json_are_ignored(self):
        ts = iso(2026, 12, 13, 9, 0)
        user = {"type": "user", "timestamp": ts, "message": {"role": "user", "content": "GEHEIM"}}
        write_jsonl(
            self.claude / "-tmp-demo--t3-projects-sample" / "s1.jsonl",
            [user, "{kaputt", claude_entry(ts, "msg-9", "claude-haiku-5-5", usage(out=4))],
        )
        recs, _ = tt.load_records(self.claude, (), None)
        self.assertEqual(len(recs), 1)


class PeriodTest(TokenTestCase):
    def setUp(self) -> None:
        super().setUp()
        folder = self.claude / "-tmp-demo--t3-projects-sample"
        write_jsonl(
            folder / "s1.jsonl",
            [
                claude_entry(iso(2026, 12, 12, 23, 30), "m-yesterday", "claude-haiku-5-5", usage(out=1000)),
                claude_entry(iso(2026, 12, 13, 0, 1), "m-today-1", "claude-haiku-5-5", usage(out=2000)),
                claude_entry(iso(2026, 12, 13, 23, 59), "m-today-2", "claude-haiku-5-5", usage(out=3000)),
                claude_entry(iso(2026, 12, 14, 0, 1), "m-tomorrow", "claude-haiku-5-5", usage(out=4000)),
                claude_entry(iso(2026, 12, 7, 8, 0), "m-monday-before", "claude-haiku-5-5", usage(out=500_000)),
            ],
        )

    def test_today_is_local_midnight_to_midnight(self):
        text = self.report("today", "models")
        self.assertIn("Haiku: 5 Tausend Tokens", text)

    def test_yesterday(self):
        self.assertIn("Haiku: 1 Tausend Tokens", self.report("yesterday", "models"))

    def test_week_starts_monday(self):
        # Montag 07.12. 08:00 zählt, Samstag 12.12. 23:30 nicht mehr als "heute", aber in der Woche.
        self.assertIn("Haiku: 506 Tausend Tokens", self.report("week", "models"))

    def test_all_contains_everything(self):
        self.assertIn("Haiku: 510 Tausend Tokens", self.report("all", "models"))

    def test_week_bounds_on_sunday_and_monday(self):
        start, end = tt.period_bounds("week", NOW)
        self.assertEqual(datetime.fromtimestamp(start, VIENNA).date().isoformat(), "2026-12-07")
        start, _ = tt.period_bounds("week", datetime(2026, 12, 14, 9, 0, tzinfo=VIENNA))
        self.assertEqual(datetime.fromtimestamp(start, VIENNA).date().isoformat(), "2026-12-14")

    def test_no_usage_in_period(self):
        now = datetime(2026, 1, 5, 12, 0, tzinfo=VIENNA)
        self.assertEqual(self.report("month", "summary", now=now), "Diesen Monat: keine Token-Nutzung gefunden.")


class CostTest(TokenTestCase):
    def test_opus_prices_per_million(self):
        rec = Rec("claude", "claude-opus-5-5", 0, "s", "p", False, 1_000_000, 1_000_000, 1_000_000, 1_000_000, "")
        self.assertAlmostEqual(tt.record_cost(rec), 15 + 75 + 18.75 + 1.5)

    def test_haiku_prices_per_million(self):
        rec = Rec("claude", "claude-haiku-5-5", 0, "s", "p", False, 1_000_000, 1_000_000, 1_000_000, 1_000_000, "")
        self.assertAlmostEqual(tt.record_cost(rec), 1 + 5 + 1.25 + 0.1)

    def test_codex_cached_input_is_cheaper(self):
        rec = Rec("codex", "gpt-6.3-astra", 0, "s", "p", False, 600_000, 0, 400_000, 100_000, "")
        self.assertAlmostEqual(tt.record_cost(rec), 600_000 * 2.5 / 1e6 + 400_000 * 0.25 / 1e6 + 100_000 * 10 / 1e6)

    def test_unknown_model_has_no_cost(self):
        rec = Rec("claude", "claude-opus-unlisted", 0, "s", "p", False, 10, 0, 0, 0, "")
        self.assertIsNone(tt.record_cost(rec))

    def test_unknown_model_reported_as_unbekannt(self):
        folder = self.base / "claude" / "projects" / "-tmp-demo--t3-projects-sample"
        write_jsonl(folder / "s1.jsonl", [claude_entry(iso(2026, 12, 13, 9, 0), "u-1", "claude-opus-unlisted", usage(out=2000))])
        text = self.report("today", "models")
        self.assertIn("Kosten unbekannt", text)
        self.assertNotIn("Dollar", text.split("\n")[1])

    def test_summary_names_cost_as_estimate(self):
        folder = self.claude / "-tmp-demo--t3-projects-sample"
        write_jsonl(folder / "s1.jsonl", [claude_entry(iso(2026, 12, 13, 9, 0), "c-1", "claude-opus-5-5", usage(out=1_000_000))])
        text = self.report("today", "summary")
        self.assertIn("geschätzt, bei API-Preisen; dein Abo rechnet anders", text)
        self.assertIn("75,00 Dollar", text)  # 1 Mio. Output-Tokens zu 75 USD


class CodexTest(TokenTestCase):
    def _token_count(self, ts: str, inp: int, cached: int, out: int) -> dict:
        total = {"input_tokens": inp, "cached_input_tokens": cached, "output_tokens": out, "total_tokens": inp + out}
        return {"timestamp": ts, "type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": total}}}

    def test_cumulative_totals_are_not_summed_twice(self):
        path = self.codex / "2026" / "12" / "13" / "rollout-a.jsonl"
        write_jsonl(
            path,
            [
                {"timestamp": iso(2026, 12, 13, 9, 0), "type": "session_meta", "payload": {"id": "cx-1", "cwd": "/tmp/demo/.t3/projects/sample"}},
                {"timestamp": iso(2026, 12, 13, 9, 0), "type": "turn_context", "payload": {"model": "gpt-6.3-astra", "cwd": "/elsewhere"}},
                self._token_count(iso(2026, 12, 13, 9, 1), 100, 40, 10),
                self._token_count(iso(2026, 12, 13, 9, 2), 250, 100, 30),
                self._token_count(iso(2026, 12, 13, 9, 2), 250, 100, 30),  # identische Wiederholung
                self._token_count(iso(2026, 12, 13, 9, 3), 300, 100, 40),
            ],
        )
        recs, files = tt.load_records(self.claude, (self.codex,), None)
        self.assertEqual(files, 1)
        self.assertEqual(sum(r.inp + r.cr + r.out for r in recs), 340)  # letzte Summe 300 + 40
        self.assertEqual(sum(r.cr for r in recs), 100)
        self.assertEqual(sum(r.inp for r in recs), 200)
        self.assertEqual({r.model for r in recs}, {"gpt-6.3-astra"})
        self.assertEqual({r.project for r in recs}, {"sample"})  # Start-cwd, nicht /elsewhere

    def test_token_usage_record_is_fallback(self):
        path = self.codex_archive / "rollout-b.jsonl"
        record = {
            "timestamp": iso(2026, 12, 13, 10, 0),
            "type": "token_usage_record",
            "payload": {"model": "gpt-6.3-astra", "thread_token_usage": {"input_tokens": 50, "cached_input_tokens": 10, "output_tokens": 5}},
        }
        write_jsonl(path, [record])
        recs, _ = tt.load_records(self.claude, (self.codex_archive,), None)
        self.assertEqual(sum(r.inp + r.cr + r.out for r in recs), 55)

    def test_archived_sessions_are_counted(self):
        turn = {"timestamp": iso(2026, 12, 13, 8, 0), "type": "turn_context", "payload": {"model": "gpt-6.3-astra"}}
        write_jsonl(self.codex_archive / "rollout-c.jsonl", [turn, self._token_count(iso(2026, 12, 13, 8, 0), 20, 0, 5)])
        text = self.report("today", "models")
        self.assertIn("Codex/GPT: 25 Tokens", text)


class MissingSourcesTest(TokenTestCase):
    def test_missing_folders_are_reported(self):
        self.assertEqual(self.report("today", "summary"), "Keine Transkripte gefunden, weder Claude Code noch Codex.")

    def test_one_source_missing_still_works(self):
        folder = self.claude / "-tmp-demo--t3-projects-sample"
        write_jsonl(folder / "s1.jsonl", [claude_entry(iso(2026, 12, 13, 9, 0), "x-1", "claude-haiku-5-5", usage(out=500))])
        self.assertIn("Haiku", self.report("today", "models"))

    def test_invalid_arguments(self):
        self.assertTrue(self.report("gestern").startswith("Fehler: period"))
        self.assertTrue(self.report("today", "alles").startswith("Fehler: detail"))


class LabelTest(TokenTestCase):
    def test_brain_folder_is_ultron_and_project_folder_wins_over_cwd(self):
        write_jsonl(
            self.claude / "-tmp-demo--t3-projects-sample-brain" / "b.jsonl",
            [claude_entry(iso(2026, 12, 13, 9, 0), "b-1", "claude-haiku-5-5", usage(out=100), cwd="/tmp/demo/.t3/projects/sample/brain")],
        )
        # Gleicher Ordner des Projekts, aber der cwd hat nach einem `cd` in den Brain-Ordner gewechselt.
        write_jsonl(
            self.claude / "-tmp-demo--t3-projects-sample" / "main.jsonl",
            [claude_entry(iso(2026, 12, 13, 9, 0), "f-1", "claude-opus-5-5", usage(out=1000), cwd="/tmp/demo/.t3/projects/sample/brain")],
        )
        text = self.report("today", "projects")
        self.assertIn("- Ultron selbst: 100 Tokens", text)
        self.assertIn("- sample: 1 Tausend Tokens", text)

    def test_subagent_share(self):
        write_jsonl(
            self.claude / "-tmp-demo--t3-projects-sample" / "s1" / "subagents" / "agent-z.jsonl",
            [claude_entry(iso(2026, 12, 13, 9, 0), "a-1", "claude-haiku-5-5", usage(out=1000))],
        )
        write_jsonl(
            self.claude / "-tmp-demo--t3-projects-sample" / "s1.jsonl",
            [claude_entry(iso(2026, 12, 13, 9, 1), "a-2", "claude-opus-5-5", usage(out=1000))],
        )
        self.assertIn("Sub-Agenten 50 %", self.report("today", "projects"))

    def test_scratch_and_sessions_detail(self):
        write_jsonl(
            self.claude / "-tmp-demo--t3-scratch-2026-12-13-frage-abc123" / "s.jsonl",
            [claude_entry(iso(2026, 12, 13, 9, 0), "s-1", "claude-sonnet-5-5", usage(out=2000), session="abcdef123456")],
        )
        text = self.report("today", "sessions")
        self.assertIn("Scratch", text)
        self.assertIn("claude abcdef12", text)


class SummaryTest(TokenTestCase):
    def test_summary_has_four_sentences_and_a_tip(self):
        write_jsonl(
            self.claude / "-tmp-demo--t3-projects-sample" / "s1.jsonl",
            [
                claude_entry(iso(2026, 12, 13, 9, 0), "p-1", "claude-opus-5-5", usage(inp=100, out=2000, cw=5000, cr=900_000), session="s-a"),
                claude_entry(iso(2026, 12, 13, 9, 5), "p-2", "claude-haiku-5-5", usage(out=500, cr=10_000), session="s-b"),
            ],
        )
        text = self.report("today", "summary")
        self.assertTrue(text.startswith("Heute: "))
        self.assertIn("Cache-Lesevorgänge", text)
        self.assertIn("Nach Modell: Opus", text)
        self.assertIn("Teuerstes Projekt: sample", text)
        self.assertIn("Tipp: Opus macht", text)
        self.assertNotIn("GEHEIM", text)  # Inhalte nie ausgeben
        self.assertLessEqual(text.count(". "), 4)

    def test_tip_without_data(self):
        self.assertEqual(tt.tip(tt.Agg(), {}, {}), "Noch keine Daten für einen Spartipp.")


class FormatTest(unittest.TestCase):
    def test_counts_are_speakable(self):
        self.assertEqual(tt.fmt_count(512), "512")
        self.assertEqual(tt.fmt_count(845_000), "845 Tausend")
        self.assertEqual(tt.fmt_count(999_600), "1 Million")
        self.assertEqual(tt.fmt_count(2_400_000), "2,4 Millionen")
        self.assertEqual(tt.fmt_count(1_000_000), "1 Million")
        self.assertEqual(tt.fmt_count(1_200_000_000), "1,2 Milliarden")

    def test_money_is_german(self):
        self.assertEqual(tt.fmt_money(4.5), "4,50 Dollar")
        self.assertEqual(tt.fmt_money(0.004), "unter einem Cent")

    @mock.patch.object(tt, "project_dir", Path("/tmp/demo/.t3/projects/sample"))
    def test_project_labels(self):
        self.assertEqual(tt.folder_label("-tmp-demo--t3-projects-sample-brain"), "Ultron selbst")
        self.assertEqual(tt.folder_label("-tmp-demo--t3-projects-startup"), "startup")
        self.assertEqual(tt.folder_label("-tmp-demo--t3-scratch-2026-12-13-x-1"), "Scratch")
        self.assertEqual(tt.project_label("/tmp/demo/.t3/projects/sample/brain"), "Ultron selbst")
        self.assertEqual(tt.project_label("/tmp/demo/Documents/Notes"), "Notes")


class CacheTest(TokenTestCase):
    def test_unchanged_files_are_not_parsed_again(self):
        cache = self.base / "cache" / "tokens.json"
        folder = self.claude / "-tmp-demo--t3-projects-sample"
        path = folder / "s1.jsonl"
        write_jsonl(path, [claude_entry(iso(2026, 12, 13, 9, 0), "k-1", "claude-haiku-5-5", usage(out=10))])

        real = tt._parse_claude
        with mock.patch.object(tt, "_parse_claude", wraps=real) as parse:
            first, _ = tt.load_records(self.claude, (), cache)
            self.assertEqual(parse.call_count, 1)
            self.assertTrue(cache.exists())
            self.assertNotIn("GEHEIM", cache.read_text(encoding="utf-8"))  # nur Zahlen und Metadaten
            second, _ = tt.load_records(self.claude, (), cache)
            self.assertEqual(parse.call_count, 1)  # aus dem Cache
            self.assertEqual(first, second)

            write_jsonl(
                path,
                [
                    claude_entry(iso(2026, 12, 13, 9, 0), "k-1", "claude-haiku-5-5", usage(out=10)),
                    claude_entry(iso(2026, 12, 13, 9, 1), "k-2", "claude-haiku-5-5", usage(out=30)),
                ],
            )
            third, _ = tt.load_records(self.claude, (), cache)
            self.assertEqual(parse.call_count, 2)  # Größe geändert: neu gelesen
            self.assertEqual(sum(r.out for r in third), 40)

    def test_bad_rows_in_valid_json_are_reparsed(self):
        cache = self.base / "tokens.json"
        path = self.claude / "sample" / "session.jsonl"
        write_jsonl(path, [claude_entry(iso(2026, 12, 13), "k", "demo", usage(out=7))])
        tt.load_records(self.claude, (), cache)
        data = json.loads(cache.read_text())
        data["files"][str(path)]["recs"] = [["broken"]]
        cache.write_text(json.dumps(data))
        recs, _ = tt.load_records(self.claude, (), cache)
        self.assertEqual(recs[0].out, 7)

    def test_broken_cache_is_ignored(self):
        cache = self.base / "tokens.json"
        cache.write_text("{kaputt", encoding="utf-8")
        write_jsonl(
            self.claude / "-tmp-demo--t3-projects-sample" / "s1.jsonl",
            [claude_entry(iso(2026, 12, 13, 9, 0), "k-9", "claude-haiku-5-5", usage(out=7))],
        )
        recs, _ = tt.load_records(self.claude, (), cache)
        self.assertEqual(sum(r.out for r in recs), 7)


if __name__ == "__main__":
    unittest.main()
