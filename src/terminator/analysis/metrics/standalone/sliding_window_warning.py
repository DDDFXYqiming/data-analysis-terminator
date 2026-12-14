from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from typing import Any

from terminator.analysis.metrics.standalone._samples import sample_fields, sample_source
from terminator.config.schema import MetricDefinition


class Module:
    module = "sliding_window_warning"
    PARAM_KEYS = (
        "sample_fields",
        "dedup_minutes",
        "fetch_size",
        "label_field",
        "orange_threshold",
        "red_threshold",
        "time_field",
        "top_n",
        "window_minutes",
        "yellow_threshold",
    )

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any]:
        fetch_size = int(definition.params.get("fetch_size", 5000))
        time_field = str(definition.params.get("time_field", "timestamp"))
        label_field = str(definition.params.get("label_field", "subcategory"))
        return {
            "size": fetch_size,
            "query": dict(context.get("query") or {"match_all": {}}),
            "sort": [{time_field: {"order": "asc"}}],
            "_source": [time_field, label_field, *sample_fields(definition.params).values()],
        }

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        hits = response.get("hits", {}).get("hits", [])
        params = {k: v for k, v in definition.params.items() if k not in ("module",)}

        window_minutes = int(params.get("window_minutes", 30))
        yellow_threshold = int(params.get("yellow_threshold", 5))
        orange_threshold = int(params.get("orange_threshold", 20))
        red_threshold = int(params.get("red_threshold", 50))
        dedup_minutes = int(params.get("dedup_minutes", 5))
        top_n = int(params.get("top_n", 3))
        time_field = str(params.get("time_field", "timestamp"))
        label_field = str(params.get("label_field", "subcategory"))

        fields = sample_fields(params)
        records = []
        for hit in hits:
            source = hit.get("_source", {})
            time_str = source.get(time_field)
            if not time_str:
                continue
            try:
                dt = datetime.fromisoformat(str(time_str).replace("Z", "+00:00"))
            except (ValueError, TypeError):
                continue

            label_val = source.get(label_field, "")
            if isinstance(label_val, list):
                label_val = label_val[0] if label_val else ""

            source = sample_source(source, fields)
            sample = (
                source.get("excerpt")
                or source.get("action")
                or source.get("reply")
                or source.get("content", "")
            )
            if isinstance(sample, list):
                sample = sample[0] if sample else ""

            records.append({
                "dt": dt,
                "label": str(label_val).strip(),
                "sample": str(sample)[:200],
                "record_id": source.get("record_id", ""),
            })

        events = []
        for i, rec in enumerate(records):
            window_start = rec["dt"] - timedelta(minutes=window_minutes)
            count = 0
            for j in range(i, -1, -1):
                if records[j]["dt"] < window_start:
                    break
                if records[j]["label"] == rec["label"]:
                    count += 1

            level = None
            if count >= red_threshold:
                level = "red"
            elif count >= orange_threshold:
                level = "orange"
            elif count >= yellow_threshold:
                level = "yellow"

            if level:
                events.append({
                    "trigger_time": rec["dt"].isoformat(),
                    "secondary_label": rec["label"],
                    "level": level,
                    "count": count,
                    "record_id": rec["record_id"],
                    "samples": [rec["sample"]],
                })

        deduped = []
        for event in events:
            if not deduped:
                deduped.append(event)
                continue
            last = deduped[-1]
            if event["secondary_label"] == last["secondary_label"] and event["level"] == last["level"]:
                try:
                    t1 = datetime.fromisoformat(event["trigger_time"])
                    t2 = datetime.fromisoformat(last["trigger_time"])
                    if abs((t1 - t2).total_seconds()) <= dedup_minutes * 60:
                        continue
                except (ValueError, TypeError):
                    pass
            deduped.append(event)

        summary = {"yellow": 0, "orange": 0, "red": 0, "total": 0}
        for event in deduped:
            summary[event["level"]] += 1
            summary["total"] += 1

        label_counts = Counter(e["secondary_label"] for e in deduped)
        top_events = [
            {"secondary_label": label, "trigger_count": count}
            for label, count in label_counts.most_common(top_n)
        ]

        return {
            "id": definition.id,
            "summary": summary,
            "events": deduped,
            "top_events": top_events,
            "params": params,
        }

