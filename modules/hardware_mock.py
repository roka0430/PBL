import time
import random  # TODO: デモ用
import threading
from datetime import datetime
from pathlib import Path

from .data_modules import Image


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

        self._stop_event = threading.Event()

        sample_path = Path(__file__).resolve().parent.parent / "demo" / "sample.jpg"
        self._sample_jpeg = sample_path.read_bytes()

    def get_image(self) -> Image:
        return Image(data=self._sample_jpeg, captured_at=datetime.now())

    def get_mjpeg_frames(self):
        jpeg = self._sample_jpeg
        frame = (
            b"--frame\r\n"
            b"Content-Type: image/jpeg\r\n"
            b"Content-Length: " + str(len(jpeg)).encode() + b"\r\n"
            b"\r\n" + jpeg + b"\r\n"
        )

        while not self._stop_event.is_set():
            yield frame
            fps = self.settings.get("sys.camera_stream_fps") or 10
            self._stop_event.wait(1.0 / fps)

    def close(self):
        self._stop_event.set()
        print("camera close")


class SoilMoistureSensor:
    def read(self) -> int:
        # TODO: MCP3002から取得
        return random.randint(0, 1023)

    def close(self):
        print("soil moisture sensor close")


class TemperatureAndHumiditySensor:
    def read(self) -> tuple[float, float]:
        return random.randint(100, 400) / 10, random.randint(0, 1000) / 10  # 温度, 湿度
