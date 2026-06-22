# BlueIris Overlay Macros

Utility for Blue Iris overlays.

The application periodically receives weather data and writes formatted text to weather.txt.
This file can then be used in Blue Iris as an overlay text source.

Blue Iris: https://blueirissoftware.com/

## How it works

1. Configure `settings.json`.
2. The application reads remote configuration from your intermediary server.
3. The intermediary server provides weather API configuration.
4. The application updates weather text every configured interval.
5. The result is written to the exact `weather.txt` path specified in `settings.json`.


## Build

```bash
python -m PyInstaller --clean -F -w -n "BlueIrisOverlayMacros" --add-data "resources;resources" app.py
```


## Notes

* Blue Iris Tools is not required.
* `weather.txt` can be created in any path specified in `settings.json`.
* The update interval is controlled by the remote or local configuration.
* The application is intended to run as a small background helper for Blue Iris overlays.
