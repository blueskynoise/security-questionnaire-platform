"""Composition root: the one place that connects format adapters to the core (11 §2)."""

from __future__ import annotations

from sqp.core.format_port import REGISTRY, register


def register_adapters() -> None:
    from sqp.formats.csv.adapter import CsvAdapter

    if "csv" not in REGISTRY:
        register(CsvAdapter())
