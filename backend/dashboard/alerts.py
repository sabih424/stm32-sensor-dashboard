"""Threshold alerts with hysteresis.

A rule raises once when a metric crosses its threshold and clears only after
the value comes back past the threshold by `hysteresis`, so a reading that
hovers at the limit does not flood the alert log.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

METRICS = ("temp_c", "humidity_pct", "pressure_hpa")


@dataclass(frozen=True)
class Rule:
    metric: str
    op: str  # ">" or "<"
    threshold: float
    hysteresis: float = 0.0
    severity: str = "warning"  # warning | critical

    def __post_init__(self):
        if self.metric not in METRICS:
            raise ValueError(f"unknown metric {self.metric!r}")
        if self.op not in (">", "<"):
            raise ValueError(f"op must be '>' or '<', got {self.op!r}")
        if self.hysteresis < 0:
            raise ValueError("hysteresis must be >= 0")

    @property
    def name(self) -> str:
        return f"{self.metric} {self.op} {self.threshold:g}"

    def breached(self, value: float) -> bool:
        return value > self.threshold if self.op == ">" else value < self.threshold

    def recovered(self, value: float) -> bool:
        if self.op == ">":
            return value <= self.threshold - self.hysteresis
        return value >= self.threshold + self.hysteresis


@dataclass(frozen=True)
class AlertEvent:
    device: str
    rule: Rule
    state: str  # "raised" | "cleared"
    value: float

    def to_dict(self) -> dict:
        return {
            "device": self.device,
            "rule": self.rule.name,
            "metric": self.rule.metric,
            "op": self.rule.op,
            "threshold": self.rule.threshold,
            "severity": self.rule.severity,
            "state": self.state,
            "value": self.value,
        }


DEFAULT_RULES = [
    Rule("temp_c", ">", 30.0, hysteresis=0.5, severity="critical"),
    Rule("temp_c", "<", 5.0, hysteresis=0.5, severity="warning"),
    Rule("humidity_pct", ">", 70.0, hysteresis=2.0, severity="warning"),
]


def rules_from_json(text: str | None) -> list[Rule]:
    """Parse ALERT_RULES, e.g. '[{"metric":"temp_c","op":">","threshold":30}]'."""
    if not text:
        return list(DEFAULT_RULES)
    return [Rule(**r) for r in json.loads(text)]


@dataclass
class AlertEngine:
    rules: list[Rule]
    _active: set[tuple[str, Rule]] = field(default_factory=set)

    def active(self) -> list[tuple[str, Rule]]:
        return sorted(self._active, key=lambda k: (k[0], k[1].name))

    def evaluate(self, device: str, reading: dict) -> list[AlertEvent]:
        events = []
        for rule in self.rules:
            value = reading.get(rule.metric)
            if value is None:
                continue
            key = (device, rule)
            if key not in self._active and rule.breached(value):
                self._active.add(key)
                events.append(AlertEvent(device, rule, "raised", value))
            elif key in self._active and rule.recovered(value):
                self._active.discard(key)
                events.append(AlertEvent(device, rule, "cleared", value))
        return events
