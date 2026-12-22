# Use as a library

Everything in `geosync.__all__` is the public API, described in {doc}`api`. The other modules are internal and may change. The package is typed: it ships a `py.typed` marker, so type checkers see its annotations.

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

## Results and errors

{func}`geosync.update` and {func}`geosync.check` return one {class}`geosync.Result` per extract, in the order of `extracts`. They never raise for a single extract: a `Result` carries either the {class}`geosync.Action` and the local position, or the error. An invalid configuration raises {class}`geosync.ConfigError`, when the `Config` is created.

`update` blocks until every extract is done, including any Overpass rebuild.

## Logging

The loggers are named after the modules, under `geosync`. Their level comes from the `GEOSYNC_LOG_LEVEL` environment variable, `INFO` by default; the format and the destination are up to the application. In a terminal, downloads and conversions also draw a progress bar on standard error; elsewhere they draw nothing.
