# PokéLab — PostgreSQL vs. MongoDB

Eine ausführbare DBI-Projektabgabe mit Pokémon-Sammlung, relationalem Referenzmodell, echten MongoDB-Adaptern, geprüftem CRUD-Benchmark und einer **eigenständigen deutschen HTML-Präsentation mit 27 Folien**.

**Präsentation öffnen:** [`web/slides.html`](web/slides.html). Die Datei enthält Styles, JavaScript und die gemessenen Referenzergebnisse; sie funktioniert direkt per Doppelklick ohne Server oder Internet. Pfeiltasten / Leertaste wechseln Folien, `N` zeigt ausführliche Sprechernotizen, `O` die Übersicht, `F` Vollbild. „Drucken / PDF“ druckt alle Folien. Die Architekturentscheidungen stehen auf den Folien und ausführlicher in ihren Notizen.

**Dashboard:** nach dem Start unter <http://127.0.0.1:8000>, Präsentation unter <http://127.0.0.1:8000/slides>.

**k6-Lasttest** (Zusatz, misst über HTTP): <http://127.0.0.1:8000/benchmark>. Gemeinsame Seed-Batches, native SQL-/Mongo-Presets, drei Query-Editoren, Indexsteuerung, echte k6-Suites mit VUs und Indexvergleich, detaillierte Statistik, persistente Historie und optional Grafana. [Bedienung, Architektur und Unterschiede zur Vorlage](docs/benchmark-workbench.md).

## Start mit Nix, Podman und Just

```bash
nix-shell
just db
just serve
```

`shell.nix` stellt Python mit psycopg und PyMongo, k6, Just, Chromium/Playwright für die Browserchecks sowie `ruff` und `prettier` bereit. `just db` startet PostgreSQL und MongoDB per `podman compose` und wartet auf den Healthcheck; `just down` stoppt alle Container, die Volumes bleiben erhalten. `just --list` zeigt alle Rezepte. PostgreSQL bindet an `127.0.0.1:5432` (Login `pokelab`/`pokelab`, SQL-Editor `pokelab_editor`), MongoDB an `127.0.0.1:27017` ohne Login; beides nicht öffentlich exponieren.

## Start ohne Nix

Voraussetzungen: Python 3.11 oder neuer und Podman (oder Docker) mit Compose.

```bash
podman compose up -d --wait mongo postgres
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pokelab.server
```

Unter Windows PowerShell die Umgebung mit `.venv\Scripts\Activate.ps1` aktivieren. Andere Server lassen sich über `POSTGRES_URI`, `POSTGRES_EDITOR_URI` und `MONGO_URI` verwenden; die Kennung muss Datenbanken anlegen/löschen sowie Schema und Indexe verwalten dürfen. Zugangsdaten nicht einchecken. Ein Cloudvergleich ist **nicht implementiert oder als Bonus beansprucht**.

## Benchmark ausführen

```bash
# Kompletter Abgabelauf: 1.800 geprüfte Messungen (100 / 1.000 / 10.000 / 100.000); ersetzt results/reference.* und die Foliendaten
just bench-full

# Schneller Funktionstest aller Varianten
python -m pokelab.benchmark --sizes 100 --repeats 1 --output results/local-smoke.json

# Nur PostgreSQL
python -m pokelab.benchmark --variants postgres --sizes 10 1000 --repeats 3 --output results/local-postgres.json
```

Größen zwischen 10 und 100.000, 1–20 CLI-Wiederholungen, frei wählbare Varianten und Seed (`--seed`) sind möglich. Auf dem Referenzrechner dauerte der vollständige Lauf mehrere Minuten. Nur einen Runner gleichzeitig starten und während der Messung keine CRUD-Aktionen durchführen.

| Variante | Struktur | Zusatz |
| --- | --- | --- |
| `postgres` | species, moves, captures, capture_moves | Foreign Keys, `synchronous_commit=on`, eigenes Schema pro Lauf |
| `mongo_embedded` | Fang mit eingebetteter Spezies und Attacken | Nur obligatorischer `_id`-Index |
| `mongo_indexed` | Dasselbe Embedded-Modell | Index `(region ASC, level DESC, id ASC)` |
| `mongo_schema` | Dasselbe Embedded-Modell | Striktes BSON-JSON-Schema |
| `mongo_referenced` | captures, species, moves | Integer-Referenzen und `$lookup` |

Ein Testfall entspricht einem Fang, nicht einer physischen Zeile. Bei 100.000 Fällen entstehen relational 500.028 Zeilen: 100.000 Fänge, 400.000 Beziehungen, 12 Spezies und 16 Attacken. Embedded speichert 100.000 Dokumente; Referenced 100.028. Kataloge sind unveränderlich. Die Daten sind synthetisch und bilden offizielle Pokémon-Regeln nicht vollständig ab.

## Abgedeckte Anforderungen

| Aufgabe | Nachweis |
| --- | --- |
| Mindestens 3 Tabellen, m:n, skalierbarer Seed | `pokelab/schema.sql`, `pokelab/domain.py` |
| Frontendoptimiertes Embedded-Modell | `docs/embedded.example.json`, `pokelab/stores.py` |
| Insert bei 100 / 1.000 / 10.000 / 100.000 | Referenzbericht mit zehn Wiederholungen |
| 4 Finds | Vollständig, Filter, Filter+Projektion, Filter+Projektion+Sortierung |
| 2 Updates | `favorite=true` mit Filter; `reviewed=true` ohne Filter |
| Delete mit Filter | Kanto und Level ≥ 50; SQL-Cascade eingeschlossen |
| Laufzeiten + Korrektheit | Benchmark mit Digest- und Zustandsprüfungen, Unittests |
| Aggregation (vorgeschlagen 0,5) | Anzahl und Levelsumme je Typ, SQL vs. Mongo-Pipeline |
| Referencing (1,0) | Komplette erneute Benchmarkserie für Referencing |
| JSON Schema (0,75) | Laufzeitvergleich und 8 serverseitige Rejections |
| CRUD/Test-Frontend (1,5) | Echte Persistenz, Editierdialog, Fortschritt, Varianten, Charts |
| Indexvergleich (1,0) | Laufzeiten und `explain(executionStats)` |

Die vorgeschlagenen Erweiterungen ergeben 4,75 mögliche Bonuspunkte, **keine garantierte Bewertung**. Zusätzlich ist jetzt k6 im neuen Labor umgesetzt; dessen Punkte bewertet die Lehrperson. Cloud und zusätzliche selbst vorgeschlagene Bonusthemen werden nicht beansprucht.

Das Repository war leer; die neue Pokémon-Baseline wurde vom Auftraggeber freigegeben. Die ursprüngliche Bedingung **„bestehendes relationales Projekt“** sollte daher mit der Lehrperson geklärt werden. Teamnamen, Zweierteam, rechtzeitige Abgabe, mündliche Fragen und ein separat verlangter schriftlicher Theorieteil sind organisatorisch zu ergänzen. Die Folien enthalten Theoriegrundlagen, behaupten aber nicht, eine gesondert bewertete Theoriearbeit zu ersetzen.

## Messmethode und Grenzen

1. Identische Daten mit lokalem `random.Random(42)` erzeugen. Größen teilen dasselbe Seed-Präfix.
2. Pro Größe und Wiederholung Varianten deterministisch mischen. Jede Variante erhält eine frische temporäre Datenbank.
3. Schema/Index/Verbindung vor der Messung anlegen. Insert enthält Mapping, Katalog-/Beziehungswrites und Commit bzw. Write-Acknowledgement.
4. Vor jedem Read einen vollständigen ungemessenen Warm-up ausführen. Read bis zur vollständigen DTO-Liste mit `perf_counter_ns()` messen; keine bloßen Cursor und keine Ergebnis-Limits.
5. Ergebnisse gegen eine unabhängige Python-Referenz prüfen. Nach Mutationen vollständigen Zustand vergleichen. Prüfung und Hashing liegen außerhalb der gemessenen Zeit.
6. Nur eigene temporäre Daten entfernen. Rohzeiten, Ergebnisanzahl, SHA-256, Reihenfolge, Umgebung, Pläne, Schema-Tests und Statistiken speichern.

Filter: `region='Kanto' AND level>=50`. Projektion: `id,nickname,level,region`. Sortierung: `level DESC,id ASC`. Aggregation: Anzahl und ganzzahlige Levelsumme pro Speziestyp. Die vier Reads und Aggregation laufen vor den Updates und Delete.

MongoDB schreibt geordnete Batches zu 1.000 mit `w=1,j=true`; PostgreSQL schreibt jeden Insert als eine Transaktion per `COPY`. Die Atomicity-Garantien sind somit **nicht identisch**. MongoDB läuft als Standalone; keine Multi-Dokument-Transaktionen. Beide Datenbanken laufen als Server über Loopback. Die Zahlen messen das konkrete Anwendungsszenario, nicht eine allgemeine Überlegenheit von SQL oder NoSQL. Seed, DDL, Indexaufbau und Negativtests sind nicht Bestandteil der gemeldeten CRUD-Zeiten. Index-Pflege und Schema-Validierung während Writes sind Bestandteil.

Caches werden nicht geleert; auch Zustandstests wärmen sie. Zehn Wiederholungen machen den Median stabiler, reichen aber nicht für belastbare Tail-Latency-Aussagen. `p95` ist nearest-rank und bei zehn Samples weiterhin gleich dem Maximum. Der Referenzlauf entstand auf einem Entwicklungsrechner, ohne isolierte Lastkontrolle. CPU-/I/O-Konkurrenz, andere Maschinen und MongoDB-Versionen können Ergebnisse deutlich ändern.

## Ergebnisse und Präsentation aktualisieren

- `results/reference.json` / `.csv`: vollständige Referenzmessreihe. Die Größe 10.000 wurde mit denselben Einstellungen nachgemessen und eingefügt; `config.merged_runs` nennt beide Läufe.
- `results/latest.json` / `.csv`: letzter CLI-Lauf ohne `--output`.
- Dashboard-Läufe landen als `results/local-<run_id>.json` / `.csv` und erscheinen unter Ergebnisse als eigener Lauf neben der Referenz.
- `web/slides.html`: eigenständiger Snapshot der Referenzergebnisse; kein Zugriff auf eine laufende API nötig.

Um einen eigenen abgeschlossenen Lauf bewusst in die Folien zu übernehmen:

```bash
python scripts/embed_results.py results/local-<run_id>.json
```

Der Import akzeptiert nur erfolgreiche, vollständig geprüfte Reports. Die unveränderten Referenzdateien bleiben erhalten. Die Folien sind für die vollständige fünf Varianten × drei Größen-Matrix gestaltet; bei Teilmessungen erscheinen fehlende Werte als solche.

## Tests

```bash
python -m unittest discover -s tests -v
RUN_POSTGRES_TESTS=1 RUN_MONGO_TESTS=1 python -m unittest discover -s tests -v

# Zusätzlich laufender HTTP-Server erforderlich:
RUN_POSTGRES_TESTS=1 RUN_MONGO_TESTS=1 RUN_HTTP_TESTS=1 python -m unittest discover -s tests -v

# Zusätzlich echte k6-Suites und Streaming prüfen (k6 aus nix-shell oder K6_BIN):
RUN_POSTGRES_TESTS=1 RUN_MONGO_TESTS=1 RUN_HTTP_TESTS=1 RUN_K6_TESTS=1 python -m unittest discover -s tests -v
```

Ohne `RUN_POSTGRES_TESTS=1` bzw. `RUN_MONGO_TESTS=1` werden reale Datenbanktests ausdrücklich übersprungen; ohne `RUN_HTTP_TESTS=1` die HTTP-Tests. Kein In-Memory-Mock wird als echter Mongo-Test ausgegeben. HTTP-Tests legen eigene Datensätze an und löschen sie wieder; sie können leere Demo-Varianten initialisieren. Der Server bleibt bei Ausfall einer Datenbank startbar, zeigt den Offlinezustand und liefert Fehlermeldungen statt simuliertem Erfolg.

Optionaler Browsercheck: Playwright für Python und Chromium installieren, dann `python scripts/browser_check.py`. Der Browsercheck nutzt das `chromium`-Programm aus PATH, prüft UI-CRUD, Charts, Folien, Mobile und Offlinebetrieb und schreibt Screenshots/PDF nach `.runtime/browser/`. Diese QA-Abhängigkeiten sind nicht für den Betrieb erforderlich. Die tatsächlich ausgeführten Checks stehen in [`VALIDATION.md`](VALIDATION.md).

## Projektübersicht

```text
pokelab/
  domain.py       # Kataloge, deterministischer Seed, Eingabeprüfung
  schema.sql      # Relationales DDL
  stores.py       # PostgreSQL- und MongoDB-Adapter, JSON Schema
  benchmark.py    # Messung, Gleichheitsprüfung, Statistik, JSON/CSV
  server.py       # Lokale API, Demo-CRUD, Hintergrundjob
web/
  index.html      # Dashboard
  app.js          # CRUD, Job-Polling, Messvisualisierung
  styles.css      # Responsive UI
  slides.html     # Eigenständige 27-Folien-Präsentation
docs/             # Vollständiges Schema + beide Dokumentbeispiele
tests/            # Domänen-, Adapter- und HTTP-Integrationstests
scripts/          # Mongo-Start, Ergebnis-Embedding, optionaler Browsercheck
results/          # Echte Rohdaten und Referenzbericht
```

API: `GET /api/health`, `GET /api/catalog`, `GET /api/runs`, `GET /api/results?run=…`, `GET/POST /api/benchmark`, `GET/POST /api/captures?variant=…`, `GET/PUT/DELETE /api/captures/:id?variant=…`, `POST /api/captures/seed?variant=…`. Mutationen erwarten `Content-Type: application/json`. Die API ist für eine lokale Vorführung, nicht für öffentliches Hosting konzipiert.

## Quellen

- [MongoDB Data Modeling](https://www.mongodb.com/docs/manual/data-modeling/best-practices/)
- [MongoDB Schema Validation](https://www.mongodb.com/docs/manual/core/schema-validation/)
- [MongoDB Compound Indexes](https://www.mongodb.com/docs/manual/core/indexes/index-types/index-compound/)
- [MongoDB Write Concern](https://www.mongodb.com/docs/manual/reference/write-concern/)
- [PyMongo Bulk Writes](https://www.mongodb.com/docs/languages/python/pymongo-driver/current/crud/bulk-write/)
- [PostgreSQL COPY](https://www.postgresql.org/docs/18/sql-copy.html)
- [PostgreSQL PREPARE](https://www.postgresql.org/docs/18/sql-prepare.html)
- [psycopg Transactions](https://www.psycopg.org/psycopg3/docs/basic/transactions.html)
- [Musterprojekt aus der Aufgabenstellung](https://github.com/schletz/Dbi3Sem/tree/master/13_NoSQL/Uebungen/SalesDb/SalesDbGenerator); diese Implementierung ist eigenständig, kein Port dieses Codes.
