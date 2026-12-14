"""Token-Auswertung: Verbrauch aus Claude-Code- und Codex-Transkripten, grob in API-Kosten umgerechnet.

Liest nur Zahlen und Metadaten (Zeit, Modell, Projekt, Sitzungs-ID). Nachrichteninhalte werden
weder ausgegeben noch gespeichert. Pro Datei wird das Ergebnis in ~/.cache/ultron/tokens.json
zwischengespeichert (Schlüssel: Pfad, mtime, Größe).

Aufruf: uv run python -m ultron.tools_tokens --period week --detail models
"""

from __future__ import annotations

import argparse
import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from collections.abc import Sequence
from typing import NamedTuple

from ultron.config import project_dir, transcript_folder
from ultron.tools_common import atomic_write, local_now, local_tz

# Preise in USD pro 1 Mio. Tokens: (Input, Output, Cache-Schreiben, Cache-Lesen).
# "gpt*"/"codex*" gelten als Präfix. Modelle ohne Eintrag: Kosten "unbekannt".
PRICE_PER_MTOK: dict[str, tuple[float, float, float | None, float]] = {
    "claude-opus-5-5": (15.0, 75.0, 18.75, 1.5),
    "claude-opus-4-8": (15.0, 75.0, 18.75, 1.5),
    "claude-sonnet-5-5": (3.0, 15.0, 3.75, 0.3),
    "claude-haiku-5-5": (1.0, 5.0, 1.25, 0.1),
    "gpt*": (2.5, 10.0, None, 0.25),
    "codex*": (2.5, 10.0, None, 0.25),
}

CLAUDE_ROOT = Path.home() / ".claude" / "projects"
# Codex legt abgeschlossene Sitzungen in archived_sessions ab; der Verbrauch zählt trotzdem.
CODEX_ROOTS: tuple[Path, ...] = (Path.home() / ".codex" / "sessions", Path.home() / ".codex" / "archived_sessions")
CACHE_PATH = Path.home() / ".cache" / "ultron" / "tokens.json"
CACHE_VERSION = 2  # erhöhen, sobald sich das Parsen ändert (sonst liefert der Cache alte Zuordnungen)

PERIODS = ("today", "yesterday", "week", "month", "all")
DETAILS = ("summary", "models", "projects", "sessions")
PERIOD_LABEL = {
    "today": "Heute",
    "yesterday": "Gestern",
    "week": "Diese Woche",
    "month": "Diesen Monat",
    "all": "Insgesamt",
}
COST_NOTE = "geschätzt, bei API-Preisen; dein Abo rechnet anders"
ULTRON_LABEL = "Ultron selbst"


class Rec(NamedTuple):
    """Ein abgerechneter Verbrauchseintrag (Zahlen und Metadaten, kein Inhalt)."""

    provider: str  # "claude" oder "codex"
    model: str
    ts: float  # Unix-Sekunden
    session: str
    project: str
    agent: bool  # Sub-Agent-Arbeit
    inp: int  # Input ohne Cache-Lesevorgänge
    cw: int  # Cache-Schreibvorgänge
    cr: int  # Cache-Lesevorgänge
    out: int  # Output
    key: str  # Dedupe-Schlüssel (Message-ID + Request-ID), leer = keiner


@dataclass
class Agg:
    tokens: int = 0
    inp: int = 0
    cw: int = 0
    cr: int = 0
    out: int = 0
    cost: float = 0.0
    unknown: int = 0  # Tokens ohne Preis
    agent: int = 0
    first_ts: float = float("inf")
    sessions: set = field(default_factory=set)
    fams: set = field(default_factory=set)


# ---------- Hilfen: Zahlen, Modelle, Projekte, Zeit ----------


def de(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def fmt_count(n: float) -> str:
    """Gerundet und sprechbar: 512, 845 Tausend, 2,4 Millionen, 1,2 Milliarden (ohne Einheit Tokens)."""
    a = abs(float(n))
    if a < 1000:
        return f"{round(n)}"
    if a < 999_500:
        return f"{round(n / 1000)} Tausend"
    if a < 999_500_000:
        v = n / 1e6
        return "1 Million" if round(abs(v), 1) == 1.0 else f"{de(v)} Millionen"
    v = n / 1e9
    return "1 Milliarde" if round(abs(v), 1) == 1.0 else f"{de(v)} Milliarden"


def fmt_money(usd: float) -> str:
    if 0 < usd < 0.01:
        return "unter einem Cent"
    return f"{de(usd, 2)} Dollar"


def pct(part: float, total: float) -> str:
    return f"{round(100 * part / total) if total else 0} %"


def family_of(model: str) -> str:
    m = (model or "").lower()
    if m.startswith("claude-opus"):
        return "Opus"
    if m.startswith("claude-sonnet"):
        return "Sonnet"
    if m.startswith("claude-haiku"):
        return "Haiku"
    if m.startswith(("gpt", "codex")):
        return "Codex/GPT"
    return model or "unbekannt"


def price_for(model: str) -> tuple[float, float, float | None, float] | None:
    if model in PRICE_PER_MTOK:
        return PRICE_PER_MTOK[model]
    lower = (model or "").lower()
    for key, price in PRICE_PER_MTOK.items():
        if key.endswith("*") and lower.startswith(key[:-1]):
            return price
    return None


def record_cost(rec: Rec) -> float | None:
    """Geschätzte Kosten in USD, None wenn das Modell keinen Preis hat."""
    price = price_for(rec.model)
    if price is None:
        return None
    p_in, p_out, p_cw, p_cr = price
    if rec.cw and p_cw is None:
        return None
    return (rec.inp * p_in + rec.out * p_out + rec.cw * (p_cw or 0.0) + rec.cr * p_cr) / 1e6


def project_label(cwd: str) -> str:
    """Projektname aus dem Start-Arbeitsverzeichnis (Codex); der Brain-Ordner ist Ultrons eigener Verbrauch."""
    path = (cwd or "").rstrip("/")
    if not path:
        return "unbekannt"
    if path == str(project_dir / "brain"):
        return ULTRON_LABEL
    match = re.search(r"/\.t3/projects/([^/]+)", path)
    if match:
        return match.group(1)
    if "/.t3/scratch/" in path:
        return "Scratch"
    if path == str(Path.home()):
        return "Home"
    return Path(path).name or path


def folder_label(folder: str) -> str:
    """Projektname aus dem Transkript-Ordner von Claude Code (Ordner = Projekt der Sitzung, nicht der aktuelle cwd)."""
    if not folder:
        return "unbekannt"
    if folder == transcript_folder(project_dir / "brain"):
        return ULTRON_LABEL
    if "-t3-projects-" in folder:
        return folder.rsplit("-t3-projects-", 1)[-1]
    if "-t3-scratch-" in folder:
        return "Scratch"
    return folder.removeprefix(transcript_folder(Path.home()) + "-")


def period_bounds(period: str, now: datetime) -> tuple[float, float]:
    """Halboffenes Intervall [start, end) in Unix-Sekunden, Mitternacht in der Ortszeit von `now`."""
    tz = now.tzinfo
    today = now.date()
    tomorrow = today + timedelta(days=1)

    def midnight(day) -> float:
        return datetime(day.year, day.month, day.day, tzinfo=tz).timestamp()

    if period == "today":
        return midnight(today), midnight(tomorrow)
    if period == "yesterday":
        return midnight(today - timedelta(days=1)), midnight(today)
    if period == "week":  # Montag bis heute, wie der Zeitbericht
        monday = today - timedelta(days=today.weekday())
        return midnight(monday), midnight(tomorrow)
    if period == "month":
        return midnight(today.replace(day=1)), midnight(tomorrow)
    return 0.0, float("inf")


def _parse_ts(value) -> float | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _int(value) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


# ---------- Einlesen pro Datei ----------


def _parse_claude(path: Path, root: Path) -> list[list]:
    try:
        rel_parts = path.relative_to(root).parts
    except ValueError:
        rel_parts = (path.name,)
    top = rel_parts[0] if len(rel_parts) > 1 else ""
    agent_path = "subagents" in rel_parts
    label = folder_label(top)
    rows: list[list] = []
    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return rows
    with fh:
        for line in fh:
            if '"assistant"' not in line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict) or entry.get("type") != "assistant":
                continue
            msg = entry.get("message")
            usage = msg.get("usage") if isinstance(msg, dict) else None
            if not isinstance(usage, dict):
                continue
            ts = _parse_ts(entry.get("timestamp"))
            if ts is None:
                continue
            inp = _int(usage.get("input_tokens"))
            cw = _int(usage.get("cache_creation_input_tokens"))
            cr = _int(usage.get("cache_read_input_tokens"))
            out = _int(usage.get("output_tokens"))
            if not (inp or cw or cr or out):
                continue
            mid = msg.get("id")
            rid = entry.get("requestId")
            key = f"{mid}|{rid or ''}" if mid else str(entry.get("uuid") or "")
            agent = agent_path or entry.get("isSidechain") is True
            rows.append(
                list(
                    Rec(
                        "claude",
                        str(msg.get("model") or "unbekannt"),
                        ts,
                        str(entry.get("sessionId") or path.stem),
                        label,
                        bool(agent),
                        inp,
                        cw,
                        cr,
                        out,
                        key,
                    )
                )
            )
    return rows


def _parse_codex(path: Path) -> list[list]:
    """Codex meldet kumulative Summen pro Sitzung: aus den Differenzen werden Einzelbeträge gebildet."""
    session = path.stem
    cwd = ""
    model = "unbekannt"
    token_counts: list[tuple[float, str, dict]] = []
    thread_records: list[tuple[float, str, dict]] = []
    try:
        fh = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return []
    with fh:
        for line in fh:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            kind = entry.get("type")
            payload = entry.get("payload") if isinstance(entry.get("payload"), dict) else {}
            if kind == "session_meta":
                session = str(payload.get("id") or payload.get("session_id") or session)
                cwd = str(payload.get("cwd") or cwd)
            elif kind == "turn_context":
                model = str(payload.get("model") or model)
                cwd = cwd or str(payload.get("cwd") or "")  # Start-Verzeichnis zählt, nicht spätere Wechsel
            elif kind == "event_msg" and payload.get("type") == "token_count":
                ts = _parse_ts(entry.get("timestamp"))
                info = payload.get("info")
                total = info.get("total_token_usage") if isinstance(info, dict) else None
                if ts is not None and isinstance(total, dict):
                    token_counts.append((ts, model, total))
            elif kind == "token_usage_record":
                ts = _parse_ts(entry.get("timestamp"))
                total = payload.get("thread_token_usage")
                if ts is not None and isinstance(total, dict):
                    thread_records.append((ts, str(payload.get("model") or model), total))
    series = token_counts or thread_records
    label = project_label(cwd)
    rows: list[list] = []
    prev = (0, 0, 0)
    for ts, m, total in series:
        cur = (_int(total.get("input_tokens")), _int(total.get("cached_input_tokens")), _int(total.get("output_tokens")))
        delta = tuple(c - p for c, p in zip(cur, prev))
        if min(delta) < 0:  # Zähler zurückgesetzt: die aktuelle Summe zählt ganz
            delta = cur
        prev = cur
        inp = max(0, delta[0] - delta[1])
        cr = delta[1]
        out = delta[2]
        if inp or cr or out:
            rows.append(list(Rec("codex", m, ts, session, label, False, inp, 0, cr, out, "")))
    return rows


def _transcript_files(claude_root: Path, codex_roots: Sequence[Path]):
    sources = [(claude_root, "claude")] + [(root, "codex") for root in codex_roots]
    for root, parser in sources:
        if root.is_dir():
            for path in sorted(root.rglob("*.jsonl")):
                yield path, root, parser


def _load_cache(path: Path | None) -> dict:
    if path is None:
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("version") != CACHE_VERSION:
        return {}
    return data.get("files") if isinstance(data.get("files"), dict) else {}


def _valid_cached_row(row) -> bool:
    if not isinstance(row, list) or len(row) != len(Rec._fields):
        return False
    rec = Rec(*row)
    return (
        all(isinstance(s, str) for s in (rec.provider, rec.model, rec.session, rec.project, rec.key))
        and type(rec.agent) is bool
        and type(rec.ts) in (float, int) and math.isfinite(rec.ts)
        and all(type(n) is int and n >= 0 for n in (rec.inp, rec.cw, rec.cr, rec.out))
        and rec.inp + rec.cw + rec.cr + rec.out > 0
    )


def _save_cache(path: Path | None, files: dict) -> None:
    if path is None:
        return
    try:
        atomic_write(path, json.dumps({"version": CACHE_VERSION, "files": files}, ensure_ascii=False))
    except OSError:
        pass  # Cache ist optional


def _dedupe(recs: list[Rec]) -> list[Rec]:
    """Gleiche Message-ID + Request-ID (Streaming-Duplikate) zählen einmal, mit der größeren Ausgabe."""
    out: list[Rec] = []
    index: dict[str, int] = {}
    for rec in recs:
        if not rec.key:
            out.append(rec)
            continue
        pos = index.get(rec.key)
        if pos is None:
            index[rec.key] = len(out)
            out.append(rec)
        elif rec.out + rec.inp + rec.cr + rec.cw > out[pos].out + out[pos].inp + out[pos].cr + out[pos].cw:
            out[pos] = rec
    return out


def load_records(
    claude_root: Path = CLAUDE_ROOT,
    codex_roots: Sequence[Path] = CODEX_ROOTS,
    cache_path: Path | None = CACHE_PATH,
) -> tuple[list[Rec], int]:
    """Alle Einträge beider Quellen (dedupliziert) und die Anzahl gefundener Dateien."""
    cached = _load_cache(cache_path)
    files: dict[str, dict] = {}
    rows: list[list] = []
    count = 0
    changed = False
    for path, root, parser in _transcript_files(claude_root, codex_roots):
        count += 1
        try:
            st = path.stat()
        except OSError:
            continue
        key = str(path)
        entry = cached.get(key)
        file_rows = entry.get("recs") if isinstance(entry, dict) else None
        if not (
            isinstance(file_rows, list) and entry.get("mtime_ns") == st.st_mtime_ns
            and entry.get("size") == st.st_size and all(map(_valid_cached_row, file_rows))
        ):
            file_rows = _parse_claude(path, root) if parser == "claude" else _parse_codex(path)
            changed = True
        files[key] = {"mtime_ns": st.st_mtime_ns, "size": st.st_size, "recs": file_rows}
        rows.extend(file_rows)
    if changed or set(cached) != set(files):
        _save_cache(cache_path, files)
    recs = [Rec(*row) for row in rows]
    return _dedupe(recs), count


# ---------- Aggregation und Text ----------


def _add(agg: Agg, rec: Rec) -> None:
    tokens = rec.inp + rec.cw + rec.cr + rec.out
    agg.tokens += tokens
    agg.inp += rec.inp
    agg.cw += rec.cw
    agg.cr += rec.cr
    agg.out += rec.out
    cost = record_cost(rec)
    if cost is None:
        agg.unknown += tokens
    else:
        agg.cost += cost
    if rec.agent:
        agg.agent += tokens
    agg.sessions.add((rec.provider, rec.session))
    agg.fams.add(family_of(rec.model))
    agg.first_ts = min(agg.first_ts, rec.ts)


def _group(recs: list[Rec], key_of) -> dict:
    groups: dict = {}
    for rec in recs:
        _add(groups.setdefault(key_of(rec), Agg()), rec)
    return groups


def _by_tokens(groups: dict) -> list:
    return sorted(groups.items(), key=lambda kv: kv[1].tokens, reverse=True)


def _by_cost(groups: dict) -> list:
    return sorted(groups.items(), key=lambda kv: (kv[1].cost, kv[1].tokens), reverse=True)


def _cost_text(agg: Agg) -> str:
    if agg.unknown and not agg.cost:
        return "Kosten unbekannt"
    if agg.unknown:
        return f"Kosten rund {fmt_money(agg.cost)}, ohne {fmt_count(agg.unknown)} Tokens unbekannter Modelle"
    return f"Kosten rund {fmt_money(agg.cost)}"


def tip(total: Agg, fams: dict, projects: dict) -> str:
    """Ein konkreter Spartipp aus den Zahlen."""
    t = total.tokens
    if not t:
        return "Noch keine Daten für einen Spartipp."
    opus = fams.get("Opus")
    if opus and opus.tokens / t >= 0.6:
        return f"Opus macht {pct(opus.tokens, t)} aus – mehr an Haiku delegieren."
    ultron = projects.get(ULTRON_LABEL)
    if ultron and ultron.sessions and ultron.tokens / t >= 0.15:
        per = ultron.tokens / len(ultron.sessions)
        return f"Ultron selbst braucht im Schnitt {fmt_count(per)} Tokens pro Sitzung – Kontext klein halten."
    if total.cw >= 100_000 and total.cw / max(total.cw + total.cr, 1) >= 0.3:
        return "viele Cache-Neuschreibungen: längere Sitzungen statt neuer Chats."
    return "Sitzungen nach einem Themenwechsel neu starten, dann wächst der Kontext nicht unnötig."


def _summary(label: str, sel: list[Rec]) -> str:
    total = Agg()
    for rec in sel:
        _add(total, rec)
    fams = _group(sel, lambda r: family_of(r.model))
    projects = _group(sel, lambda r: r.project)
    shares = [f"{name} {pct(a.tokens, total.tokens)}" for name, a in _by_tokens(fams)[:4] if a.tokens / total.tokens >= 0.01]
    top_name, top = _by_cost(projects)[0]
    s1 = (
        f"{label}: {fmt_count(total.tokens)} Tokens insgesamt, "
        f"davon {pct(total.cr, total.tokens)} Cache-Lesevorgänge."
    )
    s2 = f"Nach Modell: {', '.join(shares)}."
    s3 = (
        f"{_cost_text(total)} ({COST_NOTE}). "
        f"Teuerstes Projekt: {top_name} mit {fmt_count(top.tokens)} Tokens."
    )
    s4 = f"Tipp: {tip(total, fams, projects)}"
    return " ".join([s1, s2, s3, s4])


def _models_text(label: str, sel: list[Rec]) -> list[str]:
    total = sum(r.inp + r.cw + r.cr + r.out for r in sel)
    fams = _group(sel, lambda r: family_of(r.model))
    lines = [f"Modelle, {label} ({COST_NOTE}):"]
    for name, a in _by_tokens(fams):
        lines.append(f"- {name}: {fmt_count(a.tokens)} Tokens ({pct(a.tokens, total)}), {_cost_text(a)}")
    return lines


def _projects_text(label: str, sel: list[Rec]) -> list[str]:
    total = sum(r.inp + r.cw + r.cr + r.out for r in sel)
    projects = _group(sel, lambda r: r.project)
    lines = [f"Projekte, {label} ({COST_NOTE}):"]
    for name, a in _by_cost(projects)[:8]:
        lines.append(
            f"- {name}: {fmt_count(a.tokens)} Tokens ({pct(a.tokens, total)}), {_cost_text(a)}, "
            f"Sub-Agenten {pct(a.agent, a.tokens)}"
        )
    return lines


def _sessions_text(label: str, sel: list[Rec], tz) -> list[str]:
    sessions = _group(sel, lambda r: (r.provider, r.session, r.project))
    lines = [f"Sitzungen, {label} ({COST_NOTE}):"]
    ranked = sorted(sessions.items(), key=lambda kv: (kv[1].cost, kv[1].tokens), reverse=True)[:5]
    for (provider, session, project), a in ranked:
        started = datetime.fromtimestamp(a.first_ts, tz)
        fams = "/".join(sorted(a.fams))
        agent = f", Sub-Agenten {pct(a.agent, a.tokens)}" if a.agent else ""
        lines.append(
            f"- {started:%d.%m. %H:%M} · {project} · {fams} · {fmt_count(a.tokens)} Tokens · "
            f"{_cost_text(a)}{agent} · {provider} {session[:8]}"
        )
    return lines


def build_report(
    period: str = "today",
    detail: str = "summary",
    *,
    now: datetime | None = None,
    claude_root: Path = CLAUDE_ROOT,
    codex_roots: Sequence[Path] = CODEX_ROOTS,
    cache_path: Path | None = CACHE_PATH,
) -> str:
    p = (period or "today").strip().lower()
    d = (detail or "summary").strip().lower()
    if p not in PERIODS:
        return "Fehler: period muss today, yesterday, week, month oder all sein."
    if d not in DETAILS:
        return "Fehler: detail muss summary, models, projects oder sessions sein."
    now = now or local_now()
    recs, files = load_records(claude_root, codex_roots, cache_path)
    if files == 0:
        return "Keine Transkripte gefunden, weder Claude Code noch Codex."
    start, end = period_bounds(p, now)
    sel = [r for r in recs if start <= r.ts < end]
    label = PERIOD_LABEL[p]
    if not sel:
        return f"{label}: keine Token-Nutzung gefunden."
    if d == "summary":
        return _summary(label, sel)
    if d == "models":
        return "\n".join(_models_text(label, sel))
    if d == "projects":
        return "\n".join(_projects_text(label, sel))
    return "\n".join(_sessions_text(label, sel, now.tzinfo or local_tz()))


def token_report(period: str = "today", detail: str = "summary") -> str:
    """Token-Verbrauch aus Claude-Code- und Codex-Sitzungen. period: today, yesterday, week, month oder all. detail: summary, models, projects oder sessions. Nennt Mengen, Anteile und geschätzte API-Kosten, nie Inhalte."""
    return build_report(period, detail)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Token-Auswertung für Claude Code, Codex und Ultron.")
    parser.add_argument("--period", choices=PERIODS, default="today")
    parser.add_argument("--detail", choices=DETAILS, default="summary")
    args = parser.parse_args(argv)
    print(build_report(args.period, args.detail))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
