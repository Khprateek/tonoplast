"""
harmonizer.py
Core SKU, UOM, and multi-format date harmonization algorithms plus DuckDB UDF bindings.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import re
from typing import Any, Dict, Set, Tuple

import yaml

from tonoplast.engine.paths import resolve_rules_dir
from tonoplast.engine.rule_schema import RulePack


def load_supplier_catalog_cross_ref(
    source: str | Path | Any = None,
) -> Dict[str, str]:
    """
    Loads supplier-to-internal part cross-references from an explicit DataFrame or CSV path.
    Returns a dictionary mapping clean_supplier_part_num -> internal_part_num.
    """
    if source is None:
        return {}
    try:
        import pandas as pd

        if isinstance(source, pd.DataFrame):
            df = source
        else:
            path = Path(source)
            df = pd.read_csv(path) if path.exists() else None
    except Exception:
        df = None

    if df is not None and len(df) > 0:
        active = df[df["is_active"] == True] if "is_active" in df.columns else df  # noqa: E712
        mapping: Dict[str, str] = {}
        for _, row in active.iterrows():
            raw_k = str(row.get("clean_supplier_part_num", row.get("supplier_part_num", ""))).strip().upper()
            clean_k = re.sub(r"[^A-Z0-9]", "", raw_k)
            internal_v = str(row.get("internal_part_num", "")).strip().upper()
            if clean_k and internal_v:
                mapping[clean_k] = internal_v
        return mapping

    return {}


KNOWN_SUPPLIER_SKU_ALIASES: Dict[str, str] = {}


def extract_adaptive_ngrams(s: str) -> Set[str]:
    """
    Extracts boundary-padded character n-grams for fast candidate pre-filtering:
    - Short strings (<= 4 chars): pads '^...$' and extracts bigrams (2-grams).
    - Longer strings (> 4 chars): extracts trigrams (3-grams) plus boundary bigrams.
    """
    cleaned = (s or "").strip().upper()
    if not cleaned:
        return set()

    length = len(cleaned)
    ngrams: Set[str] = set()
    padded = f"^{cleaned}$"
    ngrams.add(padded[:2])
    ngrams.add(padded[-2:])

    if length <= 4:
        for i in range(len(padded) - 1):
            ngrams.add(padded[i : i + 2])
    else:
        for i in range(length - 2):
            ngrams.add(cleaned[i : i + 3])

    return ngrams


def build_ngram_inverted_index(catalog: Dict[str, str]) -> Dict[str, Set[str]]:
    """Constructs an in-memory inverted index mapping n-grams to catalog alias keys."""
    index: Dict[str, Set[str]] = {}
    for alias_key in catalog:
        for ng in extract_adaptive_ngrams(alias_key):
            index.setdefault(ng, set()).add(alias_key)
    return index


_ALIAS_NGRAM_INDEX: Dict[str, Set[str]] = build_ngram_inverted_index(KNOWN_SUPPLIER_SKU_ALIASES)


def _load_bundled_engine_rules() -> Tuple[Dict[str, str], Dict[str, Dict[str, str]]]:
    """Load bundled UOM synonyms and mismatch reason-code taxonomies from YAML rule packs."""
    uoms: Dict[str, str] = {}
    reasons: Dict[str, Dict[str, str]] = {}
    rules_dir = resolve_rules_dir()
    if not rules_dir.is_dir():
        return uoms, reasons
    for path in sorted([*rules_dir.glob("*.yml"), *rules_dir.glob("*.yaml")]):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not data.get("uom_synonyms") and not data.get("reason_codes"):
            continue
        pack = RulePack.model_validate(
            {
                "version": data.get("version", 1),
                "name": data.get("name", path.stem),
                "uom_synonyms": data.get("uom_synonyms", {}),
                "reason_codes": data.get("reason_codes", {}),
            }
        )
        for raw, target in pack.uom_synonyms.items():
            uoms.setdefault(raw, target)
        for code, spec in pack.reason_codes.items():
            reasons.setdefault(code, spec.model_dump())
    return uoms, reasons


# Populated at import time from src/tonoplast/rules/ (10_uom_synonyms.yml, 20_reason_codes.yml);
# canonical tokens (CASE, CTN, PKT, ...) need no entry because normalize_uom_quantity falls back directly.
UOM_SYNONYM_MAP, REASON_CODE_TAXONOMY = _load_bundled_engine_rules()


def normalize_uom_quantity(
    raw_qty: float | str | None,
    raw_uom: str | None,
    target_uom: str | None,
    pack_size_ea: float | None = 1.0,
    unit_weight_kg: float | None = 1.0,
) -> float:
    """
    Converts heterogeneous supplier dispatch quantities (BOX_100, PK_50, CASE_24, PKT_12, CTN_50, MT, LB, GMS, DZN, GROSS, PAIR)
    into the canonical ITEM_MASTER base_uom (EA, KG, LTR, MTR).
    """
    if raw_qty is None:
        return 0.0
    try:
        qty = float(str(raw_qty).replace(",", "").strip())
    except (ValueError, TypeError):
        return 0.0
    if qty < 0.0:
        return 0.0

    src = (raw_uom or "").strip().upper()
    tgt = (target_uom or "EA").strip().upper()
    ea_synonyms = {"EA", "EACH", "PCS", "PIECES", "NOS", "UNITS", "NO"}

    # Delimiter is optional so delimiterless forms (e.g. CS100, PKT12) also match.
    pack_match = re.match(
        r"^(?:CASES|CARTONS|PACKETS|BOXES|CRATES|PACKS|BAGS|PALLETS|"
        r"CTNS|PKTS|PKGS|PKS|CASE|CARTON|PACKET|PALLET|"
        r"BOX|BAG|CRATE|PACK|CTN|PKT|PKG|PLT|CS|BX|PK)[_\s\-/]*(\d+)$",
        src,
    )
    if pack_match and (tgt in ea_synonyms or UOM_SYNONYM_MAP.get(tgt) in ea_synonyms):
        return round(qty * float(pack_match.group(1)), 2)
    if pack_match and UOM_SYNONYM_MAP.get(tgt, tgt) == "KG":
        if unit_weight_kg and unit_weight_kg > 0:
            return round(qty * float(pack_match.group(1)) * float(unit_weight_kg), 2)
        return 0.0

    if src in {"DZN", "DOZ", "DOZEN"} and tgt in ea_synonyms:
        return round(qty * 12.0, 2)
    if src in {"GROSS", "GRS"} and tgt in ea_synonyms:
        return round(qty * 144.0, 2)
    if src in {"PAIR", "PR", "PRS", "PAIRS"} and tgt in ea_synonyms:
        return round(qty * 2.0, 2)
    if src in {"THOUSAND", "TH"} and tgt in ea_synonyms:
        return round(qty * 1000.0, 2)

    src = UOM_SYNONYM_MAP.get(src, src)
    tgt = UOM_SYNONYM_MAP.get(tgt, tgt)

    if src in ea_synonyms and tgt in ea_synonyms:
        return round(qty, 2)
    if src == tgt:
        return round(qty, 2)

    # pack_size_ea defaults to 1.0 meaning "unknown": both bare-pack branches
    # below treat <= 1.0 as unknown and fall back to 100.0 (see -> KG branch).
    if src in {"BOX", "BAG", "CRATE", "PACK", "PK", "PALLET", "CASE", "CTN", "PKT"} and tgt in ea_synonyms:
        multiplier = float(pack_size_ea) if pack_size_ea and pack_size_ea > 1.0 else 100.0
        return round(qty * multiplier, 2)

    if src in {"MT", "TON", "TONNE", "TONNES"} and tgt == "KG":
        return round(qty * 1000.0, 2)
    if src == "KG" and tgt in {"MT", "TON", "TONNE"}:
        return round(qty / 1000.0, 3)

    if src in {"G", "GM", "GRAM", "GRAMS"} and tgt == "KG":
        return round(qty / 1000.0, 3)
    if src == "KG" and tgt in {"G", "GM", "GRAM", "GRAMS"}:
        return round(qty * 1000.0, 2)

    if src in {"MT", "TON", "TONNE"} and tgt in ea_synonyms and unit_weight_kg and unit_weight_kg > 0:
        return round((qty * 1000.0) / float(unit_weight_kg), 2)
    if src == "KG" and tgt in ea_synonyms and unit_weight_kg and unit_weight_kg > 0:
        return round(qty / float(unit_weight_kg), 2)
    if src in ea_synonyms and tgt == "KG" and unit_weight_kg and unit_weight_kg > 0:
        return round(qty * float(unit_weight_kg), 2)

    if src in {"LB", "LBS", "POUND", "POUNDS"} and tgt == "KG":
        return round(qty * 0.45359237, 2)

    if src in {"LTR", "L", "LITER", "LITRE"} and tgt in {"ML", "MILLILITER"}:
        return round(qty * 1000.0, 2)
    if src in {"ML", "MILLILITER"} and tgt in {"LTR", "L", "LITER", "LITRE"}:
        return round(qty / 1000.0, 3)

    if src in {"MTR", "M", "METER"} and tgt in {"MM", "MILLIMETER"}:
        return round(qty * 1000.0, 2)
    if src in {"MM", "MILLIMETER"} and tgt in {"MTR", "M", "METER"}:
        return round(qty / 1000.0, 3)

    if src in {"BOX", "BAG", "CRATE", "PACK", "PK", "PALLET", "CASE", "CTN", "PKT"} and tgt == "KG":
        if unit_weight_kg and unit_weight_kg > 0:
            # Align with the -> EA branch: default pack_size_ea=1.0 is "unknown" -> 100.0.
            effective_pack = float(pack_size_ea) if pack_size_ea and pack_size_ea > 1.0 else 100.0
            return round(qty * effective_pack * float(unit_weight_kg), 2)
        return 0.0

    return round(qty, 2)


def jaro_winkler_similarity(s1: str, s2: str, prefix_weight: float = 0.1) -> float:
    """Computes standard Jaro-Winkler string similarity in [0.0, 1.0]."""
    a = (s1 or "").strip().upper()
    b = (s2 or "").strip().upper()
    if a == b:
        return 1.0 if a else 0.0
    len_a, len_b = len(a), len(b)
    if len_a == 0 or len_b == 0:
        return 0.0

    match_dist = max(0, max(len_a, len_b) // 2 - 1)
    a_matches = [False] * len_a
    b_matches = [False] * len_b
    matches = 0

    for i in range(len_a):
        start = max(0, i - match_dist)
        end = min(i + match_dist + 1, len_b)
        for j in range(start, end):
            if b_matches[j] or a[i] != b[j]:
                continue
            a_matches[i] = True
            b_matches[j] = True
            matches += 1
            break

    if matches == 0:
        return 0.0

    transpositions = 0
    k = 0
    for i in range(len_a):
        if not a_matches[i]:
            continue
        while not b_matches[k]:
            k += 1
        if a[i] != b[k]:
            transpositions += 1
        k += 1

    jaro = (
        (matches / len_a)
        + (matches / len_b)
        + ((matches - transpositions / 2.0) / matches)
    ) / 3.0

    prefix = 0
    for ch_a, ch_b in zip(a[:4], b[:4]):
        if ch_a == ch_b:
            prefix += 1
        else:
            break

    return round(min(1.0, jaro + prefix * prefix_weight * (1.0 - jaro)), 4)


def check_revision_mismatch(raw_sku: str, po_part_num: str) -> bool:
    """Detects conflicting ECO revision tags on shared stems (e.g., -01 vs -02)."""
    raw_clean = (raw_sku or "").strip().upper()
    po_clean = (po_part_num or "").strip().upper()
    if not raw_clean or not po_clean:
        return False
    m_raw = re.search(r"^(.*?)(?:[-_]?(?:REV|R)?)(\d{1,3}|[A-Z]{1,2})$", raw_clean)
    m_po = re.search(r"^(.*?)(?:[-_]?(?:REV|R)?)(\d{1,3}|[A-Z]{1,2})$", po_clean)
    if m_raw and m_po:
        alnum_stem_raw = re.sub(r"[^A-Z0-9]", "", m_raw.group(1))
        alnum_stem_po = re.sub(r"[^A-Z0-9]", "", m_po.group(1))
        if alnum_stem_raw and alnum_stem_raw == alnum_stem_po:
            rev_raw, rev_po = m_raw.group(2), m_po.group(2)
            if rev_raw.isdigit() and rev_po.isdigit():
                return int(rev_raw) != int(rev_po)
            return rev_raw != rev_po
    return False


def detect_numeric_transposition(s1: str, s2: str) -> bool:
    """Detects swapped digits inside numeric tokens (e.g., 6204 vs 6240)."""
    if not s1 or not s2:
        return False
    nums1 = re.findall(r"\d+", s1)
    nums2 = re.findall(r"\d+", s2)
    for n1 in nums1:
        for n2 in nums2:
            if len(n1) >= 2 and len(n1) == len(n2) and n1 != n2:
                diffs = [(i, c1, c2) for i, (c1, c2) in enumerate(zip(n1, n2)) if c1 != c2]
                if len(diffs) == 2:
                    (_, a1, b1), (_, a2, b2) = diffs
                    if a1 == b2 and a2 == b1:
                        return True
    return False


def check_dimension_conflict(raw_sku: str, po_sku: str) -> bool:
    """Detects explicit numeric sizing mismatches (e.g., M12 vs M6, 6204 vs 6205)."""
    if not raw_sku or not po_sku:
        return False
    raw_nums = set(re.findall(r"\d+", raw_sku))
    po_nums = set(re.findall(r"\d+", po_sku))
    shared_nums = raw_nums.intersection(po_nums)
    unmatched_raw = raw_nums - shared_nums
    unmatched_po = po_nums - shared_nums
    if unmatched_raw and unmatched_po:
        for n_po in unmatched_po:
            for n_raw in unmatched_raw:
                if len(n_po) == len(n_raw):
                    return True
                if abs(len(n_po) - len(n_raw)) <= 1 and int(n_po) != int(n_raw):
                    return True
    return False


def resolve_supplier_sku(
    raw_sku: str | None,
    po_part_num: str | None = None,
    catalog_part_num: str | None = None,
    catalog_map: Dict[str, str] | None = None,
) -> Tuple[str, str, float]:
    """
    Reconciles supplier part identifiers to canonical ITEM_MASTER internal_part_num.
    Returns (resolved_part_num, match_method, confidence_score).
    """
    cleaned_raw = (raw_sku or "").strip().upper()
    cleaned_po = (po_part_num or "").strip().upper()
    catalog_target = (catalog_part_num or "").strip().upper()

    if cleaned_po and cleaned_raw == cleaned_po:
        return cleaned_po, "EXACT_MATCH", 1.00

    if cleaned_po and check_revision_mismatch(cleaned_raw, cleaned_po):
        return cleaned_raw, "REVISION_MISMATCH_SUSPECTED", 0.70

    if cleaned_po and detect_numeric_transposition(cleaned_raw, cleaned_po):
        return cleaned_raw, "NUMERIC_TRANSPOSITION_SUSPECTED", 0.65

    alnum_raw = re.sub(r"[^A-Z0-9]", "", cleaned_raw)
    alnum_po = re.sub(r"[^A-Z0-9]", "", cleaned_po)

    if alnum_po and alnum_raw == alnum_po:
        return cleaned_po, "HYPHEN_NORMALIZED", 0.98

    if alnum_po and alnum_raw.endswith(alnum_po) and len(alnum_raw) > len(alnum_po):
        if len(alnum_raw) - len(alnum_po) <= 8:
            return cleaned_po, "VENDOR_PREFIX_STRIPPED", 0.96

    if catalog_target and not detect_numeric_transposition(alnum_raw, catalog_target):
        return catalog_target, "VENDOR_CATALOG_ALIAS", 0.95

    active_catalog = catalog_map if catalog_map is not None else KNOWN_SUPPLIER_SKU_ALIASES
    if alnum_raw in active_catalog:
        return active_catalog[alnum_raw], "VENDOR_CATALOG_ALIAS", 0.95

    has_dim_conflict = False
    if cleaned_po:
        has_dim_conflict = check_dimension_conflict(cleaned_raw, cleaned_po)
        if not has_dim_conflict:
            po_tokens = [t for t in re.split(r"[-_./\s]", cleaned_po) if len(t) >= 2]
            matched_tokens = sum(1 for tok in po_tokens if tok in alnum_raw)
            if len(po_tokens) >= 2 and matched_tokens >= len(po_tokens) - 1 and (matched_tokens / len(po_tokens)) >= 0.75:
                return cleaned_po, "PO_TOKEN_SIMILARITY", 0.89

            jw_po = jaro_winkler_similarity(alnum_raw, alnum_po)
            if jw_po >= 0.93:
                return cleaned_po, "JARO_WINKLER_FUZZY", round(jw_po, 2)
            if jw_po >= 0.85:
                return cleaned_po, "FUZZY_MATCH_REVIEW_BAND", round(jw_po, 2)

    if alnum_raw and active_catalog:
        active_index = (
            _ALIAS_NGRAM_INDEX
            if active_catalog is KNOWN_SUPPLIER_SKU_ALIASES
            else build_ngram_inverted_index(active_catalog)
        )
        query_ngrams = extract_adaptive_ngrams(alnum_raw)
        candidate_overlaps: Dict[str, int] = {}
        for ng in query_ngrams:
            for candidate_key in active_index.get(ng, ()):
                candidate_overlaps[candidate_key] = candidate_overlaps.get(candidate_key, 0) + 1

        best_alias_sku = None
        best_jw = 0.0
        evaluated_keys: Set[str] = set()

        if candidate_overlaps:
            for candidate_key, _ in sorted(candidate_overlaps.items(), key=lambda x: x[1], reverse=True):
                evaluated_keys.add(candidate_key)
                if detect_numeric_transposition(alnum_raw, candidate_key):
                    continue
                score = jaro_winkler_similarity(alnum_raw, candidate_key)
                if score > best_jw:
                    best_jw = score
                    best_alias_sku = active_catalog[candidate_key]
                if best_jw >= 0.95:
                    break

        if best_jw < 0.85:
            for alias_key, canonical_sku in active_catalog.items():
                if alias_key in evaluated_keys or detect_numeric_transposition(alnum_raw, alias_key):
                    continue
                score = jaro_winkler_similarity(alnum_raw, alias_key)
                if score > best_jw:
                    best_jw = score
                    best_alias_sku = canonical_sku

        if best_alias_sku:
            if best_jw >= 0.93:
                return best_alias_sku, "JARO_WINKLER_FUZZY", round(best_jw, 2)
            if best_jw >= 0.85:
                return best_alias_sku, "FUZZY_MATCH_REVIEW_BAND", round(best_jw, 2)

    if cleaned_po and not has_dim_conflict:
        po_tokens = [t for t in re.split(r"[-_./\s]", cleaned_po) if len(t) >= 2]
        raw_tokens = {t for t in re.split(r"[-_./\s]", cleaned_raw) if len(t) >= 2}
        has_token_overlap = any(tok in alnum_raw for tok in po_tokens) or any(tok in alnum_po for tok in raw_tokens)
        if has_token_overlap or jaro_winkler_similarity(alnum_raw, alnum_po) >= 0.72:
            return cleaned_po, "PO_LINEAGE_FALLBACK", 0.82

    return cleaned_raw, "UNRESOLVED", 0.00


def parse_asn_date(raw_date_str: str | None, supplier_date_fmt: str | None = "YYYY-MM-DD") -> date | None:
    """Parses ISO, regional delimited, dot, compact EDI, Excel serial, and Unix epoch dates."""
    val = (raw_date_str or "").strip()
    if not val:
        return None

    if not re.fullmatch(r"\d{9,10}", val):
        val = re.sub(r"[T\s]\d{1,2}:\d{2}(?::\d{2})?.*$", "", val).strip()

    if re.fullmatch(r"\d{9,10}", val):
        try:
            dt = datetime.fromtimestamp(int(val), tz=timezone.utc).date()
            return dt if 2000 <= dt.year <= 2050 else None
        except (ValueError, OverflowError, OSError):
            return None

    if re.fullmatch(r"\d{5}", val):
        try:
            serial_days = int(val)
            if 35000 <= serial_days <= 65000:
                return date(1899, 12, 30) + timedelta(days=serial_days)
        except (ValueError, OverflowError):
            pass

    edi_match = re.fullmatch(r"(20\d{2})(\d{2})(\d{2})", val)
    if edi_match:
        try:
            return date(int(edi_match.group(1)), int(edi_match.group(2)), int(edi_match.group(3)))
        except ValueError:
            return None

    iso_match = re.fullmatch(r"(\d{4})[-/.](0?[1-9]|1[0-2])[-/.](0?[1-9]|[12]\d|3[01])", val)
    if iso_match:
        try:
            return date(int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3)))
        except ValueError:
            return None

    for pattern, is_2digit in (
        (r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", False),
        (r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2})", True),
    ):
        delim_match = re.fullmatch(pattern, val)
        if delim_match:
            try:
                first = int(delim_match.group(1))
                second = int(delim_match.group(2))
                yr_raw = int(delim_match.group(3))
                year = 2000 + yr_raw if is_2digit else yr_raw
                fmt_pref = (supplier_date_fmt or "DD/MM/YYYY").strip().upper()
                if first > 12:
                    return date(year, second, first)
                if second > 12:
                    return date(year, first, second)
                if fmt_pref.startswith(("MM", "M/", "M-", "M.", "M ")):
                    return date(year, first, second)
                return date(year, second, first)
            except ValueError:
                return None

    for fmt in (
        "%d-%b-%Y", "%d/%b/%Y", "%d.%b.%Y", "%d %b %Y", "%d %B %Y",
        "%d-%b-%y", "%d/%b/%y", "%d.%b.%y", "%d %b %y",
        "%d-%B-%Y", "%d/%B/%Y", "%d.%B.%Y",
        "%d-%B-%y", "%d/%B/%y", "%d.%B.%y", "%d %B %y",
        "%d. %b %Y", "%d. %B %Y", "%d. %b %y", "%d. %B %y",
        "%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y",
        "%b-%d-%Y", "%B-%d-%Y", "%b-%d-%y", "%B-%d-%y",
        "%b/%d/%Y", "%B/%d/%Y",
        "%Y/%m/%d", "%d-%m-%Y",
    ):
        try:
            return datetime.strptime(val, fmt).date()
        except ValueError:
            continue

    return None


def register_duckdb_udfs(conn: Any, catalog_map: Dict[str, str] | None = None) -> None:
    """
    Registers harmonization Python functions inside a DuckDB connection so SQL analytical
    views execute UOM scaling, fuzzy SKU matching, and date disambiguation directly in SQL.
    Safe to call on connections sharing a DuckDB instance: skips creation if already registered
    and reads `catalog_map` by reference so runtime catalog updates require no re-registration.
    """
    active_catalog = catalog_map if catalog_map is not None else KNOWN_SUPPLIER_SKU_ALIASES

    existing = {
        str(row[0]).lower()
        for row in conn.execute(
            "SELECT function_name FROM duckdb_functions() WHERE function_name LIKE 'udf_%'"
        ).fetchall()
    }

    def _udf_normalize_uom(
        raw_qty: float | None,
        raw_uom: str | None,
        target_uom: str | None,
        pack_size_ea: float | None,
        unit_weight_kg: float | None,
    ) -> float:
        return normalize_uom_quantity(raw_qty, raw_uom, target_uom, pack_size_ea, unit_weight_kg)

    def _udf_resolve_sku(
        raw_sku: str | None,
        po_part_num: str | None,
        catalog_part_num: str | None,
    ) -> Dict[str, Any]:
        part, method, conf = resolve_supplier_sku(
            raw_sku,
            po_part_num,
            catalog_part_num,
            catalog_map=active_catalog,
        )
        return {
            "resolved_part_num": part,
            "sku_match_method": method,
            "sku_confidence": float(conf),
        }

    def _udf_parse_asn_date(raw_date_str: str | None, supplier_date_fmt: str | None) -> date | None:
        return parse_asn_date(raw_date_str, supplier_date_fmt or "YYYY-MM-DD")

    if "udf_normalize_uom" not in existing:
        conn.create_function(
            "udf_normalize_uom",
            _udf_normalize_uom,
            ["DOUBLE", "VARCHAR", "VARCHAR", "DOUBLE", "DOUBLE"],
            "DOUBLE",
            null_handling="special",
        )
    if "udf_resolve_supplier_sku" not in existing:
        conn.create_function(
            "udf_resolve_supplier_sku",
            _udf_resolve_sku,
            ["VARCHAR", "VARCHAR", "VARCHAR"],
            "STRUCT(resolved_part_num VARCHAR, sku_match_method VARCHAR, sku_confidence DOUBLE)",
            null_handling="special",
        )
    if "udf_parse_asn_date" not in existing:
        conn.create_function(
            "udf_parse_asn_date",
            _udf_parse_asn_date,
            ["VARCHAR", "VARCHAR"],
            "DATE",
            null_handling="special",
        )
