# BlueIris Overlay Macros

BlueIris Overlay Macros is a Windows app that writes current weather conditions
from OpenWeatherMap to a text file. Blue Iris reads the file and displays the
weather on your camera feeds.

> Clear sky, 18°C (feels like 17°C)

The app refreshes the file on a schedule while it is open. You can customize the
text, preview the overlay, and manage settings locally or remotely. Blue Iris
Tools is optional.

## Get started

1. Extract the ZIP to a folder where you can save files. Open
   `BlueIrisOverlayMacros.exe`. The Windows build includes Python and Tk.
2. In **Settings**, select **OpenWeatherMap**. Enter your API key and the camera's
   latitude and longitude in decimal degrees. Set the refresh interval in minutes.
   The default is 5 minutes.
3. Select **Save and get weather**. Check the text in **Overview** and select
   **Open overlay file** to see what the app wrote.
4. In Blue Iris, use `weather.txt` as the text source for the camera overlay.
   The app saves the file next to the executable by default. To find the full
   path, open **Settings** and select **Advanced**.

The preview uses a built-in illustration. The app saves only the overlay text.
If your administrator provides a server address and token, follow the
[managed setup instructions](#managed-setup).

## Everyday use

- Check the overlay preview to see the text written for Blue Iris and when it was
  last updated.
- Select **Refresh weather** to update the overlay immediately.
- Select **Open overlay file** to inspect the saved text.
- Open Settings to change your location, API key, or update interval.
- Choose **Diagnostics** or **View log** beside an error to see what happened.

You can keep using the app while it fetches updates. If an update fails, the last
successful overlay stays in place and the app explains the problem. Full file
locations and configuration details are available under Advanced in Settings.

## Managed setup

Managed setup is for installations that get their weather settings from a server.
In **Settings**, select **Managed setup**. Enter the server address and access
token your administrator provided, then select **Connect and save**.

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

The data folder depends on how you run the app.

- **Windows EXE** uses the folder containing the executable.
- **Source checkout** uses the project folder, including editable installs with
  `python -m pip install -r requirements.txt`.
- **Installed wheel** uses the application data folder. On Windows, the default
  is `%LOCALAPPDATA%\BlueIrisOverlayMacros`.

### Choose an output file

In **Settings**, select **Advanced** to see the current path. The path field is
read-only. Select **Open settings file**, set `weather_file` in `settings.json`,
and restart the app. Update the text source in Blue Iris to match.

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

Weather descriptions and the built-in template use English by default. When
loading an older configuration, the app updates the original Russian defaults
to English and preserves custom templates, descriptions, and provider URLs.

### Configuration server

The server must return the `config.json` object shown above directly, without an
HTTP redirect. The access token is sent in the `Auth` request header. The optional
`version` field identifies the configuration. Open **About** to check the app version.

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

Use Python 3.10 or later with Tk 8.6. From the project folder, run these
commands in PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

## Test and build on Windows

Run the tests and the startup check from the same folder. The startup check uses
temporary files and opens the Tk interface invisibly. It checks the settings,
overlay preview, and diagnostics without contacting a weather provider.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
.\.venv\Scripts\python.exe app.py --self-test
```

To build the Windows release, install PyInstaller in the virtual environment and
run the build script. It checks the packaged app before copying the executable
and ZIP archive to `dist`.

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\build.ps1
```

## About

Open **About** in the app to see the version, contact the author, or open the
project repository.
