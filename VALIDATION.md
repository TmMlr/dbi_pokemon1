# Ausgeführte Validierung

Die folgende Referenzmessreihe und der ursprüngliche 24-Folien-Browsercheck stammen vom 1. Dezember. Die Erweiterung nach zoo-db vom 2. Dezember ist im abschließenden Abschnitt separat dokumentiert; die Präsentation enthält jetzt 27 Folien.

## Referenzlauf

- Run-ID: `20261201T142627Z-556fdee2`
- Start: `2026-12-01T14:26:27 UTC`
- Betriebssystem: Linux 7.0.12, x86_64, glibc 2.42; 12 logische CPUs
- Python 3.13.13, SQLite 3.51.2, MongoDB Community 8.2.7, PyMongo 4.16.0
- MongoDB lief als echter lokaler Standalone-Prozess über Loopback; kein Mock.
- SQLite: WAL, `synchronous=FULL`, Foreign Keys aktiv
- MongoDB: `w=1`, `j=true`

```bash
python -m pokelab.benchmark --sizes 100 1000 100000 --repeats 3
```

**Ergebnis: 405 von 405 Messungen abgeschlossen und inhaltlich verifiziert.** Je Größe 135 Messungen; fünf Varianten, drei Wiederholungen und neun Operationen. Die JSON-Datei enthält 135 Statistikzeilen, 15 Query-Pläne, acht Schema-Negativtests und alle Rohmessungen.

Originalartefakte: [`results/reference.json`](results/reference.json), [`results/reference.csv`](results/reference.csv). Beide sind unabhängig von späteren Dashboard-Läufen. Die identischen Referenzstatistiken sind in [`web/slides.html`](web/slides.html) eingebettet.

### Medians bei 100.000 Fängen, in Millisekunden

| Operation | SQLite | Embedded | + Index | + Schema | Referenced |
| --- | ---: | ---: | ---: | ---: | ---: |
| Insert | 1.141,13 | 1.376,33 | 1.548,67 | 1.770,90 | 1.315,36 |
| Find ohne Filter | 1.842,60 | 598,82 | 613,36 | 584,02 | 8.601,04 |
| Find mit Filter | 171,66 | 99,65 | 87,80 | 99,64 | 1.129,97 |
| Find mit Projektion | 26,20 | 46,92 | 33,83 | 46,94 | 45,49 |
| Find mit Sortierung | 28,72 | 56,38 | 32,56 | 59,09 | 56,60 |
| Aggregation | 54,17 | 35,40 | 36,59 | 37,58 | 1.742,42 |
| Update mit Filter | 33,24 | 106,82 | 98,02 | 189,09 | 103,45 |
| Update ohne Filter | 57,94 | 506,09 | 517,48 | 1.182,05 | 537,79 |
| Delete mit Filter | 124,38 | 146,69 | 167,96 | 93,94 | 82,43 |

Dies sind lokale Beobachtungen, keine universelle Rangliste. Die drei Einzelwerte, Min/Max und nearest-rank-p95 sind im Report erhalten. Der Lauf wurde während der Entwicklung, ohne dedizierte Lastisolierung durchgeführt. Siehe die Methodik und Grenzen in README und Folien.

### Indexnachweis

Für den sortierten Find bei 100.000 Fängen:

| Mongo-Variante | Treffer | Untersuchte Dokumente | Untersuchte Indexschlüssel |
| --- | ---: | ---: | ---: |
| Embedded | 12.712 | 100.000 | 0 |
| + Index | 12.712 | 12.712 | 12.712 |
| + Schema | 12.712 | 100.000 | 0 |
| Referenced | 12.712 | 100.000 | 0 |

Der zusätzliche Index wird als `IXSCAN` mit `region_level_id` im tatsächlichen Ausführungsplan bestätigt. Die Projektion benötigt `nickname`, das nicht im Index liegt: Dokumentzugriffe bleiben erforderlich.

### Schema-Negativtests

Alle acht Fälle direkt gegen die Datenbank ausgeführt und mit MongoDB-Fehlercode `121` zurückgewiesen:

1. Fehlender Spitzname
2. Level mit falschem Typ
3. Level außerhalb 1–100
4. Ungültige Region
5. Leere Attackenliste
6. Negative Stärke einer verschachtelten Attacke
7. Nicht erlaubtes Zusatzfeld
8. Ungültiges Update auf Level 0

## Automatisierte Tests

```bash
RUN_MONGO_TESTS=1 RUN_HTTP_TESTS=1 python -m unittest discover -s tests -v
```

**11 Tests bestanden, keine übersprungenen Tests in diesem Lauf.** HTTP-Server und MongoDB waren aktiv.

- Reproduzierbarer Seed und 100.000 eindeutige IDs
- Fachliche Eingabegrenzen und Benchmark-Konfiguration
- Vollständiger relationaler Roundtrip inklusive m:n-Beziehungen
- Filter, Projektion, stabile Sortierung, Aggregation und begrenzte Demo-Reads
- Foreign-Key-Verletzung mit vollständigem Transaktions-Rollback
- Cascade-Delete ohne übrig gebliebene Beziehungssätze
- Wiederholte Benchmark-Ausführung mit verifizierten Ergebnissen
- CRUD-Parität über alle fünf Adaptervarianten
- Echte serverseitige JSON-Schema-Rejections und Indexnutzung
- HTTP Create/Read/Update/Delete für alle fünf Varianten
- HTTP-Fehlerbehandlung, ungültige Requests, Host-/Origin-Grenzen, Pfadbegrenzung und Health/Report-Endpunkte

## Browserprüfung

Ausgeführt mit Python Playwright 1.59.0 und lokalem Chromium 149.0.7827.102:

```bash
python scripts/browser_check.py
```

**Alle Acceptance-Checks bestanden; keine JavaScript-Laufzeitfehler.**

- Dashboard lädt den vollständigen Bericht und zeigt fünf Balken sowie neun Tabellenzeilen.
- Operation und Skalierung lassen sich umschalten.
- Ein Kurzbenchmark mit allen fünf Varianten wurde über den UI-Button gestartet: 45 geprüfte Messungen, Fortschritt, Abschlusszustand und Ergebnisanzeige funktionieren. Danach wurden die zuvor vorhandenen `latest`-Dateien wiederhergestellt.
- MongoDB-Datensatz über den Dialog angelegt, als JSON gelesen, geändert und gelöscht.
- Referenced-Sammlung geladen.
- Responsive Sammlung bei 390 × 844 Pixeln ohne horizontalen Seitenüberlauf.
- 24 Folien, Vor-/Zurück-Navigation, Übersicht und Sprechernotizen geprüft.
- Alle Folien bei 1440 × 900 Pixeln ohne horizontalen Seitenüberlauf.
- Interaktive Messdiagramme und direkter `file://`-Offlinebetrieb geprüft.
- Druckausgabe erzeugt 24 PDF-Seiten; keine Inhalte unterhalb des druckbaren Folienbereichs.
- Screenshots von Dashboard, Sammlung, Mobile und Folien visuell geprüft.

Temporäre QA-Artefakte liegen lokal unter `.runtime/browser/` und sind bewusst nicht Teil der Quelldateien. Sie lassen sich mit dem Check erneut erzeugen. Das vorinstallierte Browser-Connector-Tool fand seine Chrome-Distribution nicht; die Prüfung wurde stattdessen erfolgreich mit dem vorhandenen Chromium über Playwright ausgeführt.

## Nicht beansprucht

Der ursprüngliche Referenzlauf enthält keinen Cloudlauf, kein k6, keine Cold-Cache-Messung, keine Lastsimulation mit konkurrierenden Nutzern und kein produktives Deployment. Das neue Labor ergänzt k6 separat. Docker Compose ist als Startweg enthalten; hier wurde der Nix-Startweg tatsächlich benutzt, da der Docker-Socket in der Arbeitsumgebung nicht zugänglich war. Der Referenzlauf ist eine technische Funktions- und Laufzeitprüfung; organisatorische Abgabebedingungen und die abschließende Benotung kann er nicht nachweisen.

## Erweiterung nach zoo-db · 2. Dezember 2026

Untersuchter Quellstand: `hannahfluch/zoo-db@27048804fe46984198e8448a6659e1eaff675d60`. Implementiert wurde das lokale Benchmark-Labor für die bestehenden PokéLab-Datenmodelle; Details in [`docs/benchmark-workbench.md`](docs/benchmark-workbench.md).

```bash
RUN_MONGO_TESTS=1 RUN_HTTP_TESTS=1 RUN_K6_TESTS=1 python -m unittest discover -s tests -v
```

**30 Tests bestanden, keine übersprungenen Tests**, letzter kompletter Lauf: 24,288 Sekunden. Echte SQLite-, MongoDB- und HTTP-Integration; k6 **2.0.0**, installiert über Nix. Der Backend-Test nutzt einen eigenen temporären HTTP-Server und eigene Fixture-Datenbanken.

- Echte k6-Suite: drei Datenmodelle, je 100 Ausgangsfänge, zwei Iterationen, ein VU, zehn Operationen, ohne und mit Index: **120 gemessene Requests**.
- Echte k6-Suite: drei Datenmodelle, zwei Iterationen, zwei VUs, neun Query-Operationen: **54 gemessene Requests**.
- Nach jeder Serie stimmten vollständige Fixture-Digests mit dem Ausgangszustand überein. Gemischte ursprüngliche Indexe (SQLite an, Embedded aus, Referenced an) wurden korrekt restauriert.
- Native Projektionen, Related-Find und Aggregation lieferten in den Adaptertests äquivalente Werte. Native Voll-Reads konsumierten alle 100 Einträge bei maximal 25 Vorschauzeilen.
- Fehler im Warm-up wurden gezielt injiziert: Indexwiederherstellung funktionierte auch dann.
- Gleichzeitige Labor-/Pflichtlaufstarts und CRUD-Mutationen wurden mit HTTP 409 abgewiesen; unautorisierte k6-Samples mit 403.
- SQL-/Mongo-Editoren: gültige Queries, eigene Writes, Verwerfen/Speichern, ungültige Syntax und verbotene externe/ausführbare Operationen geprüft.
- Statistik: bekannte Werte für Mittel, interpolierte Quantile, SD und t-Intervall; leere/einzelne Samples, Nullwerte und ungültige Timings geprüft. Bei parallelen VUs keine Konfidenzintervalle.
- Jobhistorie über neue Serviceinstanzen hinweg erhalten.
- Separater Transporttest mit echtem k6 und einem synthetischen HTTP-/Influx-Empfänger: getaggte Messpunkte trafen **vor Laufende** ein. Dieser Test prüft den Metriktransport, nicht Datenbankleistung.

Die beiden echten k6-Berichte inklusive aller **174 Rohsamples**, Phasen, Indexzustände und vollständiger k6-Summaries liegen unter [`results/workbench-checks.json`](results/workbench-checks.json). Es sind Funktions-/Integrationsläufe mit kleinen Stichproben, keine belastbare neue Leistungsrangliste. Die alte 405-Messungen-Referenz und ihre Folienstatistiken bleiben unverändert.

### Browser und Präsentation

```bash
python scripts/browser_workbench.py
python scripts/browser_check.py
```

Beide Checks bestanden. Geprüft: gemeinsamer Fixture-Insert, alle drei Query-Editoren, Preset-Laden, Tastaturshortcut, gespeicherte Entwürfe, echter k6-Start aus dem Formular, beide Indexphasen, Wechsel zwischen Zeitmaßen und p99/Mittelwert, JSON-Download und mobile Darstellung. Ein entdeckter mobiler Navigationsüberlauf wurde behoben. Die Browserprüfung wartet auf die konkrete neue Job-ID, damit ein alter Abschlusszustand nicht als neuer Erfolg zählt.

Der bisherige Sammlungs-/Pflichtlauf-Workflow besteht weiterhin seine Browserprüfung. Die Präsentation hat jetzt **27 Folien**, öffnet offline, navigiert mit Tastatur/Übersicht/Notizen und erzeugt **27 PDF-Seiten ohne abgeschnittene Inhalte**. Keine JavaScript-Laufzeitfehler in den beiden Acceptance-Läufen.

### Monitoring-Prüfgrenze

`docker compose --profile monitoring config --quiet` bestand; Dashboard-JSON ist gültig. Der reale k6/Influx-Streamingpfad wurde mit dem HTTP-Empfänger getestet. Die vollständigen Grafana-/InfluxDB-Container wurden in dieser Umgebung **nicht gestartet**, da der Docker-Daemon nicht zugänglich war. Die optionale Monitoring-Konfiguration ist deshalb kein behaupteter End-to-end-Grafana-Nachweis.
