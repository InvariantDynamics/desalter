"""Deterministic JSON Schema export for refinery integration contracts."""

from __future__ import annotations

import json
from pathlib import Path

from ..analytics.contracts import ANALYTICS_SCHEMA_MODELS
from ..dcs.contracts import DCS_SCHEMA_MODELS
from ..oracle.models import ORACLE_SCHEMA_MODELS
from .contracts import SCHEMA_MODELS


def schema_filename(model_name: str) -> str:
    chars: list[str] = []
    for index, char in enumerate(model_name):
        if char.isupper() and index:
            chars.append("_")
        chars.append(char.lower())
    return f"{''.join(chars)}.v1.schema.json"


def rendered_schemas() -> dict[str, str]:
    return {
        schema_filename(model.__name__): json.dumps(
            model.model_json_schema(),
            indent=2,
            sort_keys=True,
        )
        + "\n"
        for model in (*SCHEMA_MODELS, *DCS_SCHEMA_MODELS, *ANALYTICS_SCHEMA_MODELS,
                      *ORACLE_SCHEMA_MODELS)
    }


def export_schemas(output_dir: Path, *, check: bool = False) -> tuple[Path, ...]:
    rendered = rendered_schemas()
    paths = tuple(output_dir / filename for filename in sorted(rendered))
    if check:
        mismatches = [
            path
            for path in paths
            if not path.is_file() or path.read_text(encoding="utf-8") != rendered[path.name]
        ]
        if mismatches:
            joined = ", ".join(str(path) for path in mismatches)
            raise ValueError(f"generated schemas are missing or stale: {joined}")
        return paths

    output_dir.mkdir(parents=True, exist_ok=True)
    for path in paths:
        path.write_text(rendered[path.name], encoding="utf-8")
    return paths
