# Overpass

With `overpass.enabled: true`, every `update` also keeps a local [Overpass API](https://wiki.openstreetmap.org/wiki/Overpass_API) in step with `overpass.extract`. It needs Docker and the `overpass` extra (`pip install 'geosync[overpass]'`), and uses the [`wiktorn/overpass-api`](https://github.com/wiktorn/Overpass-API) image.

## What happens

1. **Conversion.** Overpass imports OSM XML compressed with bzip2, so the PBF is converted to `{zone}-latest.osm.bz2`. The conversion runs again whenever the PBF is newer than the BZ2.
2. **Database.** When the BZ2 changes, the database is built again from it in a temporary container, `geosync-overpass-init`. Then the `geosync-overpass` container serves it on `overpass.port`. The database lives in the Docker volume `geosync-overpass-db`.
3. **Service.** The container restarts after a crash or a reboot. If it is found stopped while Overpass is enabled, `update` starts it again.

Which BZ2 the database was built from is recorded as a label on the container. A missing container, a failed build or a newer BZ2 therefore all lead to a rebuild, with no state file.

If a build fails, the extract fails with the last lines of the container's log, and the next run tries again.

## Bounding box

With `overpass.bbox`, only an area is served. The BZ2 is then named after the box, e.g. `sud-latest_16.8501_41.1171_16.8776_41.1299.osm.bz2`, so changing the box means a new file, converted again.

The area holds the nodes inside the box, the ways that use them and the relations that use either, like the `complete_ways` strategy of `osmium extract`:

- ways crossing the border are kept whole, with their nodes outside the box, so their geometry stays complete;
- relations are kept without the members that are outside the box.

Selecting the area takes a second read of the PBF, but the BZ2 and the database are much smaller. If [osmium-tool](https://osmcode.org/osmium-tool/) is installed, it does the selection in seconds instead of minutes (see {doc}`extract`).

## Costs

Overpass is not updated with diffs: it is rebuilt from the BZ2, and during a rebuild it does not answer. Some measurements on `europe/italy/sud` (70 million objects), on a laptop with a Docker VM of 2 CPUs and 2 GB of memory:

| | Conversion | Database build |
|---|---|---|
| Whole extract | about 7 minutes, 800 MB | about 13 minutes, 5.8 GB |
| A city-sized box | about 4 minutes, 11 MB; about 3 seconds with osmium-tool | about 20 seconds |

With a whole region, a weekly update is more sensible than a daily one. The database is built with a low `OVERPASS_FLUSH_SIZE`, so that a whole region fits in 2 GB of memory; with the image's default, the same build ran out of memory.

## Querying

Overpass wants the bounding box as south, west, north, east, unlike `overpass.bbox`:

```bash
curl http://localhost:12345/api/interpreter --data-urlencode 'data=
[out:json];
node["amenity"="cafe"](41.11707,16.85011,41.12993,16.87757);
out count;
'
```

## Serving any file

`geosync serve` runs Overpass on any OSM file, with no configuration: typically a past version rebuilt by `geosync restore` (see {doc}`history`), or an area cut by `geosync extract`.

```bash
geosync serve data/sud-rec-4065.osm.pbf
geosync serve data/sud-rec-4065.osm.pbf --bbox 16.85,41.11,16.88,41.13 --port 12345
```

The file is converted to a BZ2 next to it, `{name}[_{bbox}].osm.bz2`, unless that is already newer, and the database is built from it, in the same `geosync-overpass` container. From Python: `geosync.serve(source, bbox=None, port=12345)`.

There is a single Overpass instance, so `serve` and `update` share it, with these rules:

- `serve` always takes over, and marks the instance as its own.
- While an instance started by `serve` runs, `update` leaves it alone, whether Overpass is enabled or not.
- Once it is stopped, with `geosync stop`, the next `update` takes Overpass back, if it is enabled, and builds it again on the extract.

## Stopping it

Set `overpass.enabled: false` and run `update`: Overpass is stopped and stays stopped, even after a reboot. An instance started by `geosync serve` is left running.

`geosync stop`, or `geosync.stop_overpass()`, stops Overpass whoever started it, and needs no configuration.

In both cases container and database are kept, so serving the same BZ2 again only starts it, in a few seconds.
