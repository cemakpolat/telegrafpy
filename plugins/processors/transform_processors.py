"""Small processors that reshape metrics, with the settings Telegraf uses for them"""
from datetime import datetime, timedelta, timezone as utc_offset
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo
from base import Metric, Processor


class RenameProcessor(Processor):
    """replace: list of {measurement | tag | field = "old", dest = "new"}"""

    def __init__(self, replace: List[Dict[str, str]]):
        self.rules = []
        for rule in replace:
            kinds = [k for k in ("measurement", "tag", "field") if k in rule]
            if len(kinds) != 1 or not rule.get("dest"):
                raise ValueError(f"rename: a rule needs dest and one of measurement, tag or field: {rule}")
            self.rules.append((kinds[0], rule[kinds[0]], rule["dest"]))

    def process(self, metrics: List[Metric]) -> List[Metric]:
        out = []
        for m in metrics:
            name, tags, fields = m.name, dict(m.tags), dict(m.fields)
            for kind, old, new in self.rules:
                if kind == "measurement":
                    name = new if name == old else name
                else:
                    values = tags if kind == "tag" else fields
                    if old in values:
                        values[new] = values.pop(old)
            out.append(Metric(name, tags, fields, m.timestamp))
        return out


class DefaultsProcessor(Processor):
    """fields: values for fields that are missing, None or blank"""

    def __init__(self, fields: Dict[str, Any]):
        self.fields = fields

    def process(self, metrics: List[Metric]) -> List[Metric]:
        def blank(value):
            return value is None or isinstance(value, str) and not value.strip()
        return [Metric(m.name, m.tags, {**m.fields, **{k: v for k, v in self.fields.items() if blank(m.fields.get(k))}},
                       m.timestamp) for m in metrics]


class EnumProcessor(Processor):
    """mapping: list of {field | tag = "name", value_mappings = {old = new}, dest, default}.
    Without dest the value is replaced; without default an unknown value stays as it is."""

    def __init__(self, mapping: List[Dict[str, Any]]):
        for rule in mapping:
            if ("field" in rule) == ("tag" in rule) or not isinstance(rule.get("value_mappings"), dict):
                raise ValueError(f"enum: a mapping needs value_mappings and one of field or tag: {rule}")
        self.mapping = mapping

    def process(self, metrics: List[Metric]) -> List[Metric]:
        out = []
        for m in metrics:
            tags, fields = dict(m.tags), dict(m.fields)
            for rule in self.mapping:
                values, name = (fields, rule["field"]) if "field" in rule else (tags, rule["tag"])
                if name not in values:
                    continue
                value = values[name]
                key = str(value).lower() if isinstance(value, bool) else str(value)  # TOML keys are text
                if key in rule["value_mappings"]:
                    new = rule["value_mappings"][key]
                elif "default" in rule:
                    new = rule["default"]
                else:
                    continue
                values[rule.get("dest", name)] = new if values is fields else str(new)
            out.append(Metric(m.name, tags, fields, m.timestamp))
        return out


class DateProcessor(Processor):
    """Adds the metric's time as text, e.g. the month, as a tag or a field"""

    def __init__(self, tag_key: Optional[str] = None, field_key: Optional[str] = None, date_format: str = "%Y-%m-%d",
                 date_offset: float = 0, timezone: str = "UTC"):
        """date_format: as in Python's strftime. date_offset: seconds. timezone: e.g. "Europe/Berlin" """
        if bool(tag_key) == bool(field_key):
            raise ValueError("date: set one of tag_key and field_key")
        self.tag_key, self.field_key, self.date_format = tag_key, field_key, date_format
        self.offset = timedelta(seconds=date_offset)
        self.zone = utc_offset.utc if timezone == "UTC" else ZoneInfo(timezone)

    def process(self, metrics: List[Metric]) -> List[Metric]:
        out = []
        for m in metrics:
            text = (datetime.fromtimestamp(m.timestamp, utc_offset.utc) + self.offset).astimezone(self.zone).strftime(
                self.date_format)
            out.append(Metric(m.name, {**m.tags, self.tag_key: text}, m.fields, m.timestamp) if self.tag_key
                       else Metric(m.name, m.tags, {**m.fields, self.field_key: text}, m.timestamp))
        return out


class PivotProcessor(Processor):
    """Turns a tag and a value into a field: sensor=temp value=3 becomes temp=3"""

    def __init__(self, tag_key: str, value_key: str):
        self.tag_key, self.value_key = tag_key, value_key

    def process(self, metrics: List[Metric]) -> List[Metric]:
        out = []
        for m in metrics:
            if self.tag_key in m.tags and self.value_key in m.fields:
                tags, fields = dict(m.tags), dict(m.fields)
                fields[tags.pop(self.tag_key)] = fields.pop(self.value_key)
                m = Metric(m.name, tags, fields, m.timestamp)
            out.append(m)
        return out


class CloneProcessor(Processor):
    """Adds a copy of every metric with another name or more tags"""

    def __init__(self, name_override: Optional[str] = None, name_prefix: str = "", name_suffix: str = "",
                 tags: Optional[Dict[str, str]] = None):
        self.name_override, self.name_prefix, self.name_suffix = name_override, name_prefix, name_suffix
        self.tags = tags or {}

    def process(self, metrics: List[Metric]) -> List[Metric]:
        return metrics + [Metric(self.name_prefix + (self.name_override or m.name) + self.name_suffix,
                                 {**m.tags, **self.tags}, dict(m.fields), m.timestamp) for m in metrics]
