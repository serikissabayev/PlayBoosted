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
    assert "CPU" in html and "н/д" not in html                 # чего нет, того не показываем вовсе
    for absent in ("GPU", "NVIDIA", "nvidia-smi", "LibreHardwareMonitor", "БАТАРЕЯ", "батареи нет"):
        assert absent not in html
    assert len(bar(50, 100, 10)) == 10 and spark([0, 50, 100]) == "▁▄█"


def test_render_radeon_shows_only_what_driver_gives():
    g = {"name": "AMD Radeon RX 580 Series", "temp": 58.0, "util": 41.0, "clock": 1340.0, "clock_max": 1366,
         "power": 92.0, "power_limit": 185.0, "mem_used": None, "mem_total": None}
    hist = {k: [] for k in ("gpu_temp", "gpu_util", "cpu_util", "gpu_power")}
    html = render({"gpu": g, "cpu_util": 5.0, "bat_percent": None}, hist)
    assert "AMD Radeon RX 580 Series" in html and "58 °C" in html and "41 %" in html and "92.0 W" in html
    assert "NVIDIA" not in html and "Память" not in html and "н/д" not in html and "БАТАРЕЯ" not in html


def test_gpuinfo_vendor_and_order(monkeypatch):
    from gameboost import gpuinfo
    assert gpuinfo.vendor_of(r"PCI\VEN_1002&DEV_67DF") == "AMD" and gpuinfo.vendor_of("0x10de") == "NVIDIA"
    monkeypatch.setattr(gpuinfo.sys, "platform", "win32")
    monkeypatch.setattr(gpuinfo, "_windows", lambda: [{"name": "Intel UHD Graphics 630", "vendor": "Intel", "primary": True},
                                                       {"name": "Radeon RX 580 Series", "vendor": "AMD", "primary": False}])
    gpus = gpuinfo.detect(refresh=True)
    assert gpus[0]["vendor"] == "AMD" and gpuinfo.label() == "AMD Radeon RX 580 Series"
    monkeypatch.setattr(gpuinfo, "_windows", lambda: [{"name": "NVIDIA RTX 5000 Ada Generation Laptop GPU",
                                                       "vendor": "NVIDIA", "primary": True}])
    gpuinfo.detect(refresh=True)
    assert gpuinfo.label() == "NVIDIA RTX 5000 Ada Generation Laptop GPU"      # без «NVIDIA NVIDIA»
    gpuinfo.detect(refresh=True) if False else None
    gpuinfo._CACHE = None


def test_gpuinfo_linux_sysfs(tmp_path, monkeypatch):
    from gameboost import gpuinfo
    for i, (vid, name) in enumerate((("0x8086", None), ("0x1002", "Radeon RX 580 Series"))):
        d = tmp_path / f"card{i}" / "device"
        d.mkdir(parents=True)
        (d / "vendor").write_text(vid + "\n")
        if name:
            (d / "product_name").write_text(name + "\n")
    monkeypatch.setattr(gpuinfo, "_lspci_names", lambda: {})
    gpus = gpuinfo._linux(str(tmp_path))
    assert {"name": "Radeon RX 580 Series", "vendor": "AMD", "primary": False} in gpus
    assert any(g["vendor"] == "Intel" and g["name"] == "Intel Graphics" for g in gpus)


def test_gpu_reader_radeon_windows(monkeypatch):
    from gameboost import amd, gpuinfo
    from tests.test_amd import FakeAdl
    a = amd.AdlOdn(FakeAdl())
    monkeypatch.setattr(amd, "adl", lambda: a)
    monkeypatch.setattr(gpuinfo.sys, "platform", "win32")
    monkeypatch.setattr(gpuinfo, "main_gpu", lambda: {"name": "Radeon RX 580 Series", "vendor": "AMD", "primary": True})
    monkeypatch.setattr(gpuinfo, "label", lambda: "AMD Radeon RX 580 Series")
    r = gpuinfo.GpuReader(None)
    monkeypatch.setattr(r, "_total_util_windows", lambda: 33.0)
    d = r.read()
    assert d["name"] == "AMD Radeon RX 580 Series" and d["temp"] == 61 and d["power"] == 92
    assert d["power_limit"] == 185 and d["clock_max"] == 1366


def test_overlay_hides_unknown(monkeypatch):
    from gameboost.ui.overlay import format_lines
    lines = format_lines({"available": False}, {"gpu": {"temp": 60.0}}, None, False)
    assert lines == ["GPU t°  60°C"]                          # ни «нужен PresentMon», ни «Разгон выкл», ни «—»
