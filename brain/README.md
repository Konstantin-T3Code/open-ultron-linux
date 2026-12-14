# Ultron

> English project overview, quick start and guard summary: [../README.md](../README.md)

Persönlicher Sprachassistent für Omarchy. „Ultron“ sagen,
den kurzen Ton abwarten und Deutsch oder Englisch sprechen. Nach der Antwort
bleiben sechs Sekunden für eine Rückfrage ohne Weckwort.

## Installation

Im Verzeichnis `brain` mit angemeldetem Claude Code, uv, curl, PortAudio und
PipeWire `./install.sh` ausführen. Das Skript lädt die Modelle nach
`~/.local/share/ultron` und aktiviert den systemd-Benutzerdienst.
Ultron nutzt das PipeWire-Standardmikrofon. Nur der erkannte Text und die von
Claude benötigten Werkzeugdaten gehen an Claude. Audio bleibt lokal.

## Befehle

- `uv run ultron setup` lädt fehlende Modelle und Stimmen.
- `uv run ultron run` startet den Assistenten im Vordergrund. Strg+C beendet ihn.
- `uv run ultron board` öffnet das lokale Board unter [127.0.0.1:7655](http://127.0.0.1:7655/). Ohne Dienst läuft es bis Strg+C im Vordergrund.
- `uv run ultron say "Guten Abend."` testet Stimme und Orb.
- `uv run ultron ask "Wie spät ist es?"` fragt Claude ohne Mikrofon.
- `uv run ultron test-pipeline frage.wav rückfrage.wav` spielt eine oder mehrere Aufnahmen durch dieselbe Pausenerkennung, Transkription und Sprachausgabe. Die Fragen gehen wie beim Mikrofon an Claude und können Werkzeuge auslösen.
- `uv run ultron listen-once` nimmt nach dem Ton eine Frage auf.
- `systemctl --user status ultron` zeigt den Status, `journalctl --user -u ultron -f` das Protokoll.

Für manuelle Tests den Dienst mit `systemctl --user stop ultron` pausieren
und anschließend mit `systemctl --user start ultron` starten.

## Aufgaben

Der Dienst stellt das Board nur auf dem eigenen Rechner bereit. Unter
`board_port` lässt sich der Port ändern. Das Board braucht keinen Vault.
Ultron speichert die Aufgaben in `$XDG_DATA_HOME/ultron/board.md` (normalerweise
`~/.local/share/ultron/board.md`). Fehlt die Datei, übernimmt Ultron einmalig
`Ultron/Board.md` aus dem eingerichteten Vault. Das Original bleibt unverändert.
Für einen eigenen Speicherort unter `board_path` einen absoluten Pfad oder
`~/…` angeben. Ein Doppelklick öffnet den Kartentext zum Bearbeiten.
Mit `@{2026-12-24}` am Ende des Texts lässt sich eine Fälligkeit setzen.

## Architektur

1. WebRTC und ein adaptiver Lautstärkeschwellwert erkennen kurze Sprachabschnitte. Nach einer Pause prüft Faster Whisper Base die letzten 1,5 Sekunden lokal (int8, zwei CPU-Threads). Bei einem Treffer prüft ein zweiter Durchlauf mit denselben Audiodaten und ohne Weckwort im Kontext auf Verwechslungen wie „Ultra“. Fehlt Base, nutzt Ultron wie früher Vosk. `uv run ultron setup` installiert Base nach.
2. Sounddevice nimmt mit 16 kHz auf. WebRTC VAD erkennt Sprechpausen.
3. Faster Whisper small läuft mit int8 und vier CPU-Threads. Der Dienst lädt und wärmt das Modell beim Start auf.
4. Claude Haiku und der MCP-Server laufen dauerhaft. Nach zehn Minuten Gesprächspause startet eine neue Sitzung. Bei längeren Werkzeugaufrufen erklingt einmal ein leiser Ton.
5. Beide Piper-Stimmen laden beim Start. Piper spricht den ersten vollständigen Satz, während Claude weiterschreibt. Der Omarchy-Orb zeigt beim Zuhören den Mikrofonpegel und beim Sprechen die Wiedergabelautstärke an. Beide senden höchstens alle 80 ms einen Pegel und setzen ihn zum Schluss auf null.

## Laufzeiten

Die Protokollzeilen `Pipeline +… s` messen ab dem erkannten Sprachende. Bei
`ask` beginnt die Messung mit der Texteingabe im neuen Prozess. `brain_first_text`
bezeichnet den ersten Text der Antwort, `playback_start` den ersten Schreibzugriff
auf die Audioausgabe. Die Zeit bis zur Erkennung des Sprachendes (690 ms Stille
plus WebRTC-Nachlauf) und die Latenz der Lautsprecher kommen hinzu.
`test-pipeline` liest die Audiodateien ohne Echtzeitverzögerung ein.

## Unterbrechen und einstellen

Während einer Antwort „Ultron“ sagen, den Ton abwarten und neu fragen.
Normale Sprache unterbricht die Wiedergabe nicht, weil auch die Lautsprecher
im Mikrofon zu hören sind. Ultron vergleicht bei einem Treffer zusätzlich
den Lautstärkeverlauf mit der Wiedergabe (bis 450 ms Verzögerung, unabhängig
von der Mikrofonverstärkung). Bei Sätzen mit dem eigenen Weckwort pausiert
die Erkennung. Im Rückfragefenster beenden „Stopp“, „Stop“ und „Sei still“
das Gespräch lokal.

`uv run ultron setup` legt `~/.config/ultron/config.toml` einmalig an.
Fehlende Einträge verwenden die folgenden Standardwerte.

```toml
board_path = ""
board_port = 7655
wake_confidence = 0.30       # Vosk-Ersatz: Mindestwert pro Wort, 0 bis 1
wake_probability = 0.52      # Whisper: Mindestwert exp(avg_logprob), 0 bis 1
wake_match = 0.85            # 0.5 bis 1, Lautvarianten 0.90, exakte Treffer 1
wake_no_speech = 0.55        # maximaler Whisper-Wert für fehlende Sprache, 0 bis 1
wake_rms = 0.003             # minimale Lautstärke relativ zum Vollpegel, 0 bis 1
wake_pause_ms = 210          # 60 bis 600 ms, auf 30-ms-Schritte aufgerundet
echo_threshold = 0.85        # Echo ab dieser Ähnlichkeit verwerfen, 0.1 bis 1
wake_debounce_seconds = 2.0  # Sperrzeit nach einem Treffer, 0 bis 60
volume = 0.85                # Sprachlautstärke, 0 bis 1
follow_up_seconds = 6        # 0 deaktiviert Rückfragen, maximal 120
silence_ms = 690             # 30 bis 5000 ms, auf 30-ms-Schritte aufgerundet

[voices]
de = "de_DE-thorsten-medium"
en = "en_US-ryan-high"

[freiheit]
modus = "opus_wacht"
projekte = ["~/Projects", "~/code"]
agent_modell = "sonnet"
waechter_modell = "opus"
```

Den Modus änderst du selbst in der Datei. `scripts/render-install.py` ergänzt
die Tabelle bei bestehenden Installationen und erhält vorhandene Werte.
Der Wächter liest sie bei jedem Werkzeugaufruf neu. Er prüft die acht
eingebauten Claude-Werkzeuge über `PreToolUse`. Einfache Lesezugriffe,
Websuchen und direkte Codeänderungen in `projekte` sind normalerweise frei.
Für die übrigen Aktionen gilt folgende Auswahl.

- `opus_wacht` lässt das Wächtermodell ohne Werkzeuge entscheiden. Fehler und
  Zeitüberschreitungen führen zur Ja/Nein-Karte.
- `alles_bestaetigen` zeigt die Karte.
- `frei` erlaubt diese Aktionen ohne weitere Prüfung.

Erkennbare Katastrophen und direkte Änderungen am Wächter bleiben gesperrt.
Zugriffe auf Geheimnisse, sudo und Änderungen an Ultron oder den Claude-Einstellungen
brauchen weiterhin einen Klick. Nach Mail-, Web- oder Download-Zugriffen
brauchen auch sonst freie Änderungen eine Bestätigung. Der Wächter sieht den
angeforderten Befehl. Was ein gestartetes Programm intern tut, kann er nicht
zuverlässig kontrollieren. Verwende vertrauenswürdige Projektordner.
Das gekürzte Entscheidungsprotokoll liegt in `~/.local/state/ultron/guard.log`.

Ein Coding-Auftrag über `agent_auftrag` braucht immer einen Klick. Bis zu zwei
Aufträge laufen parallel. `agent_status` zeigt den Stand, die Ausgabe liegt unter
`~/.local/state/ultron/agents/`. Ultron meldet das Ergebnis per Benachrichtigung
und spricht es, sobald er wieder auf das Weckwort wartet.

`notiz_merken` und die Lehren der Coding-Aufträge ergänzen
`~/.local/share/ultron/notizbuch.md`. Nach fremden Inhalten fragt Ultron auch
hier nach. Die nächsten Sitzungen erhalten die letzten 4 KiB. Mit
`uv run ultron notizbuch-aufraeumen` fasst Opus das Notizbuch ohne Werkzeuge
zusammen. Die vorherige Fassung bleibt als `notizbuch.md.bak` erhalten.
Ab 4 KiB versucht Ultron dies im Leerlauf höchstens einmal in 24 Stunden.

Für eine andere Piper-Stimme den Modellnamen ohne Dateiendung eintragen
und erneut `uv run ultron setup` ausführen. Nach Änderungen
`systemctl --user restart ultron` ausführen. Dabei lädt Claude auch die
aktuelle Persona. `journalctl --user -u ultron -g 'Wake '` zeigt Treffer und
abgelehnte Kandidaten mit Wortlaut, Konfidenz, Ähnlichkeit, Wahrscheinlichkeit für fehlende Sprache
(`no_speech`), abweichendem Wort im zweiten Durchlauf (`conflict`),
Wiedergabestatus und Echo-Ähnlichkeit. Whisper protokolliert nur das
weckwortähnliche Ende. Ultron speichert keine Mikrofonaufnahmen.

Bei Fehlaktivierungen `wake_probability` schrittweise erhöhen. Bei knapp
abgelehnten Treffern ohne `conflict` diesen Wert etwas senken. Für ausschließlich
exakte Treffer einschließlich „Ul Tron“ und „Ultrón“ `wake_match = 1` setzen.
Wenn leises Sprechen gar keine Kandidaten erzeugt, zuerst den Mikrofonpegel
prüfen und gegebenenfalls `wake_rms` senken. Nach dem Namen kurz pausieren.

## Weckwort lautlos testen

Im Verzeichnis `brain` läuft `uv run python scripts/eval_wake.py /tmp/ultron-eval`
ohne Mikrofon, Audioausgabe, Orb oder Claude. Das Skript erzeugt in einem
neuen Ordner WAVs mit den deutschen und englischen Piper-Stimmen aus
`~/.local/share/ultron/voices` und `~/.local/share/piper`. Es variiert Tempo
und Tonhöhe, mischt Rauschen (16 dB) oder modulierte Akkorde mit Rauschen
(8 dB) hinzu und simuliert bei beiden Mischungen Raumhall. Die Gegenproben
umfassen ähnlich klingende Wörter und ganze Sätze. Beide Detektoren bekommen
dieselben Aufnahmen. Ein vorhandener Ordner mit `cases.json` verwendet dieselben
WAVs erneut. Die Piper-Synthese selbst kann bei jedem neuen Ordner variieren.

Die JSON-Dateien enthalten je Aufnahme die Entscheidungen und Punktwerte.
Als Fehlalarm zählt der erste Treffer pro negativer Aufnahme. Die Hochrechnung
auf eine Stunde gilt für diesen Mix mit vielen Verwechslungswörtern. Die
Latenz beginnt mit dem letzten aktiven Sample vor dem Hall und endet mit der
Entscheidung inklusive Rechenzeit. Mikrofon und Orb kommen im Betrieb hinzu.
Die CPU-Angabe bezieht sich auf einen Kern und die gesamte Testaudiodauer.
`--detector whisper` und `--detector vosk` prüfen jeweils nur einen Detektor.

Eine spätere Option ist ein eigenes openWakeWord-Modell. Dafür fehlen lokal
die Trainingsumgebung, ein repräsentativer Geräusch- und Sprachdatensatz
sowie ein unabhängiger Test mit echten Stimmen. Die aktuelle Lösung nutzt
das vorhandene Base-Modell ohne Training.


### Messung am 13.12.2026

Zwei Durchläufe mit je drei Modellen (Thorsten medium und high, Ryan high),
je 54 Weckrufen und 297 Gegenproben. Die Varianten für Tempo und Tonhöhe
waren im ersten Lauf 0,84/0,94 und 1,16/1,07, im zweiten 0,88/0,93 und
1,14/1,08, zusätzlich jeweils eine unveränderte Aufnahme. Diese Daten dienten
auch der Abstimmung. Zwei Piper-Sprecher ersetzen keinen Test mit echten Stimmen.

| Messwert | Vosk | WebRTC + Whisper Base |
| --- | ---: | ---: |
| „Ultron“ | 28/54 | 38/54 |
| „Hey Ultron“ | 25/54 | 36/54 |
| Beide zusammen | 49,1 % | 68,5 % |
| Fehlalarme in 1 521 s Gegenproben | 27 | 1 („Waltraud“) |
| Fehlalarme je Teststunde | 63,9 | 2,37 |
| Entscheidung ab Wortende, Median / 95. Perzentil | 408 / 649 ms | 272 / 321 ms |
| CPU des Dienstes im Leerlauf, je 60 s | 4,1 % | 1,4 % |

In einem verrauschten „Hey Ultron“ entschied Whisper bereits 134 ms vor dem
markierten Ende. Bei vier in Echtzeit eingelesenen WAVs mit echter Orb-Steuerung
dauerte es 259–439 ms bis zur Bestätigung des Zuhörens (Vosk 193–642 ms).
Mikrofon und Bildschirmaufbau waren an dieser Messung nicht beteiligt.
