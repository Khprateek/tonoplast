"""Git-versioned YAML rule packs for column aliases, UOM synonyms, and reason-code taxonomies.

Default Community rule packs live in ``src/tonoplast/rules/`` and load automatically.
Custom ERP or plant profiles can be layered on top via ``TONOPLAST_RULE_PACKS`` (files or
directories, ``os.pathsep``-separated) or ``load_rule_packs(...)`` without editing Python source::

    version: 1
    name: acme-sap-profile
    column_aliases:
      PURCHASE_ORDER_LINES:
        po_number: ["Beleg", "Einkaufsbeleg"]
    uom_synonyms:
      STK: EA

Built-in aliases, UOM synonyms, and reason codes keep priority over custom additions.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import List

import yaml

from tonoplast.engine.harmonizer import REASON_CODE_TAXONOMY, UOM_SYNONYM_MAP
from tonoplast.engine.paths import resolve_rules_dir
from tonoplast.engine.rule_schema import SUPPORTED_RULE_PACK_VERSIONS, ReasonCodeSpec, RulePack


def apply_rule_pack(pack: RulePack) -> None:
    """Append pack column aliases (normalized, de-duplicated, lowest priority), UOM synonyms, and reason codes."""
    if pack.column_aliases:
        from tonoplast.ingestion.loader import TABLE_SCHEMAS, _normalize_header

        for table, cols in pack.column_aliases.items():
            aliases = TABLE_SCHEMAS[table.upper()]["aliases"]
            for col, extra in cols.items():
                current = aliases.setdefault(col, [col])
                for al in extra:
                    norm = _normalize_header(al)
                    if norm and norm not in current:
                        current.append(norm)
    for raw, target in pack.uom_synonyms.items():
        UOM_SYNONYM_MAP.setdefault(str(raw).strip().upper(), str(target).strip().upper())
    for code, spec in pack.reason_codes.items():
        REASON_CODE_TAXONOMY.setdefault(code, spec.model_dump())


def load_rule_pack(path: str | Path) -> RulePack:
    """Parse, validate, and apply one YAML rule pack file."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    pack = RulePack.model_validate(data)
    apply_rule_pack(pack)
    return pack


def load_rule_packs(paths: str | Path | List[str | Path]) -> List[RulePack]:
    """Load rule pack files, or every ``*.yml`` / ``*.yaml`` in given directories (sorted by name)."""
    if isinstance(paths, (str, Path)):
        paths = [p for p in str(paths).split(os.pathsep) if p.strip()]
    packs: List[RulePack] = []
    for entry in paths:
        p = Path(entry).expanduser()
        files = sorted([*p.glob("*.yml"), *p.glob("*.yaml")]) if p.is_dir() else [p]
        packs.extend(load_rule_pack(f) for f in files)
    return packs


def load_bundled_rule_packs() -> List[RulePack]:
    """Load the Community default YAML rule packs shipped under ``src/tonoplast/rules/``."""
    rules_dir = resolve_rules_dir()
    return load_rule_packs([rules_dir]) if rules_dir.is_dir() else []


def load_env_rule_packs() -> List[RulePack]:
    """Load packs from ``TONOPLAST_RULE_PACKS``; a broken pack fails loudly rather than being skipped."""
    raw = os.getenv("TONOPLAST_RULE_PACKS", "")
    return load_rule_packs(raw) if raw.strip() else []
