import time
import random  # TODO: デモ用
import threading
from datetime import datetime
from pathlib import Path

from .dataclasses import Image


class Pump:
    def __init__(self, settings):
        self.settings = settings

    def start(self):
        duty_cycle_percent = self.settings.get("sys.pump_duty_cycle_percent")
        print(f"pump start [duty={duty_cycle_percent / 100}]")

    def stop(self):
        print("pump stop")

    def close(self):
        print("pump close")


class Camera:
    def __init__(self, settings):
        self.settings = settings

        self._image: Image | None = None
        self._captured_at = 0.0
        self._lock = threading.Lock()

    def capture_image(self) -> Image:
        path = Path("demo/sample.jpg")  # TODO: ここに撮影処理を追加

        image = Image(data=path.read_bytes(), captured_at=datetime.now())

        self._image = image
        self._captured_at = time.monotonic()

        return image

    def get_image(self) -> Image:
        with self._lock:
            cache_seconds = self.settings.get("sys.camera_capture_interval_sec")

            if (
                self._image is None
                or time.monotonic() - self._captured_at >= cache_seconds
            ):
                return self.capture_image()
            return self._image


class SoilMoistureSensor:
    def read(self) -> int:
        # TODO: MCP3002から取得
        return random.randint(0, 1023)

    def close(self):
        print("soil moisture sensor close")


class TemperatureAndHumiditySensor:
    def read(self) -> tuple[float, float]:
        return random.randint(100, 400) / 10, random.randint(0, 1000) / 10  # 温度, 湿度
