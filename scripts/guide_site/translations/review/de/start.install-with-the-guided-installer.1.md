### Geführte Installation

Das Installationsprogramm stellt Ihnen einige Fragen und zeigt eine Zusammenfassung an,
bevor es Änderungen vornimmt. Schlägt ein Schritt fehl, prüft es die selbst angelegten
Datenbankdateien, macht seine Änderungen rückgängig und meldet, was noch zu tun ist.
Muss es eine Datenbankmigration rückgängig machen, prüft es die SHA-256-Prüfsumme und
das Schema der Sicherungskopie, bevor es die aktuelle Datenbank und ihre Begleitdateien
beiseitelegt. Belegt während der Wiederherstellung eine andere Datei den Namen der
Datenbank, behält das Installationsprogramm diese Datei und nennt Ihnen den Speicherort
der Originale. Schließen Sie alle weiteren Instanzen der App und prüfen Sie diese Dateien,
bevor Sie es erneut versuchen.

Bei der Installation und bei Updates bereitet das Installationsprogramm den Python-Bytecode
der neuen Version vor. Sobald es die neue Version geprüft und aktiviert hat, öffnet die
Desktopverknüpfung diese Version.

```powershell
git clone https://github.com/DanTheRealMan/beatneat.git
cd beatneat
.\install.ps1
```

Ein Doppelklick auf `install.cmd` bewirkt dasselbe. Unter Linux und macOS führen Sie
`./install.sh` aus.

Im Fenster und im interaktiven Terminal durchlaufen Sie fünf Schritte.

1. Unter **Ihre Musik** wählen Sie die Ordner und den Speicherort für die
   Wiederherstellung aus.
2. Unter **Programme** wählen Sie externe Werkzeuge aus.
3. Unter **Extras** finden Sie Verknüpfungen, Automatisierung,
   Erweiterungen und optionale Onlinedienste.
4. Unter **KI-Apps** sehen Sie die KI-Apps auf diesem Computer, etwa Claude Code
   oder Codex. Markieren Sie eine App, um ihr Fragen zu Ihrer Bibliothek zu stellen.
   Sie können diesen Schritt überspringen. Lesen Sie, [was eine verbundene App
   darf](ai-and-cli-examples.md#what-a-connected-app-may-do).
5. **Prüfen und installieren** zeigt Ihnen vor der Bestätigung, welche Einstellungen
   und Dateien das Installationsprogramm ändern wird.

Mit `--text` öffnen Sie das Terminal. Es öffnet sich auch, wenn kein Installationsfenster
verfügbar ist. Mit den Pfeiltasten wechseln Sie zwischen den Optionen, mit der Leertaste
wählen Sie Einträge aus und mit Esc gehen Sie zurück. Verwenden Sie `--no-color` oder
`NO_COLOR` für eine Ausgabe ohne Farben. Mit `--quiet` und bei umgeleiteter Ausgabe
erhalten Sie einfache Textzeilen.

Während der Installation zeigt die Checkliste den aktuellen Schritt und den Fortschritt
in Prozent an. Sobald genügend Messwerte vorliegen, sehen Sie auch die geschätzte
Restzeit. Bei Downloads zeigt das Installationsprogramm die Übertragungsrate an.
**Pausieren** wartet auf einen sicheren Haltepunkt, **Fortsetzen**
setzt die Installation fort und **Stoppen und Änderungen rückgängig machen**
nimmt die Änderungen der Installation zurück. Im Terminal drücken Sie `p` zum Pausieren
oder Fortsetzen und `s` zum Anhalten. Ihre Musik und der Inhalt des
Wiederherstellungsordners bleiben unverändert.

Linux verwendet für den Menüeintrag mit der Endung `.desktop` Ihren XDG-Anwendungsordner.
Unter macOS erstellt die Option für die Menüverknüpfung die Datei
`~/Applications/BeatNeat.command`. Aktivieren Sie den Serverstart bei der Anmeldung,
legt das Installationsprogramm für Ihr Konto unter Linux einen Autostarteintrag oder
unter macOS einen LaunchAgent an. Die `.command`-Verknüpfung unter macOS und die
Startprogramme für die Installation unter Linux und macOS akzeptieren Pfade mit
Leerzeichen und Apostrophen.

In den einfachen Textabfragen haben Sie dieselben Auswahlmöglichkeiten.

1. **uv und Python.** Das Skript sucht nach `uv`. Fehlt es, erklärt das Skript, wozu es
   dient und woher es stammt (offizielles Installationsprogramm von Astral), und fragt
   vor der Installation nach. Anschließend sucht es nach Python 3.12. Fehlt diese Version,
   fragt es nach, bevor `uv` sie in seinen eigenen Ordner herunterlädt. Sonst ändert
   sich auf dem Computer nichts.
2. **Willkommen.** Die Installation belegt etwa 900 MB, überwiegend für Qt.
   Die geführte Installation legt das Programm unter Windows in
   `%LOCALAPPDATA%\Programs\beatneat-app`, unter Linux in `~/.local/share/beatneat-app`
   und unter macOS in `~/Library/Application Support/beatneat-app` ab. Bei einem Update
   bleibt der bisherige Programmordner erhalten. Ihre Bibliothek und Ihre Einstellungen
   sind separat gespeichert. Verwenden Sie das Deinstallationsprogramm, um das Programm
   zu entfernen und Ihre Bibliothek zu behalten.
3. **Dieser Computer wird überprüft.** Geprüft werden Betriebssystem, Python,
   `uv`, freier Speicherplatz, Schreibzugriff, eine vorhandene Installation, eine
   laufende Instanz von BeatNeat und Ihre vorhandenen Bibliotheksdaten. Außerdem wird
   geprüft, ob `fpcalc` und ffmpeg vorhanden sind und in welcher Version.
4. **Installationsumfang wählen.** Zu jeder Option sehen Sie
   eine kurze Erklärung. Die empfohlenen Optionen sind bereits markiert. Geben Sie die
   jeweilige Nummer ein, um eine Option ein- oder auszuschalten.

   | Auswahl | Was installiert wird | Empfohlen |
   |---|---|---|
   | Desktop-App | Das BeatNeat-Fenster (Qt) | Ja |
   | Befehlszeile und separat BeatNeat mit KI-Apps, Skripten oder „Prüfen“ im Browser verwenden. | Die erste Option stellt die `beatneat`-Befehle bereit. Die zweite aktiviert den Hintergrundserver für die Automatisierung. | Befehlszeile ja, Server nein |
   | `beatneat` zum PATH hinzufügen | Eintrag in Ihrem Benutzer-PATH (Windows) oder ein kleines Startprogramm in `~/.local/bin` | Ja |
   | Verknüpfungen im Startmenü | **BeatNeat** und **BeatNeat setup (BeatNeat-Setup)** in einem Startmenüordner (unter Linux ein Eintrag im Anwendungsmenü) | Ja |
   | Desktop-Verknüpfung | Ein BeatNeat-Symbol | Ja |
   | Server bei der Anmeldung starten, wenn Sie den Server ausgewählt haben | Ein Autostarteintrag für Ihr Benutzerkonto (Autostartordner, `~/.config/autostart`, unter macOS ein LaunchAgent), niemals ein Systemdienst | Nein |

5. **Optionale Erweiterungen.** Wählen Sie Tempo- und Tonartanalyse (`audio-analysis`),
   Spracherkennung (`speech`) oder Stimmungsanalyse (`mood`). Das Installationsprogramm
   zeigt für jede Erweiterung die Downloadgröße, den Platzbedarf, die Lizenzen und
   die Anforderungen an CPU oder GPU. Bei einer Neuinstallation sind anfangs alle
   Erweiterungen deaktiviert. Für die Spracherkennung können Sie das gewählte
   Whisper-Modell schon bei der Installation zwischenspeichern. Im Fenster und im
   Terminal sehen Sie die bereits heruntergeladenen Bytes und die geschätzte Restzeit.
   Wenn Sie die Installation stoppen, wird der unvollständige Whisper-Download verworfen.
   Vorhandene Modelle bleiben erhalten. Die optionale Installation der Stimmungsanalyse lädt die
   [festgelegten Modelle](user-guide/tools.md#set-up-local-mood-analysis) herunter und
   prüft sie. Bei einem solchen Download speichert **Download pausieren**
   die Bytes, die das Installationsprogramm prüfen kann. **Download fortsetzen** zeigt Bytes und Prozentzahl an. Sobald neue Daten eintreffen, sehen
   Sie auch die geschätzte Restzeit. **Stoppen und Änderungen rückgängig machen**
   nimmt die Installation zurück und behält den geprüften Anfang des Downloads,
   sofern die Quelle das Fortsetzen unterstützt. Öffnen Sie das Installationsprogramm
   erneut mit ausgewählter Stimmungsanalyse, um den gespeicherten Download fortzusetzen
   oder zu verwerfen. Vor der Installation prüft das Programm für jedes Modell die
   vollständige Größe und die SHA-256-Prüfsumme. **Stimmung prüfen** und
   **Anderen CLAP-Modellordner festlegen** gelten nur auf
   diesem Computer.
6. **KI-Apps.** Markieren Sie die Apps, die Sie verbinden möchten. Entscheiden
   Sie dann, ob diese Änderungen anwenden dürfen oder nur Daten ansehen und Änderungen
   vorbereiten dürfen. Anfangs sind nur bereits verbundene Apps markiert.
7. **Externe Programme.** Für Chromaprint `fpcalc` ab Version 1.6.2
   (Fingerabdrücke und Erkennung) und ffmpeg mit ffprobe (Analyse der Audioqualität,
   verlustfreie Reparaturen und Konvertierungen, APE-Wiedergabe, fehlertolerante
   Dekodierung) haben Sie mehrere Möglichkeiten. Nutzen Sie die gefundene Version,
   lassen Sie das Programm installieren (winget unter Windows, apt, dnf oder pacman
   unter Linux, Homebrew unter macOS), geben Sie eine vorhandene Version an oder
   überspringen Sie das Programm. Das Installationsprogramm speichert in den
   Einstellungen von BeatNeat den tatsächlichen Programmpfad, niemals eine Verknüpfung
   aus dem winget-Ordner `Links`. Beim Starten über solche Verknüpfungen geht nach
   und nach Windows-Kernelspeicher verloren. Das Installationsprogramm merkt sich,
   welche Programme es selbst installiert hat.
