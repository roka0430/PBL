import time
import threading
from datetime import datetime
from pathlib import Path

import cv2

import board
import adafruit_ahtx0
import spidev
from gpiozero import PWMOutputDevice

from .dataclasses import Image


class Pump:
    MOTOR_PIN = 26
    PWM_FREQUENCY = 5000

    def __init__(self, settings):
        self.settings = settings

        self._motor = PWMOutputDevice(
            self.MOTOR_PIN, frequency=self.PWM_FREQUENCY, initial_value=0
        )

    def start(self):
        duty_cycle_percent = self.settings.get("sys.pump_duty_cycle_percent")
        self._motor.value = duty_cycle_percent / 100

    def stop(self):
        self._motor.off()

    def close(self):
        self._motor.off()
        self._motor.close()


class Camera:
    IMAGE_WIDTH = 1920
    IMAGE_HEIGHT = 1080

    def __init__(self, settings):
        self.settings = settings

        self._image: Image | None = None
        self._captured_at = 0.0
        self._lock = threading.Lock()
        self._camera = None

    def _open(self):
        camera = cv2.VideoCapture(0, cv2.CAP_V4L2)

        if not camera.isOpened():
            raise RuntimeError("Failed to open USB camera")

        camera.set(cv2.CAP_PROP_FRAME_WIDTH, self.IMAGE_WIDTH)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, self.IMAGE_HEIGHT)

        self._camera = camera
        return camera

    def _close(self):
        if self._camera is not None:
            self._camera.release()
            self._camera = None

    def _read_frame(self):
        camera = self._camera if self._camera is not None else self._open()

        for _ in range(10):
            success, frame = camera.read()
            if not success:
                raise RuntimeError("Failed to capture image")

        success, frame = camera.read()
        if not success:
            raise RuntimeError("Failed to capture image")

        return frame

    def capture_image(self) -> Image:
        try:
            frame = self._read_frame()
        except RuntimeError:
            self._close()
            frame = self._read_frame()

        success, encoded = cv2.imencode(".jpg", frame)
        if not success:
            raise RuntimeError("Failed to encode image to JPEG")

        image = Image(
            data=encoded.tobytes(),
            captured_at=datetime.now(),
        )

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

    def close(self):
        self._close()


class SoilMoistureSensor:
    def __init__(self):
        self._spi = spidev.SpiDev()
        self._spi.open(0, 0)
        self._spi.max_speed_hz = 1_000_000
        self._spi.mode = 0

    def read(self) -> int:
        response = self._spi.xfer2([0x68, 0x00])
        return ((response[0] & 0x03) << 8) | response[1]

    def close(self):
        self._spi.close()


class TemperatureAndHumiditySensor:
    def __init__(self):
        self._sensor = None
        self._error = None

        try:
            self._sensor = adafruit_ahtx0.AHTx0(board.I2C())
        except Exception as e:
            self._error = e

    def read(self) -> tuple[float, float]:
        if self._sensor is None:
            raise RuntimeError("温湿度センサを利用できません") from self._error

        temperature = self._sensor.temperature
        humidity = self._sensor.relative_humidity

        return temperature, humidity
