import time
import threading
from datetime import datetime

import cv2

import board
import adafruit_ahtx0
import spidev
from gpiozero import PWMOutputDevice

from .data_modules import Image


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
    STREAM_FRAME_TIMEOUT_SEC = 3.0

    def __init__(self, settings):
        self.settings = settings

        self._condition = threading.Condition()
        self._stop_event = threading.Event()
        self._thread = None
        self._thread_lock = threading.Lock()
        self._closed = False

        self._frame = None
        self._stream_jpeg = None
        self._seq = 0
        self._captured_at = None

        self._snapshot_seq = -1
        self._snapshot_jpeg = None

    def _stream_fps(self) -> float:
        fps = self.settings.get("sys.camera_stream_fps")
        return float(fps) if fps else 10.0

    def _stream_size(self) -> tuple[int, int]:
        width = self.settings.get("sys.camera_stream_width")
        width = int(width) if width else 1280
        return width, width * 9 // 16

    def _jpeg_quality(self) -> int:
        quality = self.settings.get("sys.camera_stream_jpeg_quality")
        return int(quality) if quality else 80

    def _open(self):
        camera = cv2.VideoCapture(0, cv2.CAP_V4L2)

        if not camera.isOpened():
            return None

        camera.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        camera.set(cv2.CAP_PROP_FRAME_WIDTH, self.IMAGE_WIDTH)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, self.IMAGE_HEIGHT)
        camera.set(cv2.CAP_PROP_FPS, 30)

        return camera

    def _encode_stream(self, frame) -> bytes | None:
        width, height = self._stream_size()

        if frame.shape[1] != width:
            frame = cv2.resize(frame, (width, height))

        success, encoded = cv2.imencode(
            ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, self._jpeg_quality()]
        )

        return encoded.tobytes() if success else None

    def _capture_loop(self):
        camera = None
        next_encode_at = 0.0

        while not self._stop_event.is_set():
            if camera is None:
                camera = self._open()
                if camera is None:
                    self._stop_event.wait(1.0)
                    continue

            success, frame = camera.read()
            if not success:
                camera.release()
                camera = None
                self._stop_event.wait(1.0)
                continue

            now = time.monotonic()
            if now < next_encode_at:
                continue
            next_encode_at = now + 1.0 / self._stream_fps()

            jpeg = self._encode_stream(frame)
            if jpeg is None:
                continue

            with self._condition:
                self._frame = frame
                self._stream_jpeg = jpeg
                self._seq += 1
                self._captured_at = datetime.now()
                self._condition.notify_all()

        if camera is not None:
            camera.release()

    def _ensure_thread(self):
        with self._thread_lock:
            if self._closed:
                return
            if self._thread is None or not self._thread.is_alive():
                self._stop_event.clear()
                self._thread = threading.Thread(target=self._capture_loop, daemon=True)
                self._thread.start()

    def get_mjpeg_frames(self):
        self._ensure_thread()
        last_seq = 0
        last_frame_at = time.monotonic()

        while not self._stop_event.is_set():
            with self._condition:
                self._condition.wait_for(
                    lambda: self._seq > last_seq or self._stop_event.is_set(),
                    timeout=1.0,
                )
                if self._seq == last_seq:
                    if (
                        time.monotonic() - last_frame_at
                        >= self.STREAM_FRAME_TIMEOUT_SEC
                    ):
                        return
                    continue
                last_seq = self._seq
                jpeg = self._stream_jpeg
                last_frame_at = time.monotonic()

            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n"
                b"Content-Length: " + str(len(jpeg)).encode() + b"\r\n"
                b"\r\n" + jpeg + b"\r\n"
            )

    def get_image(self) -> Image:
        self._ensure_thread()

        with self._condition:
            self._condition.wait_for(lambda: self._frame is not None, timeout=5.0)

            if self._frame is None:
                raise RuntimeError("Failed to capture image")

            if self._snapshot_seq != self._seq:
                success, encoded = cv2.imencode(
                    ".jpg", self._frame, [cv2.IMWRITE_JPEG_QUALITY, 93]
                )

                if not success:
                    raise RuntimeError("Failed to encode image to JPEG")

                self._snapshot_jpeg = encoded.tobytes()
                self._snapshot_seq = self._seq

            return Image(data=self._snapshot_jpeg, captured_at=self._captured_at)

    def close(self):
        with self._thread_lock:
            self._closed = True
            thread = self._thread
            self._thread = None

        self._stop_event.set()

        with self._condition:
            self._condition.notify_all()

        if thread is not None:
            thread.join(timeout=3.0)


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
        self._i2c = None
        self._sensor = None
        self._error = None

        try:
            self._connect()
        except Exception as e:
            self._error = e

    def _connect(self):
        i2c = board.I2C()

        try:
            sensor = adafruit_ahtx0.AHTx0(i2c)
        except Exception:
            i2c.deinit()
            raise

        self._i2c = i2c
        self._sensor = sensor
        self._error = None

    def _disconnect(self):
        self._sensor = None

        if self._i2c is not None:
            self._i2c.deinit()
            self._i2c = None

    def read(self) -> tuple[float, float]:
        # 起動時に未接続だった場合や、抜き差し後の復旧を次の読み取りで試す
        if self._sensor is None:
            try:
                self._connect()
            except Exception as e:
                self._error = e
                raise RuntimeError("温湿度センサを利用できません") from e

        try:
            temperature = self._sensor.temperature
            humidity = self._sensor.relative_humidity
        except Exception:
            self._disconnect()
            raise

        return temperature, humidity
