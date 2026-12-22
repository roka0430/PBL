from datetime import datetime
from dataclasses import dataclass, fields, field
from collections.abc import Callable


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

    def to_tuple(self) -> tuple[float, datetime]:
        return (self.value, self.measured_at)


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
        values = [
            value
            for value in (self.soil_moisture, self.temperature, self.humidity)
            if value is not None
        ]

        if not values:
            return None

        return max(value.measured_at for value in values)


@dataclass
class Image:
    data: bytes
    captured_at: datetime
