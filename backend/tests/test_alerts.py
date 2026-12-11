import pytest

from dashboard.alerts import DEFAULT_RULES, AlertEngine, Rule, rules_from_json


def run(engine, values, metric="temp_c"):
    return [(e.state, e.value) for v in values for e in engine.evaluate("d1", {metric: v})]


def test_raises_once_while_above_threshold():
    eng = AlertEngine([Rule("temp_c", ">", 30.0, hysteresis=0.5)])
    assert run(eng, [29.0, 30.5, 31.0, 32.0]) == [("raised", 30.5)]


def test_hysteresis_prevents_flapping_at_the_limit():
    eng = AlertEngine([Rule("temp_c", ">", 30.0, hysteresis=0.5)])
    events = run(eng, [30.1, 29.9, 30.1, 29.8, 30.2, 29.5])
    assert events == [("raised", 30.1), ("cleared", 29.5)]


def test_low_threshold_rule():
    eng = AlertEngine([Rule("temp_c", "<", 5.0, hysteresis=1.0)])
    assert run(eng, [6.0, 4.0, 5.5, 6.0]) == [("raised", 4.0), ("cleared", 6.0)]


def test_alerts_are_tracked_per_device():
    eng = AlertEngine([Rule("temp_c", ">", 30.0)])
    assert eng.evaluate("a", {"temp_c": 31.0})[0].device == "a"
    assert eng.evaluate("b", {"temp_c": 31.0})[0].device == "b"
    assert len(eng.active()) == 2


def test_missing_metric_is_ignored():
    eng = AlertEngine([Rule("humidity_pct", ">", 70.0)])
    assert eng.evaluate("d1", {"temp_c": 99.0}) == []


def test_event_dict_fields():
    (e,) = AlertEngine([Rule("humidity_pct", ">", 70.0, severity="critical")]).evaluate("d", {"humidity_pct": 80.0})
    assert e.to_dict() == {"device": "d", "rule": "humidity_pct > 70", "metric": "humidity_pct", "op": ">",
                           "threshold": 70.0, "severity": "critical", "state": "raised", "value": 80.0}


def test_rules_from_json_and_defaults():
    assert rules_from_json(None) == DEFAULT_RULES
    (r,) = rules_from_json('[{"metric": "temp_c", "op": "<", "threshold": 0}]')
    assert r.name == "temp_c < 0"


@pytest.mark.parametrize("kwargs", [
    {"metric": "co2", "op": ">", "threshold": 1},
    {"metric": "temp_c", "op": ">=", "threshold": 1},
    {"metric": "temp_c", "op": ">", "threshold": 1, "hysteresis": -1},
])
def test_invalid_rules_rejected(kwargs):
    with pytest.raises(ValueError):
        Rule(**kwargs)
