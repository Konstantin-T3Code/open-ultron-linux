import unittest

from ultron import speech_text as st
from ultron.speech_text import normalize


class DeutschTest(unittest.TestCase):
    def de(self, text: str) -> str:
        return normalize(text, "de")

    # Datum
    def test_full_date_is_ordinal_month_year(self):
        self.assertEqual(self.de("13.12.2026"), "dreizehnter Dezember zweitausendsechsundzwanzig")

    def test_iso_date(self):
        self.assertEqual(self.de("2026-12-13"), "dreizehnter Dezember zweitausendsechsundzwanzig")

    def test_day_and_month_without_year(self):
        self.assertEqual(self.de("13.12. ist frei"), "dreizehnter Dezember ist frei")

    def test_dative_after_am(self):
        self.assertEqual(self.de("Wir treffen uns am 13.12."), "Wir treffen uns am dreizehnten Dezember")

    def test_weak_form_after_der(self):
        self.assertEqual(self.de("Sonntag, der 13.12.2026"), "Sonntag, der dreizehnte Dezember zweitausendsechsundzwanzig")

    def test_may_and_decimal_with_grouping(self):
        self.assertEqual(self.de("am 1. Mai 2026"), "am ersten Mai zweitausendsechsundzwanzig")
        self.assertEqual(normalize("1,234.50", "en"), "one thousand two hundred thirty-four point fifty")

    def test_month_name_date(self):
        self.assertEqual(self.de("13. Dezember 2026"), "dreizehnter Dezember zweitausendsechsundzwanzig")

    def test_old_year_is_read_as_hundreds(self):
        self.assertEqual(self.de("1.1.1900"), "erster Januar neunzehnhundert")

    def test_version_number_is_not_a_date(self):
        self.assertEqual(self.de("Python 3.12"), "Python drei Punkt zwölf")
        self.assertEqual(self.de("Python 3.12."), "Python drei Punkt zwölf.")

    # Uhrzeit
    def test_time_with_minutes(self):
        self.assertEqual(self.de("20:15"), "zwanzig Uhr fünfzehn")

    def test_time_with_uhr(self):
        self.assertEqual(self.de("um 20:15 Uhr, Alex"), "um zwanzig Uhr fünfzehn, Alex")

    def test_full_hour(self):
        self.assertEqual(self.de("8:00"), "acht Uhr")

    def test_dotted_time_with_uhr(self):
        self.assertEqual(self.de("18.30 Uhr"), "achtzehn Uhr dreißig")

    def test_hour_one_is_masculine_ein(self):
        self.assertEqual(self.de("13:01"), "dreizehn Uhr eins")
        self.assertEqual(self.de("1 Uhr"), "ein Uhr")

    # Zahlen
    def test_decimal_comma(self):
        self.assertEqual(self.de("2,5"), "zwei Komma fünf")

    def test_thousands_dot(self):
        self.assertEqual(self.de("1.200"), "eintausendzweihundert")
        self.assertEqual(self.de("1.000.000"), "eine Million")

    def test_ordinal_with_article(self):
        self.assertEqual(self.de("der 3. Platz"), "der dritte Platz")
        self.assertEqual(self.de("am 21. Juni"), "am einundzwanzigsten Juni")

    def test_number_before_sentence_end_stays_cardinal(self):
        self.assertEqual(self.de("Platz 3. Das war's"), "Platz drei. Das war's")

    def test_one_before_feminine_noun(self):
        self.assertEqual(self.de("Du warst heute 1 Stunde 20 Minuten aktiv."),
                         "Du warst heute eine Stunde zwanzig Minuten aktiv.")

    def test_percent_and_currency(self):
        self.assertEqual(self.de("50 %"), "fünfzig Prozent")
        self.assertEqual(self.de("5 €"), "fünf Euro")
        self.assertEqual(self.de("1 €"), "ein Euro")
        self.assertEqual(self.de("2,50 €"), "zwei Euro fünfzig")

    def test_degrees_and_minus(self):
        self.assertEqual(self.de("20 °C"), "zwanzig Grad Celsius")
        self.assertEqual(self.de("-5 °C"), "minus fünf Grad Celsius")

    def test_phone_like_digits_are_read_one_by_one(self):
        self.assertEqual(self.de("0664 1234567"), "null sechs sechs vier eins zwei drei vier fünf sechs sieben")

    def test_standalone_year(self):
        self.assertEqual(self.de("1999"), "neunzehnhundertneunundneunzig")

    # Abkürzungen, Markdown, Links
    def test_common_abbreviations(self):
        self.assertEqual(self.de("z. B. d. h."), "zum Beispiel das heißt")
        self.assertEqual(self.de("usw. bzw. inkl."), "und so weiter beziehungsweise inklusive")
        self.assertEqual(self.de("Nr. 4, ca. 5"), "Nummer vier, circa fünf")

    def test_weekday_abbreviation_before_date(self):
        self.assertEqual(self.de("Mo., 13.12."), "Montag, dreizehnter Dezember")

    def test_markdown_is_removed(self):
        self.assertEqual(self.de("**fett** und `code`"), "fett und code")
        self.assertEqual(self.de("# Titel\n- Punkt eins"), "Titel\nPunkt eins")

    def test_url_becomes_a_link(self):
        self.assertEqual(self.de("Siehe https://example.com/x."), "Siehe ein Link.")

    def test_markdown_link_keeps_its_text(self):
        self.assertEqual(self.de("[Doku](https://example.com)"), "Doku")

    def test_sir_is_unchanged(self):
        self.assertEqual(self.de("Alex"), "Alex")

    # Gesamtsätze
    def test_full_ultron_answer(self):
        self.assertEqual(
            self.de("Heute ist Sonntag, der 13.12.2026, es ist 20:15 Uhr, Alex."),
            "Heute ist Sonntag, der dreizehnte Dezember zweitausendsechsundzwanzig, es ist zwanzig Uhr fünfzehn, Alex.",
        )

    def test_region_variant_is_accepted(self):
        self.assertEqual(normalize("20:15", "de-AT"), "zwanzig Uhr fünfzehn")


class ZahlwoerterDeTest(unittest.TestCase):
    def test_cardinals(self):
        self.assertEqual(st.cardinal_de(0), "null")
        self.assertEqual(st.cardinal_de(21), "einundzwanzig")
        self.assertEqual(st.cardinal_de(101), "hunderteins")
        self.assertEqual(st.cardinal_de(1000), "eintausend")
        self.assertEqual(st.cardinal_de(100000), "hunderttausend")

    def test_ordinals(self):
        self.assertEqual(st.ordinal_de(3), "dritter")
        self.assertEqual(st.ordinal_de(13), "dreizehnter")
        self.assertEqual(st.ordinal_de(21), "einundzwanzigster")
        self.assertEqual(st.ordinal_de(33), "dreiunddreißigster")


class EnglishTest(unittest.TestCase):
    def en(self, text: str) -> str:
        return normalize(text, "en")

    def test_full_date(self):
        self.assertEqual(self.en("13.12.2026"), "December thirteenth, twenty twenty-six")

    def test_iso_date(self):
        self.assertEqual(self.en("2026-12-13"), "December thirteenth, twenty twenty-six")

    def test_day_and_month_without_year(self):
        self.assertEqual(self.en("13.12."), "December thirteenth")

    def test_month_name_with_suffix(self):
        self.assertEqual(self.en("December 13th"), "December thirteenth")

    def test_time_is_twelve_hour_with_period(self):
        self.assertEqual(self.en("20:15"), "eight fifteen p.m.")
        self.assertEqual(self.en("08:00"), "eight a.m.")
        self.assertEqual(self.en("20:05"), "eight oh five p.m.")

    def test_time_keeps_sentence_period(self):
        self.assertEqual(self.en("It is 20:15."), "It is eight fifteen p.m.")

    def test_version_number(self):
        self.assertEqual(self.en("Python 3.12"), "Python three point twelve")
        self.assertEqual(self.en("Python 3.12."), "Python three point twelve.")

    def test_ordinals_with_suffix(self):
        self.assertEqual(self.en("3rd place"), "third place")
        self.assertEqual(st.ordinal_en(21), "twenty-first")

    def test_currency_and_percent(self):
        self.assertEqual(self.en("€5"), "five euros")
        self.assertEqual(self.en("$20"), "twenty dollars")
        self.assertEqual(self.en("1 €"), "one euro")
        self.assertEqual(self.en("50%"), "fifty percent")

    def test_thousands_and_small_numbers(self):
        self.assertEqual(self.en("1,200 items"), "one thousand two hundred items")
        self.assertEqual(self.en("42 items"), "forty-two items")

    def test_year_reading(self):
        self.assertEqual(self.en("1999"), "nineteen ninety-nine")
        self.assertEqual(st.year_en(2006), "two thousand six")

    def test_abbreviations(self):
        self.assertEqual(self.en("e.g. Mr. Smith, etc."), "for example Mister Smith, et cetera")

    def test_degrees_minus_and_phone(self):
        self.assertEqual(self.en("-5 °C"), "minus five degrees Celsius")
        self.assertEqual(self.en("0664 1234567"), "zero six six four one two three four five six seven")

    def test_markdown_and_url(self):
        self.assertEqual(self.en("**bold** https://example.com"), "bold a link")

    def test_weekday_abbreviation(self):
        self.assertEqual(self.en("Mon., 13.12."), "Monday, December thirteenth")


class LanguageTest(unittest.TestCase):
    def test_unknown_language_is_rejected(self):
        with self.assertRaises(ValueError):
            normalize("hola", "es")


if __name__ == "__main__":
    unittest.main()
