from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from terminator.config.schema import MetricDefinition


@runtime_checkable
class MetricModule(Protocol):

    module: str
    PARAM_KEYS: tuple[str, ...]

    def build_query(self, definition: MetricDefinition, context: dict[str, Any]) -> dict[str, Any] | None:
        ...

    def normalize(self, definition: MetricDefinition, response: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        ...

