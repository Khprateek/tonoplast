"""Versioned Pydantic schema for Tonoplast Community YAML rule packs."""

from __future__ import annotations

from typing import Dict, List, Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

SUPPORTED_RULE_PACK_VERSIONS = {1}


class ReasonCodeSpec(BaseModel):
    """Metadata for one reconciliation, AP audit, or SKU-resolution reason code."""

    model_config = ConfigDict(extra="forbid")

    category: Literal["triage", "ap", "sku_resolution", "ingestion"]
    severity: Literal["info", "warning", "critical"] = "warning"
    description: str
    action_hint: str = ""

    @field_validator("description")
    @classmethod
    def _check_description(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Reason code description must be non-empty")
        return cleaned

    @field_validator("action_hint")
    @classmethod
    def _clean_hint(cls, v: str) -> str:
        return v.strip()


class RulePack(BaseModel):
    """Validated rule pack for column aliases, UOM synonyms, and mismatch reason codes."""

    model_config = ConfigDict(extra="forbid")

    version: int = 1
    name: str
    column_aliases: Dict[str, Dict[str, List[str]]] = {}
    uom_synonyms: Dict[str, str] = {}
    reason_codes: Dict[str, ReasonCodeSpec] = {}

    @field_validator("version")
    @classmethod
    def _check_version(cls, v: int) -> int:
        if v not in SUPPORTED_RULE_PACK_VERSIONS:
            raise ValueError(
                f"Unsupported rule pack version {v}; supported: {sorted(SUPPORTED_RULE_PACK_VERSIONS)}"
            )
        return v

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Rule pack name must be non-empty")
        return cleaned

    @field_validator("uom_synonyms")
    @classmethod
    def _check_uom_synonyms(cls, v: Dict[str, str]) -> Dict[str, str]:
        normalized: Dict[str, str] = {}
        for raw, target in v.items():
            norm_raw = raw.strip().upper()
            norm_target = target.strip().upper()
            if not norm_raw or not norm_target:
                raise ValueError(f"UOM synonym entries must be non-empty ({raw!r}: {target!r})")
            if norm_raw in normalized and normalized[norm_raw] != norm_target:
                raise ValueError(f"Conflicting UOM synonym '{norm_raw}' in rule pack")
            normalized[norm_raw] = norm_target
        return normalized

    @field_validator("reason_codes")
    @classmethod
    def _check_reason_codes(cls, v: Dict[str, ReasonCodeSpec]) -> Dict[str, ReasonCodeSpec]:
        normalized: Dict[str, ReasonCodeSpec] = {}
        for code, spec in v.items():
            norm_code = code.strip().upper()
            if not norm_code:
                raise ValueError("Reason code keys must be non-empty")
            if norm_code in normalized:
                raise ValueError(f"Duplicate reason code '{norm_code}' in rule pack")
            normalized[norm_code] = spec
        return normalized

    @model_validator(mode="after")
    def _check_targets(self) -> "RulePack":
        if not self.column_aliases:
            return self
        from tonoplast.ingestion.loader import TABLE_SCHEMAS, get_all_canonical_columns

        for table, cols in self.column_aliases.items():
            if table.upper() not in TABLE_SCHEMAS:
                raise ValueError(f"Unknown table '{table}' in rule pack '{self.name}'")
            canonical = set(get_all_canonical_columns(table))
            for col in cols:
                if col not in canonical:
                    raise ValueError(f"Unknown column '{table}.{col}' in rule pack '{self.name}'")
        return self
