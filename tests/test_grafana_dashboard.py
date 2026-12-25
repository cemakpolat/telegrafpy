"""The dashboard that Compose starts must ask for data that the inputs really write"""
import json
import re
from pathlib import Path

from plugins.inputs.cpu_input import CPUInputPlugin
from plugins.inputs.disk_input import DiskInputPlugin
from plugins.inputs.network_input import NetworkInputPlugin
from plugins.inputs.ram_input import RAMInputPlugin

DASHBOARD = Path(__file__).parent.parent / "grafana/provisioning/dashboards/system.json"


def test_dashboard_fields_exist():
    written = {}
    for plugin in (CPUInputPlugin(), RAMInputPlugin(), DiskInputPlugin(), NetworkInputPlugin()):
        for metric in plugin.gather():
            written.setdefault(metric.name, set()).update(metric.fields)
    asked = set()
    for panel in json.loads(DASHBOARD.read_text(encoding="utf-8"))["panels"]:
        query = panel["targets"][0]["query"]
        name = re.search(r'r\._measurement == "(\w+)"', query).group(1)
        fields = set(re.findall(r'r\._field == "(\w+)"', query))
        assert fields and fields <= written[name], panel["title"]
        asked.add(name)
    assert asked == {"cpu", "ram", "disk", "network"}
