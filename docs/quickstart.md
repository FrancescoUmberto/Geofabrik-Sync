# Quick start

## Requirements

- Python 3.12 or later.
- [Docker](https://docs.docker.com/get-docker/), only to run Overpass.
- Optional: [osmium-tool](https://osmcode.org/osmium-tool/), which makes cutting an area much faster (see {doc}`extract`).

## Installation

```bash
pip install geosync              # PBF updates only
pip install 'geosync[overpass]'  # also the local Overpass, through Docker
```

This installs the `geosync` command and the `geosync` package.

## First run

1. Write a configuration file, e.g. `osm.yaml`:

   ```yaml
   data_dir: data              # relative to this file
   extracts:
     - europe/italy/centro     # Geofabrik paths, as in their download URLs
     - europe/monaco
   ```

2. See what an update would do, without changing anything:

   ```bash
   geosync check --config osm.yaml
   ```

   ```text
   europe/italy/centro: full download (local sequence: none)
   europe/monaco: full download (local sequence: none)
   ```

3. Update:

   ```bash
   geosync update --config osm.yaml
   ```

   The first run downloads each extract to `data/{zone}-latest.osm.pbf`, e.g. `data/centro-latest.osm.pbf`. Later runs apply only the new diffs, or do nothing if the files are up to date.

## Commands

```text
geosync check  --config FILE   # tell what update would do; change nothing
geosync update --config FILE   # bring every extract, and Overpass, up to date
```

Results go to standard output, one line per extract, with the local sequence after the command:

```text
europe/italy/centro: apply diffs (local sequence: 4065)
europe/italy/sud: failed (404 Client Error: Not Found for url: ...)
```

Logs go to standard error, so `geosync check --config osm.yaml > report.txt` saves only the results. In a terminal, downloads and conversions show their progress.

| Exit code | Meaning |
|---|---|
| `0` | every extract succeeded |
| `1` | at least one extract failed; the others were still updated |
| `2` | the arguments or the configuration are invalid |

## Logging

The `GEOSYNC_LOG_LEVEL` environment variable sets how much is logged: `DEBUG`, `INFO` (the default), `WARNING`, `ERROR` or `CRITICAL`.

```bash
GEOSYNC_LOG_LEVEL=DEBUG geosync check --config osm.yaml
```
