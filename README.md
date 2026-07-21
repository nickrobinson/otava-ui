# Otava UI

A professional web dashboard for [Apache Otava](https://github.com/apache/otava) —
statistical change-point detection for continuous performance engineering.

Otava finds statistically significant shifts (regressions *and* improvements) in your
benchmark history using the e-divisive algorithm. This project wraps the official
`apache/otava` Docker image with a clean, zero-dependency web UI so you can actually
*see* what it finds.

![Overview](docs/overview.png)

## Features

- **Change-point overview** — every detected change across all tracked benchmarks in
  one filterable table: date, test, metric, magnitude, p-value, and the commit that
  introduced it
- **Direction-aware coloring** — metrics declare whether lower or higher is better
  (`time_ms` vs `throughput`), so a drop in throughput is correctly flagged red while a
  drop in latency shows green
- **Per-test charts** — full time series for every metric with change points annotated
  in place, before → after means, and hover tooltips showing the exact run and commit
- **Real analysis, not a reimplementation** — the backend shells out to the stock
  `otava analyze --output json` inside the official image; the UI only renders what
  Otava's statistics engine reports
- **No build step, no frameworks** — one Python file (stdlib only) and one HTML file;
  the charts are hand-rolled SVG

## Quick start

Requires Docker with Compose. Nothing else.

```bash
git clone git@github.com:nickrobinson/otava-ui.git
cd otava-ui
docker compose up -d dashboard
open http://localhost:8866
```

That's it. The repo ships with 120 days of demo benchmark data (five tests, nine
metric series, with realistic noise and injected step changes), so the dashboard is
populated on first load. The first page load takes a couple of seconds while Otava
runs the actual change-point analysis; results are cached until config or data change.

## Screenshots

Per-test detail — each metric gets a chart with change points annotated at the commit
where they happened, plus the statistical evidence below:

![Test detail](docs/test-detail.png)

Hover any chart for the exact value, run time, and commit:

![Chart tooltip](docs/chart-tooltip.png)

## Tracking your own benchmarks

Benchmark results are plain CSV files in `data/`, one file per test. Each row is one
run of that benchmark:

```csv
time,commit,time_ms,throughput
2026-03-24 03:00:00 +0000,78759b51f9eb,60.84,16425
2026-03-25 03:00:00 +0000,d5ea044a31c0,60.81,16077
```

Register the test in `config/otava.yaml`:

```yaml
tests:
  writes.insert_batch_10:          # group.name — the UI groups the sidebar by prefix
    type: csv
    file: /data/insert_batch_10.csv
    time_column: time
    attributes: [commit]
    metrics:
      insert_batch_10.time_ms:     # metric names must be globally unique
        column: time_ms            # ...so map them to the CSV column explicitly
        direction: -1              # -1 = lower is better, 1 = higher is better
      insert_batch_10.throughput:
        column: throughput
        direction: 1
    csv_options:
      delimiter: ","
      quotechar: "'"
```

Then hit **Refresh** in the UI (or reload). The server fingerprints the config and CSV
files by mtime, so new rows appended by your CI are picked up automatically — a typical
setup appends one row per benchmark run in CI and lets the dashboard do the rest.

Validate a config change at any time:

```bash
docker compose run --rm otava validate
```

### Tuning detection

Otava exposes sensitivity knobs (`--p-value`, `--magnitude`, `--window`) on the CLI.
Use the `otava` service to experiment before changing anything:

```bash
docker compose run --rm otava analyze writes.insert_batch_10 --magnitude 0.05
```

## Using the Otava CLI directly

The compose file keeps a plain CLI service alongside the dashboard:

```bash
docker compose run --rm otava list-tests
docker compose run --rm otava list-metrics reads.point_lookup
docker compose run --rm otava analyze reads.range_scan          # pretty table output
docker compose run --rm otava analyze reads.range_scan --output json
```

## API

The dashboard server exposes the data it renders:

| Endpoint | Returns |
|---|---|
| `GET /api/overview` | all tests + every detected change point (with means, stddevs, p-values, regression flag) |
| `GET /api/series?test=<name>` | full time series for one test: timestamps, commits, per-metric values and directions |

## How it works

```
┌────────────────────────── docker: apache/otava ──────────────────────────┐
│                                                                          │
│  ui/server.py  ──(subprocess)──▶  otava analyze --output json            │
│      │                                   │                               │
│      │ reads raw series                  │ e-divisive change detection   │
│      ▼                                   ▼                               │
│  data/*.csv  ◀──────────────────  config/otava.yaml                      │
│                                                                          │
└──────────────▲───────────────────────────────────────────────────────────┘
               │ :8866
        ui/static/index.html   (single-file dashboard, hand-rolled SVG charts)
```

`server.py` runs inside the official `apache/otava` image, so the analysis is always
the real thing. It reads `config/otava.yaml` to discover tests, serves raw series
straight from the CSVs, and invokes the `otava` CLI for change-point detection,
merging the one-JSON-document-per-test output into a single API response.

## Project layout

```
├── config/otava.yaml        # test + metric definitions (this is Otava's own config)
├── data/*.csv               # benchmark results, one file per test
├── ui/server.py             # API + static server (Python stdlib, runs in the otava image)
├── ui/static/index.html     # the dashboard (no build step, no dependencies)
├── scripts/generate_data.py # regenerates the demo data
└── docker-compose.yaml      # `dashboard` (web UI :8866) + `otava` (one-shot CLI)
```

## Regenerating the demo data

```bash
python3 scripts/generate_data.py
```

Edit the script to change the injected regressions/improvements — each series is
`base level + gaussian noise` with multiplicative step changes at chosen indices,
which is exactly the kind of signal e-divisive is built to find.

## Beyond CSV

Otava also speaks Graphite, PostgreSQL, and BigQuery. Because this UI delegates all
analysis to the stock CLI, pointing it at a real backend is a config change
(`config/otava.yaml` + credentials in `docker-compose.yaml`), not a code change.
See the [Otava docs](https://otava.apache.org/) for backend configuration.
