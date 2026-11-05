import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from gameboost import sensors
from gameboost.ui.monitor_page import render, bar, spark


def test_parse_nvidia_smi():
    g = sensors.parse_nvidia_smi("NVIDIA RTX 5000 Ada, 62, 83, 1950, 2100, 78.40, 110.00, 4096, 16384\n")
    assert g["name"].startswith("NVIDIA") and g["temp"] == 62 and g["power"] == 78.4 and g["mem_total"] == 16384
    g = sensors.parse_nvidia_smi("X, 50, [N/A], 100, 200, [N/A], [N/A], 1, 2")
    assert g["util"] is None and g["power"] is None
    assert sensors.parse_nvidia_smi("") is None


def test_parse_extra():
    import json
    js = json.dumps({"lhm": [
        {"Name": "CPU Package", "SensorType": "Temperature", "Value": 71.0, "Identifier": "/intelcpu/0/temperature/16"},
        {"Name": "CPU Package", "SensorType": "Power", "Value": 28.5, "Identifier": "/intelcpu/0/power/0"},
        {"Name": "GPU Core", "SensorType": "Temperature", "Value": 40, "Identifier": "/gpu-nvidia/0/temperature/0"}],
        "bat": [{"ChargeRate": 0, "DischargeRate": 21500}]})
    e = sensors.parse_extra(js)
    assert e["cpu_temp"] == 71.0 and e["cpu_power"] == 28.5 and e["bat_watts"] == 21.5 and e["bat_charging"] is False
    assert sensors.parse_extra("garbage")["cpu_temp"] is None


def test_sampler_with_fakes():
    s = sensors.Sensors(gpu_reader=lambda exe: {"name": "G", "temp": 60, "util": 50, "clock": 1000, "clock_max": 2000,
                                                "power": 50, "power_limit": 100, "mem_used": 1, "mem_total": 2},
                        extra_reader=lambda: {"cpu_temp": 55, "cpu_power": 15, "bat_watts": None, "bat_charging": None},
                        freq_reader=lambda: (3000.0, 4000.0))
    d = s.sample()
    assert d["cpu_clock"] == 3000 and d["cpu_temp"] == 55 and list(s.hist["gpu_temp"]) == [60]


def test_render_handles_missing_everything():
    html = render({"gpu": None, "cpu_util": 10.0}, {k: [] for k in ("gpu_temp", "gpu_util", "cpu_util", "gpu_power")})
    assert "CPU" in html and "н/д" in html
    assert len(bar(50, 100, 10)) == 10 and spark([0, 50, 100]) == "▁▄█"
