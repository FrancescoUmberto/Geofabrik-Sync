# geosync

[![CI](https://github.com/FrancescoUmberto/Geosync/actions/workflows/ci.yml/badge.svg)](https://github.com/FrancescoUmberto/Geosync/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/geosync)](https://pypi.org/project/geosync/)
[![Python](https://img.shields.io/pypi/pyversions/geosync)](https://pypi.org/project/geosync/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](https://github.com/FrancescoUmberto/Geosync/blob/master/LICENSE)

Keep [Geofabrik](https://download.geofabrik.de/) OpenStreetMap extracts (`.osm.pbf`) up to date, and optionally serve one of them through a local [Overpass API](https://wiki.openstreetmap.org/wiki/Overpass_API).

📖 **Documentation:** <https://francescoumberto.github.io/Geosync/>

It works as a command line tool and as a Python library. Each run brings every configured extract to the latest version published by Geofabrik:

- **Diffs, not downloads.** An extract that is a little behind is updated with Geofabrik's daily diffs, applied with [pyosmium](https://osmcode.org/pyosmium/). The whole file is downloaded only the first time, or when diffs cannot be used.
- **No state file.** The version of a local extract is read from the header of the PBF itself.
- **Safe writes.** Every file is written next to its final path and renamed into place only when complete, so an interrupted run never leaves a broken file.
- **Recovery.** A corrupted file, a missing diff or an extract too far behind lead to a full download.
- **Overpass.** One extract, optionally cut to a bounding box, can be served by the [`wiktorn/overpass-api`](https://github.com/wiktorn/Overpass-API) Docker image, rebuilt whenever the extract changes.
- **History.** Optionally, the diffs are kept with a base copy, so any version of the last days can be restored.
- **Areas.** `geosync extract` cuts a bounding box out of any OSM file.

## Requirements

- Python 3.12 or later.
- [Docker](https://docs.docker.com/get-docker/), only to run Overpass.
- Optional: [osmium-tool](https://osmcode.org/osmium-tool/), which makes cutting an area much faster.

## Installation

```bash
pip install geosync              # PBF updates only
pip install 'geosync[overpass]'  # also the local Overpass, through Docker
```

This installs the `geosync` command and the `geosync` package.

## Quick start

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

   ```
   europe/italy/centro: full download (local sequence: none)
   europe/monaco: full download (local sequence: none)
   ```

3. Update:

   ```bash
   geosync update --config osm.yaml
   ```

   The first run downloads each extract to `data/{zone}-latest.osm.pbf` (e.g. `data/centro-latest.osm.pbf`). Later runs apply only the new diffs, or do nothing if the files are up to date.

Results go to standard output, one line per extract; logs go to standard error. The exit code is `0` if every extract succeeded, `1` if at least one failed (the others are still updated), `2` if the arguments or the configuration are invalid.

Set `GEOSYNC_LOG_LEVEL=DEBUG` (or `WARNING`, `ERROR`) to change how much is logged. In a terminal, downloads show a progress bar.

## Configuration

`configs/config.yaml` is a template with every setting. Unknown settings are rejected, so a typo does not go unnoticed.

| Setting | Default | Meaning |
|---|---|---|
| `data_dir` | required | Folder for all the files. A relative path is relative to the configuration file. |
| `extracts` | required | Geofabrik paths of the extracts, e.g. `europe/italy` or `europe/italy/centro`. Two extracts cannot share the last segment of their path, since files are named after it. |
| `recovery.max_lag_days` | `30` | If the local file is further behind than this, it is downloaded again instead of applying many diffs. |
| `recovery.full_download_on_corruption` | `true` | Download again a file that cannot be read. If `false`, the extract fails and the file is left as it is. |
| `overpass.enabled` | `false` | Serve `overpass.extract` with Overpass. If set back to `false`, the next `update` stops it. |
| `overpass.extract` | | The extract to serve; it must be one of `extracts`. |
| `overpass.bbox` | whole extract | `[min_lon, min_lat, max_lon, max_lat]`: serve only this area. |
| `overpass.port` | `12345` | Overpass answers on `http://localhost:<port>/api/interpreter`. |
| `overpass.image` | `wiktorn/overpass-api` | Docker image. |
| `history.enabled` | `false` | Keep past versions restorable with `geosync restore`. |
| `history.keep_days` | keep all | Every `keep_days` days a new chain of base and diffs starts, and the chain before the previous one is deleted. |
| `history.mode` | `diff_snapshots` | The only mode implemented; `history_file` is planned. |

The `update` section and `overpass.use_local_diffs` are accepted but not used yet: they belong to planned features.

### Reusing a file you already have

Each extract is stored as `{zone}-latest.osm.pbf`, where `zone` is the last segment of its path. A file with another name is not used: rename it (e.g. `centro-261217.osm.pbf` to `centro-latest.osm.pbf`) and the next run will update it with diffs instead of downloading it. If such a file is found, the log says so.

## How an update is decided

For each extract, the local position (read from the PBF header) is compared with the latest one published by Geofabrik:

| Situation | Action |
|---|---|
| No local file, or no position in its header | full download |
| Local file unreadable | full download (see `full_download_on_corruption`) |
| Same position as Geofabrik | nothing |
| Behind by more than `max_lag_days` | full download |
| Otherwise | apply the diffs |

While applying diffs:

| Problem | Action |
|---|---|
| A diff or the file is corrupted | full download (see `full_download_on_corruption`) |
| The next diff is missing on Geofabrik, 1 or 2 diffs behind | fail and retry on the next run: diffs are usually published shortly after |
| The next diff is missing, 3 or more diffs behind | full download, since a diff cannot be skipped |
| Network or other errors | fail and retry on the next run; the file is left as it is |

## Overpass

With `overpass.enabled: true`, every `update` also does the following for `overpass.extract`:

1. **Conversion.** Overpass imports OSM XML compressed with bzip2, so the PBF is converted to `{zone}-latest.osm.bz2`. With a `bbox`, the file is `{zone}-latest_{bbox}.osm.bz2` and holds only the nodes in the area, the ways using them (whole, so their geometry stays complete) and the relations using either, like the `complete_ways` strategy of `osmium extract`. The conversion runs again whenever the PBF is newer than the BZ2.
2. **Database.** When the BZ2 changes, the Overpass database is built again from it in a temporary container, then the `geosync-overpass` container serves it. The database lives in the Docker volume `geosync-overpass-db`.
3. **Service.** The container restarts after a crash or a reboot. If it was stopped, `update` starts it again.

Overpass is not updated with diffs: it is rebuilt from the BZ2. During a rebuild it does not answer. Some measurements on `europe/italy/sud` (70 million objects), on a laptop with a Docker VM of 2 CPUs and 2 GB of memory:

| | Conversion | Database build |
|---|---|---|
| Whole extract | about 7 minutes, 800 MB | about 13 minutes, 5.8 GB |
| A city-sized bbox | about 4 minutes, 11 MB | about 20 seconds |

A bbox therefore makes rebuilds much cheaper; with a whole region, a weekly update is more sensible than a daily one.

`geosync serve FILE [--bbox ...] [--port ...]` runs Overpass on any OSM file instead, with no configuration, for example a version rebuilt by `geosync restore`. There is a single instance: `serve` takes it over, and `update` leaves it alone while it runs. `geosync stop` stops Overpass whoever started it; after that, `update` takes it back if it is enabled.

A query, once Overpass is running (Overpass wants the bbox as south, west, north, east):

```bash
curl http://localhost:12345/api/interpreter --data-urlencode 'data=
[out:json];
node["amenity"="cafe"](41.11707,16.85011,41.12993,16.87757);
out count;
'
```

## History

With `history.enabled: true`, every diff applied is kept in `{zone}-diffs/`, next to a base copy of the extract, `{zone}-base-{seq}.osm.pbf`. A base is a hard link to the latest PBF, so it takes no extra space until the next update. OSM diffs only go forward, so a past version is rebuilt from the newest base before it:

```bash
geosync restore --config config.yaml --extract europe/italy/sud --date 2026-11-01
geosync restore --config config.yaml --extract europe/italy/sud --sequence 4065
```

The result is `{zone}-rec-{seq}.osm.pbf`, which `geosync serve` can serve with Overpass; `--date` means the last version published by the end of that day, in UTC. `--extract` can be left out when the configuration has a single extract. Restoring uses only the files on disk.

With `keep_days: 30`, a new base starts a new chain every 30 days, and the chain before the previous one is deleted: the last 30 days, and at most 59, are always restorable. A full download also starts a new chain. See the [documentation](https://francescoumberto.github.io/Geosync/history.html) for details.

## Extracting an area

`geosync extract` cuts an area out of any OSM file, with no configuration:

```bash
geosync extract data/sud-latest.osm.pbf --bbox 16.85,41.11,16.88,41.13 --output bari.osm.pbf
```

`--bbox` is `min_lon,min_lat,max_lon,max_lat`; the extension of `--output` sets the format (`.osm.pbf`, `.osm.bz2`, `.osm`), and without it the file goes next to the source, named after the box. Ways crossing the border stay whole. The replication header is not kept, since the region's diffs do not apply to an area. If [osmium-tool](https://osmcode.org/osmium-tool/) is installed it does the selection, much faster: 3 seconds instead of about 2.5 minutes on `europe/italy/sud`. From Python: `geosync.extract(source, bbox, target=None)`.

## Scheduling

Geofabrik publishes diffs once a day, so running more often gains nothing. Run `geosync update` from a scheduler, e.g. a systemd timer or a cron job:

```cron
30 6 * * * geosync update --config /srv/osm/osm.yaml
```

## Use as a library

Everything in `geosync.__all__` is the public API; the other modules are internal and may change. The package is typed (`py.typed`).

```python
import logging
from pathlib import Path

from geosync import BBox, Config, OverpassConfig, check, update

# The library logs, but never configures logging: the application does.
logging.basicConfig(level=logging.INFO)

config = Config(
    data_dir=Path("/srv/osm"),
    extracts=("europe/italy/sud",),
    overpass=OverpassConfig(  # optional
        enabled=True,
        extract="europe/italy/sud",
        bbox=BBox(16.85011, 41.11707, 16.87757, 41.12993),
    ),
)
# or: config = Config.load_config("osm.yaml")

for result in update(config):  # check(config) tells what update would do
    if result.action is None:  # it failed
        print(f"{result.extract}: failed ({result.error})")
    else:
        print(f"{result.extract}: {result.action.value}")
```

`update` never raises for a single extract: each `Result` carries either the action done and the local position, or the error. An invalid configuration raises `ConfigError`.

## Development

The project uses [uv](https://docs.astral.sh/uv/):

```bash
make test        # uv run pytest
make check-all   # format, lint (ruff), type check (mypy --strict), test
```

Tests need no network and no Docker: downloads and Docker are replaced by fakes, and diffs are served by a local HTTP server.

See [CONTRIBUTING.md](https://github.com/FrancescoUmberto/Geosync/blob/master/CONTRIBUTING.md) to propose a change, and [CHANGELOG.md](https://github.com/FrancescoUmberto/Geosync/blob/master/CHANGELOG.md) for what changed in each version.

## License and citation

geosync is released under the [Apache License 2.0](https://github.com/FrancescoUmberto/Geosync/blob/master/LICENSE). Whoever redistributes it, modified or not, must keep the license and the [NOTICE](https://github.com/FrancescoUmberto/Geosync/blob/master/NOTICE) file, which credits the author, and state any changes made.

If you use geosync in research or in a publication, please cite it. The repository's [CITATION.cff](https://github.com/FrancescoUmberto/Geosync/blob/master/CITATION.cff) gives the reference; on GitHub, "Cite this repository" formats it as APA or BibTeX.

## OpenStreetMap data

OpenStreetMap data is © OpenStreetMap contributors, available under the [Open Database License](https://www.openstreetmap.org/copyright). This tool downloads it from Geofabrik; no data is included in this repository or in the package, and none should be committed.
