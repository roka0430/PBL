import os
import time
import threading
from datetime import datetime, timedelta

from .enums import SystemStatus, AutoWateringMode, WateringResult, WateringType
from .data_modules import Task, SensorValue, SensorValues, Image
from .settings import Settings
from .database import WateringDatabase, SensorDatabase
from .line import LineMessage

hardware_mode = os.environ["HARDWARE_MODE"]

if hardware_mode == "real":
    from .hardware import (
        Pump,
        Camera,
        SoilMoistureSensor,
        TemperatureAndHumiditySensor,
    )
elif hardware_mode == "mock":
    from .hardware_mock import (
        Pump,
        Camera,
        SoilMoistureSensor,
        TemperatureAndHumiditySensor,
    )


MIN_WATER_AMOUNT_ML = 10  # 1回給水量下限
MAX_WATER_AMOUNT_ML = 500  # 1回給水量上限

MIN_WATERING_INTERVAL_SEC = 10  # 給水間隔制限

# 校正した乾燥時・湿潤時の生値の範囲から、これ以上外れた生値は
# センサ切断・短絡などによる異常値として扱う（MCP3002は10bit: 0〜1023）
SOIL_MOISTURE_RAW_VALID_MARGIN = 150


class SystemController:
    def __init__(self):
        self.settings = Settings()

        self.status = SystemStatus.IDLE
        self._status_lock = threading.Lock()
        self.auto_watering_mode = AutoWateringMode.OFF

        self.system_stop_event = threading.Event()
        self.watering_stop_event = threading.Event()
        self.task_changed_event = threading.Event()

        self.watering_database = WateringDatabase()
        self.sensor_database = SensorDatabase()
        self.last_sensor_saved_at = self.sensor_database.get_last_measured_at()

        self.sensor_values = SensorValues()
        self.pump = Pump(self.settings)
        self.camera = Camera(self.settings)
        self.soil_moisture_sensor = SoilMoistureSensor()
        self.temperature_and_humidity_sensor = TemperatureAndHumiditySensor()

        self._soil_moisture_failed = False
        self._temperature_humidity_failed = False

        self.line_message = LineMessage()
        self._temp_alert_type = None
        self._temp_alert_since = None
        self._temp_alert_notified = False

        self._tasks = {
            "sensors": Task(
                callback=self._check_sensors,
                interval_key="sys.sensing_interval_sec",
            ),
            "save_sensors": Task(
                callback=self._save_sensors,
                interval_key="sys.sensor_saving_interval_sec",
            ),
            "threshold_control": Task(
                callback=self._process_auto_watering,
                interval_key="thr.determination_interval_sec",
                enabled=False,
            ),
            "fixed_amount": Task(
                callback=self._process_auto_watering,
                interval_key="fix.determination_interval_sec",
                enabled=False,
            ),
            "scheduled": Task(
                callback=self._process_auto_watering,
                interval_key="sch.interval_sec",
                enabled=False,
            ),
        }

    #

    def mainloop(self):
        time.sleep(self.settings.get("sys.startup_waiting_sec"))

        now = time.monotonic()
        for task in self._tasks.values():
            interval = self.settings.get(task.interval_key)
            task.next_run = now if task.run_immediately else now + interval

        while not self.system_stop_event.is_set():
            self.task_changed_event.clear()
            now = time.monotonic()

            due_tasks = [
                task
                for task in self._tasks.values()
                if task.enabled and task.next_run <= now
            ]

            if due_tasks:
                for task in due_tasks:
                    interval = self.settings.get(task.interval_key)
                    task.next_run = time.monotonic() + interval

                    try:
                        task.callback()
                    except Exception as e:
                        print(f"定期タスクの実行に失敗しました: {e}")
                continue

            enabled_tasks = [task for task in self._tasks.values() if task.enabled]

            if enabled_tasks:
                next_run = min(task.next_run for task in enabled_tasks)
                timeout = max(0.0, next_run - time.monotonic())
            else:
                timeout = None

            self.task_changed_event.wait(timeout)

    # -------------------- 外部 --------------------

    def stop_system(self):
        self.system_stop_event.set()
        self.stop_watering()

    def close(self):
        self.pump.close()
        self.soil_moisture_sensor.close()
        self.camera.close()

    #

    def get_status(self) -> SystemStatus:
        return self.status

    def emergency_stop(self):
        self.stop_watering()
        self.auto_watering_mode = AutoWateringMode.OFF

    def set_auto_watering_mode(self, mode):
        if mode not in {mode.value for mode in AutoWateringMode}:
            return
        self.auto_watering_mode = AutoWateringMode(mode)
        self._sync_tasks_with_mode()

    def get_auto_watering_mode(self):
        return self.auto_watering_mode.value

    #

    def manual_watering(self, amount_ml) -> WateringResult:
        try:
            amount_ml = int(amount_ml)
        except (TypeError, ValueError):
            return WateringResult.INVALID_AMOUNT

        if not MIN_WATER_AMOUNT_ML <= amount_ml <= MAX_WATER_AMOUNT_ML:
            return WateringResult.INVALID_AMOUNT

        last_watered_at = self.watering_database.get_last_watered_at()
        if last_watered_at is not None:
            elapsed = (datetime.now() - last_watered_at).total_seconds()
            if elapsed < MIN_WATERING_INTERVAL_SEC:
                return WateringResult.TOO_SOON

        return self._start_watering_once(WateringType.MANUAL, amount_ml)

    def stop_watering(self):
        self.watering_stop_event.set()
        self.pump.stop()

    #

    def get_sensor_values(self) -> SensorValues:
        return self.sensor_values

    def get_temperature_alert(self):
        alert_type = self._temp_alert_type
        notified = self._temp_alert_notified
        since = self._temp_alert_since

        return {
            "alerting": alert_type is not None and notified,
            "type": alert_type,
            "since": since.isoformat() if since else None,
        }

    def get_image(self) -> Image:
        return self.camera.get_image()

    def get_mjpeg_frames(self):
        return self.camera.get_mjpeg_frames()

    #

    def get_settings(self) -> list[dict]:
        return self.settings.get_settings()

    def get_setting_definitions(self) -> list[dict]:
        return self.settings.get_definitions()

    def set_setting(self, key, value):
        success, value = self.settings.update(key, value)

        if not success:
            return {"success": False, "key": key}

        self._sync_tasks_with_setting(key)
        return {"success": True, "key": key, "value": value}

    #

    def get_history_count(self) -> int:
        return self.watering_database.get_count()

    def get_watering_history(self, before_id, after_id, limit) -> list[dict]:
        return self.watering_database.get(
            before_id=before_id, after_id=after_id, limit=limit
        )

    def get_sensor_history(self, limit) -> list[dict]:
        return self.sensor_database.get(limit=limit)

    #

    def calibrate(self, key, options={}):
        if key == "sys.soil_moisture_dry" or key == "sys.soil_moisture_wet":
            value = self._calibrate_soil_moisture()
        elif key == "sys.pump_flow_rate_ml_sec":
            value = self._calibrate_pump_flow_rate(options)
        else:
            raise ValueError(f"Unknown calibration key: {key}")

        return value

    # -------------------- タスク管理 --------------------

    def _sync_tasks_with_mode(self):
        for mode in AutoWateringMode:
            if mode == AutoWateringMode.OFF:
                continue

            task = self._tasks[mode.value]

            if mode == self.auto_watering_mode:
                interval = self.settings.get(task.interval_key)
                task.enabled = True
                task.next_run = time.monotonic() + interval
            else:
                task.enabled = False
                task.next_run = None

        self.task_changed_event.set()

    def _sync_tasks_with_setting(self, updated_key):
        changed = False

        for task in self._tasks.values():
            if task.interval_key != updated_key:
                continue

            interval = self.settings.get(task.interval_key)
            task.next_run = time.monotonic() + interval
            changed = True

        if changed:
            self.task_changed_event.set()

    # -------------------- 自動給水 --------------------

    def _process_auto_watering(self):
        with self._status_lock:
            if self.status != SystemStatus.IDLE:
                return

        if self.auto_watering_mode == AutoWateringMode.OFF:
            return

        if self.auto_watering_mode == AutoWateringMode.THRESHOLD_CONTROL:
            self._process_threshold_control()

        if self.auto_watering_mode == AutoWateringMode.FIXED_AMOUNT:
            self._process_fixed_amount()

        if self.auto_watering_mode == AutoWateringMode.SCHEDULED:
            self._process_scheduled()

    def _process_threshold_control(self):
        if self._is_soil_dry("thr.start_soil_moisture_percent") is not True:
            return

        self._start_watering_loop(WateringType.AUTO)

    def _process_fixed_amount(self):
        if self._is_soil_dry("fix.start_soil_moisture_percent") is not True:
            return

        amount_ml = self.settings.get("fix.amount_ml")
        self._start_watering_once(WateringType.AUTO, amount_ml)

    def _process_scheduled(self):
        amount_ml = self.settings.get("sch.amount_ml")
        self._start_watering_once(WateringType.AUTO, amount_ml)

    #

    def _is_soil_dry(self, key) -> bool | None:
        value = self._get_valid_soil_moisture()

        if value is None:
            return None

        return value < self.settings.get(key)

    def _is_soil_wet(self, key) -> bool | None:
        value = self._get_valid_soil_moisture()

        if value is None:
            return None

        return value > self.settings.get(key)

    def _get_valid_soil_moisture(self) -> float | None:
        soil_moisture = self.sensor_values.soil_moisture

        if soil_moisture is None:
            return None

        max_age = timedelta(seconds=self.settings.get("sys.sensing_interval_sec") * 2)

        if datetime.now() - soil_moisture.measured_at > max_age:
            print("too old sensor value")
            return None

        return soil_moisture.value

    # -------------------- 給水処理 --------------------

    def _start_watering_once(self, watering_type, amount_ml) -> WateringResult:
        with self._status_lock:
            if self.status != SystemStatus.IDLE:
                return WateringResult.NOT_IDLE
            self.status = SystemStatus.WATERING

        self.watering_stop_event.clear()

        try:
            thread = threading.Thread(
                target=self._run_watering_once,
                args=(watering_type, amount_ml),
                daemon=False,
            )
            thread.start()
        except Exception:
            with self._status_lock:
                self.status = SystemStatus.IDLE

            return WateringResult.THREAD_START_FAILED

        return WateringResult.ACCEPTED

    def _run_watering_once(self, watering_type, amount_ml):
        try:
            self._watering(amount_ml)
        finally:
            with self._status_lock:
                self.status = SystemStatus.IDLE

            success = not self.watering_stop_event.is_set()
            self._record_watering_history(success, watering_type, amount_ml)

    #

    def _start_watering_loop(self, watering_type) -> WateringResult:
        with self._status_lock:
            if self.status != SystemStatus.IDLE:
                return WateringResult.NOT_IDLE
            self.status = SystemStatus.WATERING

        self.watering_stop_event.clear()

        try:
            thread = threading.Thread(
                target=self._run_watering_loop,
                args=(watering_type,),
                daemon=False,
            )
            thread.start()
        except Exception:
            with self._status_lock:
                self.status = SystemStatus.IDLE

            return WateringResult.THREAD_START_FAILED

        return WateringResult.ACCEPTED

    def _run_watering_loop(self, watering_type):
        total_amount_ml = 0

        try:
            while not self.watering_stop_event.is_set():
                amount_ml = self.settings.get("thr.amount_ml")

                self._watering(amount_ml)
                total_amount_ml += amount_ml

                if self.watering_stop_event.wait(
                    self.settings.get("thr.soak_wait_sec")
                ):
                    break

                self._check_soil_moisture()

                is_wet = self._is_soil_wet("thr.stop_soil_moisture_percent")

                # 湿った場合だけでなく、センサ異常（None）の場合も給水を止める
                if is_wet is not False or total_amount_ml > MAX_WATER_AMOUNT_ML:
                    break
        finally:
            with self._status_lock:
                self.status = SystemStatus.IDLE

            success = not self.watering_stop_event.is_set()
            self._record_watering_history(success, watering_type, total_amount_ml)

    #

    def _watering(self, amount_ml):
        duration_sec = amount_ml / self.settings.get("sys.pump_flow_rate_ml_sec")
        self._watering_for_duration(duration_sec)

    def _watering_for_duration(self, duration_sec):
        try:
            self.pump.start()
            stopped = self.watering_stop_event.wait(duration_sec)

            if stopped:
                return

        finally:
            self.pump.stop()

    def _record_watering_history(self, success, watering_type, amount_ml):
        if self.settings.get("sys.save_watering_history"):
            self.watering_database.add(
                success=success,
                watered_at=datetime.now(),
                watering_type=watering_type,
                amount_ml=amount_ml,
            )

    # -------------------- センシング --------------------

    def _check_sensors(self):
        with self._status_lock:
            if self.status == SystemStatus.IDLE:
                self._check_soil_moisture()
        self._check_temperature_and_humidity()
        self._monitor_temperature()

    def _check_soil_moisture(self):
        try:
            soil_moisture_raw = self.soil_moisture_sensor.read()
        except Exception as e:
            self.sensor_values.soil_moisture = None
            self.sensor_values.soil_moisture_raw = None

            if not self._soil_moisture_failed:
                print(f"土壌水分センサの読み取りに失敗しました: {e}")
                self._soil_moisture_failed = True

            return

        measured_at = datetime.now()

        # 生値は異常時も残し、管理画面で切断時の値を確認できるようにする
        self.sensor_values.soil_moisture_raw = SensorValue(
            value=soil_moisture_raw, measured_at=measured_at
        )

        dry = self.settings.get("sys.soil_moisture_dry")
        wet = self.settings.get("sys.soil_moisture_wet")
        valid_min = min(dry, wet) - SOIL_MOISTURE_RAW_VALID_MARGIN
        valid_max = max(dry, wet) + SOIL_MOISTURE_RAW_VALID_MARGIN

        if dry == wet or not valid_min <= soil_moisture_raw <= valid_max:
            self.sensor_values.soil_moisture = None

            if not self._soil_moisture_failed:
                print(
                    "土壌水分センサの値が異常です: "
                    f"raw={soil_moisture_raw}, "
                    f"正常範囲={valid_min}〜{valid_max}（切断の可能性）"
                )
                self._soil_moisture_failed = True

            return

        if self._soil_moisture_failed:
            print("土壌水分センサが復旧しました")
            self._soil_moisture_failed = False

        soil_moisture = (soil_moisture_raw - dry) / (wet - dry) * 100
        soil_moisture = max(0.0, min(100.0, soil_moisture))

        self.sensor_values.soil_moisture = SensorValue(
            value=soil_moisture, measured_at=measured_at
        )

    def _check_temperature_and_humidity(self):
        try:
            temperature, humidity = self.temperature_and_humidity_sensor.read()
        except Exception as e:
            self.sensor_values.temperature = None
            self.sensor_values.humidity = None

            if not self._temperature_humidity_failed:
                print(f"温湿度センサの読み取りに失敗しました: {e}")
                self._temperature_humidity_failed = True

            return

        if self._temperature_humidity_failed:
            print("温湿度センサが復旧しました")
            self._temperature_humidity_failed = False

        measured_at = datetime.now()

        self.sensor_values.temperature = SensorValue(
            value=temperature, measured_at=measured_at
        )

        self.sensor_values.humidity = SensorValue(
            value=humidity, measured_at=measured_at
        )

    #

    def _save_sensors(self):
        if not self.settings.get("sys.save_sensor_history"):
            return

        measured_at = self.sensor_values.get_latest_measured_at()

        if measured_at is None or measured_at == self.last_sensor_saved_at:
            return

        # 一部のセンサが異常でも、取得できた値は保存し、異常な項目はNULLにする
        self.sensor_database.add(
            measured_at=measured_at,
            temperature=(
                self.sensor_values.temperature.value
                if self.sensor_values.temperature is not None
                else None
            ),
            humidity=(
                self.sensor_values.humidity.value
                if self.sensor_values.humidity is not None
                else None
            ),
            soil_moisture=(
                self.sensor_values.soil_moisture.value
                if self.sensor_values.soil_moisture is not None
                else None
            ),
        )

        self.last_sensor_saved_at = measured_at

    # -------------------- 高温低温警報 --------------------

    def _monitor_temperature(self):
        sensor_value = self.sensor_values.temperature

        if sensor_value is None:
            # 古い警報状態を現在の警報として表示し続けない
            self._temp_alert_type = None
            self._temp_alert_since = None
            self._temp_alert_notified = False
            return

        temperature, now = sensor_value.to_tuple()

        high = self.settings.get("sys.high_temperature_threshold")
        low = self.settings.get("sys.low_temperature_threshold")

        if temperature >= high:
            alert_type = "high"
        elif temperature <= low:
            alert_type = "low"
        elif self._temp_alert_type == "high" and temperature >= high - 1:
            alert_type = "high"
        elif self._temp_alert_type == "low" and temperature <= low + 1:
            alert_type = "low"
        else:
            alert_type = None

        if alert_type != self._temp_alert_type:
            if alert_type is None and self._temp_alert_notified:
                print("気温は正常範囲に戻りました")

            self._temp_alert_type = alert_type
            self._temp_alert_since = now if alert_type else None
            self._temp_alert_notified = False
            return

        if alert_type is None or self._temp_alert_notified:
            return

        alert_delay_sec = self.settings.get("sys.temperature_alert_delay_sec")
        alert_delay = timedelta(seconds=alert_delay_sec)

        if now - self._temp_alert_since < alert_delay:
            return

        label = "高温" if alert_type == "high" else "低温"
        threshold = high if alert_type == "high" else low

        text = (
            f"⚠️ {label}警報\n"
            f"現在の気温: {temperature:.1f}℃（しきい値 {threshold:g}℃）\n"
            f"{alert_delay_sec // 60}分以上続いています。植物の様子を確認してください。"
        )

        if self._send_temperature_alert(text):
            self._temp_alert_notified = True
        else:
            self._temp_alert_since = now

    def _send_temperature_alert(self, text):
        if not self.settings.get("sys.temperature_alert_to_line"):
            print(f"temperature alert: {self._temp_alert_type}")
            return True

        try:
            return self.line_message.send(text)
        except Exception as e:
            print(f"LINE送信に失敗しました: {e}")
            return False

    # -------------------- 校正 --------------------

    def _set_calibrating_status(self):
        self.stop_watering()

        deadline = time.monotonic() + 3
        while self.status != SystemStatus.IDLE:
            if time.monotonic() >= deadline:
                raise TimeoutError("Watering did not stop in time")
            time.sleep(0.05)

        with self._status_lock:
            if self.status != SystemStatus.IDLE:
                raise RuntimeError("System is busy")
            self.status = SystemStatus.CALIBRATING

    def _calibrate_soil_moisture(self):
        self._set_calibrating_status()

        try:
            values = []
            for i in range(5):
                self._check_soil_moisture()

                if self.sensor_values.soil_moisture is None:
                    raw = self.sensor_values.soil_moisture_raw
                    raise RuntimeError(
                        "土壌水分センサの値が異常なため校正できません"
                        f"（raw={raw.value if raw is not None else None}）"
                    )

                values.append(self.sensor_values.soil_moisture_raw.value)

                if i < 4:
                    time.sleep(1)

            return round(sum(values) / len(values))
        finally:
            with self._status_lock:
                self.status = SystemStatus.IDLE

    def _calibrate_pump_flow_rate(self, options):
        self._set_calibrating_status()
        duration_sec = options["duration_sec"]

        try:
            self.watering_stop_event.clear()
            self._watering_for_duration(duration_sec)
        finally:
            with self._status_lock:
                self.status = SystemStatus.IDLE

        return None
