"""Kanban-Tools: To-dos im lokalen Markdown-Board."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, timedelta

from ultron.tools_common import (
    EditConflict, board_path, handle_file_errors, legacy_board_path, local_now, read_text_exact, save_edit,
)

# Drei Spalten: Aufgaben (offen), In Bearbeitung, Fertig.
DEFAULT_COLUMN = "Aufgaben"
DOING_COLUMN = "In Bearbeitung"
DONE_COLUMN = "Fertig"
COLUMNS = (DEFAULT_COLUMN, DOING_COLUMN, DONE_COLUMN)
# Alte Spaltennamen (vor der Umstellung auf drei Spalten), casefold-Schlüssel.
LEGACY_COLUMNS = {
    "backlog": DEFAULT_COLUMN,
    "heute": DEFAULT_COLUMN,
    "in arbeit": DOING_COLUMN,
    "erledigt": DONE_COLUMN,
}
ITEM_MAX = 300
DONE_SHOWN = 5

ITEM_RE = re.compile(r"^- \[([ xX])\] (.*?)\s*$")
HEADER_RE = re.compile(r"^## (.+?)\s*$")
DUE_RE = re.compile(r"\s*@\{(\d{4}-\d{2}-\d{2})\}")
SETTINGS_OPEN = "%% kanban:settings"

BOARD_TEMPLATE = [
    "---",
    "kanban-plugin: board",
    "---",
    "",
    "## Aufgaben",
    "",
    "## In Bearbeitung",
    "",
    "## Fertig",
    "",
    "%% kanban:settings",
    '{"kanban-plugin":"board","list-collapse":[false,false,false]}',
    "%%",
    "",
]


@dataclass
class Section:
    name: str
    header: int  # Index der Überschrift-Zeile
    end: int  # Exklusiver Endindex des Abschnitts


@dataclass
class Item:
    idx: int
    column: str
    checked: bool
    text: str  # Text ohne Checkbox, mit ggf. Fälligkeit


def _sections(lines: list[str]) -> list[Section]:
    headers = [i for i, ln in enumerate(lines) if HEADER_RE.match(ln)]
    settings = [i for i, ln in enumerate(lines) if ln.strip().startswith("%%")]
    result: list[Section] = []
    for n, h in enumerate(headers):
        end = headers[n + 1] if n + 1 < len(headers) else len(lines)
        cut = [s for s in settings if h < s < end]
        if cut:
            end = min(cut)
        result.append(Section(HEADER_RE.match(lines[h]).group(1), h, end))
    return result


def _items(lines: list[str]) -> list[Item]:
    found: list[Item] = []
    for sec in _sections(lines):
        for i in range(sec.header + 1, sec.end):
            m = ITEM_RE.match(lines[i])
            if m:
                found.append(Item(i, sec.name, m.group(1).lower() == "x", m.group(2)))
    return found


def _find_section(lines: list[str], name: str) -> Section | None:
    for sec in _sections(lines):
        if sec.name.casefold() == name.strip().casefold():
            return sec
    return None


def _alias(name: str) -> str:
    """Alte Spaltennamen (Backlog, Heute, In Arbeit, Erledigt) auf die neuen abbilden, sonst unverändert."""
    key = name.strip().casefold()
    return LEGACY_COLUMNS.get(key, name.strip())


def _target_column(name: str) -> str:
    """Zielspalte beim Umbau: bekannte Namen (alt oder neu) werden zugeordnet, Unbekanntes landet in Aufgaben."""
    key = name.strip().casefold()
    for col in COLUMNS:
        if col.casefold() == key:
            return col
    return LEGACY_COLUMNS.get(key, DEFAULT_COLUMN)


def _column_or_error(lines: list[str], name: str | None) -> str:
    """Kanonischer Spaltenname, oder eine Fehlermeldung (beginnt mit „Fehler“)."""
    if not name or not name.strip():
        name = DEFAULT_COLUMN
    sec = _find_section(lines, _alias(name))
    if sec is None:
        names = ", ".join(s.name for s in _sections(lines))
        return f"Fehler: Spalte „{name.strip()}“ gibt es nicht. Vorhanden: {names}."
    return sec.name


def _display(text: str) -> str:
    """Fälligkeit `@{datum}` als „(fällig datum)“ anzeigen."""
    m = DUE_RE.search(text)
    if not m:
        return text
    return DUE_RE.sub("", text).strip() + f" (fällig {m.group(1)})"


def _strip_due(text: str) -> str:
    return DUE_RE.sub("", text).strip()


def _due_of(text: str) -> str | None:
    m = DUE_RE.search(text)
    return m.group(1) if m else None


def _parse_due(value: str) -> str:
    """Akzeptiert YYYY-MM-DD, 'heute' oder 'morgen'. Wirft ValueError bei Unsinn."""
    v = value.strip().casefold()
    today = local_now().date()
    if v in ("heute", "today"):
        return today.isoformat()
    if v in ("morgen", "tomorrow"):
        return (today + timedelta(days=1)).isoformat()
    return date.fromisoformat(v).isoformat()


class _BadSettings(Exception):
    pass


def _settings_data(lines: list[str]) -> tuple[int, int, dict] | None:
    """Einstellungsblock (Zeilenindex von Öffner und Schließer, Inhalt) oder None. Wirft _BadSettings bei Müll."""
    for i, ln in enumerate(lines):
        if ln.strip() == SETTINGS_OPEN:
            for j in range(i + 1, len(lines)):
                if lines[j].strip() == "%%":
                    try:
                        data = json.loads("\n".join(lines[i + 1 : j]))
                    except ValueError as exc:
                        raise _BadSettings from exc
                    if not isinstance(data, dict):
                        raise _BadSettings
                    return i, j, data
            raise _BadSettings
    return None


def migrate_lines(lines: list[str]) -> list[str]:
    """Rechnet ein Board mit alten Spalten auf die drei neuen um.

    Karten aus Backlog/Heute landen in Aufgaben, In Arbeit wird In Bearbeitung, Erledigt wird Fertig.
    Reihenfolge und Häkchen bleiben, Vorwort und Frontmatter bleiben. Der Einstellungsblock bekommt
    genau drei list-collapse-Einträge. Gibt `lines` unverändert zurück, wenn nichts zu tun ist oder
    das Layout ungewohnt ist (dann fasst die Funktion nichts an).
    """
    try:
        settings = _settings_data(lines)
    except _BadSettings:
        return lines
    if settings is not None:
        i, j, data = settings
        if any(ln.strip() for ln in lines[j + 1 :]):  # Einstellungen müssen das Ende sein
            return lines
        body = lines[:i]
        collapse = data.get("list-collapse")
    else:
        body = lines
        collapse = None
    if any(ln.strip().startswith("%%") for ln in body):
        return lines
    sections = _sections(body)
    if not sections:
        return lines
    names = [s.name for s in sections]
    collapse_ok = settings is None or (isinstance(collapse, list) and len(collapse) == len(COLUMNS))
    if set(names) == set(COLUMNS) and len(names) == len(COLUMNS) and collapse_ok:
        return lines

    first = sections[0].header
    cr = "\r" if body[first].endswith("\r") else ""  # CRLF-Dateien bleiben CRLF
    bodies: dict[str, list[str]] = {col: [] for col in COLUMNS}
    for sec in sections:
        chunk = body[sec.header + 1 : sec.end]
        while chunk and not chunk[0].strip():
            chunk = chunk[1:]
        while chunk and not chunk[-1].strip():
            chunk = chunk[:-1]
        bodies[_target_column(sec.name)].extend(chunk)

    out = body[:first]
    for col in COLUMNS:
        out += [f"## {col}{cr}", cr, *bodies[col]]
        if bodies[col]:
            out.append(cr)

    old = collapse if isinstance(collapse, list) else []
    # Alte Reihenfolge 0=Backlog, 2=In Arbeit, 3=Erledigt; Heute (1) fällt weg.
    keep = [bool(old[k]) if k < len(old) else False for k in (0, 2, 3)]
    data = dict(settings[2]) if settings is not None else {"kanban-plugin": "board"}
    data["list-collapse"] = keep
    block = [
        SETTINGS_OPEN + cr,
        json.dumps(data, separators=(",", ":"), ensure_ascii=False) + cr,
        "%%" + cr,
    ]
    trailing = lines[j + 1 :] if settings is not None else [""]
    return out + block + trailing


def _read_board() -> tuple[list[str] | None, bool]:
    """Import once and migrate only the destination, under the usual write checks."""
    path = board_path()
    try:
        original = read_text_exact(path)
    except FileNotFoundError:
        original = None
    if original is None:
        legacy = legacy_board_path()
        if legacy is None or legacy == path or not legacy.is_file():
            return None, False
        source = read_text_exact(legacy)
    else:
        source = original
    lines = migrate_lines(source.split("\n"))
    updated = "\n".join(lines)
    if updated != original:
        save_edit(path, original, updated)
    return lines, updated != original


def migrate_board() -> bool:
    return _read_board()[1]


def _load() -> list[str] | None:
    return _read_board()[0]


def _save(original: list[str] | None, lines: list[str]) -> None:
    previous = None if original is None else "\n".join(original)
    save_edit(board_path(), previous, "\n".join(lines))


def _item_end(lines: list[str], idx: int) -> int:
    end = idx + 1
    while end < len(lines) and lines[end].startswith((" ", "\t")) and lines[end].strip():
        end += 1
    return end


def _insert(lines: list[str], column: str, line: str, continuation=(), position: int | None = None) -> list[str]:
    """Fügt eine Zeile an der gewünschten Stelle oder am Ende ein, ohne den Rest der Datei zu verändern."""
    sec = _find_section(lines, column)
    assert sec is not None  # wird vorher geprüft
    existing = [it for it in _items(lines) if it.column == sec.name]
    # split("\n") retains carriage returns on existing lines. Match the section.
    cr = "\r" if lines[sec.header].endswith("\r") else ""
    added = [line + cr, *continuation]
    if position is not None and not 0 <= position <= len(existing):
        raise ValueError("Ungültige Position.")
    if position is not None and position < len(existing):
        pos = existing[position].idx
    elif existing:
        pos = _item_end(lines, existing[-1].idx)
    elif sec.header + 1 < sec.end and lines[sec.header + 1].strip() == "":
        pos = sec.header + 2
        added.append(cr)
    else:
        pos = sec.header + 1
        added = [cr, *added, cr]
    return lines[:pos] + added + lines[pos:]


def _remove_at(lines: list[str], idx: int) -> list[str]:
    new = lines[:idx] + lines[_item_end(lines, idx):]
    # Keine doppelte Leerzeile zurücklassen.
    if 0 < idx < len(new) and new[idx - 1].strip() == "" and new[idx].strip() == "":
        new = new[:idx] + new[idx + 1 :]
    return new


def _match(lines: list[str], query: str) -> tuple[Item | None, str | None]:
    """Findet genau einen Eintrag. Bei Mehrdeutigkeit kommen die Kandidaten zurück, nicht eine Vermutung."""
    q = (query or "").strip().casefold()
    if not q:
        return None, "Fehler: Welche Aufgabe? Bitte Text angeben."
    items = _items(lines)
    hits = [it for it in items if q in it.text.casefold()]
    if not hits:
        return None, f"Keine Aufgabe passt zu „{query.strip()}“."
    if len(hits) > 1:
        exact = [it for it in hits if _strip_due(it.text).casefold() == q]
        if len(exact) == 1:
            return exact[0], None
        cands = "\n".join(f"- {it.column}: {_display(it.text)}" for it in hits[:8])
        return None, f"Mehrdeutig, welche meinst du?\n{cands}"
    return hits[0], None


def _no_board() -> str:
    return "Es gibt noch kein Board. Lege zuerst eine Aufgabe an."


@handle_file_errors
def kanban_list(column: str | None = None) -> str:
    """Zeigt die Aufgaben des Kanban-Boards, gegliedert nach Spalten (Aufgaben, In Bearbeitung, Fertig).

    Optional `column` für genau eine Spalte. Fertig zeigt nur die letzten 5 Einträge.
    """
    lines = _load()
    if lines is None:
        return "Das Board ist leer (noch keine Datei)."
    target: str | None = None
    if column and column.strip():
        resolved = _column_or_error(lines, column)
        if resolved.startswith("Fehler"):
            return resolved
        target = resolved
    out: list[str] = []
    for sec in _sections(lines):
        if target and sec.name != target:
            continue
        items = [it for it in _items(lines) if it.column == sec.name]
        if not items:
            out.append(f"{sec.name} (leer)")
            continue
        shown = items
        hidden = 0
        if sec.name == DONE_COLUMN and not target and len(items) > DONE_SHOWN:
            hidden = len(items) - DONE_SHOWN
            shown = items[-DONE_SHOWN:]
        out.append(f"{sec.name} ({len(items)}):")
        if hidden:
            out.append(f"  (+{hidden} ältere ausgeblendet)")
        out += [f"- {_display(it.text)}" for it in shown]
    return "\n".join(out) if out else "Das Board hat keine Spalten."


def _card_text(text: str, due: str | None = None) -> tuple[str, str | None]:
    clean = _strip_due(" ".join((text or "").split()))
    if not clean or "\0" in clean:
        raise ValueError("Ungültige oder leere Aufgabe.")
    if len(clean) > ITEM_MAX:
        raise ValueError(f"Aufgabe zu lang (max. {ITEM_MAX} Zeichen).")
    value = due if due and due.strip() else _due_of(text or "")
    try:
        return clean, _parse_due(value) if value else None
    except ValueError as exc:
        raise ValueError("Fälligkeit nicht verstanden. Bitte YYYY-MM-DD, 'heute' oder 'morgen' angeben.") from exc


def _card_line(checked: bool, text: str, due: str | None = None) -> str:
    box = "x" if checked else " "
    return f"- [{box}] {text}" + (f" @{{{due}}}" if due else "")


def _add(lines: list[str], column: str, clean: str, due: str | None) -> list[str]:
    for it in _items(lines):
        if _strip_due(it.text).casefold() == clean.casefold():
            raise ValueError(f"Gibt es schon in {it.column}: {_display(it.text)}")
    return _insert(lines, column, _card_line(column == DONE_COLUMN, clean, due))


@handle_file_errors
def kanban_add(text: str, column: str = DEFAULT_COLUMN, due: str | None = None) -> str:
    """Legt eine neue Aufgabe auf dem Kanban-Board an. Standard-Spalte: Aufgaben.

    `due` ist optional: Datum YYYY-MM-DD, 'heute' oder 'morgen'. Spalten: Aufgaben, In Bearbeitung, Fertig.
    """
    try:
        clean, due_value = _card_text(text, due)
    except ValueError as exc:
        return f"Fehler: {exc}"
    original = _load()
    lines = original if original is not None else list(BOARD_TEMPLATE)
    resolved = _column_or_error(lines, column)
    if resolved.startswith("Fehler"):
        return resolved
    try:
        _save(original, _add(lines, resolved, clean, due_value))
    except ValueError as exc:
        return str(exc)
    suffix = f" (fällig {due_value})" if due_value else ""
    return f"Hinzugefügt zu {resolved}: {clean}{suffix}"


def _relocate(lines: list[str], item: Item, target: str, position: int | None = None) -> list[str]:
    continuation = lines[item.idx + 1 : _item_end(lines, item.idx)]
    rest = _remove_at(lines, item.idx)
    return _insert(rest, target, _card_line(target == DONE_COLUMN, item.text), continuation, position)


def _move(item_query: str, to_column: str, done: bool) -> str:
    lines = _load()
    if lines is None:
        return _no_board()
    item, err = _match(lines, item_query)
    if err:
        return err
    target = _column_or_error(lines, DONE_COLUMN if done else to_column)
    if target.startswith("Fehler"):
        return target
    if item.column == target:
        if done and not item.checked:
            updated = lines.copy()
            updated[item.idx] = lines[item.idx].replace("[ ]", "[x]", 1)
            _save(lines, updated)
            return f"Erledigt: {_display(item.text)}"
        if done:
            return f"Schon erledigt: {_display(item.text)}"
        return f"Ist schon in {target}: {_display(item.text)}"
    _save(lines, _relocate(lines, item, target))
    verb = "Erledigt" if target == DONE_COLUMN else f"Verschoben nach {target}"
    return f"{verb}: {_display(item.text)}"


@handle_file_errors
def kanban_move(item: str, to_column: str) -> str:
    """Verschiebt eine Aufgabe in eine andere Spalte. `item` ist ein Teiltext (ohne Groß/Kleinschreibung).

    Bei mehreren Treffern nennt die Antwort die Kandidaten statt zu raten.
    Spalten: Aufgaben, In Bearbeitung, Fertig.
    """
    return _move(item, to_column, done=False)


@handle_file_errors
def kanban_done(item: str) -> str:
    """Markiert eine Aufgabe als erledigt: verschiebt sie nach Fertig und hakt sie ab.

    `item` ist ein Teiltext des Aufgabentexts. Bei Mehrdeutigkeit nennt die Antwort die Kandidaten.
    """
    return _move(item, DONE_COLUMN, done=True)


@handle_file_errors
def kanban_remove(item: str) -> str:
    """Löscht eine Aufgabe vom Board komplett. `item` ist ein Teiltext. Bei Mehrdeutigkeit: Kandidaten.

    Verschieben oder abhaken statt löschen: lieber kanban_done verwenden.
    """
    lines = _load()
    if lines is None:
        return _no_board()
    found, err = _match(lines, item)
    if err:
        return err
    _save(lines, _remove_at(lines, found.idx))
    return f"Entfernt aus {found.column}: {_display(found.text)}"


def _suggest_first_step(text: str) -> str:
    """Kleine Stichwort-Heuristik für einen ersten Schritt (kein LLM-Aufruf)."""
    t = text.casefold()
    rules = [
        (("anmeld", "login", "einlog"), "Zugangsdaten bereitlegen und den Anmeldebefehl im Terminal starten."),
        (("einricht", "setup", "installier"), "Die Einstellungen öffnen und nur den ersten Schritt machen."),
        (("testen", "test"), "Einen konkreten Testfall festlegen und einmal ausprobieren."),
        (("mail", "schreib", "nachricht", "text"), "Die wichtigsten Stichpunkte notieren, Rest später."),
        (("kauf", "bestell"), "Zwei Anbieter oder Preise vergleichen."),
    ]
    for keys, step in rules:
        if any(k in t for k in keys):
            return step
    return "In 10 Minuten anfangen: nur den ersten konkreten Handgriff festlegen."


@handle_file_errors
def kanban_next() -> str:
    """Schlägt die eine nächste Aufgabe vor: zuerst In Bearbeitung, dann die früheste Fälligkeit in Aufgaben,
    sonst die erste Aufgabe in Aufgaben.

    Gibt die Aufgabe mit einem Vorschlag für einen ersten kleinen Schritt zurück.
    """
    lines = _load()
    if lines is None:
        return "Nichts offen: das Board ist leer."
    items = _items(lines)
    open_items = [it for it in items if not it.checked and it.column != DONE_COLUMN]
    doing = [it for it in open_items if it.column.casefold() == DOING_COLUMN.casefold()]
    pick = doing[0] if doing else None
    if pick is None:
        todo = [it for it in open_items if it.column.casefold() == DEFAULT_COLUMN.casefold()]
        dated = sorted((it for it in todo if _due_of(it.text)), key=lambda it: _due_of(it.text))
        pick = dated[0] if dated else (todo[0] if todo else None)
    if pick is None:
        return "Nichts offen. Alles erledigt."
    return f"Als Nächstes: {_display(pick.text)}\nErster kleiner Schritt: {_suggest_first_step(pick.text)}"


def _revision(lines: list[str]) -> str:
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def board_snapshot(if_none_match: str | None = None) -> dict | None:
    lines = _load() or BOARD_TEMPLATE
    revision = _revision(lines)
    if if_none_match == f'"{revision}"':
        return None
    columns = {name: [] for name in COLUMNS}
    for item in _items(lines):
        if item.column in columns:
            columns[item.column].append({
                "id": f"{revision}:{item.idx}", "text": _strip_due(item.text),
                "checked": item.checked, "due": _due_of(item.text),
            })
    return {"revision": revision, "columns": [{"name": k, "cards": v} for k, v in columns.items()]}


def change_board(action: str, data: dict) -> None:
    """IDs include the file revision so old line numbers can never target another card."""
    original = _load()
    lines = original if original is not None else BOARD_TEMPLATE
    if action in ("add", "edit"):
        text = data.get("text")
        if not isinstance(text, str):
            raise ValueError("Aufgabentext fehlt.")
        clean, due = _card_text(text)
    if action == "add":
        if not _find_section(lines, DEFAULT_COLUMN):
            raise ValueError("Spalte Aufgaben fehlt.")
        updated = _add(lines, DEFAULT_COLUMN, clean, due)
    else:
        revision = _revision(lines)
        item = next((it for it in _items(lines) if f"{revision}:{it.idx}" == data.get("id")), None)
        if item is None:
            raise EditConflict
        if action == "delete":
            updated = _remove_at(lines, item.idx)
        elif action == "edit":
            updated = lines.copy()
            cr = "\r" if lines[item.idx].endswith("\r") else ""
            updated[item.idx] = _card_line(item.checked, clean, due) + cr
        elif action in ("move", "done"):
            target = DONE_COLUMN if action == "done" else data.get("column")
            position = data.get("position")
            if target not in COLUMNS or not _find_section(lines, target):
                raise ValueError("Ungültige Spalte.")
            if position is not None and type(position) is not int:
                raise ValueError("Ungültige Position.")
            updated = _relocate(lines, item, target, position)
        else:
            raise ValueError("Unbekannte Aktion.")
    _save(original, updated)


def kanban_open() -> str:
    """Öffnet das lokale Ultron Board auf dem Bildschirm."""
    from .board_server import open_board

    return open_board()
