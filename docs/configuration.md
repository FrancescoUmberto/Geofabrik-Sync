# Configuration

The configuration is a YAML file, or a {class}`geosync.Config` built in Python (see {doc}`library`). The repository has a template with every setting, `configs/config.yaml`.

Unknown settings are rejected, so a typo does not go unnoticed. An invalid file stops the command with exit code `2` and a message that names the file and the setting.

```yaml
data_dir: ../data/italy
extracts:
  - europe/italy/centro
  - europe/italy/sud

recovery:
  full_download_on_corruption: true
  max_lag_days: 30

overpass:
  enabled: true
  extract: europe/italy/sud
  bbox: [16.85011, 41.11707, 16.87757, 41.12993]
  port: 12345
  image: wiktorn/overpass-api

history:
  enabled: true
  keep_days: 30
```

## Settings

`data_dir`
: Required. Folder for all the files. A relative path is relative to the configuration file, not to the current folder. It is created if missing; it cannot be a file.

`extracts`
: Required. Geofabrik paths of the extracts, at any depth: `europe/italy`, `europe/italy/centro`. Leading and trailing slashes are ignored. Two extracts cannot share the last segment of their path, since files are named after it.

`recovery.max_lag_days`
: Default `30`. If the local file is further behind than this, it is downloaded again instead of applying many diffs.

`recovery.full_download_on_corruption`
: Default `true`. Download again a file that cannot be read. If `false`, the extract fails and the file is left as it is, for you to inspect.

`overpass.enabled`
: Default `false`. Serve `overpass.extract` with Overpass. If set back to `false`, the next `update` stops it, keeping its database. See {doc}`overpass`.

`overpass.extract`
: Required if Overpass is enabled. The extract to serve; it must be one of `extracts`.

`overpass.bbox`
: Optional. `[min_lon, min_lat, max_lon, max_lat]` in degrees (west, south, east, north): serve only this area.

`overpass.port`
: Default `12345`. Overpass answers on `http://localhost:<port>/api/interpreter`.

`overpass.image`
: Default `wiktorn/overpass-api`. Docker image.

`history.enabled`
: Default `false`. Keep past versions restorable with `geosync restore`. See {doc}`history`.

`history.keep_days`
: Optional. Every `keep_days` days a new chain of base and diffs starts, and the chain before the previous one is deleted: the last `keep_days` days stay restorable. Without it, nothing is deleted.

`history.mode`
: Default `diff_snapshots`, the only mode implemented. `history_file`, a full-history file, is planned.

The `update` section and `overpass.use_local_diffs` are accepted but not used yet: they belong to planned features.

## File names

Each extract is stored in `data_dir` as `{zone}-latest.osm.pbf`, where `zone` is the last segment of its path:

| Extract | File |
|---|---|
| `europe/italy` | `italy-latest.osm.pbf` |
| `europe/italy/centro` | `centro-latest.osm.pbf` |

A file with another name is not used. To reuse a file you already have, rename it, e.g. `centro-261217.osm.pbf` to `centro-latest.osm.pbf`: the next run updates it with diffs instead of downloading it. When the expected file is missing but another `{zone}-*.osm.pbf` is there, the log points it out.
