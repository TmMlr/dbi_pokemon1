# Benchmark-Labor

Das Labor unter **<http://127.0.0.1:8000/benchmark>** misst native SQL- und Mongo-Abfragen auf PokéLabs PostgreSQL- und MongoDB-Modellen. Inspiriert von [hannahfluch/zoo-db](https://github.com/hannahfluch/zoo-db).

## Bedienung

1. `just db` (PostgreSQL und MongoDB) und den Server starten, auf NixOS mit `nix-shell`; die Shell enthält jetzt auch k6. Außerhalb von Nix k6 installieren oder `K6_BIN` auf dessen ausführbare Datei setzen. Python benötigt psycopg und PyMongo.
2. „Benchmark-Labor“ im Menü öffnen. „Alle drei“ wählt PostgreSQL, Embedded und Referenced. Einzelne Ziele sowie die bisherigen Index-/Schema-Varianten sind ebenfalls auswählbar.
3. Einen gemeinsamen Batch von 100, 1.000 oder 100.000 **Fängen** mit einem Seed einfügen. Vier Attackenbeziehungen pro Fang werden ebenfalls gespeichert. Es werden nicht N Zeilen in jeden Katalog eingefügt: Spezies und Attacken bleiben die kleinen Kataloge dieses Projekts.
4. Einzelabfragen ausführen, SQL/Mongo-Editoren ausprobieren oder die k6-Suite starten. Die vollständige Abfrage läuft; nur die Vorschau ist auf 25 Zeilen begrenzt.
5. Für k6 Iterationen, VUs, Insertgröße, Seed, Workload und Indexmodus wählen. Ergebnisse, Rohmessungen, k6-Log und vollständige k6-Summary bleiben im Versuchsprotokoll. Über JSON-Download exportieren.

Der bisherige **Pflichtlauf** auf der Startseite und die CLI bleiben unverändert. Sie vergleichen vollständig rekonstruierte Frontend-Dokumente mit einer unabhängigen Python-Erwartung. Das Labor arbeitet mit **nativen Abfragen**, frei bearbeitbaren Queries und wiederholten HTTP-Aufrufen. Die alte Referenzmessreihe wird dadurch nicht überschrieben; ihre Zahlen dürfen nicht mit den neuen k6-Zahlen zu einer Messreihe vermischt werden.

## Datenisolation und Entscheidungen

**Eigener Fixturebereich.** PostgreSQL: Schema `pokelab_lab_postgres`. MongoDB: `pokelab_lab_<variante>`. Die Sammlung unter `pokelab_demo_…`, der alte temporäre Benchmark und `results/reference.*` bleiben getrennt. Testbatches werden angehängt. Gleiche Startdaten erhält man durch Reset und anschließendes gemeinsames Einfügen. Wenn vorher nur ein Ziel geändert wurde, beseitigt gemeinsames Anhängen diese Unterschiede nicht.

**Rollback in PostgreSQL, Kopie in MongoDB.** PostgreSQL führt unbestätigte Mutationen direkt auf den Fixtures in einer Transaktion aus, die immer zurückgerollt wird. Ein Rollback in MongoDB bräuchte Multi-Dokument-Transaktionen; Standalone-MongoDB dieses Projekts bietet sie nicht. Deshalb laufen unbestätigte Mongo-Mutationen auf einer frischen Kopie der Fixtures mit gleichem Schema/Indexzustand; die Kopie wird im `finally`-Block entfernt. MongoDB kopiert die nativen Dokumente in 1.000er-Batches; dort wird kein „Rollback“ vorgetäuscht. Bestätigte normale Writes verwenden die jeweiligen bestehenden Garantien: PostgreSQL-Transaktion bzw. MongoDB-Dokument-/Batch-Garantien. Gemeinsames Einfügen über mehrere Datenbanken ist keine verteilte Transaktion; bereits erfolgreiche Ziele stehen im Jobbericht, wenn ein späteres Ziel scheitert.

**Konsequenz für VUs.** Mehrere VUs konkurrieren um Client-/Serverressourcen und lesen dieselben Fixtures. Mongo-Mutationen schreiben in getrennte Kopien; PostgreSQL-Mutationen sperren dieselben Zeilen bis zum Rollback. Konflikte zwischen VUs sind daher nur bei PostgreSQL möglich und kein gezielter Test. Vorbereitung, Generierung und Cleanup sind separat sichtbar; die Gesamtzeit enthält sie. Das Mongo-Kopieren wärmt Caches und benötigt zusätzlichen temporären Speicher. Bei großen Fixtures und vielen VUs ist entsprechend viel RAM, Plattenplatz und Zeit erforderlich.

**Exklusive Jobs.** Ein gemeinsames Gate verhindert parallele Laborjobs, parallele Starts des bisherigen HTTP-Pflichtlaufs und CRUD-Schreibzugriffe während Tests. k6 erhält ein zufälliges, kurzlebiges Token. Jede Ziel-/Operation-/Iterationskombination wird nur einmal angenommen. Nach Prozessfehlern wartet die Suite auf bereits laufende Handler, bevor Indexe restauriert und weitere Jobs freigegeben werden. CLI-Läufe und externe Datenbankwriter umgehen den lokalen HTTP-Lock; während der Messung nicht parallel verwenden.

**Fehler und Neustarts.** Originalindexe werden in `finally` wiederhergestellt, auch wenn Warm-up oder k6 fehlschlagen. Bei einem harten Prozess-/Rechnerabbruch kann keine Cleanup-Garantie gegeben werden. Laufende Historieneinträge werden nach Neustart als unterbrochen angezeigt. Prüfe dann den Indexstatus; temporäre Datenbanken sind an `pokelab_lab_tmp_…` erkennbar. Kein pauschales Löschen fremder Datenbanken.

## Abfragen und Editorgrenzen

Native Voll-Reads liefern die jeweiligen physischen Fangdatensätze; relationale Katalogdaten sind darin Referenz-IDs. Die vorgefertigten Projektionen, der Related-Find (Speziesname und Attackenanzahl) und die Typ-Aggregation liefern äquivalente Fachwerte, die Integrationstests vergleichen. Vollständige cursorbasierte Reads werden gezählt und konsumiert; nur die Vorschau ist begrenzt. Mongo-Updates zeigen sowohl `rows` (matched) als auch `modified`; PostgreSQL meldet seine betroffenen Zeilen. Unveränderte Werte können dadurch unterschiedliche `modified`-Angaben ergeben.

Der doppelte-ID-Test wird immer verworfen, auch wenn „Änderungen behalten“ aktiviert ist. Erwartet werden PostgreSQL-SQLSTATE `23505` und MongoDB `11000`. Andere Fehler sind keine erfolgreichen Negativtests. Die bereits vorhandenen acht JSON-Schema-Negativtests bleiben Teil des alten verifizierten Benchmarks.

SQL läuft als `PREPARE editor_statement AS …` mit erweitertem Protokoll: genau ein `SELECT`, `INSERT`, `UPDATE`, `DELETE`, `MERGE` oder `VALUES`, einschließlich CTE, Join und `RETURNING`; DDL, `SET` und Transaktionssteuerung lehnt PostgreSQL ab. Der Editor meldet sich als `pokelab_editor` an, der nur die Fixturetabellen lesen und schreiben darf. Ohne Commit wird jedes Statement zurückgerollt, auch CTEs mit Schreiboperationen. Timeout: 120 Sekunden.

MongoDB akzeptiert einen **geparsten Ausdruck**, keine JavaScript-Ausführung:

```javascript
db.captures.find({region: 'Kanto', level: {$gte: 50}})
  .project({_id: 0, id: 1, nickname: 1, level: 1})
  .sort({level: -1, id: 1}).limit(25)
```

Unterstützt: `find`, `findOne`, `aggregate`, `countDocuments`, `distinct`, `insertOne/Many`, `updateOne/Many`, `replaceOne`, `deleteOne/Many`; bei `find` außerdem `sort`, `project`, `skip`, `limit`, `hint`, `toArray`. Collections sind auf die Projekt-Collections begrenzt. Werte: Objekte mit einfachen oder zitierten Schlüsseln, Arrays, Strings, Zahlen, Boolean, null, `ISODate`, `new Date`, `ObjectId`. Für reguläre Ausdrücke `$regex` mit einem String verwenden; Slash-RegExp-Literale werden nicht unterstützt. `$where`, JavaScript-Funktionen, `$out`, `$merge`, `$unionWith` und Lookups auf fremde Collections werden abgelehnt. Allgemeine Mongo-Shell-Skripte, Variablen und zusätzliche Methodenoptionen sind nicht Teil dieses Editors. Abfragen sind auf 120 Sekunden begrenzt.

Raw-Editorwrites können fachliche Beziehungen oder eingebettete Kopien verändern; das ist kein Ersatz für die validierte Sammlungs-API. Eine fehlerhafte Mongo-Bulkoperation mit explizitem Commit kann teilweise gespeichert sein. Rollback und Kopie verhindern dagegen standardmäßig Änderungen an den eigentlichen Fixtures.

## Messung und Statistik

- **databaseMs:** native Treiberoperation einschließlich Cursorverbrauch; SQL inklusive Transaktion/Commit. Für Inserts der bestehende Adapterpfad einschließlich Modellabbildung und Commit/Write-Ack. Keine Behauptung reiner Datenbankserverzeit.
- **generationMs:** Seed-Datengenerierung für einen Insert.
- **preparationMs:** Store-/Kopie-/Editorverbindung und Query-Parsing vor der DB-Operation.
- **cleanupMs:** Rollback, Verbindungsfreigabe bzw. Löschen der Wegwerfkopie.
- **totalMs:** gesamte Operation einschließlich Vorbereitung, Generierung, Checks und Cleanup.
- **HTTP:** k6 `http_req_duration`, mit Serverbearbeitung und Antworttransfer, in der vollständigen Summary und optional Grafana.

Indexaufbau, PostgreSQL-`ANALYZE` und ein Warm-up pro Ziel/Operation sind separate Phasenangaben. Jeder Indexmodus erhält eine eigene vollständige k6-Serie; die ursprünglichen Einstellungen werden restauriert. Inserts und alle anderen k6-Mutationen werden immer verworfen. Ein Query-Workload auf leeren Fixtures wird mit verständlichem Fehler abgelehnt.

k6 verwendet `shared-iterations`: 2 Iterationen / 2 VUs bedeutet insgesamt 2 Iterationen, nicht 4. Für drei Ziele, zwei Iterationen, zehn kombinierte Operationen und zwei Indexmodi entstehen 120 gemessene Requests, zusätzlich Warm-ups. Es gibt keinen Verzicht auf fehlgeschlagene Messungen: k6-Thresholds verlangen erfolgreiche Requests und Checks, und der Runner prüft die vollständige Anzahl von HTTP-Requests und Samples.

Quantile im Labor sind **linear interpoliert** und entsprechen k6s Darstellung. Die alte Referenzreihe verwendet dagegen nearest-rank-p95. Standardabweichung ist die Stichproben-SD mit n−1; CV = SD/Mittelwert × 100 %. Ein approximatives zweiseitiges 95%-Student-t-Intervall des Mittelwerts wird nur bei einem VU und mindestens zwei Samples gezeigt. Bei parallelen VUs wird es bewusst weggelassen. Unter zwei Samples gibt es keine geschätzte SD; bei Mittelwert null keinen CV. Wenige oder korrelierte Wiederholungen erlauben keine robusten Aussagen über allgemeine Überlegenheit.

## Optionale Live-Metriken

```bash
just monitoring
just serve
```

`just serve` setzt `BENCHMARK_INFLUX_URL` und `GRAFANA_URL`; die UI blendet dann den Grafana-Link ein. Ohne laufendes InfluxDB laufen k6-Suites trotzdem vollständig durch. k6 streamt während des Laufs DB-, Operations-, Generierungs-, Vorbereitungs- und Cleanup-Zeit sowie Requestanzahl/Erfolg mit Tags für Lauf, Datenbank, Operation und Indexmodus. Der provisionierte InfluxQL-Dashboard erlaubt Auswahl der Run-ID. InfluxDB-Aufbewahrung: 30 Tage. Der Kernbenchmark benötigt diese Dienste nicht. Ein Monitoringfehler ist im k6-Log erkennbar; JSON-Rohsamples bleiben im Job erhalten. Die Dienste binden nur an Loopback.

## APIs und Code

| Methode | Pfad | Zweck |
| --- | --- | --- |
| GET | `/api/benchmark/catalog` | Presets und ausführbarer Querytext |
| GET | `/api/benchmark/state` | Fixturezustand, Indexe, k6, aktiver Job |
| POST | `/api/benchmark/jobs` | Job starten, HTTP 202 |
| GET | `/api/benchmark/jobs` | Letzte 50 Jobs |
| GET | `/api/benchmark/jobs/:id` | Fortschritt und Ergebnis |
| POST | `/api/benchmark/sample` | Intern, nur mit aktivem k6-Token |

Beispiele:

```json
{"action":"insert","target":"all","count":1000,"seed":42}
{"action":"query","target":"all","queryId":"find_sorted","commit":false}
{"action":"indexes","target":"postgres","enabled":true}
{"action":"suite","target":"all","indexes":"both","iterations":5,"vus":1,"workload":"all","insertCount":1000,"seed":42}
{"action":"reset","target":"all","confirm":"RESET BENCHMARK DATA"}
```

`bench_service.py`: Jobs, k6, Token, Historie. `bench_fixtures.py`: Stores, Indexe, Mongo-Kopien, Editorrechte. `bench_custom.py`: Queryparser und Treiberaufrufe. `bench_queries.py`: sichtbarer Presetkatalog. `bench_statistics.py`: Statistik. `benchmarks/workload.js`: realer k6-Client. `web/benchmark.*`: UI.

Tests mit laufendem PostgreSQL, MongoDB, HTTP-Server und k6:

```bash
RUN_POSTGRES_TESTS=1 RUN_MONGO_TESTS=1 RUN_HTTP_TESTS=1 RUN_K6_TESTS=1 python -m unittest discover -s tests -v
python scripts/browser_workbench.py
```

Die echten k6-Integrationstests starten einen eigenen temporären HTTP-Server und eigene Datenbanken. Der separate Telemetrietest verwendet einen synthetischen Query-Endpunkt ausschließlich zur Prüfung des tatsächlichen k6/Influx-Transports. Der Browsercheck hängt einen kleinen Testbatch im lokalen Labor an und lässt die Sammlung unverändert.

Quellen: [k6 shared iterations](https://grafana.com/docs/k6/latest/using-k6/scenarios/executors/shared-iterations/), [k6 custom summary](https://grafana.com/docs/k6/latest/results-output/end-of-test/custom-summary/).
