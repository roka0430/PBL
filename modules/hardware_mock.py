import os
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
    STREAM_FRAME_TIMEOUT_SEC = 10.0
    FAILURE_CYCLE_SEC = 60.0
    FAILURE_START_SEC = 15.0
    FAILURE_DURATION_SEC = 30.0

    def __init__(self, settings):
        self.settings = settings

        self._stop_event = threading.Event()
        self._failure_enabled = os.environ.get("MOCK_CAMERA_FAILURE") == "1"
        self._failure_started_at = None

        sample_path = Path(__file__).resolve().parent.parent / "demo" / "sample.jpg"
        self._sample_jpeg = sample_path.read_bytes()

    def _in_failure(self) -> bool:
        if not self._failure_enabled:
            return False
        if self._failure_started_at is None:
            self._failure_started_at = time.monotonic()
        elapsed = (time.monotonic() - self._failure_started_at) % self.FAILURE_CYCLE_SEC
        return (
            self.FAILURE_START_SEC
            <= elapsed
            < self.FAILURE_START_SEC + self.FAILURE_DURATION_SEC
        )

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

        last_frame_at = time.monotonic()
        was_in_failure = False

        while not self._stop_event.is_set():
            if self._in_failure():
                if not was_in_failure:
                    print("[mock camera] failure: frame supply stopped")
                    was_in_failure = True
                if time.monotonic() - last_frame_at >= self.STREAM_FRAME_TIMEOUT_SEC:
                    print("[mock camera] stream timeout: closing stream")
                    return
                self._stop_event.wait(0.5)
                continue

            if was_in_failure:
                print("[mock camera] recovered: frame supply resumed")
                was_in_failure = False

            yield frame
            last_frame_at = time.monotonic()
            fps = self.settings.get("sys.camera_stream_fps") or 10
            self._stop_event.wait(1.0 / fps)

    def close(self):
        self._stop_event.set()
        print("camera close")


class SoilMoistureSensor:
    def read(self) -> int:
        # TODO: MCP3002から取得
        return random.randint(300, 800)

    def close(self):
        print("soil moisture sensor close")


class TemperatureAndHumiditySensor:
    def read(self) -> tuple[float, float]:
        return random.randint(0, 400) / 10, random.randint(0, 1000) / 10  # 温度, 湿度
