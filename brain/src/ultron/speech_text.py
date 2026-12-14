"""Text für die Sprachausgabe: Datum, Uhrzeit, Zahlen, Abkürzungen und Markdown als gesprochene Wörter.

Einstieg:
    normalize(text: str, lang: str) -> str      lang: "de" oder "en" (auch "de-AT", "en-US")

Nur Standardbibliothek, reine Funktionen, keine Abhängigkeit von TTS oder Audio.
"""

from __future__ import annotations

import re

# ---------- Zahlen Deutsch ----------

_UNITS_DE = [
    "null", "eins", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun", "zehn",
    "elf", "zwölf", "dreizehn", "vierzehn", "fünfzehn", "sechzehn", "siebzehn", "achtzehn", "neunzehn",
]
_UNIT_PART_DE = ["", "ein", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun"]
_TENS_DE = {2: "zwanzig", 3: "dreißig", 4: "vierzig", 5: "fünfzig", 6: "sechzig", 7: "siebzig", 8: "achtzig", 9: "neunzig"}
_ORDINAL_DE = {
    1: "erster", 2: "zweiter", 3: "dritter", 4: "vierter", 5: "fünfter", 6: "sechster", 7: "siebter",
    8: "achter", 9: "neunter", 10: "zehnter", 11: "elfter", 12: "zwölfter", 20: "zwanzigster",
    30: "dreißigster", 40: "vierzigster", 50: "fünfzigster", 60: "sechzigster", 70: "siebzigster",
    80: "achtzigster", 90: "neunzigster", 100: "hundertster", 1000: "tausendster",
}
MONTHS_DE = [
    "Januar", "Februar", "März", "April", "Mai", "Juni",
    "Juli", "August", "September", "Oktober", "November", "Dezember",
]


def cardinal_de(n: int) -> str:
    """Kardinalzahl auf Deutsch, 0 bis 999 999 999 (1 -> 'eins', 21 -> 'einundzwanzig')."""
    if n < 0:
        raise ValueError("negative Zahl")
    if n < 20:
        return _UNITS_DE[n]
    if n < 100:
        tens, ones = divmod(n, 10)
        return _TENS_DE[tens] if ones == 0 else f"{_UNIT_PART_DE[ones]}und{_TENS_DE[tens]}"
    if n < 1000:
        hundreds, rest = divmod(n, 100)
        head = "hundert" if hundreds == 1 else f"{_UNITS_DE[hundreds]}hundert"
        return head + (cardinal_de(rest) if rest else "")
    if n < 1_000_000:
        thousands, rest = divmod(n, 1000)
        head = "eintausend" if thousands == 1 else f"{cardinal_de(thousands)}tausend"
        return head + (cardinal_de(rest) if rest else "")
    millions, rest = divmod(n, 1_000_000)
    head = "eine Million" if millions == 1 else f"{cardinal_de(millions)} Millionen"
    return head + (" " + cardinal_de(rest) if rest else "")


def year_de(year: int) -> str:
    """Jahreszahl: 1900 -> 'neunzehnhundert', 2026 -> 'zweitausendsechsundzwanzig'."""
    if 1100 <= year <= 1999:
        hundreds, rest = divmod(year, 100)
        return cardinal_de(hundreds) + "hundert" + (cardinal_de(rest) if rest else "")
    return cardinal_de(year)


def ordinal_de(n: int) -> str:
    """Ordinalzahl, Grundform: 3 -> 'dritter', 13 -> 'dreizehnter', 21 -> 'einundzwanzigster'."""
    if n in _ORDINAL_DE:
        return _ORDINAL_DE[n]
    if n <= 0:
        raise ValueError("Ordinalzahl muss positiv sein")
    word = cardinal_de(n)
    for ending, replacement in (("drei", "dritter"), ("sieben", "siebter"), ("acht", "achter"), ("eins", "erster")):
        if word.endswith(ending):
            return word[: -len(ending)] + replacement
    if word.endswith(("ig", "hundert", "tausend")):
        return word + "ster"
    return word + "ter"


def _ordinal_form_de(n: int, article: str | None) -> str:
    """Flexion nach Artikel: 'der' -> schwach ('dreizehnte'), 'am/vom/zum/bis zum' -> Dativ ('dreizehnten')."""
    base = ordinal_de(n)
    if article == "weak":
        return base[:-1]
    if article == "oblique":
        return base[:-1] + "n"
    return base


def _digits_de(digits: str) -> str:
    return " ".join(_UNITS_DE[int(char)] for char in digits)


def _int_de(digits: str, standalone: bool) -> str:
    """Ganze Zahl aus einer Ziffernfolge. Lange Folgen und führende Nullen werden Ziffer für Ziffer gelesen."""
    if len(digits) >= 7 or (len(digits) > 1 and digits.startswith("0")):
        return _digits_de(digits)
    value = int(digits)
    if standalone and len(digits) == 4 and 1100 <= value <= 1999:
        return year_de(value)
    return cardinal_de(value)


def _frac_de(digits: str) -> str:
    """Nachkommastellen: '5' -> 'fünf', '12' -> 'zwölf', '05' -> 'null fünf'."""
    if len(digits) <= 2 and not digits.startswith("0"):
        return cardinal_de(int(digits))
    return _digits_de(digits)


def num_de(token: str) -> str:
    """Eine Zahl wie '7', '1.200', '2,5', '3.12', '1.200,50' auf Deutsch."""
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", token):
        return cardinal_de(int(token.replace(".", "")))
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+,\d+", token):
        whole, frac = token.split(",")
        return f"{cardinal_de(int(whole.replace('.', '')))} Komma {_frac_de(frac)}"
    if "," in token:
        whole, frac = token.split(",", 1)
        return f"{_int_de(whole, False)} Komma {_frac_de(frac)}"
    if "." in token:  # Versionsnummern und Punktzahlen: 'Python 3.12' -> 'drei Punkt zwölf'
        whole, frac = token.split(".", 1)
        return f"{_int_de(whole, False)} Punkt {_frac_de(frac)}"
    return _int_de(token, True)


# ---------- Zahlen Englisch ----------

_UNITS_EN = [
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen",
]
_TENS_EN = {2: "twenty", 3: "thirty", 4: "forty", 5: "fifty", 6: "sixty", 7: "seventy", 8: "eighty", 9: "ninety"}
_ORDINAL_SPECIAL_EN = {
    "one": "first", "two": "second", "three": "third", "five": "fifth",
    "eight": "eighth", "nine": "ninth", "twelve": "twelfth",
}
MONTHS_EN = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]


def cardinal_en(n: int) -> str:
    """Kardinalzahl auf Englisch, 0 bis 999 999 999 (21 -> 'twenty-one')."""
    if n < 0:
        raise ValueError("negative Zahl")
    if n < 20:
        return _UNITS_EN[n]
    if n < 100:
        tens, ones = divmod(n, 10)
        return _TENS_EN[tens] if ones == 0 else f"{_TENS_EN[tens]}-{_UNITS_EN[ones]}"
    if n < 1000:
        hundreds, rest = divmod(n, 100)
        return f"{_UNITS_EN[hundreds]} hundred" + (f" {cardinal_en(rest)}" if rest else "")
    if n < 1_000_000:
        thousands, rest = divmod(n, 1000)
        return f"{cardinal_en(thousands)} thousand" + (f" {cardinal_en(rest)}" if rest else "")
    millions, rest = divmod(n, 1_000_000)
    return f"{cardinal_en(millions)} million" + (f" {cardinal_en(rest)}" if rest else "")


def year_en(year: int) -> str:
    """Jahreszahl: 1999 -> 'nineteen ninety-nine', 2026 -> 'twenty twenty-six', 2006 -> 'two thousand six'."""
    if 2000 <= year <= 2009:
        return "two thousand" + (f" {_UNITS_EN[year - 2000]}" if year > 2000 else "")
    if 1100 <= year <= 1999 or 2010 <= year <= 2099:
        hundreds, rest = divmod(year, 100)
        if rest == 0:
            return f"{cardinal_en(hundreds)} hundred"
        if rest < 10:
            return f"{cardinal_en(hundreds)} oh {_UNITS_EN[rest]}"
        return f"{cardinal_en(hundreds)} {cardinal_en(rest)}"
    return cardinal_en(year)


def ordinal_en(n: int) -> str:
    """Ordinalzahl auf Englisch: 13 -> 'thirteenth', 21 -> 'twenty-first', 30 -> 'thirtieth'."""
    if n <= 0:
        raise ValueError("Ordinalzahl muss positiv sein")
    match = re.match(r"^(.*[ -])?([a-z]+)$", cardinal_en(n))
    prefix, last = (match.group(1) or "", match.group(2)) if match else ("", cardinal_en(n))
    if last in _ORDINAL_SPECIAL_EN:
        ordinal_last = _ORDINAL_SPECIAL_EN[last]
    elif last.endswith("y"):
        ordinal_last = last[:-1] + "ieth"
    else:
        ordinal_last = last + "th"
    return prefix + ordinal_last


def _digits_en(digits: str) -> str:
    return " ".join(_UNITS_EN[int(char)] for char in digits)


def _int_en(digits: str, standalone: bool) -> str:
    if len(digits) >= 7 or (len(digits) > 1 and digits.startswith("0")):
        return _digits_en(digits)
    value = int(digits)
    if standalone and len(digits) == 4 and 1100 <= value <= 2099:
        return year_en(value)
    return cardinal_en(value)


def _frac_en(digits: str) -> str:
    if len(digits) <= 2 and not digits.startswith("0"):
        return cardinal_en(int(digits))
    return _digits_en(digits)


def num_en(token: str) -> str:
    """Eine Zahl wie '7', '1,200', '3.12' auf Englisch."""
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+", token):
        return cardinal_en(int(token.replace(",", "")))
    if "." in token:  # 'Python 3.12' -> 'three point twelve'
        whole, frac = token.split(".", 1)
        number = cardinal_en(int(whole.replace(",", ""))) if "," in whole else _int_en(whole, False)
        return f"{number} point {_frac_en(frac)}"
    return _int_en(token, True)


# ---------- Datum und Uhrzeit ----------

_MONTH_ABBR_DE = {
    "jan": "Januar", "jänner": "Januar", "feb": "Februar", "mär": "März", "märz": "März",
    "apr": "April", "jun": "Juni", "jul": "Juli", "aug": "August", "sep": "September", "sept": "September",
    "okt": "Oktober", "nov": "November", "dez": "Dezember",
}
_MONTH_RE_DE = (
    r"Januar|Jänner|Jan|Februar|Feb|März|Mär|April|Apr|Mai|Juni|Jun|Juli|Jul|August|Aug|"
    r"September|Sept|Sep|Oktober|Okt|November|Nov|Dezember|Dez"
)
_MONTH_RE_EN = (
    r"January|February|March|April|May|June|July|August|September|October|November|December|"
    r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec"
)
_MONTH_ABBR_EN = {
    "jan": "January", "feb": "February", "mar": "March", "apr": "April", "jun": "June", "jul": "July",
    "aug": "August", "sep": "September", "sept": "September", "oct": "October", "nov": "November", "dec": "December",
}
# Artikel und Präpositionen vor einem Datum oder einer Ordnungszahl
_PRE_DE = r"(?P<pre>\b(?i:der|die|das|den|dem|des|am|vom|zum|im|auf dem|bis zum|seit dem|ab dem)\s+)?"


def _article_de(pre: str | None) -> str | None:
    word = (pre or "").strip().lower()
    if not word:
        return None
    return "weak" if word in ("der", "die", "das") else "oblique"


def _date_words_de(day: int, month: int, year: int | None, article: str | None) -> str:
    words = f"{_ordinal_form_de(day, article)} {MONTHS_DE[month - 1]}"
    return words + (f" {year_de(year)}" if year is not None else "")


def _valid_date(day: int, month: int) -> bool:
    return 1 <= day <= 31 and 1 <= month <= 12


_ISO_DE = re.compile(rf"{_PRE_DE}(?<!\d)(?P<y>\d{{4}})-(?P<m>\d{{2}})-(?P<d>\d{{2}})(?!\d)")
_DMY_DE = re.compile(rf"{_PRE_DE}(?<![\d.])(?P<d>\d{{1,2}})\.(?P<m>\d{{1,2}})\.(?P<y>\d{{4}})?(?!\d)")
_MONTHNAME_DE = re.compile(
    rf"{_PRE_DE}(?<![\d.])(?P<d>\d{{1,2}})\.\s*(?P<mn>{_MONTH_RE_DE})(?![A-Za-zÄÖÜäöüß])(?:\.?\s+(?P<y>\d{{4}})(?!\d))?"
)


def _sub_iso_de(match: re.Match) -> str:
    pre = match.group("pre") or ""
    day, month, year = int(match.group("d")), int(match.group("m")), int(match.group("y"))
    if not _valid_date(day, month):
        return match.group(0)
    return pre + _date_words_de(day, month, year, _article_de(pre))


_VERSION_WORDS = {
    "python", "version", "v", "java", "node", "php", "ruby", "go", "rust", "kotlin", "typescript",
    "release", "windows", "ios", "android", "macos", "office", "ubuntu", "kernel", "firefox", "chrome",
    "sdk", "api", "qt", "iphone",
}


def _is_version_context(text: str, start: int) -> bool:
    """'Python 3.12.' ist eine Version, kein Datum: davor steht ein Software-Wort."""
    before = re.search(r"([A-Za-z]+)\s*$", text[:start])
    return bool(before) and before.group(1).lower() in _VERSION_WORDS


def _sub_dmy_de(match: re.Match) -> str:
    pre = match.group("pre") or ""
    day, month = int(match.group("d")), int(match.group("m"))
    year = int(match.group("y")) if match.group("y") else None
    if not _valid_date(day, month):
        return match.group(0)
    if year is None and not pre and _is_version_context(match.string, match.start()):
        return match.group(0)
    return pre + _date_words_de(day, month, year, _article_de(pre))


def _sub_monthname_de(match: re.Match) -> str:
    pre = match.group("pre") or ""
    day = int(match.group("d"))
    full = _MONTH_ABBR_DE.get(match.group("mn").lower(), match.group("mn"))
    month = MONTHS_DE.index(full) + 1
    year = int(match.group("y")) if match.group("y") else None
    if not 1 <= day <= 31:
        return match.group(0)
    return pre + _date_words_de(day, month, year, _article_de(pre))


_TIME_DE = re.compile(r"(?<![\d:.])(?P<h>\d{1,2})(?::|\.(?=\d{2}\s*Uhr\b))(?P<m>\d{2})(?![\d:])(?:\s*Uhr\b)?")


def _sub_time_de(match: re.Match) -> str:
    hour, minute = int(match.group("h")), int(match.group("m"))
    if hour > 23 or minute > 59:
        return match.group(0)
    hour_word = "ein" if hour == 1 else cardinal_de(hour)
    return f"{hour_word} Uhr" + ("" if minute == 0 else f" {cardinal_de(minute)}")


_ABBR_DE = [
    (re.compile(r"\bz\.\s?B\."), "zum Beispiel"),
    (re.compile(r"\bd\.\s?h\."), "das heißt"),
    (re.compile(r"\bu\.\s?a\."), "unter anderem"),
    (re.compile(r"\busw\."), "und so weiter"),
    (re.compile(r"\bbzw\."), "beziehungsweise"),
    (re.compile(r"\binkl\."), "inklusive"),
    (re.compile(r"\bca\."), "circa"),
    (re.compile(r"\bNr\."), "Nummer"),
    (re.compile(r"\bHr\."), "Herr"),
    (re.compile(r"\bDr\."), "Doktor"),
    (re.compile(r"\bProf\."), "Professor"),
    (re.compile(r"\bevtl\."), "eventuell"),
    (re.compile(r"\bggf\."), "gegebenenfalls"),
    (re.compile(r"\bvgl\."), "vergleiche"),
    (re.compile(r"\bStd\."), "Stunden"),
    (re.compile(r"\bTel\."), "Telefon"),
    (re.compile(r"\bFr\.(?=\s+[A-ZÄÖÜ])"), "Frau"),
    (re.compile(r"\bMo\.(?=\s*,|\s+\d)"), "Montag"),
    (re.compile(r"\bDi\.(?=\s*,|\s+\d)"), "Dienstag"),
    (re.compile(r"\bMi\.(?=\s*,|\s+\d)"), "Mittwoch"),
    (re.compile(r"\bDo\.(?=\s*,|\s+\d)"), "Donnerstag"),
    (re.compile(r"\bFr\.(?=\s*,|\s+\d)"), "Freitag"),
    (re.compile(r"\bSa\.(?=\s*,|\s+\d)"), "Samstag"),
    (re.compile(r"\bSo\.(?=\s*,|\s+\d)"), "Sonntag"),
]
_MONTH_ABBR_STANDALONE_DE = re.compile(r"\b(Jan|Feb|Mär|Apr|Jun|Jul|Aug|Sept|Sep|Okt|Nov|Dez)\.(?=\s*\d|\s|,|$)")

_ABBR_EN = [
    (re.compile(r"\be\.g\."), "for example"),
    (re.compile(r"\bi\.e\."), "that is"),
    (re.compile(r"\betc\."), "et cetera"),
    (re.compile(r"\bvs\."), "versus"),
    (re.compile(r"\bapprox\."), "approximately"),
    (re.compile(r"\bNo\.(?=\s*\d)"), "number"),
    (re.compile(r"\bDr\."), "Doctor"),
    (re.compile(r"\bMr\."), "Mister"),
]
_WEEKDAY_ABBR_EN = {
    "Mon": "Monday", "Tue": "Tuesday", "Wed": "Wednesday", "Thu": "Thursday",
    "Fri": "Friday", "Sat": "Saturday", "Sun": "Sunday",
}
_WEEKDAY_ABBR_EN_RE = re.compile(r"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\.(?=\s*,|\s+\d)")
_MONTH_ABBR_STANDALONE_EN = re.compile(r"\b(Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)\.(?=\s*\d|\s|,|$)")

_TIME_EN = re.compile(
    r"(?<![\d:.])(?P<h>\d{1,2}):(?P<m>\d{2})(?![\d:])(?:\s?(?P<ap>[AaPp])\.?[Mm]\.?(?![A-Za-z]))?"
)


def _sub_time_en(match: re.Match) -> str:
    hour, minute = int(match.group("h")), int(match.group("m"))
    if hour > 23 or minute > 59:
        return match.group(0)
    if match.group("ap"):
        suffix = "a.m." if match.group("ap").lower() == "a" else "p.m."
        hour12 = hour
    else:
        suffix = "a.m." if hour < 12 else "p.m."
        hour12 = hour % 12 or 12
    if suffix.endswith(".") and match.string[match.end():match.end() + 1] == ".":
        suffix = suffix[:-1]  # „eight fifteen p.m.“ plus Satzpunkt, nicht „p.m..“
    hour_word = cardinal_en(hour12)
    if minute == 0:
        return f"{hour_word} {suffix}"
    if minute < 10:
        return f"{hour_word} oh {_UNITS_EN[minute]} {suffix}"
    return f"{hour_word} {cardinal_en(minute)} {suffix}"


_ISO_EN = re.compile(r"(?<!\d)(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})(?!\d)")
_DMY_EN = re.compile(r"(?<![\d.])(?P<d>\d{1,2})\.(?P<m>\d{1,2})\.(?P<y>\d{4})?(?!\d)")
_MONTH_FIRST_EN = re.compile(
    rf"\b(?P<mn>{_MONTH_RE_EN})\.?\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?!\d)(?:,?\s+(?P<y>\d{{4}})(?!\d))?"
)
_DAY_FIRST_EN = re.compile(
    rf"(?<![\d.])(?P<d>\d{{1,2}})(?:st|nd|rd|th)?\.?\s+(?P<mn>{_MONTH_RE_EN})(?![A-Za-z])(?:,?\s+(?P<y>\d{{4}})(?!\d))?"
)


def _month_en(name: str) -> str:
    return _MONTH_ABBR_EN.get(name.lower(), name)


def _date_words_en(day: int, month_name: str, year: int | None) -> str:
    words = f"{month_name} {ordinal_en(day)}"
    return words + (f", {year_en(year)}" if year is not None else "")


def _sub_iso_en(match: re.Match) -> str:
    day, month, year = int(match.group("d")), int(match.group("m")), int(match.group("y"))
    if not _valid_date(day, month):
        return match.group(0)
    return _date_words_en(day, MONTHS_EN[month - 1], year)


def _sub_dmy_en(match: re.Match) -> str:
    day, month = int(match.group("d")), int(match.group("m"))
    year = int(match.group("y")) if match.group("y") else None
    if not _valid_date(day, month):
        return match.group(0)
    if year is None and _is_version_context(match.string, match.start()):
        return match.group(0)
    return _date_words_en(day, MONTHS_EN[month - 1], year)


def _sub_month_first_en(match: re.Match) -> str:
    day = int(match.group("d"))
    if not 1 <= day <= 31:
        return match.group(0)
    year = int(match.group("y")) if match.group("y") else None
    return _date_words_en(day, _month_en(match.group("mn")), year)


# ---------- Ordnungszahlen, Geld, Prozent, Grad ----------

_ORD_DE = re.compile(rf"{_PRE_DE}(?<![\d.])(?P<d>\d{{1,2}})\.(?=\s+[A-Za-zÄÖÜäöüß])")
_ORD_SUFFIX_EN = re.compile(r"(?<![\w])(?P<n>\d{1,2})(?:st|nd|rd|th)(?![A-Za-z])")

_NUM_DE = r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?"
_NUM_EN = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"


def _money_de(token: str, unit: str) -> str:
    if token == "1":
        return f"ein {unit}"
    if re.fullmatch(r"\d+,\d{2}", token):  # 5,50 € -> fünf Euro fünfzig
        whole, cents = token.split(",")
        return f"{_int_de(whole, False)} {unit} {cardinal_de(int(cents))}"
    return f"{num_de(token)} {unit}"


def _money_en(token: str, singular: str, plural: str) -> str:
    return f"{num_en(token)} {singular if token == '1' else plural}"


_PHONE = re.compile(r"(?<![\w.,])\+?\d(?:[\d ()/-]*\d)?(?![\w])")


def _phone_words(match: re.Match, lang: str) -> str:
    raw = match.group(0)
    digits = re.sub(r"\D", "", raw)
    if len(digits) < 7:  # kurze Ziffernfolgen sind Zahlen, lange Nummern werden Ziffer für Ziffer gelesen
        return raw
    words = _digits_de(digits) if lang == "de" else _digits_en(digits)
    return ("plus " if raw.startswith("+") else "") + words


def _strip_markup(text: str, link_word: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\((?:https?://|www\.)[^)\s]*\)", r"\1", text)
    text = re.sub(r"(?:https?://|www\.)[^\s<>\"']*[^\s<>\"'.,;:!?)\]]", link_word, text)
    text = re.sub(r"^[ \t]*(?:-{3,}|_{3,}|\*{3,})[ \t]*$", "", text, flags=re.M)
    text = re.sub(r"^[ \t]*(?:#{1,6}[ \t]+|>[ \t]?|[-+•*][ \t]+)", "", text, flags=re.M)
    text = text.replace("|", " ")
    return re.sub(r"[*`#]", "", text)


def _tidy(text: str) -> str:
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _apply(text: str, rules: list[tuple[re.Pattern, object]]) -> str:
    for pattern, replacement in rules:
        text = pattern.sub(replacement, text)
    return text


def _normalize_de(text: str) -> str:
    text = _strip_markup(text, "ein Link")
    text = _apply(text, [
        (_MONTHNAME_DE, _sub_monthname_de),
        (_DMY_DE, _sub_dmy_de),
        (_ISO_DE, _sub_iso_de),
        (_TIME_DE, _sub_time_de),
    ])
    for pattern, replacement in _ABBR_DE:
        text = pattern.sub(replacement, text)
    text = _MONTH_ABBR_STANDALONE_DE.sub(lambda m: _MONTH_ABBR_DE[m.group(1).lower()], text)
    text = _apply(text, [
        (re.compile(r"(?:(?<=\s)|^)-(?=\d)"), "minus "),  # vor Grad- und Währungsregeln, sonst geht das Vorzeichen verloren
        (re.compile(r"(?:(?<=\s)|^)\+(?=\d)"), "plus "),
        (re.compile(rf"(?<![\w.,])({_NUM_DE})\s?%"), lambda m: f"{num_de(m.group(1))} Prozent"),
        (re.compile(rf"(?<![\w.,])({_NUM_DE})\s?€"), lambda m: _money_de(m.group(1), "Euro")),
        (re.compile(rf"€\s?({_NUM_DE})"), lambda m: _money_de(m.group(1), "Euro")),
        (re.compile(rf"(?<![\w.,])({_NUM_DE})\s?\$"), lambda m: _money_de(m.group(1), "Dollar")),
        (re.compile(rf"\$\s?({_NUM_DE})"), lambda m: _money_de(m.group(1), "Dollar")),
        (re.compile(rf"(?<![\w.,])({_NUM_DE})\s?°\s?C\b"), lambda m: f"{num_de(m.group(1))} Grad Celsius"),
        (re.compile(rf"(?<![\w.,])({_NUM_DE})\s?°\s?F\b"), lambda m: f"{num_de(m.group(1))} Grad Fahrenheit"),
        (re.compile(rf"(?<![\w.,])({_NUM_DE})\s?°"), lambda m: f"{num_de(m.group(1))} Grad"),
        (_ORD_DE, _sub_ord_de),
        (_PHONE, lambda m: _phone_words(m, "de")),
        (re.compile(rf"(?<![\w.,])({_NUM_DE})(?![\w])"), _sub_num_de),
    ])
    return _tidy(text)


_FEMININE_DE = {
    "Stunde", "Minute", "Sekunde", "Woche", "Nacht", "Frau", "Idee", "Erinnerung",
    "Aufgabe", "Zahl", "Person", "Seite", "Datei", "Liste", "Sache", "Zeit", "Stufe", "Chance",
}


def _sub_num_de(match: re.Match) -> str:
    """'1 Stunde' -> 'eine Stunde', '1 Uhr' -> 'ein Uhr'; sonst die Zahl."""
    token = match.group(1)
    if token == "1":
        following = re.match(r"\s+([A-Za-zÄÖÜäöüß]+)", match.string[match.end():])
        if following:
            return "eine" if following.group(1) in _FEMININE_DE else "ein"
    return num_de(token)


def _sub_ord_de(match: re.Match) -> str:
    pre = match.group("pre")
    if not pre:  # „3. Platz“ ohne Artikel bleibt bei der Grundzahl
        return match.group(0)
    return pre + _ordinal_form_de(int(match.group("d")), _article_de(pre))


def _normalize_en(text: str) -> str:
    text = _strip_markup(text, "a link")
    text = _apply(text, [
        (_MONTH_FIRST_EN, _sub_month_first_en),
        (_DAY_FIRST_EN, _sub_month_first_en),
        (_DMY_EN, _sub_dmy_en),
        (_ISO_EN, _sub_iso_en),
        (_TIME_EN, _sub_time_en),
    ])
    for pattern, replacement in _ABBR_EN:
        text = pattern.sub(replacement, text)
    text = _WEEKDAY_ABBR_EN_RE.sub(lambda m: _WEEKDAY_ABBR_EN[m.group(1)], text)
    text = _MONTH_ABBR_STANDALONE_EN.sub(lambda m: _MONTH_ABBR_EN[m.group(1).lower()], text)
    text = _apply(text, [
        (re.compile(r"(?:(?<=\s)|^)-(?=\d)"), "minus "),  # vor Grad- und Währungsregeln
        (re.compile(r"(?:(?<=\s)|^)\+(?=\d)"), "plus "),
        (_ORD_SUFFIX_EN, lambda m: ordinal_en(int(m.group("n")))),
        (re.compile(rf"(?<![\w.,])({_NUM_EN})\s?%"), lambda m: f"{num_en(m.group(1))} percent"),
        (re.compile(rf"€\s?({_NUM_EN})"), lambda m: _money_en(m.group(1), "euro", "euros")),
        (re.compile(rf"(?<![\w.,])({_NUM_EN})\s?€"), lambda m: _money_en(m.group(1), "euro", "euros")),
        (re.compile(rf"\$\s?({_NUM_EN})"), lambda m: _money_en(m.group(1), "dollar", "dollars")),
        (re.compile(rf"(?<![\w.,])({_NUM_EN})\s?\$"), lambda m: _money_en(m.group(1), "dollar", "dollars")),
        (re.compile(rf"(?<![\w.,])({_NUM_EN})\s?°\s?C\b"), lambda m: f"{num_en(m.group(1))} degrees Celsius"),
        (re.compile(rf"(?<![\w.,])({_NUM_EN})\s?°\s?F\b"), lambda m: f"{num_en(m.group(1))} degrees Fahrenheit"),
        (_PHONE, lambda m: _phone_words(m, "en")),
        (re.compile(rf"(?<![\w.,])({_NUM_EN})(?![\w])"), lambda m: num_en(m.group(1))),
    ])
    return _tidy(text)


def normalize(text: str, lang: str) -> str:
    """Schreibt Datum, Uhrzeit, Zahlen, Abkürzungen, Prozent, Geld und Markdown in gesprochene Wörter.

    lang: "de" oder "en" (Regionalvarianten wie "de-AT" werden auf die Sprache gekürzt).
    Andere Sprachen lösen ValueError aus, damit nie ungeprüfter Text an die Stimme geht.
    """
    base = lang.lower().replace("_", "-").split("-")[0]
    if base == "de":
        return _normalize_de(text)
    if base == "en":
        return _normalize_en(text)
    raise ValueError(f"Sprache nicht unterstützt: {lang!r} (erlaubt: 'de', 'en')")
