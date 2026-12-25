from base import Metric,Processor
from typing import Optional, List
from filter import Filter


class Add_tagProcessor(Processor):
    def __init__(self, key: str, value: str, namepass=None, namedrop=None, tagpass=None, tagdrop=None,
                 namespace: Optional[str] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None):
        self.key = key
        self.value = value
        self.filter = Filter(namepass, namedrop, tagpass, tagdrop)
        self.namespace = namespace
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

    def process(self, metrics: list[Metric]) -> list[Metric]:
        processed_metrics = []
        for metric in metrics:
            if self.filter.filter_metric(metric):
                metric.tags[self.key] = self.value
            processed_metrics.append(metric)
        return processed_metrics