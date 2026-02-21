import os
import json
import time
import requests
import tkinter as tk
from tkinter import messagebox
import threading
import schedule
import logging


class MacrosApp:
    DEFAULT_SETTINGS = {
        "weather_file": os.path.join(os.getenv('LOCALAPPDATA'), "blueiris-overlay-macros", "weather.txt"),
        "config_file": os.path.join(os.getenv('LOCALAPPDATA'), "blueiris-overlay-macros", "config.json"),
        "settings_file": os.path.join(os.getenv('LOCALAPPDATA'), "blueiris-overlay-macros", "settings.json"),
        "logs_folder": os.path.join(os.getenv('LOCALAPPDATA'), "blueiris-overlay-macros", "logs"),
        "api_server": {
            "url": "",
            "headers": {
                "Auth": ""
            }
        },
        "version": "default"
    }

    DEFAULT_CONFIG = {
        "providers": {
        },
        "latitude": None,
        "longitude": None,
        "text": "{condition}, {temp}°C (ощущается {feels_like}°C)",
        "version": DEFAULT_SETTINGS["version"],
        "update_interval": 5  # minutes
    }

    def __init__(self):
        os.makedirs(os.path.dirname(self.DEFAULT_SETTINGS["config_file"]), exist_ok=True)
        os.makedirs(self.DEFAULT_SETTINGS["logs_folder"], exist_ok=True)
        self.setup_logging()
        self.settings = self.load_settings()
        self.config = self.DEFAULT_CONFIG

    def setup_logging(self):
        log_file = os.path.join(self.DEFAULT_SETTINGS["logs_folder"], "weather_app.log")
        logging.basicConfig(
            filename=log_file,
            level=logging.DEBUG,
            format='%(asctime)s %(levelname)s %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        )
        logging.info("Logging setup complete")

    def load_settings(self):
        settings_file = os.path.join(self.DEFAULT_SETTINGS["settings_file"])
        try:
            with open(settings_file, 'r') as file:
                return json.load(file)
        except FileNotFoundError:
            logging.warning("Settings file not found. Creating...")
            self.save_config(settings_file, self.DEFAULT_SETTINGS)
            return self.load_settings()
        except Exception as e:
            logging.error("Error loading settings", exc_info=True)
            raise e

    def load_config_from_server(self):
        logging.info("Loading config from server")
        config_file = self.DEFAULT_SETTINGS["config_file"]
        try:
            api_server = self.settings.get('api_server')
            api_server_url = api_server.get('url')
            api_server_headers = api_server.get('headers')

            if not api_server_url or not api_server_headers:
                raise Exception("Check settings.json file.")

            response = requests.get(api_server_url, headers=api_server_headers)
            if response.status_code == 200:
                config = response.json()
                self.config = config
                self.save_config(config_file, config)
                logging.info("Config loaded from server")
                return config
            else:
                raise Exception("Failed to load config from server.")
        except:
            logging.error("Error loading config from server", exc_info=True)

    def load_local_config(self):
        config_file = self.DEFAULT_SETTINGS["config_file"]
        try:
            with open(config_file, 'r') as file:
                return json.load(file)
        except FileNotFoundError:
            return self.save_config(config_file, self.DEFAULT_CONFIG)
        except Exception as e:
            logging.error("Error loading local config", exc_info=True)
            return self.DEFAULT_CONFIG

    @staticmethod
    def save_config(file, config):
        with open(file, 'w') as file:
            json.dump(config, file, indent=1)
        return config

    def get_weather_forecast(self):
        for provider_name, provider in self.config.get('providers').items():
            if not provider.get('enabled'):
                continue

            try:
                full_url = provider.get('api_url').format(
                    lat=self.config.get('latitude'),
                    lon=self.config.get('longitude'),
                    api_key=provider.get('api_key')
                )

                response = requests.get(full_url)

                if response.status_code == 200:
                    return response.json(), provider_name
                else:
                    return None, None
            except:
                logging.error(f"Error with provider {provider_name}", exc_info=True)

        return None, None

    def save_forecast_to_file(self, forecast, provider_name):
        if not forecast or not provider_name:
            return

        provider = self.config.get('providers').get(provider_name)
        weather_statuses = provider.get('weather_statuses', {})
        temp = None
        feels_like = None
        condition = None

        if provider_name == "openweathermap":
            condition = forecast.get("weather")[0].get("description")
            temp = str(round(forecast.get("main").get("temp")))
            feels_like = str(round(forecast.get("main").get("feels_like")))

        if condition:
            condition = weather_statuses.get(condition, condition.replace('-', ' '))

        condition = condition.capitalize()

        filepath = self.settings.get('weather_file')
        with open(filepath, 'w', encoding='utf-8') as file:
            file.write(self.config.get('text').format(condition=condition, temp=temp, feels_like=feels_like))

    def update_weather(self):
        logging.info('call update_weather')
        forecast, provider_name = self.get_weather_forecast()
        self.save_forecast_to_file(forecast, provider_name)

    def schedule_weather_updates(self):
        update_interval_minutes = self.config.get("update_interval", 5)

        schedule.every(12).hours.do(self.run_threaded, name='ConfigUpdate', func=self.load_config_from_server).run()
        schedule.every(update_interval_minutes).minutes.do(self.run_threaded, name='WeatherUpdate',
                                                           func=self.update_weather).run()

        while True:
            try:
                schedule.run_pending()
                time.sleep(1)
            except KeyboardInterrupt:
                logging.info("Shutting down..")
                break

    @staticmethod
    def run_threaded(name, func):
        job_thread = threading.Thread(target=func, name=f'{name}Thread')
        job_thread.start()

    def run(self):
        self.load_local_config()

        updates_thread = threading.Thread(target=self.schedule_weather_updates, daemon=True)
        updates_thread.start()

        while True:
            if not updates_thread.is_alive():
                self.run()

            time.sleep(1)


class WeatherAppUI:
    def __init__(self, app):
        self.app = app
        self.root = tk.Tk()
        self.root.title("BlueIris Overlay Macros")
        self.create_widgets()
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
        self.update_weather_ui()

        if not self.app.settings['api_server']['url'] or not self.app.settings['api_server']['headers']['Auth']:
            self.open_api_settings_dialog()

    def create_widgets(self):
        self.header = tk.Label(self.root, text="BlueIris Overlay Macros", font=("Helvetica", 16))
        self.header.pack(pady=20)

        self.label = tk.Label(self.root, text="", font=("Helvetica", 16))
        self.label.pack(pady=20)

        self.version_label = tk.Label(self.root, text=f"Config Version: {self.app.config.get('version', 'N/A')}",
                                      font=("Helvetica", 10))
        self.version_label.pack(pady=30)

        self.update_button = tk.Button(self.root, text="Update Weather", command=self.update_weather_ui_manual)
        self.update_button.pack(side=tk.LEFT, padx=5)

        self.update_button = tk.Button(self.root, text="Update Config", command=self.update_config_ui)
        self.update_button.pack(side=tk.LEFT, padx=5)

        self.settings_btn = tk.Button(self.root, text="Settings", command=self.start_file_settings)
        self.settings_btn.pack(side=tk.LEFT, padx=5)

        self.config_btn = tk.Button(self.root, text="Config", command=self.start_file_config)
        self.config_btn.pack(side=tk.LEFT, padx=5)

        self.logs_btn = tk.Button(self.root, text="Logs", command=self.start_file_logs)
        self.logs_btn.pack(side=tk.LEFT, padx=5)

    def open_api_settings_dialog(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("API Settings")

        tk.Label(dialog, text="API URL:").pack(pady=5)
        api_url_entry = tk.Entry(dialog, width=50)
        api_url_entry.pack(pady=5)
        api_url_entry.insert(0, self.app.settings['api_server']['url'])

        tk.Label(dialog, text="API Auth Token:").pack(pady=5)
        api_auth_entry = tk.Entry(dialog, width=50)
        api_auth_entry.pack(pady=5)
        api_auth_entry.insert(0, self.app.settings['api_server']['headers']['Auth'])

        def save_settings():
            self.app.settings['api_server']['url'] = api_url_entry.get()
            self.app.settings['api_server']['headers']['Auth'] = api_auth_entry.get()
            self.app.save_config(self.app.DEFAULT_SETTINGS['settings_file'], self.app.settings)
            dialog.destroy()

        tk.Button(dialog, text="Save", command=save_settings).pack(pady=20)

    def start_file_settings(self):
        os.startfile(self.app.settings.get('settings_file'))

    def start_file_config(self):
        os.startfile(self.app.settings.get('config_file'))

    def start_file_logs(self):
        os.startfile(self.app.settings.get('logs_folder'))

    def update_weather_ui_manual(self):
        self.app.update_weather()
        self.update_weather_ui()

    def update_weather_ui(self):
        try:
            if not self.app.config or self.app.config.get('version', 'default') == 'default':
                messagebox.showerror("Error", f"Can't get config from server. Check settings.json file.")
                return

            try:
                with open(self.app.settings.get("weather_file"), 'r', encoding='utf-8') as file:
                    weather_info = file.read()
            except Exception as e:
                messagebox.showerror("Error", f"Failed to read weather.txt: {e}")
                return

            self.label.config(text=weather_info)
            self.version_label.config(text=f"Config Version: {self.app.config.get('version', 'N/A')}")
        except Exception as e:
            messagebox.showerror("Error", f"Error updating weather UI: {e}")
            logging.error("Error updating weather UI", exc_info=True)

    def update_config_ui(self):
        try:
            config = self.app.load_config_from_server()

            if not config or config.get('version', 'default') == 'default':
                messagebox.showerror("Error", f"Failed to update config. Check settings.json file.")

            self.version_label.config(text=f"Config Version: {config.get('version', 'N/A')}")
        except Exception as e:
            messagebox.showerror("Error", f"Failed to update config: {e}")
            logging.error("Error updating config UI", exc_info=True)

    def on_closing(self):
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    app = MacrosApp()
    app_thread = threading.Thread(target=app.run, daemon=True)
    app_thread.start()

    time.sleep(1)

    app_ui = WeatherAppUI(app)
    app_ui.run()

    # Ensure the main thread waits for the updates_thread to complete before exiting
    while True:
        try:
            if not app_ui.root.winfo_exists():
                break
        except:
            break

        time.sleep(1)
