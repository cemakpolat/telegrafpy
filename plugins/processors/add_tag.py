from base import Metric,Processor
from typing import Dict, Optional, List
from filter import Filter


class Add_tagProcessor(Processor):
    def __init__(self, key: Optional[str] = None, value: Optional[str] = None,
                 namepass=None, namedrop=None, tagpass=None, tagdrop=None,
                 namespace: Optional[str] = None,
                 fielddrop: Optional[List[str]] = None,
                 fieldpass: Optional[List[str]] = None,
                 tags: Optional[Dict[str, str]] = None):
        if (key is None) != (value is None):
            raise ValueError("add_tag: 'key' and 'value' must be given together")
        if key is None and not tags:
            raise ValueError("add_tag: give 'key' and 'value', or a 'tags' table")
        self.key = key
        self.value = value
        self.tags = dict(tags or {})
        if key is not None:
            self.tags[key] = value
        self.filter = Filter(namepass, namedrop, tagpass, tagdrop)
        self.namespace = namespace
        self.fielddrop = fielddrop
        self.fieldpass = fieldpass

    def process(self, metrics: list[Metric]) -> list[Metric]:
        processed_metrics = []
        for metric in metrics:
            if self.filter.filter_metric(metric):
                metric.tags.update(self.tags)
            processed_metrics.append(metric)
        return processed_metrics
