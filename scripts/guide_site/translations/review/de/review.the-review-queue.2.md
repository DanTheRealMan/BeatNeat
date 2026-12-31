- Mit dem Suchfeld über der Liste (Tastenkürzel `/`) filtern Sie nach Dateinamen oder
  Pfad, aktuellem und vorgeschlagenem Interpreten, Titel oder Album, Anbieter, Status,
  dem Hinweis zur Prüfung der Spieldauer und der Begründung des Vorschlags. Bei mehreren
  Suchwörtern müssen alle vorkommen. Sie finden beschädigte Quellen auch über die Art
  des Schadens („mpeg header“, „truncated“). Filtern ändert niemals die gespeicherten
  Vorschläge.
- Die Zeilen haben eine neutrale Farbe. Ausgewählte Zeilen sind hellindigoblau.
- Klicken Sie mit der rechten Maustaste auf einen Vorschlag oder drücken Sie `Shift+F10`
  oder die Menütaste. Sie sehen die Aktionen der Entscheidungsleiste, des Menüs
  „Freigeben“ und von **Mehr** für Ihre Auswahl, nach Zweck gruppiert. Die erneute
  Prüfung der gesamten Warteschlange und die Rücknahme der letzten Änderung bleiben
  unter „Mehr“. Hinzu kommen „Abspielen“, „Übergeordneten Ordner öffnen“, „In Bibliothek
  anzeigen“, „Pfad kopieren“, „Mit Plex synchronisieren“ und die Coveraktionen des Vorschlags.
  Siehe [Kontextmenüs](the-desktop-app.md#right-click-menus).
- **Kurzinfo zum Vorschlag.** Lassen Sie den Mauszeiger etwa eine Sekunde auf einer
  Zeile ruhen. Neben dem Zeiger erscheint eine kleine Karte mit dem Wichtigsten zum
  Vorschlag. Sie folgt dem Zeiger entlang der Zeile und bleibt innerhalb des Fensters.
  Sie sehen den Status und den Dateinamen, bei einer beschädigten Datei zuerst den
  Schaden, dann die Einschätzung, die aktuelle Verlässlichkeit und nur die Werte, die
  sich ändern. Der alte Wert ist durchgestrichen, danach steht der neue. Ist das Album
  schon richtig, steht das dabei. Unter **Vor der Freigabe prüfen**
  sehen Sie bis zu zwei Gründe. Zuerst kommt ein Grund zum Anhören, dann Zweifel an der
  Datei oder am Titel, dann Warnungen (und N weitere unter „Warum dieser Vorschlag?“). Außerdem sehen Sie, welche Quellen übereinstimmen,
  welche widersprechen und welche zusammen mit den geprüften Regeln herangezogen wurden.
  Die Karte bleibt offen, solange der Zeiger darauf liegt. Bewegen Sie ihn weg, scrollen
  Sie in der Titelliste oder drücken Sie eine beliebige Taste, um sie zu schließen. Sind mehrere Zeilen ausgewählt und
  zeigen Sie auf eine davon, sehen Sie eine Zusammenfassung der Auswahl („3 zu prüfen · 1 zum Anhören“). Nach dem Rückgängigmachen zeigt die Karte **Rückgängig gemacht** und zählt den Titel getrennt von den Titeln unter **Angewendet**. Bei langen Karten können Sie über oder unter der Zeile in der Karte scrollen. Die Karte erhält nie den
  Tastaturfokus. Wählen Sie mit der Tastatur die Zeile aus und lesen Sie den Abschnitt
  „**Warum dieser Vorschlag?**“. Die Karte schreibt niemals etwas und wird nur für die Zeile erstellt,
  auf der der Zeiger ruht. Unter **Einstellungen > Erkennung und Recherche > Prüfen > Beim Zeigen auf eine Zeile unter „Prüfen“** (`review_row_hover`) wählen Sie die Karte (Voreinstellung), eine
  einfache Kurzinfo mit Pfad und Einschätzung oder keine Anzeige.

**Status und Farben der Zeilen.**

| Anzeige | Bedeutung |
|---|---|
| Indigoblaue Werte | Ausstehende Änderungen warten auf Ihre Entscheidung. |
| Indigoblau umrandete Werte | Mit der Freigabe wurden die genauen Werte festgelegt. Erst beim Anwenden wird etwas geschrieben. |
| **Angewendet** oder **Rückgängig gemacht** | Beim Anwenden wurde die Datei geschrieben und der Vorschlag abgeschlossen. Wenn Sie die Änderung rückgängig machen, wird die Datei wiederhergestellt und der Vorschlag bleibt abgeschlossen. **Freigeben** und **So lassen** bleiben daher nicht verfügbar. Suchen Sie über **Mehr > Erneut recherchieren** nach einem neuen Vorschlag. |
| **Keine Änderung nötig** | Alle vorgeschlagenen Werte stimmen bereits mit der Datei überein. Die Schaltfläche heißt **Unverändert freigeben** (siehe [Unverändert freigeben](#approve-as-is)). Sie können vorher noch ein Cover wählen. |
| **Bereit · Dateiname oder Pfad ändert sich** | Nur der Dateiname oder Pfad weicht noch ab. Die Zeile bleibt bis zur Freigabe in diesem Zustand. |
| **Album erneut prüfen** | Nach einer früheren Regel wurde ein Album mit dem Titel einer Zusammenstellung vorgeschlagen. **Mehr > Ausgewählte Alben erneut prüfen** startet eine vertiefte Recherche, die Sie abbrechen können. Bei offenen Vorschlägen können Sie die angezeigte Auswahl auch mit **Freigeben** oder **Jetzt freigeben und anwenden…** übernehmen. **Alle freigeben** in der Bibliothek überspringt diese Zeilen. |
| **Dateiname weicht ab** (Warnung) | Der ermittelte Titel passt nicht zum Dateinamen. „Prüfen“ zeigt beide Namen an. Mit „Freigeben“ halten Sie Ihre Auswahl für das Anwenden fest. Markieren Sie **Beibehalten** in der Zeile „Dateiname“, um den Namen zu behalten, oder wählen Sie **Erneut recherchieren**. Ergibt die Recherche denselben Titel, sehen Sie unter „Prüfen“ einen Hinweis. **Alle freigeben** überspringt diese Zeilen. |
| Rote Zeile mit *Beschädigte Quelle · ...* | Die Datei ist eine [beschädigte Quelle](#damaged-sources-manual-review). |
| Kennzeichnung *Mit älterer Version geprüft. Erneut prüfen.* | Eine ältere Version der Integritätsprüfung hat die Datei gelesen. Das gespeicherte Ergebnis gilt nicht als verlässlich und zählt niemals als Schaden. Mit der [Integritätsprüfung](tools.md#integrity-check) aktualisieren Sie es. Beim Anwenden prüft BeatNeat die Datei vor dem Schreiben erneut. Ist das nicht möglich, lässt es die Datei mit dem Hinweis *Zuerst erneut prüfen* aus. |

Eine ältere, bereits angewendete Entscheidung verdrängt nie einen neueren aktuellen
Vorschlag für denselben Bestandseintrag. Unter „Prüfen“ sehen Sie nur den aktuellen
Vorschlag, über den Sie entscheiden können. Die frühere Entscheidung bleibt unter
„Aktivität“ erhalten. Wenn Sie nur ein Cover schreiben, bleibt der Vorschlag offen.
Sie können das Cover also schon vor der Freigabe der Metadaten einbetten und trotzdem
später über die Metadaten entscheiden.

Der Vergleich kennzeichnet auch Änderungen, die optisch kaum zu unterscheiden sind.
**Nur Groß- und Kleinschreibung**, **Nur Leerzeichen**,
**Art der Satzzeichen**, **Ähnlich aussehende Zeichen**, **Unsichtbare Zeichen** und **Gleiche Buchstaben, anders gespeichert** erklären die Unterschiede.
„Prüfen“ markiert die geänderten Zeichen neben dem aktuellen Wert. **Beibehalten**
bewahrt den Wert der Datei exakt, einschließlich ähnlich aussehender Zeichen.
Unterscheidet sich nur die Form des Apostrophs, bleiben Dateiname und Ordner unverändert.

„Prüfen“ schlägt das genaueste Datum vor, das die Belege zur Veröffentlichung stützen.
Ein genaueres Datum in der Datei bleibt erhalten, wenn es zu diesen Belegen passt.
Ein als Platzhalter eingetragener 1. Januar kann durch die bloße Jahreszahl ersetzt
werden. Widersprechen sich die Datumsangaben, sehen Sie in der Desktop-App und im
Browser beide. Wählen Sie **Beibehalten**, um das aktuelle Datum zu behalten, oder
geben Sie das vorgeschlagene Datum frei. „Alle freigeben“ verwendet das vorgeschlagene
Datum, sofern **Beibehalten** nicht ausgewählt ist. Mit der Freigabe halten Sie die
Auswahl für das Anwenden fest.

Enthält eine vor 0.8.65 erteilte Freigabe nur das Jahr und steht in der Datei ein
genaueres Datum im selben Jahr, zeigt „Prüfen“ das genauere Datum und bittet Sie erneut
um Freigabe. Beim Anwenden wartet dieser Titel, bis Sie ihn erneut freigeben.

Eine Freigabe kann auch einen Namen aus **Band's preferred spellings** enthalten, obwohl Sie
den Interpreten unter **Interpretennamen** anders schreiben. Ihre eigene Wahl geht vor: Eine
solche Freigabe wird nicht angewendet, und der Grund wird genannt. Nehmen Sie die Freigabe
zurück und geben Sie den Titel erneut frei.

Wenn Sie später eine Schreibweise wählen und der freigegebene Interpret unverändert bleibt, behält derselbe Interpret auch als Albuminterpret die freigegebene Schreibweise. Die ausdrückliche Wahl, ein Feld beizubehalten, hat weiterhin Vorrang.

Die Prüfung zeigt einen Interpreten so, wie eine Freigabe ihn schreibt: zuerst Ihre eigene Wahl,
dann eine bevorzugte Schreibweise. Wählen Sie eine andere Schreibweise, nachdem die Titel angezeigt
wurden, bleiben die Titel dieses Interpreten beim Freigeben mehrerer Titel in der Prüfung, und der
Grund wird genannt. Sehen Sie sie sich noch einmal an und geben Sie sie dann frei.

Die Dateinamenprüfung erkennt bestätigte Künstleraliase und Dateinamen in den Formen
`Artist - Album` oder `Album - Track number - Title`, wenn sie zum Vorschlag passen.
