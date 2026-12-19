"""Registry of generated pseudo-component properties.

``Stream.comp`` is a plain ``dict[str, float]`` and must stay serializable, so
generated pseudo-components carry their properties here, keyed by name. The
default lumped engine never populates the registry; only the rigorous provider
path registers and resolves assay cuts.
"""
from __future__ import annotations

from typing import Iterable

from .assay import PseudoComponent

_PSEUDO_COMPONENTS: dict[str, PseudoComponent] = {}


def register_pseudo_components(pcs: Iterable[PseudoComponent]) -> None:
    """Register generated cuts. Conflicting re-registration is rejected so a
    name can never silently change meaning inside a run."""
    for pc in pcs:
        existing = _PSEUDO_COMPONENTS.get(pc.name)
        if existing is not None and existing != pc:
            raise ValueError(
                f"pseudo-component {pc.name!r} already registered with different properties")
        _PSEUDO_COMPONENTS[pc.name] = pc


def lookup_pseudo_component(name: str) -> PseudoComponent | None:
    return _PSEUDO_COMPONENTS.get(name)


def clear_registry() -> None:
    """Drop every registered component. Intended for tests."""
    _PSEUDO_COMPONENTS.clear()
