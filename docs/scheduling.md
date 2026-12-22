# Scheduling

Geofabrik publishes diffs once a day, so running more often gains nothing. geosync has no scheduler of its own: run `geosync update` from the system's, which also handles reboots and logs.

With cron:

```text
30 6 * * * geosync update --config /srv/osm/osm.yaml
```

With Overpass on a whole region, each update rebuilds the database (see {doc}`overpass`): a weekly schedule may be more sensible.

The exit code tells the scheduler whether the run succeeded: `1` if an extract failed, which the next run retries.
