# BlueIris Overlay Macros

Keep the weather on your Blue Iris cameras up to date. The app gets current
conditions from OpenWeatherMap and saves a short text overlay, such as the following.

> Clear sky, 18°C (feels like 17°C)

Updates run automatically while the app is open. Blue Iris Tools is not required.

## Get started

1. Open `BlueIrisOverlayMacros.exe`. Keep the app in a folder where you can save
   files. The Windows version needs the Microsoft Edge WebView2 Runtime.
2. In Settings, choose OpenWeatherMap and enter your API key, latitude, longitude,
   and how often to update the weather. The default is every 5 minutes.
3. Save your settings. The app fetches the weather and shows your overlay text.
4. Use the generated `weather.txt` file as the text source for your Blue Iris
   overlay. By default, it is saved alongside the app.

If someone manages your settings for you, use the optional managed setup described
below. The preview uses a built-in illustration. Only the overlay text is saved.

## Everyday use

- Check the overlay preview to see the text written for Blue Iris and when it was
  last updated.
- Refresh the weather whenever you want an immediate update.
- Open the overlay file to inspect the saved text.
- Open Settings to change your location, API key, or update interval.
- Choose **Diagnostics** or **View log** beside an error to see what happened.

You can keep using the app while it fetches updates. If an update fails, the last
successful overlay stays in place and the app explains the problem. Full file
locations and configuration details are available under Advanced in Settings.

## Managed setup

Managed setup is for installations that get their weather settings from a server.
Choose Managed setup in Settings, enter the configuration address and access token
provided by your administrator, then save.

The app checks for updated settings at startup and every 12 hours. If the server
is unavailable, it continues using the last valid saved configuration. Saving
OpenWeatherMap settings switches back to local setup and restores the official
OpenWeatherMap address. Local edits keep any custom address you set yourself.

## Advanced configuration

Most users can configure the app in Settings. The files below are useful when you
want to change the overlay format, choose a different output file, or manage
configuration centrally. Restart the app after editing them manually.

### Data files

| File | Purpose |
| --- | --- |
| `weather.txt` | The generated overlay text, saved as UTF-8. |
| `config.json` | Weather provider, location, text format, and update interval. |
| `settings.json` | Output file location and managed setup connection. |
| `logs/app.log` | Diagnostic log, with up to five archived files of 2 MB each. |

The EXE version stores these files alongside the executable. Running from source
stores them in the project folder. A package installed with pip uses the user's
application data folder. On Windows this is
`%LOCALAPPDATA%\BlueIrisOverlayMacros`.

### Choose an output file

Set `weather_file` in `settings.json` to the location you use for Blue Iris.

```json
{
  "weather_file": "C:/BlueIris/overlays/weather.txt",
  "remote": {
    "enabled": false,
    "url": "",
    "auth_header": ""
  }
}
```

A relative `weather_file` is resolved from the app's data folder. Older field names
also work, including `weather_txt`, `output_weather_file`, `paths.weather_file`,
and `output.weather_file`.

### Customize the weather text

In this sample `config.json`, replace `YOUR_API_KEY` and the coordinates with your own.

```json
{
  "providers": {
    "openweathermap": {
      "enabled": true,
      "api_url": "https://api.openweathermap.org/data/2.5/weather?lat={lat}&lon={lon}&lang=en&units=metric&appid={api_key}",
      "api_key": "YOUR_API_KEY",
      "weather_statuses": {}
    }
  },
  "latitude": 52.3676,
  "longitude": 4.9041,
  "text": "{condition}, {temp}°C (feels like {feels_like}°C)",
  "version": "local",
  "update_interval": 5
}
```

The `text` template supports `{condition}`, `{temp}`, and `{feels_like}`.
Temperatures are rounded to whole numbers. Use `weather_statuses` to replace
OpenWeatherMap descriptions with your preferred wording, for example
`{"overcast clouds": "overcast"}`.

Latitude must be between -90 and 90, longitude between -180 and 180, and
`update_interval` must be a positive whole number of minutes. The app expects the OpenWeatherMap response format.

The app defaults to English weather descriptions and an English text template.
Existing custom templates and provider settings are preserved.

### Configuration server

The server must return the `config.json` object shown above directly, without an
HTTP redirect. The access token is sent in the `Auth` request header. The optional
`version` field identifies the configuration. The sidebar shows the app release.

### Settings and diagnostics

Invalid JSON is reported without replacing the affected file with defaults. You
can repair it manually or save corrected settings through the app.

API keys and access tokens are stored in local JSON files, which are excluded from
Git. The configuration preview hides credentials, and the HTTP log omits request
URLs and headers. Check any log or configuration excerpt for personal information before sharing it.

## Diagnostics

1. Open **Diagnostics**. Type a search term or select **Errors only**. A match includes the full event and its stack frames.
2. Select **Copy latest error** to copy the newest error regardless of the current filter. Select text and press Ctrl+C to copy another entry.
3. For more detail, enable **Verbose log (DEBUG)** and repeat the action. To include startup events, run `BlueIrisOverlayMacros.exe --debug`. Verbose logging ends when the app closes.
4. **Open file** opens `logs/app.log`. **Open folder** shows older log files. The panel retains up to 400 events. If it reports that logging is available in memory only, copy the error before closing the app.

## Run from source

Use Python 3.10 or later. Install the project in a virtual environment with
`python -m pip install -r requirements.txt` and start it with `python app.py`.
For a Windows build, install PyInstaller in `.venv` and run `.\build.ps1`
in PowerShell. The script tests the packaged app with temporary data and puts
the EXE and ZIP in `dist`.

## About

BlueIris Overlay Macros 1.1.0 by Vladimir Pichugin.

Use **About** to contact [vladimir@pichug.in](mailto:vladimir@pichug.in)
or open the [GitHub repository](https://github.com/vladimirpichugin/blueiris-overlay-macros).
