# geosync

Keep [Geofabrik](https://download.geofabrik.de/) OpenStreetMap extracts (`.osm.pbf`) up to date, and optionally serve one of them through a local [Overpass API](https://wiki.openstreetmap.org/wiki/Overpass_API).

geosync works as a command line tool and as a Python library. Each run brings every configured extract to the latest version published by Geofabrik:

- **Diffs, not downloads.** An extract that is a little behind is updated with Geofabrik's daily diffs, applied with [pyosmium](https://osmcode.org/pyosmium/). The whole file is downloaded only the first time, or when diffs cannot be used.
- **No state file.** The version of a local extract is read from the header of the PBF itself.
- **Safe writes.** Every file is written next to its final path and renamed into place only when complete, so an interrupted run never leaves a broken file.
- **Recovery.** A corrupted file, a missing diff or an extract too far behind lead to a full download.
- **Overpass.** One extract, optionally cut to a bounding box, can be served by the [`wiktorn/overpass-api`](https://github.com/wiktorn/Overpass-API) Docker image, rebuilt whenever the extract changes.
- **History.** Optionally, the diffs are kept with a base copy, so any version of the last days can be restored.
- **Areas.** `geosync extract` cuts a bounding box out of any OSM file.

```{toctree}
:maxdepth: 2
:caption: User guide

quickstart
configuration
updates
overpass
history
extract
scheduling
```

```{toctree}
:maxdepth: 2
:caption: Reference

library
api
```

```{toctree}
:maxdepth: 1
:caption: Project

development
```

## License and citation

geosync is released under the [Apache License 2.0](https://github.com/FrancescoUmberto/Geosync/blob/master/LICENSE). Whoever redistributes it, modified or not, must keep the license and the [NOTICE](https://github.com/FrancescoUmberto/Geosync/blob/master/NOTICE) file, which credits the author, and state any changes made. If you use geosync in research or in a publication, please cite it: see [CITATION.cff](https://github.com/FrancescoUmberto/Geosync/blob/master/CITATION.cff).

OpenStreetMap data is © OpenStreetMap contributors, available under the [Open Database License](https://www.openstreetmap.org/copyright). geosync downloads it from Geofabrik; no data is included in the package.
