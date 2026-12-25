# Extracting an area

`geosync extract` cuts an area out of an OSM file. It needs no configuration: any file will do, such as an extract kept up to date by geosync, a version rebuilt by `geosync restore`, or a file downloaded elsewhere.

```bash
geosync extract data/sud-latest.osm.pbf --bbox 16.85,41.11,16.88,41.13
geosync extract data/sud-latest.osm.pbf --bbox 16.85,41.11,16.88,41.13 --output bari.osm.pbf
```

- `--bbox` is `min_lon,min_lat,max_lon,max_lat` in degrees (west, south, east, north).
- `--output` is optional, and its extension sets the format: `.osm.pbf`, `.osm.bz2` or `.osm`. By default the file goes next to the source, named after the box: `sud-latest_16.85_41.11_16.88_41.13.osm.pbf`. An existing file is replaced.

From Python:

```python
from geosync import extract

path = extract("data/sud-latest.osm.pbf", [16.85, 41.11, 16.88, 41.13])
```

## What is kept

Ways crossing the border stay whole, with all their nodes, even those outside the box. Relations are kept if they have a selected member, but members outside the box are not added. This is the `complete_ways` strategy of osmium.

The replication header is not kept: the diffs published for the whole region do not apply to an area, so the result cannot be updated with them.

## osmium-tool

If [osmium-tool](https://osmcode.org/osmium-tool/) is installed (the `osmium` command: `brew install osmium-tool`, `apt install osmium-tool`), it does the selection; otherwise geosync does it in Python. On `europe/italy/sud` (427 MB) with a box around central Bari, osmium-tool took 3 seconds and the Python selection about 2.5 minutes. osmium-tool uses more memory, about 1.9 GB on that file, against 120 MB.

The two give the same nodes and ways. osmium-tool also keeps the relations that contain selected relations, so it may keep a few more relations.

The same applies to the BZ2 that Overpass imports, when `overpass.bbox` is set.
