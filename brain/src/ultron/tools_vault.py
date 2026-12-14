"""Vault-Tools: Obsidian-Notizen (Langzeitgedächtnis) suchen, lesen, ergänzen."""

from __future__ import annotations

import re
from pathlib import Path

from ultron.config import settings
from ultron.tools_common import (
    SKIP_DIRS,
    board_path,
    handle_file_errors,
    local_now,
    read_text_exact,
    save_edit,
    vault_root,
)

READ_LIMIT = 6000
APPEND_MAX = 1000
NEW_NOTE_FOLDERS = {"ideen": "Ideen", "technik": "Technik"}
SECRET_PATTERNS = [
    re.compile(r"passw(or)?d\s*[:=]", re.IGNORECASE),
    re.compile(r"passwort", re.IGNORECASE),
    re.compile(r"api[\s_-]?key", re.IGNORECASE),
    # Lange Zeichenfolgen aus Buchstaben UND Ziffern (Tokens, Schlüssel).
    re.compile(r"(?=[A-Za-z0-9_\-]*\d)(?=[A-Za-z0-9_\-]*[A-Za-z])[A-Za-z0-9_\-]{32,}"),
]


def _root() -> Path:
    return vault_root().resolve()


def _resolve_inside(rel: str, root: Path) -> Path:
    """Löst einen vault-relativen Pfad auf und lehnt alles ab, was den Vault verlässt."""
    if Path(rel).is_absolute() or ".." in Path(rel).parts or not rel.isprintable():
        raise ValueError("Ungültiger Notizpfad.")
    target = (root / rel).resolve()
    if target.suffix.lower() != ".md":
        raise ValueError("Nur Markdown-Notizen sind erlaubt.")
    try:
        parts = target.relative_to(root).parts
    except ValueError as exc:
        raise ValueError("Pfad liegt außerhalb des Vaults.") from exc
    if any(part in SKIP_DIRS for part in parts):
        raise ValueError("Dieser Ordner wird nicht gelesen.")
    return target


def _title_of(path: Path, text: str) -> str:
    """Titel: Frontmatter `title:`, sonst erste `# `-Überschrift, sonst Dateiname."""
    fm = _frontmatter(text)
    m = re.search(r"(?m)^title:\s*(.+)$", fm)
    if m:
        return m.group(1).strip().strip('"')
    m = re.search(r"(?m)^# (.+)$", text)
    if m:
        return m.group(1).strip()
    return path.stem


def _frontmatter(text: str) -> str:
    if not text.startswith("---\n"):
        return ""
    end = text.find("\n---", 4)
    return text[4:end] if end != -1 else ""


def _clip(line: str, width: int = 160) -> str:
    line = line.strip()
    return line if len(line) <= width else line[: width - 1] + "…"


@handle_file_errors
def vault_search(query: str, limit: int = 8) -> str:
    """Sucht (ohne Groß/Kleinschreibung) in allen Notizen des Vaults nach einem Wort oder Satz.

    Gibt pro Treffer Pfad, Titel und bis zu zwei passende Zeilen zurück.
    Nutze das, um Fragen zu Projekten, Startup, Ideen oder Team zu beantworten.
    """
    query = (query or "").strip()
    if not query:
        return "Fehler: Suchbegriff fehlt."
    limit = max(1, min(int(limit or 8), 20))
    root = _root()
    if not root.is_dir():
        return f"Fehler: Vault nicht gefunden: {root}"
    needle = query.lower()
    hits: list[str] = []
    for path in sorted(root.rglob("*.md")):
        if path.is_symlink() or not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in SKIP_DIRS or part.startswith(".") for part in rel_parts[:-1]):
            continue
        try:
            text = read_text_exact(path)
        except (OSError, UnicodeDecodeError):
            continue
        rel = "/".join(rel_parts)
        title = _title_of(path, text)
        matching = [ln for ln in text.splitlines() if needle in ln.lower()]
        name_hit = needle in rel.lower() or needle in title.lower()
        if not matching and not name_hit:
            continue
        block = [f"- {rel} — {title}"]
        block += [f"  > {_clip(ln)}" for ln in matching[:2]]
        hits.append("\n".join(block))
        if len(hits) >= limit:
            break
    if not hits:
        return f"Keine Treffer für „{query}“."
    return f"{len(hits)} Treffer für „{query}“:\n" + "\n".join(hits)


@handle_file_errors
def vault_read(path: str) -> str:
    """Liest den Inhalt einer Vault-Notiz. `path` ist relativ zum Vault, z. B. 'Technik/Ultron.md'.

    Nur .md-Dateien innerhalb des Vaults. Lange Notizen werden nach 6000 Zeichen gekürzt.
    """
    rel = (path or "").strip()
    if not rel:
        return "Fehler: Pfad fehlt."
    if not rel.lower().endswith(".md"):
        return "Fehler: Nur Markdown-Notizen (.md) können gelesen werden."
    root = _root()
    try:
        target = _resolve_inside(rel, root)
    except ValueError as exc:
        return f"Fehler: {exc}"
    if not target.is_file():
        return f"Fehler: Notiz nicht gefunden: {rel}"
    text = read_text_exact(target)
    if len(text) > READ_LIMIT:
        return text[:READ_LIMIT] + f"\n… (gekürzt, {READ_LIMIT} von {len(text)} Zeichen)"
    return text


@handle_file_errors
def vault_overview() -> str:
    """Gibt die Übersichtskarte des Vaults (Map.md) zurück: Struktur und Einstiegspunkte."""
    return vault_read("Map.md")


def _looks_secret(text: str) -> bool:
    return any(p.search(text) for p in SECRET_PATTERNS)


def _set_aktualisiert(text: str, day: str) -> str:
    """Setzt `aktualisiert:` im Frontmatter auf das heutige Datum, falls die Eigenschaft existiert."""
    if not text.startswith("---\n"):
        return text
    end = text.find("\n---", 4)
    if end == -1:
        return text
    fm, rest = text[:end], text[end:]
    fm = re.sub(r"(?m)^aktualisiert:.*$", f"aktualisiert: {day}", fm, count=1)
    return fm + rest


def _new_note_text(folder: str, title: str, bullet: str, day: str) -> str:
    if folder == "Ideen":
        head = (
            "---\n"
            "type: idee\n"
            "status: Gedanke\n"
            "bereich: Ideen\n"
            f"von: {settings['user_name']}\n"
            f"datum: {day}\n"
            "tags:\n"
            "  - idee\n"
            "---\n"
        )
    else:
        head = (
            "---\n"
            "type: wissen\n"
            f"bereich: {folder}\n"
            f"aktualisiert: {day}\n"
            "tags:\n"
            "  - kontext\n"
            "---\n"
        )
    return f"{head}# {title}\n\n{bullet}\n"


@handle_file_errors
def vault_append(path: str, text: str) -> str:
    """Hängt einen datierten Stichpunkt an eine bestehende Notiz an, oder legt eine neue Notiz an.

    Neue Notizen sind nur unter Ideen/ oder Technik/ erlaubt. Der Text darf keine Passwörter,
    Tokens oder Schlüssel enthalten; so etwas wird abgelehnt.
    """
    rel = (path or "").strip()
    text = " ".join((text or "").split())
    if not rel:
        return "Fehler: Pfad fehlt."
    if not text:
        return "Fehler: Text fehlt."
    if len(text) > APPEND_MAX:
        return f"Fehler: Text zu lang (max. {APPEND_MAX} Zeichen)."
    if _looks_secret(text):
        return "Fehler: Sieht nach einem Geheimnis aus (Passwort, Token oder Schlüssel). Wird nicht gespeichert."
    if not rel.lower().endswith(".md"):
        rel += ".md"

    root = _root()
    try:
        target = _resolve_inside(rel, root)
    except ValueError as exc:
        return f"Fehler: {exc}"

    # Resolve the canonical spelling before checking for collisions. A request
    # for ideen/X must never replace an existing Ideen/X or the board.
    parts = Path(rel).parts
    folder = NEW_NOTE_FOLDERS.get(parts[0].casefold()) if parts else None
    if not target.exists() and folder and len(parts) >= 2:
        rel = "/".join([folder, *parts[1:]])
        try:
            target = _resolve_inside(rel, root)
        except ValueError as exc:
            return f"Fehler: {exc}"

    if target == board_path().resolve():
        return "Fehler: Das Board wird über die Kanban-Tools gepflegt."

    day = local_now().date().isoformat()
    bullet = f"- ({day}) {text}"

    if target.is_file():
        original = read_text_exact(target)
        updated = _set_aktualisiert(original, day)
        if updated and not updated.endswith("\n"):
            updated += "\n"
        updated += bullet + "\n"
        save_edit(target, original, updated)
        return f"Ergänzt in {rel}: {bullet}"

    resolved_parts = target.relative_to(root).parts
    if not folder or len(resolved_parts) < 2 or resolved_parts[0] != folder:
        return "Fehler: Neue Notizen nur unter Ideen/ oder Technik/ anlegen."
    title = target.stem
    save_edit(target, None, _new_note_text(folder, title, bullet, day))
    return f"Neue Notiz {rel} angelegt: {bullet}"
