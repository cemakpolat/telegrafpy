from base import Metric, OutputPlugin
from typing import Optional, List
from filter import Filter


class ConsoleOutputPlugin(OutputPlugin):
    def __init__(self, namepass=None, namedrop=None, tagpass=None, tagdrop=None,
                 namespace: Optional[str] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        self.filter = Filter(namepass, namedrop, tagpass, tagdrop)
        self.namespace = namespace
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

    def write(self, metrics: list[Metric]):
        for metric in metrics:
            if self.filter.filter_metric(metric):
                # Format tags and fields as key-value pairs
                tags_str = ", ".join(f"{k}={v}" for k, v in metric.tags.items())
                fields_str = ", ".join(f"{k}={v}" for k, v in metric.fields.items())
                print(
                    f"Metric(name={metric.name}, tags={{{tags_str}}}, fields={{{fields_str}}}, timestamp={metric.timestamp})")
