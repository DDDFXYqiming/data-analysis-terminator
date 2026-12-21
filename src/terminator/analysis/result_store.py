from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from terminator import __version__
from terminator.analysis.cache_contract import receipt_scope
from terminator.analysis.metrics._query_plan import required_definitions
from terminator.business_rules import rule_revision
from terminator.config.schema import MetricRequirements
from terminator.data.revisions import atomic_write, digest, revision, storage
from terminator.data.source import local
from terminator.logger import get_logger

_MAX_BYTES = 64 * 1024**2
_WRITE_LOCK = Lock()
_FORMAL = "completed-deterministic-v1"
_CANVAS = "verified-canvas-v3"
# A deliberately small local set with known input binding and aggregate output.
# Unknown modules, rule overlays and auxiliary data use the older whole-run proof.
_LOCAL_AGGREGATES = frozenset(("aggregate", "count_total", "date_histogram", "terms_distribution",
                               "metric_formula", "result_projection", "rank_movement"))


@dataclass(frozen=True)
class ResultKey:
    legacy: str
    canvas: str | None
    metric_proofs: tuple[tuple[str, str], ...] = ()


def deterministic_results(metrics, required, results):
    """Keep completed independent statistics, never model or raw sample results."""
    from terminator.analysis.metrics._llm_usage import metric_uses_llm
    from terminator.analysis.metrics.execution import reusable_result

    accepted = {}
    for mid, metric in required_definitions(required, metrics).items():
        data = results.get(mid)
        if (reusable_result(data)
                and metric.module not in ("sample_records", "source_detail")
                and not metric_uses_llm({**metric.params, "module": metric.module})
                and all(dep in accepted for dep in metric.inputs.values())):
            accepted[mid] = data
    return accepted


def _dependencies(value):
    if isinstance(value, list):
        for item in value:
            yield from _dependencies(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, str) and item and (str(key).endswith("_path") or key == "labeled_result"):
                path = Path(item)
                if path.is_file():
                    sha = hashlib.sha256()
                    with path.open("rb") as source:
                        for block in iter(lambda: source.read(1024**2), b""):
                            sha.update(block)
                    yield str(path.resolve()), sha.hexdigest()
                else:
                    yield item, None
            else:
                yield from _dependencies(item)


class ResultStore:
    def __init__(self, target, cfg, required: MetricRequirements, settings):
        self.target = Path(target)
        self.path = storage(self.target) / "preview.json"
        self.formal_index = self.path.with_name("formal-metric-proof.json")
        self.mixed_report = self.path.with_name("mixed-es-report.json")
        self.cfg = cfg
        self.data = cfg["data"]
        self.metrics = cfg["metrics"]
        self.settings = settings
        self.required = required

    def key(self, *, snapshot=None, aux_snapshot=None, pinned=False, rule_stamp=None, evidence_pins=None):
        try:
            version = revision(self.target, self.data, self.settings)
            if not version:
                return None
            auxiliary = None
            if local(self.data):
                from terminator.data.link_sources import auxiliary_current
                if snapshot and snapshot.path.name != version[1]:
                    return None
                aux = auxiliary_current(self.target, self.data)
                auxiliary = aux.path.name if aux else None
                if pinned and auxiliary != (aux_snapshot.path.name if aux_snapshot else None):
                    return None
            rules = rule_revision(self.target) if rule_stamp is None else rule_stamp
            if not isinstance(rules, str):
                return None
            metrics = self.metrics
            items = metrics.get("metrics", [])
            definitions = required_definitions(self.required.ids, items)
            producer = receipt_scope(definitions)
            fixed_versions = set()
            if local(self.data):
                from terminator.data.link_sources import auxiliary_at_version

                pin_fields = {"lookup_reconcile": "lookup_auxiliary_version", "classification_review": "review_aux_version"}
                fixed_versions = {
                    item[pin_fields[item["module"]]] for item in items
                    if item.get("id") in definitions and item.get("module") in pin_fields
                    and type(item.get(pin_fields[item["module"]])) is int
                }
                fixed_aux = [
                    (v, auxiliary_at_version(self.target, self.data, v).path.name) for v in sorted(fixed_versions)
                ]
            if producer:
                selected = sorted((item for item in items if item["id"] in definitions), key=lambda item: item["id"])
                metrics = {**metrics, "metrics": selected}
            inputs = [
                str(self.target.resolve()), self.data, metrics, self.required.bindings if producer else self.required.ids, rules,
                self.settings.model_dump(mode="json"), version, auxiliary,
                list(_dependencies([self.data, metrics])),
            ]
            if fixed_versions:
                inputs.append({"fixedAuxiliaryVersions": fixed_aux})
            from terminator.data import auxiliary_evidence

            evidence = auxiliary_evidence.freeze(
                self.target, self.data, (item for item in items if item.get("id") in definitions),
                origin=None if local(self.data) else auxiliary_evidence.connection_stamp(self.settings))
            if evidence:
                expected_evidence = {ref: (evidence_pins or {}).get(ref) for ref in evidence}
                if evidence_pins is not None and auxiliary_evidence.stamp(evidence) != auxiliary_evidence.stamp(expected_evidence):
                    return None
                inputs.append({"auxiliaryEvidence": auxiliary_evidence.stamp(evidence)})

            if rules and local(self.data):
                from terminator.business_rule_subtable import registered_blocks

                inputs.append(sorted((section, block["business_sample_id"], block.get("metric"))
                                     for section, block, _ in registered_blocks(self.cfg)))
            legacy = digest([__version__, *inputs])
            if producer is None:
                return ResultKey(legacy, None)
            implementation, aggregate_only = producer
            canvas = digest([_CANVAS, implementation, None if aggregate_only else __version__, *inputs])
            metric_proofs = {}
            if ("shared_thresholds" not in self.metrics and local(self.data)
                    and not rules and auxiliary is None and not fixed_versions):
                scope = digest(["local-formal-v1", str(self.target.resolve()), implementation, self.data,
                                self.settings.model_dump(mode="json"), version, rules,
                                {name: value for name, value in self.metrics.items() if name != "metrics"},
                                list(_dependencies(self.data))])
                for mid, item in definitions.items():
                    if item.module not in _LOCAL_AGGREGATES or not set(item.inputs.values()) <= metric_proofs.keys():
                        continue
                    metric_proofs[mid] = digest([
                        scope, mid, item.module, item.params, item.inputs,
                        {dep: metric_proofs[dep] for dep in item.inputs.values()}, list(_dependencies(item.params)),
                    ])
            return ResultKey(legacy, canvas, tuple(metric_proofs.items()))
        except Exception:
            get_logger().info("无法核对取数依据，跳过结果复用")
            return None

    def load(self, key, *, allow_checkpoint=False):
        result, _ = self.load_stamped(key, allow_checkpoint=allow_checkpoint)
        return result

    def load_stamped(self, key, *, allow_checkpoint=False):
        """A timestamp is attached only to a verified complete canvas receipt."""
        if not key:
            return None, None
        try:
            if self.path.resolve() != self.path:
                return None, None
            with self.path.open("rb") as stream:
                header = stream.readline(131)
                if header.endswith(b"\n"):
                    proof = header[:-1].split(b" ")
                else:
                    return None, None
                legacy = proof == [key.legacy.encode()]
                canvas = (len(proof) == 2 and len(proof[0]) == 64 and key.canvas
                          and proof[1] == key.canvas.encode())
                if not (legacy or canvas):
                    return None, None
                checksum = stream.readline(66)
                content = stream.read(_MAX_BYTES + 1)
                created_at = os.fstat(stream.fileno()).st_mtime
            if len(content) > _MAX_BYTES or hashlib.sha256(content).hexdigest().encode() + b"\n" != checksum:
                return None, None
            results = json.loads(content)
            if (isinstance(results, dict) and all(isinstance(v, dict) for v in results.values())
                    and set(self.required.ids).issubset(results)):
                return results, created_at
            if (legacy and allow_checkpoint and isinstance(results, list) and len(results) == 2
                    and results[0] == _FORMAL and isinstance(results[1], dict)):
                return deterministic_results(self.metrics.get("metrics", []), self.required.ids, results[1]), None
        except (OSError, TypeError, ValueError, KeyError, RecursionError):
            pass
        return None, None

    def _indexed_payload(self):
        # Do not serve an unverified whole-run hit: the caller checks the
        # content checksum and the separate current proof for each reused metric.
        if self.path.resolve() != self.path:
            return None, {}
        with self.path.open("rb") as stream:
            stream.readline(131)
            checksum = stream.readline(66)
            body = stream.read(_MAX_BYTES + 1)
        if len(body) > _MAX_BYTES or hashlib.sha256(body).hexdigest().encode() + b"\n" != checksum:
            return None, {}
        payload = json.loads(body)
        if isinstance(payload, list) and len(payload) == 2 and payload[0] == _FORMAL:
            payload = payload[1]
        return checksum.decode().strip(), payload if isinstance(payload, dict) else {}

    def _load_formal(self, key):
        if not key or not key.metric_proofs or self.formal_index.resolve() != self.formal_index:
            return {}
        try:
            with self.formal_index.open("rb") as stream:
                body = stream.read(256 * 1024 + 1)
            if len(body) > 256 * 1024:
                return {}
            receipt = json.loads(body)
            if not (isinstance(receipt, dict) and isinstance(proofs := receipt.get("metrics"), dict)):
                return {}
            checksum, records = self._indexed_payload()
            if checksum is None or checksum != receipt.get("content"):
                return {}
            verified = {mid: records[mid] for mid, stamp in key.metric_proofs
                        if mid in records and stamp == proofs.get(mid)}
            return deterministic_results(self.metrics.get("metrics", []), self.required.ids, verified)
        except (OSError, TypeError, ValueError, RecursionError):
            return {}

    def load_for_analysis(self, key, *, allow_checkpoint=False):
        results = self.load(key, allow_checkpoint=allow_checkpoint)
        if allow_checkpoint and results is None:
            results = self._load_formal(key) or None
        if results is None:
            return None
        # The persisted canvas has presentation-only rule projections. The
        # formal run resolves them again for its current approved rule scope.
        return {
            metric: {name: value for name, value in result.items()
                     if name not in ("businessRanking", "businessSubtables")}
            for metric, result in results.items()
        }

    def resume_count(self):
        if not self.path.is_file():
            return 0
        try:
            results = self.load_for_analysis(self.key(), allow_checkpoint=True) or {}
            return len(deterministic_results(self.metrics.get("metrics", []), self.required.ids, results))
        except (OSError, TypeError, ValueError, KeyError, RecursionError):
            return 0

    def save(self, key, results):
        if key and results and set(self.required.ids).issubset(results):
            return self._write(key, results, formal=False)

    def save_checkpoint(self, key, results):
        if not key:
            return
        try:
            statistics = deterministic_results(self.metrics.get("metrics", []), self.required.ids, results)
            if statistics:
                self._write(key, [_FORMAL, statistics], formal=True)
                self._save_formal_index(key, statistics)
        except (OSError, TypeError, ValueError, KeyError, RecursionError):
            get_logger().info("本次正式指标不适合保留复用检查点")

    def load_mixed(self, key, plan, source):
        if not key.canvas or not source:
            return None
        try:
            if self.mixed_report.resolve() != self.mixed_report:
                return None
            with self.mixed_report.open("rb") as f:
                checksum, body = f.readline(66), f.read(_MAX_BYTES + 1)
            if len(body) > _MAX_BYTES or hashlib.sha256(body).hexdigest().encode() + b"\n" != checksum:
                return None
            payload = json.loads(body)
            if (not isinstance(payload, dict)
                    or payload.get("proof") != ["mixed-es-v1", key.canvas, plan, source]):
                return None
            return payload.get("statistics")
        except (OSError, TypeError, ValueError, RecursionError):
            return None

    def save_mixed(self, key, plan, source, statistics, verify):
        if not key.canvas or not source:
            return
        try:
            content = json.dumps({"proof": ["mixed-es-v1", key.canvas, plan, source], "statistics": statistics},
                                 ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
            if len(content) > _MAX_BYTES or json.loads(content)["statistics"] != statistics:
                get_logger().info("ES mixed receipt not sealed: statistics are not a bounded JSON round trip")
                return
            checksum = hashlib.sha256(content).hexdigest().encode()
            with _WRITE_LOCK:
                # Revalidate just before replacing the single complete group.
                # Interrupted preparation leaves any previous envelope intact.
                if verify():
                    atomic_write(self.mixed_report, checksum, b"\n", content)
                    get_logger().info("ES mixed receipt sealed: %d metrics", len(statistics))
                else:
                    get_logger().info("ES mixed receipt not sealed: source version, authorization or plan changed")
        except (OSError, TypeError, ValueError, KeyError, RecursionError):
            get_logger().info("未留存本次 ES 混合统计回执")

    def _save_formal_index(self, key, statistics):
        if not key.metric_proofs:
            return
        with _WRITE_LOCK:
            if self.key() != key:
                return
            checksum, records = self._indexed_payload()
            if checksum is None:
                return
            proofs = {mid: stamp for mid, stamp in key.metric_proofs
                      if mid in statistics and mid in records and statistics[mid] == records[mid]}
            if not proofs:
                return
            # A small proof index references the existing one-slot cache. It
            # stores no duplicate values, snapshots, samples, or model text.
            body = json.dumps({"content": checksum, "metrics": proofs}, ensure_ascii=False).encode()
            if len(body) <= 256 * 1024:
                atomic_write(self.formal_index, body)

    def _write(self, key, results, *, formal):
        if not key:
            return
        try:
            content = json.dumps(results, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
            if len(content) > _MAX_BYTES or json.loads(content) != results:
                return
            with _WRITE_LOCK:
                if self.key() != key:
                    return
                # One slot only. Do not displace a compatible full canvas with a partial checkpoint.
                if formal and self.load(key) is not None:
                    return
                checksum = hashlib.sha256(content).hexdigest().encode()
                # If implementation provenance is unavailable, keep the old
                # same-release-only receipt. Never mint cross-release proof.
                first_line = key.legacy if formal or not key.canvas else f"{key.legacy} {key.canvas}"
                atomic_write(self.path, first_line.encode(), b"\n", checksum, b"\n", content)
                stamped = self.path.stat().st_mtime
            if formal:
                get_logger().info("Checkpointed %d completed deterministic report metrics", len(results[1]))
            else:
                get_logger().info("Saved %d preview metrics for reuse", len(results))
                return stamped
        except (TypeError, ValueError, OSError, RecursionError):
            get_logger().info("结果仅保留在当前进程内")
