from datetime import datetime
from dataclasses import dataclass, fields, field
from collections.abc import Callable

from .enums import TemperatureStatus


@dataclass
class Task:
    callback: Callable[[], None]
    interval_key: str
    enabled: bool = True
    run_immediately: bool = True
    next_run: float | None = None


@dataclass
class SensorValue:
    value: float
    measured_at: datetime

    def to_dict(self) -> dict:
        return {
            "value": self.value,
            "measured_at": self.measured_at.isoformat(),
        }


@dataclass
class SensorValues:
    soil_moisture: SensorValue | None = None
    soil_moisture_raw: SensorValue | None = None
    temperature: SensorValue | None = None
    humidity: SensorValue | None = None

    @property
    def ready(self) -> bool:
        return (
            self.soil_moisture is not None
            and self.soil_moisture_raw is not None
            and self.temperature is not None
            and self.humidity is not None
        )

    def to_dict(self) -> dict:
        result = {"ready": self.ready}

        for field in fields(self):
            value = getattr(self, field.name)
            result[field.name] = value.to_dict() if value is not None else None

        return result

    def get_latest_measured_at(self) -> datetime | None:
        values = [value for value in vars(self).values() if value is not None]

        if not values:
            return None

        return max(value.measured_at for value in values)


@dataclass
class Image:
    data: bytes
    captured_at: datetime


@dataclass
class TemperatureState:
    status: TemperatureStatus = TemperatureStatus.NORMAL
    detected_at: datetime | None = None
    notified_at: datetime | None = None
    peak_temperature: float | None = None

    def update(self, temperature, measured_at, high_threshold, low_threshold):
        if temperature is None:
            return

        if temperature >= high_threshold:
            new_status = TemperatureStatus.HIGH
        elif temperature <= low_threshold:
            new_status = TemperatureStatus.LOW
        else:
            new_status = TemperatureStatus.NORMAL

        if new_status is self.status:
            if self.status is TemperatureStatus.HIGH:
                self.peak_temperature = max(self.peak_temperature, temperature)
            elif self.status is TemperatureStatus.LOW:
                self.peak_temperature = min(self.peak_temperature, temperature)
            return

        if new_status is TemperatureStatus.NORMAL:
            self.status = TemperatureStatus.NORMAL
            self.detected_at = None
            self.notified_at = None
            self.peak_temperature = None
            return

        self.status = new_status
        self.detected_at = measured_at
        self.notified_at = None
        self.peak_temperature = temperature
        return

    def alarm_due(self, after):
        return (
            self.status is not TemperatureStatus.NORMAL
            and self.notified_at is None
            and self.detected_at is not None
            and datetime.now() - self.detected_at >= after
        )

    def mark_notified(self, notified_at):
        self.notified_at = notified_at
