# How updates work

Geofabrik publishes each extract as a full file and as a sequence of daily **diffs**, each numbered and timestamped. A PBF downloaded from Geofabrik records in its header the sequence number it corresponds to. geosync reads that header to know where the local file is: there is no separate state file to keep in step.

## Deciding what to do

For each extract, the local position is compared with the latest one published by Geofabrik (its `state.txt`):

| Situation | Action |
|---|---|
| No local file, or no position in its header | full download |
| Local file unreadable | full download, if `full_download_on_corruption` |
| Same position as Geofabrik | nothing |
| Behind by more than `max_lag_days` | full download |
| Otherwise | apply the diffs |

## Applying diffs

pyosmium downloads the missing diffs and writes a new PBF, with the new position in its header. The new file replaces the old one only when complete. Applying diffs rewrites the whole file, so its duration depends on the size of the extract, not on the number of diffs.

If something goes wrong:

| Problem | Action |
|---|---|
| A diff or the file is corrupted | full download, if `full_download_on_corruption` |
| The next diff is missing on Geofabrik, 1 or 2 diffs behind | the extract fails; the next run retries, since diffs are usually published shortly after |
| The next diff is missing, 3 or more diffs behind | full download, since a diff cannot be skipped |
| Network or other errors | the extract fails; the next run retries and the file is left as it is |

## Failures

One extract that fails does not stop the others. The command reports it and exits with code `1`; the library returns it in the {class}`geosync.Result` of that extract. Every write goes to a temporary file in the same folder first, so a failure or an interruption never leaves a half-written PBF.
