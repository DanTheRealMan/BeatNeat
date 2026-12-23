**Nur Groß- und Kleinschreibung ändern.** Unterscheidet sich der Name nach dem Muster vom
bisherigen Namen nur durch die Groß- und Kleinschreibung (etwa `artist - title.mp3` und
`Artist - Title.mp3`), benennt BeatNeat die Datei nach dem Schreiben der Tags über einen
vorübergehenden Namen um. So erscheint die neue Schreibweise unter Windows und auf SMB-Laufwerken.

**Titel mit Begleitdateien.** „Anwenden“ und „Stapel anwenden“ zeigen vor dem Verschieben die
genauen Pfadänderungen für zugehörige Liedtexte und Bilder. Ordnerbilder können mit dem einzigen
Titel in einem bekannten Albumordner umziehen oder mit einem ganzen Album, das laut derselben
Vorschau für „Stapel anwenden“ in ein einziges Verzeichnis kommt. Bleiben einige Titel zurück,
kopiert die Option **Einstellungen > Tags und Namen > File and folder names (Datei- und Ordnernamen) > Copy shared album images (Gemeinsame Albumbilder kopieren)**
(standardmäßig aktiviert) erkannte Bilder von Vorderseite, Rückseite und CD zu den verschobenen
Titeln, wenn diese in denselben Ordner für dasselbe Album kommen. Als Nachweis für das Album
genügt dieselbe Veröffentlichungs-ID oder die Übereinstimmung von Album und Albuminterpret.
Die Originalbilder bleiben bei den übrigen Titeln. Die Vorschau erklärt, welche Bilder sich
im Weg stehen. Beim Rückgängigmachen stellt BeatNeat die verschobenen Dateien
aus geprüften Sicherungen wieder her und verschiebt die geprüften Kopien in die Wiederherstellung.
Die Vollautomatik verwendet eine eigene bestätigte Pfadvorschau.

Folgen die letzten Titel einer Kopie ihres Covers, prüfen „Umbenennen“, „Anwenden“,
„Stapel anwenden“ und die Vollautomatik beide Bilder erneut. Gibt es in jedem Ordner
nur ein Bild für diesen Zweck und sind die Dateien bytegleich, können die Titel umziehen.
Beide Bilder und der alte Ordner bleiben erhalten. Ein anderes Bild hält den Umzug weiter auf.

Wenn Sie eine Umbenennung rückgängig machen, bei der ein Cover kopiert wurde,
verschiebt BeatNeat die Kopie in die Wiederherstellung. Die Vorschau nennt bis zu
drei Titel des Albums, die ohne Cover im Ordner bleiben würden. Stimmt das Original
noch mit der Kopie überein, sehen Sie auch, wo es liegt. Haben Sie die letzten Titel
später mit „Umbenennen“ in diesen Ordner verschoben, machen Sie zuerst diesen Schritt
rückgängig. So bleibt das Cover bei den Titeln. Auch die Vollautomatik kann Sie
auffordern, zuerst die spätere Umbenennung rückgängig zu machen.

Hat die Umbenennung das Cover mit den letzten Titeln des Albums verschoben, verschiebt
„Rückgängig machen“ das Cover zurück. Die Vorschau nennt bis zu drei Titel des Albums,
die später dazugekommen sind und ohne Cover bleiben würden. Sie sehen auch, wohin das
Bild zurückkehrt.

**Wenn zwei Alben denselben Ordner brauchen.** Angenommen, die Titel von *Coastlines*
liegen im Ordner *Piers*. „Umbenennen“ und „Stapel anwenden“ können sie mit ihrem
Cover verschieben und die Titel von *Piers* in den frei gewordenen Ordner legen.
Verhindert ein anderes Cover im Zielordner den Umzug von *Coastlines*, wartet auch
*Piers*. Die Vorschau erklärt, was *Coastlines* aufhält und warum *Piers* warten muss.
„Stapel anwenden“ kann die freigegebenen Tags trotzdem am bisherigen Speicherort schreiben.
Sollen zwei Alben die Ordner tauschen und zieht mindestens ein Bild mit, lässt
„Stapel anwenden“ beide Alben an ihrem Platz. Tauschen Sie die Ordner mit „Umbenennen“.

Sieht das Namensmuster einen gemeinsamen Ordner für mehrere Alben vor, können sie ihn
sich teilen. Ein einzelner falsch abgelegter Titel hält kein anderes Album auf.
„Umbenennen“ und „Anwenden“ weisen Sie darauf hin, wenn ein Cover zu einem anderen
Album gehören könnte. Das gilt auch für Cover im Ordner über `CD1` und `CD2`.
„Umbenennen“ kann außerdem darauf hinweisen, dass dort früher Titel eines anderen
Albums lagen. Prüfen Sie vor dem Bestätigen das Cover. Diese Hinweise verhindern
den Umzug nicht.

„Rückgängig“ bringt das Cover auch dann zurück, wenn inzwischen andere Titel im
alten Ordner liegen. Sie erfahren, wann Sie das Cover prüfen sollten. Ist inzwischen
`cover.png` hinzugekommen, legt „Rückgängig“ die Datei `cover.jpg` daneben und nennt
beide Dateien. Verschieben Sie eines der beiden Cover in einen anderen Ordner,
bevor Sie das Album erneut umbenennen. Sind beide noch da, nennt die Vorschau
unter „Umbenennen“ beide Dateien und lässt das Album an seinem Platz.
Ist der ursprüngliche Name belegt, bricht „Rückgängig“ ab.

**Lokale Wiedergabelistendateien.** „Anwenden“ unter „Prüfen“, „Stapel anwenden“ und „Umbenennen“
aktualisieren passende Pfade in M3U- und M3U8-Dateien in gespeicherten Bibliotheksordnern.
Dieselbe Vorschau zeigt vor der Bestätigung jede betroffene Zeile. Beim Anwenden bleiben relative
Pfade relativ und absolute Pfade absolut. Auch Zeichenkodierung, Byte-Reihenfolge-Markierung
(BOM) und Zeilenenden bleiben erhalten. Enthält eine M3U-Datei nur ASCII-Zeichen und braucht der
neue Name Akzente oder andere Zeichen außerhalb von ASCII, verwendet BeatNeat unter Windows die
ANSI-Codepage des Systems. „Rückgängig machen…“ unter „Aktivität“ stellt die ursprünglichen
Audiodateien und Wiedergabelisten aus geprüften Sicherungen wieder her. Haben sich mehrere Titel
in einer gemeinsamen Wiedergabeliste geändert, machen Sie den gesamten Stapel rückgängig.
Ändert sich eine aufgeführte Wiedergabeliste nach der Vorschau oder nach dem Anwenden, prüfen Sie
die geänderte Datei oder aktualisieren Sie die Vorschau vor einem neuen Versuch.

Kann „Anwenden“ unter „Prüfen“, „Stapel anwenden“ oder „Umbenennen“ eine Wiedergabeliste nicht
aktualisieren, öffnen Sie **Mehr** in derselben Vorschau für den Pfad und den Grund. Wählen Sie
**Leave these playlists unchanged (Diese Wiedergabelisten unverändert lassen)**, um die Änderungen
an den Audiodateien und die übrigen geprüften Änderungen an Wiedergabelisten anzuwenden.
Die Auswahl gilt für diese Vorschau.

Ein Bibliotheksordner, der sich nicht durchsuchen ließ, hält das Anwenden nie auf.

- Die Vorschau nennt die Anzahl solcher Ordner („1 Bibliotheksordner konnte nicht nach
  Wiedergabelisten durchsucht werden. Etwaige Wiedergabelisten darin wurden nicht geprüft“).
  **Liste anzeigen** nennt jeden Ordner und den Grund.
- „Anwenden“ bleibt verfügbar und aktualisiert alle gefundenen Wiedergabelisten.
- Ein gespeicherter Bibliotheksordner innerhalb eines anderen gespeicherten Ordners, dessen
  Unterordner mitdurchsucht werden, erscheint nicht in der Liste. Die Suche im übergeordneten
  Ordner erfasst ihn bereits.
- Ein nicht mehr vorhandener gespeicherter Bibliotheksordner steht mit dem nächsten Schritt
  in der Liste. Entfernen Sie ihn in der Bibliothek unter **Ordner**. Dabei ändert sich keine Datei.
- Bei einem verschobenen oder gelöschten Ordner meldet BeatNeat, dass er nicht mehr existiert.
  Reagiert sein Laufwerk oder seine Freigabe nicht, sehen Sie stattdessen diesen Hinweis.
  Versuchen Sie es erneut, sobald das Laufwerk oder die Freigabe wieder erreichbar ist.
- Erreicht die Suche in allen Ordnern (ohne Wiedergabelistenindex) die Höchstzahl der
  Verzeichniseinträge, steht in der Zeile, dass die Suche vorzeitig endete und Wiedergabelisten
  in nicht erreichten Ordnern ungeprüft blieben.
- Ist **Apply approved changes immediately (no confirmation window) (Freigegebene Änderungen sofort anwenden, ohne Bestätigungsfenster)**
  aktiviert, öffnet sich das Bestätigungsfenster nicht allein wegen eines solchen Ordners.
  Der Hinweis erscheint in der Fortschrittszeile unter „Prüfen“ und im Eintrag zum Anwenden unter
  „Aktivität“.
- Kommt ein solcher Ordner zwischen Bestätigung und Schreiben hinzu oder entfällt er, etwa nach
  einer Reparatur, schreibt BeatNeat trotzdem und vermerkt dies unter „Aktivität“.
- Liegt eine in der Bestätigung gezeigte Wiedergabeliste in einem Ordner, der sich beim Schreiben
  nicht mehr durchsuchen lässt, bleibt sie unverändert. BeatNeat schreibt den Rest und nennt
  die Wiedergabeliste unter „Aktivität“.

Ohne Wiedergabelistenindex durchsucht die Prüfung alle Ordner und endet nach 2 Millionen
Verzeichniseinträgen. Mit Index gibt es diese Gesamtgrenze nicht. In beiden Fällen liest BeatNeat
bis zu 8 MiB pro Wiedergabeliste und insgesamt 128 MiB. Mit einer Vorschau lassen sich bis zu
64 Wiedergabelisten und 4.096 Einträge in einer Wiedergabeliste aktualisieren. **Mehr** listet
die Wiedergabelisten und Ordner auf, die nicht geprüft oder aktualisiert werden konnten, und
meldet, wenn diese Liste selbst ihre Grenze erreicht. M3U8-Dateien benötigen gültiges UTF-8,
M3U-Dateien in UTF-16 eine Byte-Reihenfolge-Markierung. Die Vorschau kennzeichnet passende
HLS-Einträge und Datei-URIs zur manuellen Prüfung. Sie zeigt auch UNC-Einträge, die auf einen
ausgewählten Titel auf einem Laufwerk mit Laufwerksbuchstaben verweisen könnten.

Die Vollautomatik zeigt Titel mit möglichen Pfadänderungen an, wenn eine lokale Wiedergabeliste
darauf verweist oder sich nicht prüfen lässt. Wenden Sie die Änderungen für diese Titel unter
„Prüfen“ an, um die genauen Änderungen an den Wiedergabelisten zu sehen. Bleibt der bestätigte
Pfad gleich, kann die Vollautomatik weiterhin Tags anwenden.

**Wiedergabelisten schnell finden.** BeatNeat speichert einen Wiedergabelistenindex in einer Datei
neben der Datenbank. Er enthält die Unterordner und Wiedergabelisten jedes Bibliotheksordners,
den Zeitpunkt der letzten Änderung sowie die Titel, auf die jede Wiedergabeliste verweist.
Bei jeder Suche geht BeatNeat so vor.

- Es fragt bei allen gespeicherten Bibliotheksordnern, jeweils bei mehreren gleichzeitig, nach
  Änderungen seit der letzten Suche.
- Es listet nur den Inhalt geänderter Ordner auf und liest nur neue oder geänderte Wiedergabelisten.
- Es liest nur die Wiedergabelisten, die auf die zu verschiebende Datei verweisen könnten.

Die Vorschau zeigt weiterhin Zeilen aus dem aktuellen Inhalt der jeweiligen Wiedergabeliste.
Auch eine seit der letzten Suche hinzugefügte Wiedergabeliste wird gefunden, da eine neue Datei
den Änderungszeitpunkt ihres Ordners aktualisiert. Ein in den letzten fünf Minuten geänderter
Ordner wird erneut vollständig geprüft.

Bei der ersten Suche und einmal pro Woche erfasst BeatNeat alle Ordner und liest alle
Wiedergabelisten. Bei einer Bibliothek im Netzwerk mit 25.000 Ordnern dauert das etwa eine Minute.
Andere Suchen dauern Sekunden. Ein abgeschlossener Scan erledigt die wöchentliche Erfassung selbst,
sodass sie beim nächsten Anwenden entfällt.
