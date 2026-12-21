# Sensor overlays for Blue Iris

Use a gate controller, weather station or UPS to update camera overlays. The
sensor engine reads JSON and writes one UTF-8 text file per macro. Each camera
can display a different combination of readings.

## Try it locally

Run these commands from the application directory. The first uses disposable
sample data and prints a preview. The second runs one update using the
[example settings](../examples/sensors/settings.sample.json) and
[example readings](../examples/sensors/readings.sample.json).

```powershell
python app.py --sensors --demo
python app.py --sensors --config examples/sensors/settings.sample.json
```

Look in `examples/sensors/macros/` for `entrance.txt` and `power.txt`.
If both contain `STALE`, the sample readings are over five minutes old.
Edit a sample reading, save the file and run the second command again.

For ongoing use, copy the two JSON files to a dedicated folder outside the
repository. Point your sensor collector at the readings file. The following
example refreshes immediately and waits 30 seconds after each cycle.

```powershell
python app.py --sensors --config "C:\CameraData\sensors\settings.sample.json" --interval 30
```

Use an interval of 1–86,400 whole seconds. Stop with Ctrl+C. The command
reads settings once at startup, so restart it after changing the configuration.

**Migrating an existing setup.** Both previous sensor configuration formats
work unchanged. Keep your configuration and its relative input paths together.
Stop the old poller, then run `python app.py --sensors --config FILE` with the
existing file. Add `--interval 30` for continuous updates. If you keep the same
folder and output names, Blue Iris can continue using its existing macro paths.

## Connect a text macro

1. Run one update. Open the generated text file and check its contents.
2. In Blue Iris, open **Settings → Macros**, select an unused numbered macro
   such as `%1` and link it to the full file path. For the example above, use
   `C:\CameraData\sensors\macros\entrance.txt`.
3. In the camera's video settings, edit the text overlay and insert `%1`.
   Give the account running Blue Iris read access to the file.
4. Update a reading and confirm the new text appears in live view. Assign
   another macro to `power.txt` if a different camera needs battery data.

## One source

Place `source` and its options alongside `outputs`. Each placeholder starts
at the root of the readings object. A local `readings.json` containing
`{"gate":{"state":"Closed"},"weather":{"temp_c":18.5}}` works with these settings.

```json
{
  "source": "readings.json",
  "max_age_seconds": 300,
  "outputs": {
    "entrance.txt": "Gate {gate.state} | Outside {weather.temp_c} C",
    "garden.txt": "Outside {weather.temp_c} C"
  }
}
```

The entrance overlay displays `Gate Closed | Outside 18.5 C`. If the gate
field disappears, only `entrance.txt` changes to `NO DATA`.

## Multiple sources

Use `sources` with a unique, case-sensitive alias for each input. Prefix
each placeholder with its alias. Each input has its own freshness limit.
Keep source options inside each entry.

```json
{
  "sources": {
    "entry": {"source": "gate.json", "max_age_seconds": 30},
    "power": {"source": "ups.json", "max_age_seconds": 120}
  },
  "outputs": {
    "gate.txt": "Gate {entry.state}",
    "battery.txt": "UPS {power.charge}%",
    "overview.txt": "Gate {entry.state} | UPS {power.charge}%"
  }
}
```

Save `{"state":"Closed"}` in `gate.json` and `{"charge":98}` in `ups.json`.
With a five-second interval, stop updating the gate reading for over 30
seconds. The gate and overview files show `STALE`. The battery file still
shows `UPS 98%` until its own reading expires.

### Use a remote reading

To fetch the UPS value over HTTPS, replace the entire `power` entry's
value in the previous example with this object. Substitute your own trusted
endpoint and make the named environment variable available to the poller.

```json
{
  "source": "https://example.test/ups",
  "timestamp_field": "meta.observed",
  "max_age_seconds": 120,
  "bearer_env": "UPS_TOKEN"
}
```

The response must include `charge` and a fresh observation time under
`meta.observed`. The timestamp path is relative to that response, so omit
the alias. Omit `bearer_env` when the endpoint needs no authorization.

## Options and limits

| Option | Behavior |
| --- | --- |
| `source` | File path relative to the settings file, absolute path, or HTTP(S) URL. Embedded credentials and HTTP redirects are rejected. |
| `timestamp_field` | Required for HTTP(S). Local files default to modification time. Supply Unix seconds as a number or an ISO 8601 timestamp with `Z` or a UTC offset. |
| `max_age_seconds` | Integer from 1 to 31,536,000. Defaults to 300. Readings more than 30 seconds in the future also count as stale. |
| `bearer_env` | Name of the environment variable holding the bearer token. HTTPS only. Keep tokens out of files and URLs. |
| `outputs` | One or more filename-to-template pairs. Files are created in `macros/` next to the configuration. Existing matching files are replaced atomically, one file at a time. |

- Use UTF-8 JSON objects up to 1 MiB per file or response. The poller reads
  each referenced source once per cycle, up to four in parallel. It waits
  for all reads before publishing. HTTP uses an eight-second socket timeout.
- Use ASCII letters, digits, hyphens and underscores for aliases, field
  names and output basenames. Aliases allow 1–64 characters. Output basenames
  allow 1–80 characters followed by `.txt`. Use distinct names even on
  case-sensitive systems. Keep inputs separate from outputs.
- A template can contain up to 1,024 characters. Dots traverse JSON objects.
  Use finite numbers, booleans or nonblank printable strings up to 256
  characters. Arrays and formatting expressions are unsupported. Each
  rendered macro can contain up to 4 KiB of UTF-8 text.

## Interpret the result

Each cycle prints JSON with `ok` and a status for each output. Named sources
also have individual statuses. Use neutral aliases and filenames since they
appear in the status report.

| Output status | What appears in the file |
| --- | --- |
| `ok` | Rendered text |
| `unavailable` | `NO DATA` when a required source cannot be read or its timestamp is invalid |
| `stale` | `STALE` when all required sources are available but one has expired |
| `missing` | `NO DATA` when a placeholder or the rendered text fails validation |
| `write_error` | The previous file may still be visible. Check write permissions and file locks. |

A single update exits with 0 for success, 1 for degraded outputs or 2 for
invalid settings or setup errors. A stopped poller cannot mark readings stale.
Monitor the poller separately if freshness matters.
