
### Features
---
This project is built on pyosmium. The project value is everything around: scheduling, recovery, history, and Overpass.  

For the update, Geofabrik offers the **diffs** mechanism that allows to just update the file without needing to re-download the entire file. The version of the local file is read from the header of the PBF itself. Each extract is stored in `data_dir` as `{zone}-latest.osm.pbf` (e.g. `centro-latest.osm.pbf` for `europe/italy/centro`): to reuse a file you already have, rename it accordingly.

Diffs can be applied to the already downloaded file using osmium. If the file is corrupted, the entire PBF will be automatically downloaded:
- An interrupted write (prevent it by writing to a temp file and renaming it into place);
- A break in the diff sequence, or falling so far behind that a full download is cheaper;
- Geofabrik changing an extract's boundary, after which you have to re-download.

It also offers the **history** that can be:
1. **Diff snapshots** to reconstruct any data.
2. **History files**: store all the object versions inside a single file and it is possible to extract the state given a specific date. (Preferred solution)

### Components
---
The entire service can be exploited using the CLI or as a library in Python.

1. **Ingestion**: checks for updates using a given frequency (once a day, week, and so on).
2. **Scheduling.** Geofabrik publishes diffs daily, so checking more often than once a day gains nothing. A systemd timer that runs a one-shot `geofabrik-sync update` is more robust than a scheduler loop inside your process.
3. **Update**: updates the existing file(s) using the downloaded diff(s). The tool downloads diffs into a local replication folder (`state.txt` plus the `000/000/xxx.osc.gz` layout) and points both pyosmium and `OVERPASS_DIFF_URL` at it. You get one download, one source of truth, and the container needs no special handling.
4. **Overpass**: start the `wiktorn/overpass-api` container with the specified extracted file. Furthermore, the image and its execution can automatically update the file by passing the DIFF_URL as a parameter of the container.  
   Perhaps, Overpass does not use PBF files so it will be necessary to run a conversion routine before starting the container, using the specific parameter (`OVERPASS_PLANET_PREPROCESS`).

### License
---
The project can be release with any license (MIT, GPL) if any Geofabrik data is not included inside the repository.
