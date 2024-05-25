import os
import json
import time
import traceback
import requests
import tkinter as tk
from tkinter import messagebox
import threading
import schedule

class WeatherApp:
    DEFAULT_SETTINGS = {
        "weather_file": os.path.join(os.getenv('LOCALAPPDATA'), "blueiris-overlay-macros-weather", "weather.txt"),
        "config_file": os.path.join(os.getenv('LOCALAPPDATA'), "blueiris-overlay-macros-weather", "config.json"),
        "settings_file": os.path.join(os.getenv('LOCALAPPDATA'), "blueiris-overlay-macros-weather", "settings.json"),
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
        self.settings = self.load_settings()
        self.config = self.load_config_from_server()

    def load_settings(self):
        settings_file = os.path.join(self.DEFAULT_SETTINGS["settings_file"])
        try:
            with open(settings_file, 'r') as file:
                return json.load(file)
        except FileNotFoundError:
            print("Settings file not found. Creating...")
            self.save_config(settings_file, self.DEFAULT_SETTINGS)
            return self.load_settings()
        except Exception as e:
            traceback.print_exc()
            raise e

    def load_config_from_server(self):
        config_file = self.DEFAULT_SETTINGS["config_file"]
        try:
            response = requests.get(self.settings.get('api_server').get('url'),
                                    headers=self.settings.get('api_server').get('headers'))
            if response.status_code == 200:
                config = response.json()
                self.save_config(config_file, config)
                print("Config loaded from server")
                return config
            else:
                raise Exception("Failed to load config from server.")
        except:
            print(f"Error loading config from server")
            traceback.print_exc()
            return self.load_local_config()

    def load_local_config(self):
        config_file = self.DEFAULT_SETTINGS["config_file"]
        try:
            with open(config_file, 'r') as file:
                return json.load(file)
        except FileNotFoundError:
            return self.save_config(config_file, self.DEFAULT_CONFIG)
        except Exception as e:
            traceback.print_exc()
            return self.DEFAULT_CONFIG

    def save_config(self, file, config):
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
                print(f"Error with provider {provider_name}")
                traceback.print_exc()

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
        forecast, provider_name = self.get_weather_forecast()
        self.save_forecast_to_file(forecast, provider_name)

    def schedule_weather_updates(self):
        schedule.every(self.config.get("update_interval", 5)).minutes.do(self.update_weather)
        schedule.every().hour.do(self.load_config_from_server)
        while True:
            schedule.run_pending()
            time.sleep(1)

    def run(self):
        self.load_config_from_server()
        self.update_weather()
        threading.Thread(target=self.schedule_weather_updates, daemon=True).start()


class WeatherAppUI:
    def __init__(self, app):
        self.app = app
        self.root = tk.Tk()
        self.root.title("Weather App")
        self.create_widgets()
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
        self.update_weather_ui()

    def create_widgets(self):
        self.label = tk.Label(self.root, text="BlueIris Overlay Macros Weather", font=("Helvetica", 16))
        self.label.pack(pady=20)

        self.update_button = tk.Button(self.root, text="Update Weather", command=self.update_weather_ui)
        self.update_button.pack(pady=10)

        self.update_button = tk.Button(self.root, text="Update Config", command=self.update_config_ui)
        self.update_button.pack(pady=20)

        self.version_label = tk.Label(self.root, text=f"Config Version: {self.app.config.get('version', 'N/A')}", font=("Helvetica", 10))
        self.version_label.pack(pady=10)

    def update_weather_ui(self):
        try:
            self.app.update_weather()

            with open(self.app.settings.get("weather_file"), 'r', encoding='utf-8') as file:
                weather_info = file.read()

            self.label.config(text=weather_info)
            self.version_label.config(text=f"Config Version: {self.app.config.get('version', 'N/A')}")
        except Exception as e:
            messagebox.showerror("Error", f"Failed to update weather: {e}")
            traceback.format_exc()

    def update_config_ui(self):
        try:
            config = self.app.load_config_from_server()
            self.version_label.config(text=f"Config Version: {config.get('version', 'N/A')}")
        except Exception as e:
            messagebox.showerror("Error", f"Failed to update config: {e}")


    def on_closing(self):
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    weather_app = WeatherApp()
    weather_app_ui = WeatherAppUI(weather_app)
    weather_app_ui.run()
