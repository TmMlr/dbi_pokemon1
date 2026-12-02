# Ausgeführte Validierung

Von einer KI (Claude) geschrieben; Stand 2. Dezember 2026.

## Referenzlauf

- Run-ID: `20261202T203801Z-861ba176`, zusammengeführt aus den Läufen `20261202T203801Z-861ba176` und `20261202T211547Z-01ad8f2c`
- Linux 6.18.63, x86_64, glibc 2.42; 16 logische CPUs
- Python 3.13.18, PostgreSQL 18.7, psycopg 3.3.4, MongoDB 8.2.7, PyMongo 4.16.0
- Beide Datenbanken laufen als echte Server über Loopback; kein Mock.
- PostgreSQL: eine Transaktion je Write, `synchronous_commit=on`, `fsync=on`
- MongoDB: Standalone, `w=1`, `j=true`
- Größen 100, 1.000, 10.000 und 100.000; 10 Wiederholungen; Seed 42

**1.800 Messungen** (4 Größen × 5 Varianten × 9 Operationen × 10 Wiederholungen), 180 Statistikzeilen, Query-Pläne je Größe und Variante, acht Schema-Negativtests. Artefakte: [`results/reference.json`](results/reference.json), [`results/reference.csv`](results/reference.csv).

### Medians bei 100.000 Fängen, in Millisekunden

| Operation | PostgreSQL | Embedded | + Index | + Schema | Referenced |
| --- | ---: | ---: | ---: | ---: | ---: |
| Insert | 5.840,19 | 1.723,47 | 2.051,06 | 2.137,75 | 1.416,30 |
| Find ohne Filter | 1.466,39 | 685,87 | 636,16 | 644,95 | 10.743,06 |
| Find mit Filter | 170,32 | 156,40 | 198,06 | 131,83 | 1.432,47 |
| Find mit Projektion | 20,78 | 74,67 | 39,46 | 59,06 | 76,56 |
| Find mit Sortierung | 25,46 | 90,53 | 39,97 | 78,11 | 94,16 |
| Aggregation | 27,34 | 56,92 | 44,11 | 48,08 | 3.030,00 |
| Update mit Filter | 107,72 | 226,46 | 198,43 | 329,31 | 223,51 |
| Update ohne Filter | 589,17 | 1.071,38 | 1.095,57 | 2.131,67 | 1.168,87 |
| Delete mit Filter | 134,71 | 293,56 | 336,26 | 166,32 | 172,13 |

Lokale Beobachtungen mit warmen Caches, keine allgemeine Rangliste. Min/Max, p95 und alle Einzelwerte stehen im Report.

### Indexnachweis

Sortierter Find bei 100.000 Fängen, aus `executionStats`:

| Mongo-Variante | Treffer | Untersuchte Dokumente | Untersuchte Indexschlüssel |
| --- | ---: | ---: | ---: |
| Embedded | 12.712 | 100.000 | 0 |
| + Index | 12.712 | 12.712 | 12.712 |
| + Schema | 12.712 | 100.000 | 0 |
| Referenced | 12.712 | 100.000 | 0 |

### Schema-Negativtests

Alle acht Fälle direkt gegen MongoDB ausgeführt und mit Fehlercode `121` abgewiesen: fehlender Spitzname, Level mit falschem Typ, Level außerhalb 1–100, ungültige Region, leere Attackenliste, negative Stärke einer Attacke, nicht erlaubtes Zusatzfeld, ungültiges Update auf Level 0.

## Automatisierte Tests

```bash
just test-all
```

**34 Tests bestanden, keine übersprungen**, mit echtem PostgreSQL, MongoDB, HTTP-Server und k6 2.0.0. Abgedeckt sind unter anderem: reproduzierbarer Seed, relationaler Roundtrip mit m:n-Beziehung, Foreign-Key-Rollback, CRUD-Parität aller fünf Varianten, Schema-Rejections und Indexnutzung, HTTP-CRUD und Fehlerfälle, Benchmark-Labor mit k6 sowie die Schadensberechnung des Battles.

## Browserprüfung

```bash
python scripts/browser_check.py
```

Bestanden mit Playwright 1.59.0 und Chromium 157, ohne JavaScript-Fehler: Ergebnisse, Datenmodelle, Sammlungs-CRUD, Kurzbenchmark über die Oberfläche, mobile Darstellung und Folien. Die Battle-Seite und das Wachstumsdiagramm wurden zusätzlich per Screenshot geprüft.

## Nicht beansprucht

Kein Cloudlauf, keine Cold-Cache-Messung und kein produktives Deployment. Das k6-Labor misst HTTP-Anfragen über den Server und ist kein Ersatz für den Pflichtbenchmark.
