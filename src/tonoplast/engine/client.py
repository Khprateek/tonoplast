"""
TonoplastClient: DuckDB-backed columnar SQL & Python harmonization engine.

Maintains a single SQL analytical pipeline (True ATP, ASN Harmonization, Multi-Level BOM
Explosion, Financial ROI, and Triage Dispatch Queue) with session-isolated simulation
contexts and cryptographic SHA-256 override auditing.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
from io import BytesIO
import os
from pathlib import Path
import re
import threading
from typing import Any, Dict, Optional, Tuple
import uuid
from dotenv import load_dotenv
import pandas as pd
import duckdb

from tonoplast.data_generator.generate_all import generate_dataset
from tonoplast.engine import domain_config
from tonoplast.engine.harmonizer import register_duckdb_udfs
from tonoplast.engine.plugins import PluginRegistry

load_dotenv()
GENESIS_HASH: str = "GENESIS_HASH_BLOCK_" + ("0" * 45)
_DUCKDB_LOCK = threading.RLock()
_ATTACHED_POOLS: Dict[str, list[Any]] = {}
_SHARED_CLIENTS: Dict[Tuple[str, str, str], "TonoplastClient"] = {}


def _is_duckdb_lock_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "being used by another process" in msg or "conflicting lock" in msg


def get_shared_client(
    data_dir: str | None = None,
    db_path: str | None = None,
    schema: str | None = None,
    demo_mode: bool | None = None,
) -> "TonoplastClient":
    """Return the process-wide singleton TonoplastClient for a workspace target."""
    cfg = domain_config.WorkspaceConfig.from_env()
    resolved_dir = str(Path(data_dir or os.getenv("DATA_OUTPUT_DIR", "data/raw")).resolve())
    raw_db = db_path if db_path is not None else os.getenv("TONOPLAST_DB_PATH", ":memory:")
    resolved_db = ":memory:" if raw_db == ":memory:" else str(Path(raw_db).resolve())
    resolved_schema = (schema or os.getenv("TONOPLAST_SCHEMA", cfg.schema_name)).strip()
    cache_key = (resolved_dir, resolved_db, resolved_schema.lower())

    with _DUCKDB_LOCK:
        client = _SHARED_CLIENTS.get(cache_key)
        if client is None:
            client = TonoplastClient(
                data_dir=resolved_dir,
                db_path=raw_db if raw_db == ":memory:" else resolved_db,
                schema=resolved_schema,
                demo_mode=cfg.demo_mode if demo_mode is None else bool(demo_mode),
            )
            _SHARED_CLIENTS[cache_key] = client
        elif demo_mode is not None and client.state_version == 0 and not client.tables:
            client.demo_mode = bool(demo_mode)

        if client.conn is None:
            client.connect()
        return client


def reset_shared_clients() -> None:
    """Close and clear all process-wide shared clients (primarily for tests)."""
    with _DUCKDB_LOCK:
        clients = list(_SHARED_CLIENTS.values())
        _SHARED_CLIENTS.clear()
        for client in clients:
            try:
                client.close()
            except Exception:
                pass


class DatabaseBootstrapError(RuntimeError):
    """Raised when schema deployment, view creation, or table loading fails."""


class DatabaseWriteError(RuntimeError):
    """Raised when a transactional write or simulation context update fails."""


class TonoplastClient:
    """
    Primary data & analytical engine client powered by DuckDB.
    Executes SQL DDL, registers Python harmonization UDFs directly in-process,
    bulk-loads CSV/DataFrame tables via zero-copy Arrow/Pandas views, and evaluates
    starvation & financial marts cleanly.
    """

    REQUIRED_TABLE_KEYS: Tuple[str, ...] = (
        "SUPPLIER_MASTER",
        "ITEM_MASTER",
        "BILL_OF_MATERIALS",
        "PRODUCTION_SCHEDULES",
        "WAREHOUSE_INVENTORY_LEDGER",
        "PURCHASE_ORDER_LINES",
        "ASN_LINES_RAW",
        "ASN_PLANNER_OVERRIDES",
        "SUPPLIER_CATALOG_CROSS_REF",
        "SUPPLIER_INVOICES",
    )

    _TABLE_COLUMNS: Dict[str, Tuple[str, ...]] = {
        "SUPPLIER_MASTER": (
            "supplier_id",
            "supplier_name",
            "tier_level",
            "industrial_cluster",
            "state_code",
            "integration_channel",
            "default_date_format",
            "historical_otd_rate",
            "avg_lead_time_drift_days",
        ),
        "ITEM_MASTER": (
            "internal_part_num",
            "part_description",
            "part_category",
            "base_uom",
            "standard_pack_size_ea",
            "unit_weight_kg",
            "standard_cost",
            "safety_stock_qty",
            "planned_lead_time_days",
            "criticality_class",
        ),
        "BILL_OF_MATERIALS": (
            "bom_id",
            "parent_part_num",
            "component_part_num",
            "qty_per_assembly",
            "scrap_allowance_pct",
            "bom_level",
            "assembly_station_code",
        ),
        "PRODUCTION_SCHEDULES": (
            "schedule_id",
            "assembly_line_id",
            "assembly_line_name",
            "parent_part_num",
            "scheduled_start_ts",
            "scheduled_end_ts",
            "planned_output_units",
            "finished_unit_value",
            "downtime_burn_rate_hr",
            "schedule_status",
        ),
        "WAREHOUSE_INVENTORY_LEDGER": (
            "ledger_id",
            "facility_code",
            "storage_bin_id",
            "internal_part_num",
            "erp_system_on_hand_qty",
            "wms_physical_counted_qty",
            "allocated_to_prod_qty",
            "quality_hold_qty",
            "last_cycle_count_ts",
        ),
        "PURCHASE_ORDER_LINES": (
            "po_line_id",
            "po_number",
            "line_number",
            "supplier_id",
            "internal_part_num",
            "ordered_qty",
            "ordered_uom",
            "unit_price",
            "order_date",
            "promised_delivery_date",
            "po_line_status",
        ),
        "ASN_LINES_RAW": (
            "asn_line_id",
            "asn_number",
            "supplier_id",
            "po_number_ref",
            "po_line_number_ref",
            "raw_supplier_sku",
            "raw_shipped_qty",
            "raw_shipped_uom",
            "raw_shipment_date",
            "raw_eta_date",
            "carrier_name",
            "vehicle_lorry_no",
            "source_format",
            "legacy_etl_status",
            "anomaly_type",
            "ingested_at",
        ),
        "ASN_PLANNER_OVERRIDES": (
            "asn_line_id",
            "resolved_part_num",
            "normalized_qty",
            "normalized_uom",
            "normalized_eta_date",
            "resolution_action",
            "resolved_by",
            "resolved_at",
        ),
        "SUPPLIER_CATALOG_CROSS_REF": (
            "cross_ref_id",
            "supplier_id",
            "supplier_part_num",
            "clean_supplier_part_num",
            "internal_part_num",
            "mapping_confidence",
            "is_active",
            "effective_date",
        ),
        "AUDIT_LOG_LEDGER": (
            "event_id",
            "event_type",
            "asn_line_id",
            "resolved_part_num",
            "normalized_qty",
            "normalized_uom",
            "action",
            "operator_id",
            "timestamp",
            "sha256_hash",
            "prev_hash",
        ),
        "SUPPLIER_INVOICES": (
            "invoice_line_id",
            "invoice_number",
            "invoice_date",
            "supplier_id",
            "po_number_ref",
            "po_line_number_ref",
            "grn_number_ref",
            "raw_supplier_sku",
            "billed_qty",
            "billed_uom",
            "billed_unit_price",
            "billed_line_amount",
            "grn_received_qty",
            "invoice_status",
            "ingested_at",
        ),
    }

    def __init__(
        self,
        data_dir: str = "data/raw",
        db_path: str | None = None,
        plugin_registry: Optional[PluginRegistry] = None,
        schema: str | None = None,
        demo_mode: Optional[bool] = None,
    ) -> None:
        cfg = domain_config.WorkspaceConfig.from_env()
        self.db_path = db_path if db_path is not None else os.getenv("TONOPLAST_DB_PATH", ":memory:")
        self.schema = (schema or os.getenv("TONOPLAST_SCHEMA", cfg.schema_name)).strip()
        self.demo_mode = cfg.demo_mode if demo_mode is None else bool(demo_mode)
        self.data_dir = Path(data_dir)
        self.session_id = str(uuid.uuid4())
        self.conn: Optional[duckdb.DuckDBPyConnection] = None
        self.mode = "DUCKDB_EMBEDDED"
        self.tables: Dict[str, pd.DataFrame] = {}
        self.last_fallback_reason: str | None = None
        self._schema_bootstrapped = False
        self._table_snapshots: Dict[str, int] = {}
        self._baseline_cache: Any = None
        self._udf_catalog_map: Dict[str, str] = {}
        self._attached_pool_key: str | None = None
        self.state_version: int = 0
        if plugin_registry is not None:
            self.plugins = plugin_registry
        else:
            self.plugins = PluginRegistry()
            self.plugins.discover_entrypoint_plugins("tonoplast.plugins")

    @property
    def sql_schema(self) -> str:
        """Target schema identifier inside the active DuckDB catalog."""
        return self.schema

    def _refresh_sql_schema(self) -> None:
        return None

    def _refresh_udf_catalog_map(self) -> None:
        new_map = self._build_catalog_map()
        self._udf_catalog_map.clear()
        self._udf_catalog_map.update(new_map)

    def connect(self) -> bool:
        """Opens the DuckDB connection and binds the connection-isolated session variable."""
        try:
            with _DUCKDB_LOCK:
                if self.conn is None:
                    # DuckDB forbids CREATE VIEW when file catalog stem == schema name;
                    # attach via an alias on :memory: and hand out an isolated cursor.
                    if self.db_path != ":memory:":
                        Path(self.db_path).resolve().parent.mkdir(parents=True, exist_ok=True)
                    if (
                        self.db_path != ":memory:"
                        and Path(self.db_path).stem.lower() == self.schema.lower()
                    ):
                        pool_key = str(Path(self.db_path).resolve())
                        if pool_key not in _ATTACHED_POOLS:
                            root = duckdb.connect(":memory:")
                            escaped = pool_key.replace("'", "''")
                            root.execute(f"ATTACH '{escaped}' AS _tonoplast_db")
                            _ATTACHED_POOLS[pool_key] = [root, 0]
                        root, count = _ATTACHED_POOLS[pool_key]
                        _ATTACHED_POOLS[pool_key][1] = count + 1
                        self._attached_pool_key = pool_key
                        self.conn = root.cursor()
                        self.conn.execute("USE _tonoplast_db")
                    else:
                        self.conn = duckdb.connect(database=self.db_path)
                    self.conn.execute(f"SET VARIABLE tonoplast_session_id = '{self.session_id}'")
            self.mode = "DUCKDB_EMBEDDED"
            self.last_fallback_reason = None
            return True
        except Exception as exc:
            self.conn = None
            if _is_duckdb_lock_error(exc):
                self.last_fallback_reason = (
                    f"{type(exc).__name__}: DuckDB file '{self.db_path}' is locked by another OS process. "
                    "Use the unified launcher (`python scripts/entrypoint.py`) so API and UI share one process, "
                    "or set TONOPLAST_DB_PATH=:memory: for independent processes."
                )
            else:
                self.last_fallback_reason = f"{type(exc).__name__}: {exc}"
            return False

    def close(self) -> None:
        """Closes the underlying database connection if open."""
        with _DUCKDB_LOCK:
            if self.conn is not None:
                try:
                    self.conn.close()
                finally:
                    self.conn = None
                    self._schema_bootstrapped = False
                    if self._attached_pool_key and self._attached_pool_key in _ATTACHED_POOLS:
                        root, count = _ATTACHED_POOLS[self._attached_pool_key]
                        if count <= 1:
                            _ATTACHED_POOLS.pop(self._attached_pool_key, None)
                            root.close()
                        else:
                            _ATTACHED_POOLS[self._attached_pool_key][1] = count - 1
                        self._attached_pool_key = None

    @classmethod
    def _empty_table_df(cls, table_name: str) -> pd.DataFrame:
        cols = cls._TABLE_COLUMNS.get(table_name.upper(), ())
        return pd.DataFrame(columns=list(cols))

    @classmethod
    def _empty_audit_df(cls) -> pd.DataFrame:
        return cls._empty_table_df("AUDIT_LOG_LEDGER")

    _LEGACY_RENAMES: Dict[str, str] = {
        "standard_cost_inr": "standard_cost",
        "unit_price_inr": "unit_price",
        "finished_unit_value_inr": "finished_unit_value",
        "downtime_burn_rate_inr_hr": "downtime_burn_rate_hr",
    }

    # Non-text columns per table (DOUBLE / INTEGER / BOOLEAN in schema.sql).
    _NUMERIC_COLUMNS: Dict[str, frozenset] = {
        "SUPPLIER_MASTER": frozenset({"historical_otd_rate", "avg_lead_time_drift_days"}),
        "ITEM_MASTER": frozenset({"standard_pack_size_ea", "unit_weight_kg", "standard_cost",
                                  "safety_stock_qty", "planned_lead_time_days"}),
        "BILL_OF_MATERIALS": frozenset({"qty_per_assembly", "scrap_allowance_pct", "bom_level"}),
        "PRODUCTION_SCHEDULES": frozenset({"planned_output_units", "finished_unit_value",
                                           "downtime_burn_rate_hr"}),
        "WAREHOUSE_INVENTORY_LEDGER": frozenset({"erp_system_on_hand_qty", "wms_physical_counted_qty",
                                                 "allocated_to_prod_qty", "quality_hold_qty"}),
        "PURCHASE_ORDER_LINES": frozenset({"line_number", "ordered_qty", "unit_price"}),
        "ASN_LINES_RAW": frozenset({"po_line_number_ref", "raw_shipped_qty"}),
        "ASN_PLANNER_OVERRIDES": frozenset({"normalized_qty"}),
        "SUPPLIER_CATALOG_CROSS_REF": frozenset({"mapping_confidence", "is_active"}),
        "SUPPLIER_INVOICES": frozenset({"po_line_number_ref", "billed_qty", "billed_unit_price",
                                        "billed_line_amount", "grn_received_qty"}),
        "AUDIT_LOG_LEDGER": frozenset({"normalized_qty"}),
    }

    # DATE / TIMESTAMP columns: kept as text, but an empty value means "missing".
    _TEMPORAL_COLUMNS: Dict[str, frozenset] = {
        "PRODUCTION_SCHEDULES": frozenset({"scheduled_start_ts", "scheduled_end_ts"}),
        "WAREHOUSE_INVENTORY_LEDGER": frozenset({"last_cycle_count_ts"}),
        "PURCHASE_ORDER_LINES": frozenset({"order_date", "promised_delivery_date"}),
        "ASN_LINES_RAW": frozenset({"ingested_at"}),
        "ASN_PLANNER_OVERRIDES": frozenset({"normalized_eta_date", "resolved_at"}),
        "SUPPLIER_CATALOG_CROSS_REF": frozenset({"effective_date"}),
        "SUPPLIER_INVOICES": frozenset({"invoice_date", "ingested_at"}),
    }

    _NULL_TOKENS = ["", "NA", "N/A", "NaN", "nan", "NULL", "null", "None"]

    @classmethod
    def _read_persisted_csv(cls, fpath: Path, table_name: str) -> pd.DataFrame:
        """Reload a persisted CSV: text columns stay exact (leading zeros, empty strings)."""
        numeric = cls._NUMERIC_COLUMNS.get(table_name, frozenset())
        temporal = cls._TEMPORAL_COLUMNS.get(table_name, frozenset())
        dtype: Dict[str, Any] = {}
        na_values: Dict[str, Any] = {}
        for col in pd.read_csv(fpath, nrows=0).columns:
            kind = cls._LEGACY_RENAMES.get(col, col)
            if kind in numeric:
                na_values[col] = cls._NULL_TOKENS
            elif kind in temporal:
                dtype[col] = str
                na_values[col] = cls._NULL_TOKENS
            else:  # text column: keep exactly as written
                dtype[col] = str
                na_values[col] = []
        return pd.read_csv(fpath, dtype=dtype, na_values=na_values, keep_default_na=False)

    def ensure_data_loaded(self) -> Dict[str, pd.DataFrame]:
        """Loads tables from CSV or initializes either deterministic demo data or clean empty tables."""
        with _DUCKDB_LOCK:
            if self.tables and all(k in self.tables for k in self.REQUIRED_TABLE_KEYS):
                if "AUDIT_LOG_LEDGER" not in self.tables:
                    self.tables["AUDIT_LOG_LEDGER"] = self._empty_audit_df()
                return self.tables

            self.data_dir.mkdir(parents=True, exist_ok=True)
            required_files = [f"{k.lower()}.csv" for k in self.REQUIRED_TABLE_KEYS]
            existing_flags = [(self.data_dir / f).exists() for f in required_files]

            if not any(existing_flags):
                if self.demo_mode:
                    extra_asns = int(os.getenv("TONOPLAST_DEMO_EXTRA_ASNS", "480"))
                    self.tables = generate_dataset(output_dir=str(self.data_dir), extra_asns=extra_asns)
                else:
                    self.tables = {k: self.tables.get(k, self._empty_table_df(k)) for k in self.REQUIRED_TABLE_KEYS}
            else:
                for f in required_files:
                    t_name = f.replace(".csv", "").upper()
                    fpath = self.data_dir / f
                    if fpath.exists():
                        loaded_df = self._read_persisted_csv(fpath, t_name)
                        loaded_df = loaded_df.rename(
                            columns={k: v for k, v in self._LEGACY_RENAMES.items() if k in loaded_df.columns and v not in loaded_df.columns}
                        )
                        self.tables[t_name] = loaded_df
                    else:
                        self.tables[t_name] = self._empty_table_df(t_name)

            audit_file = self.data_dir / "audit_log_ledger.csv"
            if audit_file.exists():
                self.tables["AUDIT_LOG_LEDGER"] = self._read_persisted_csv(audit_file, "AUDIT_LOG_LEDGER")
            elif "AUDIT_LOG_LEDGER" not in self.tables:
                self.tables["AUDIT_LOG_LEDGER"] = self._empty_audit_df()

            return self.tables

    def load_demo_dataset(self, extra_asns: int = 480) -> Tuple[str, float]:
        """Seed sample demo CSVs in data_dir and re-bootstrap the shared DuckDB workspace."""
        with _DUCKDB_LOCK:
            self.demo_mode = True
            audit_file = self.data_dir / "audit_log_ledger.csv"
            if audit_file.exists():
                audit_file.unlink()
            self.tables = generate_dataset(output_dir=str(self.data_dir), extra_asns=extra_asns)
            self.tables["AUDIT_LOG_LEDGER"] = self._empty_audit_df()
            return self.bootstrap_schema_and_data()

    def clear_workspace(self, delete_csvs: bool = True) -> Tuple[str, float]:
        """Reset all workspace tables to empty schemas without synthetic demo rows."""
        with _DUCKDB_LOCK:
            self.demo_mode = False
            if delete_csvs and self.data_dir.exists():
                for table_name in (*self.REQUIRED_TABLE_KEYS, "AUDIT_LOG_LEDGER"):
                    csv_file = self.data_dir / f"{table_name.lower()}.csv"
                    if csv_file.exists():
                        csv_file.unlink()
            self.tables = {
                k: self._empty_table_df(k)
                for k in (*self.REQUIRED_TABLE_KEYS, "AUDIT_LOG_LEDGER")
            }
            return self.bootstrap_schema_and_data()

    def _build_catalog_map(self) -> Dict[str, str]:
        import re

        xref_df = self.tables.get("SUPPLIER_CATALOG_CROSS_REF", pd.DataFrame())
        catalog_map: Dict[str, str] = {}
        if len(xref_df) > 0:
            active = xref_df[xref_df["is_active"] == True] if "is_active" in xref_df.columns else xref_df  # noqa: E712
            for _, row in active.iterrows():
                clean_k = re.sub(
                    r"[^A-Z0-9]",
                    "",
                    str(row.get("clean_supplier_part_num", row.get("supplier_part_num", ""))).strip().upper(),
                )
                clean_v = str(row.get("internal_part_num", "")).strip().upper()
                if clean_k and clean_v:
                    catalog_map[clean_k] = clean_v
        return catalog_map

    def _load_table_into_db(self, table_name: str, df: pd.DataFrame) -> None:
        assert self.conn is not None
        self.conn.execute(f"DELETE FROM {self.sql_schema}.{table_name}")
        if len(df) == 0:
            self._table_snapshots[table_name] = id(df)
            return

        # Fetch expected target column order directly from DuckDB catalog
        cols_info = self.conn.execute(f"DESCRIBE {self.sql_schema}.{table_name}").fetchall()
        expected_cols = [str(r[0]) for r in cols_info]

        frame = df.copy()
        for col in expected_cols:
            if col not in frame.columns:
                frame[col] = None
        frame = frame[expected_cols]

        view_name = f"_tmp_load_{table_name.lower()}"
        self.conn.register(view_name, frame)
        try:
            self.conn.execute(f"INSERT INTO {self.sql_schema}.{table_name} SELECT * FROM {view_name}")
        finally:
            self.conn.unregister(view_name)

        loaded = int(self.conn.execute(f"SELECT COUNT(*) FROM {self.sql_schema}.{table_name}").fetchall()[0][0])
        if loaded != len(frame):
            raise DatabaseBootstrapError(f"[LOAD] {table_name}: expected {len(frame)} rows, DuckDB holds {loaded}")
        self._table_snapshots[table_name] = id(df)

    def _sync_dirty_tables(self) -> None:
        """Detects in-memory DataFrame replacements (e.g., uploads or tests) and syncs to DuckDB."""
        if not self._schema_bootstrapped or self.conn is None:
            return
        catalog_changed = False
        for table_name, df in self.tables.items():
            if self._table_snapshots.get(table_name) != id(df):
                try:
                    self._load_table_into_db(table_name, df)
                    if table_name == "SUPPLIER_CATALOG_CROSS_REF":
                        catalog_changed = True
                except Exception as exc:
                    raise DatabaseBootstrapError(f"Failed syncing table {table_name}: {exc}") from exc
        if catalog_changed:
            self._refresh_udf_catalog_map()

    def bootstrap_schema_and_data(self) -> Tuple[str, float]:
        """Deploys schema DDL, registers Python harmonization UDFs, creates analytical views, and loads tables."""
        import time

        t0 = time.perf_counter()
        with _DUCKDB_LOCK:
            self.ensure_data_loaded()

            if self.conn is None:
                if not self.connect():
                    raise DatabaseBootstrapError(f"Unable to connect to DuckDB: {self.last_fallback_reason}")

            assert self.conn is not None
            sql_dir = Path(__file__).parent
            errors: list[str] = []

            try:
                self._refresh_sql_schema()
                self.conn.execute(f"SET VARIABLE tonoplast_session_id = '{self.session_id}'")
                self._refresh_udf_catalog_map()
                register_duckdb_udfs(self.conn, catalog_map=self._udf_catalog_map)
            except Exception as exc:
                raise DatabaseBootstrapError(f"Failed initializing DuckDB connection & UDFs: {exc}") from exc

            qualified = self.sql_schema

            def run_sql_blocks(label: str, filename: str) -> None:
                raw_sql = (sql_dir / filename).read_text(encoding="utf-8")
                for block in raw_sql.split(";"):
                    clean = "\n".join(line for line in block.splitlines() if not line.strip().startswith("--")).strip()
                    if not clean:
                        continue
                    if qualified != "tonoplast":
                        clean = re.sub(
                            r"\bCREATE\s+SCHEMA\s+IF\s+NOT\s+EXISTS\s+tonoplast\b|\btonoplast\.",
                            lambda m: (
                                f"CREATE SCHEMA IF NOT EXISTS {qualified}"
                                if m.group(0).upper().startswith("CREATE")
                                else f"{qualified}."
                            ),
                            clean,
                            flags=re.IGNORECASE,
                        )
                    try:
                        assert self.conn is not None
                        self.conn.execute(clean)
                    except Exception as exc:
                        first_line = clean.splitlines()[0][:90]
                        errors.append(f"[{label}] {first_line} -> {type(exc).__name__}: {str(exc)[:240]}")

            run_sql_blocks("DDL", "schema.sql")
            run_sql_blocks("VIEW", "views.sql")

            for table_name, df in self.tables.items():
                try:
                    self._load_table_into_db(table_name, df)
                except Exception as exc:
                    errors.append(f"[LOAD] {table_name} -> {type(exc).__name__}: {str(exc)[:240]}")

            ws_cfg = domain_config.WorkspaceConfig.from_env()
            policies = [
                ("PLANNING_HORIZON_HOURS", ws_cfg.planning_horizon_hours, "TIME_HORIZON", "Standard production cycle buffer horizon in hours"),
                ("EBITDA_MARGIN_RATIO", ws_cfg.ebitda_margin_ratio, "FINANCIAL", "Contribution margin ratio on finished assemblies"),
                ("FREIGHT_BASE", ws_cfg.freight_base, "LOGISTICS", "Optional minimum dispatch fee for expedited shipments"),
                ("FREIGHT_MAX", ws_cfg.freight_max, "LOGISTICS", "Optional ceiling cap on expedited shipment cost"),
                ("FREIGHT_WEIGHT_TARIFF_PER_KG", ws_cfg.freight_weight_tariff, "LOGISTICS", "Optional weight tariff per kg for expedite estimates"),
                ("TRANSIT_DELAY_DAILY_DECAY", 0.18, "SIMULATION", "Daily logistics transit availability decay factor"),
            ]
            for pkey, pval, pcat, pdesc in policies:
                try:
                    self.conn.execute(
                        f"""
                        INSERT OR REPLACE INTO {qualified}.POLICY_PARAMETERS
                            (policy_key, policy_value, policy_category, description, updated_at)
                        VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                        """,
                        [pkey, float(pval), pcat, pdesc],
                    )
                except Exception as exc:
                    errors.append(f"[POLICY] {pkey} -> {type(exc).__name__}: {str(exc)[:240]}")

            if errors:
                raise DatabaseBootstrapError(
                    f"Database bootstrap failed with {len(errors)} error(s):\n  - " + "\n  - ".join(errors)
                )

            self._schema_bootstrapped = True
            self._baseline_cache = None
            self.state_version += 1
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return self.mode, elapsed_ms

    def ingest_table(self, table_name: str, df: pd.DataFrame, persist_csv: bool = True) -> int:
        """Replaces a table in memory, persists CSV if requested, and syncs directly to DuckDB."""
        key = table_name.upper()
        with _DUCKDB_LOCK:
            self.ensure_data_loaded()
            self.tables[key] = df.copy()
            if persist_csv:
                self.data_dir.mkdir(parents=True, exist_ok=True)
                self.tables[key].to_csv(self.data_dir / f"{key.lower()}.csv", index=False)
            if self._schema_bootstrapped and self.conn is not None:
                self._load_table_into_db(key, self.tables[key])
                if key == "SUPPLIER_CATALOG_CROSS_REF":
                    self._refresh_udf_catalog_map()
            self._baseline_cache = None
            self.state_version += 1
            return len(self.tables[key])

    def _fetch_df(self, sql: str) -> pd.DataFrame:
        assert self.conn is not None
        df = self.conn.execute(sql).df()
        df.columns = [str(c).lower() for c in df.columns]
        return df

    def execute_readonly_query(self, sql: str) -> pd.DataFrame:
        with _DUCKDB_LOCK:
            self._ensure_ready()
            if self.conn is None:
                raise RuntimeError("DuckDB connection is not active.")
            self.conn.execute("SET enable_external_access = false")
            self.conn.execute("BEGIN READ ONLY")
            try:
                df = self._fetch_df(sql)
            except Exception:
                self.conn.execute("ROLLBACK")
                raise
            self.conn.execute("COMMIT")
            return df

    def _sync_simulation_parameters(
        self,
        transit_delay_days: int = 0,
        quarantine_defect_pct: float = 0.0,
        demand_surge_multiplier: float = 1.0,
    ) -> None:
        if self.conn is None:
            raise DatabaseWriteError("No live DuckDB connection available.")
        try:
            self.conn.execute(f"SET VARIABLE tonoplast_session_id = '{self.session_id}'")
            self.conn.execute(
                f"""
                INSERT OR REPLACE INTO {self.sql_schema}.SIMULATION_PARAMETERS
                    (session_id, transit_delay_days, quarantine_defect_pct, demand_surge_multiplier, updated_at)
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                """,
                [
                    self.session_id,
                    int(transit_delay_days),
                    float(quarantine_defect_pct),
                    float(demand_surge_multiplier),
                ],
            )
            cutoff = datetime.now() - timedelta(days=1)
            self.conn.execute(
                f"DELETE FROM {self.sql_schema}.SIMULATION_PARAMETERS WHERE updated_at < ?",
                [cutoff],
            )
        except Exception as exc:
            raise DatabaseWriteError(f"Simulation parameters could not be synced: {exc}") from exc

    def _ensure_ready(self) -> None:
        self.ensure_data_loaded()
        if self.conn is None or not self._schema_bootstrapped:
            self.bootstrap_schema_and_data()
        else:
            self._sync_dirty_tables()

    def _make_telemetry(
        self,
        compute_source: str,
        elapsed_ms: float,
        stages: Dict[str, float],
        table_row_counts: Dict[str, int],
        total_asns: int,
        sim_params: Dict[str, Any],
    ) -> Dict[str, Any]:
        return {
            "engine_mode": self.mode,
            "compute_source": compute_source,
            "connected": self.conn is not None,
            "fallback_reason": self.last_fallback_reason,
            "latency_ms": elapsed_ms,
            "latency_sla_target_ms": 50.0,
            "total_rows_evaluated": int(sum(table_row_counts.values())),
            "total_asns": int(total_asns),
            "table_row_counts": table_row_counts,
            "schema": self.schema,
            "db_path": self.db_path,
            "session_id": self.session_id,
            "state_version": self.state_version,
            "demo_mode": self.demo_mode,
            "plugins": {
                "discovered": list(self.plugins.discovered_plugins),
                "connectors": sorted(self.plugins.connectors.keys()),
                "notification_sinks": len(self.plugins.notification_sinks),
            },
            "udf_engine": "DUCKDB_IN_PROCESS_UDFS",
            "simulation_parameters": sim_params,
            "is_simulated": bool(
                int(sim_params["transit_delay_days"]) > 0
                or float(sim_params["quarantine_defect_pct"]) > 0.0
                or float(sim_params["demand_surge_multiplier"]) != 1.0
            ),
            "latency_stages_ms": stages,
        }

    def _baseline_cache_key(self) -> Tuple[Any, ...]:
        t = self.tables
        return (
            self.conn is not None,
            self._schema_bootstrapped,
            self.state_version,
            len(t.get("ASN_PLANNER_OVERRIDES", [])),
            len(t.get("AUDIT_LOG_LEDGER", [])),
            len(t.get("ASN_LINES_RAW", [])),
            id(t.get("ASN_LINES_RAW")),
            id(t.get("PURCHASE_ORDER_LINES")),
            id(t.get("SUPPLIER_CATALOG_CROSS_REF")),
            id(t.get("BILL_OF_MATERIALS")),
            id(t.get("WAREHOUSE_INVENTORY_LEDGER")),
            id(t.get("PRODUCTION_SCHEDULES")),
            len(t.get("SUPPLIER_INVOICES", [])),
            id(t.get("SUPPLIER_INVOICES")),
        )

    @staticmethod
    def _summarize_ap_mart(ap_df: pd.DataFrame) -> Dict[str, Any]:
        """Compute deterministic cash-recovery totals from vw_ap_three_way_reconciliation."""
        if ap_df is None or len(ap_df) == 0:
            return {
                "invoice_line_count": 0,
                "flagged_invoice_count": 0,
                "clean_match_count": 0,
                "total_billed_amount": 0.0,
                "disputed_cash_amount": 0.0,
                "approved_payable_amount": 0.0,
                "duplicate_invoice_amount": 0.0,
                "rate_overcharge_amount": 0.0,
                "qty_overbill_amount": 0.0,
                "unmatched_po_amount": 0.0,
                "short_delivery_line_count": 0,
            }

        billed = pd.to_numeric(ap_df["billed_line_amount"], errors="coerce").fillna(0.0)
        disputed = pd.to_numeric(ap_df["disputed_cash_amount"], errors="coerce").fillna(0.0)
        approved = pd.to_numeric(ap_df["approved_payable_amount"], errors="coerce").fillna(0.0)
        rate_amt = pd.to_numeric(ap_df["rate_overcharge_amount"], errors="coerce").fillna(0.0)
        qty_amt = pd.to_numeric(ap_df["qty_overbill_amount"], errors="coerce").fillna(0.0)
        verdicts = ap_df["ap_verdict"].astype(str)

        dup_amt = float(billed[verdicts == "DUPLICATE_INVOICE"].sum())
        unmatched_amt = float(billed[verdicts == "UNMATCHED_PO"].sum())
        flagged_cnt = int((verdicts != "CLEAN_3WAY_MATCH").sum())
        clean_cnt = int((verdicts == "CLEAN_3WAY_MATCH").sum())
        short_deliv_cnt = int(ap_df["has_short_delivery"].fillna(False).astype(bool).sum()) if "has_short_delivery" in ap_df.columns else 0

        return {
            "invoice_line_count": int(len(ap_df)),
            "flagged_invoice_count": flagged_cnt,
            "clean_match_count": clean_cnt,
            "total_billed_amount": round(float(billed.sum()), 2),
            "disputed_cash_amount": round(float(disputed.sum()), 2),
            "approved_payable_amount": round(float(approved.sum()), 2),
            "duplicate_invoice_amount": round(dup_amt, 2),
            "rate_overcharge_amount": round(float(rate_amt.sum()), 2),
            "qty_overbill_amount": round(float(qty_amt.sum()), 2),
            "unmatched_po_amount": round(unmatched_amt, 2),
            "short_delivery_line_count": short_deliv_cnt,
        }

    def compute_analytical_marts(
        self,
        transit_delay_days: int = 0,
        quarantine_defect_pct: float = 0.0,
        demand_surge_multiplier: float = 1.0,
    ) -> Dict[str, Any]:
        """Evaluates all 5 DuckDB SQL analytical views for baseline or what-if disruption scenarios."""
        import time

        with _DUCKDB_LOCK:
            self._ensure_ready()
            sim_active = (
                int(transit_delay_days) > 0
                or float(quarantine_defect_pct) > 0.0
                or float(demand_surge_multiplier) != 1.0
            )

            if not sim_active:
                key = self._baseline_cache_key()
                if self._baseline_cache is not None and self._baseline_cache[0] == key:
                    return dict(self._baseline_cache[1])

            t0 = time.perf_counter()
            s = self.sql_schema
            stages: Dict[str, float] = {}

            self._sync_simulation_parameters(
                transit_delay_days=transit_delay_days,
                quarantine_defect_pct=quarantine_defect_pct,
                demand_surge_multiplier=demand_surge_multiplier,
            )

            def timed(name: str, sql: str) -> pd.DataFrame:
                ts = time.perf_counter()
                df = self._fetch_df(sql)
                stages[name] = round((time.perf_counter() - ts) * 1000.0, 2)
                return df

            risk_df = timed("view_bom_line_starvation_risk", f"SELECT * FROM {s}.vw_bom_line_starvation_risk")

            if sim_active and self._baseline_cache is not None:
                base_res = self._baseline_cache[1]
                inv_mart = base_res.get("inventory_mart", pd.DataFrame())
                asn_joined = base_res.get("asn_lineage_mart", pd.DataFrame())
                triage_queue = base_res.get("triage_queue", pd.DataFrame())
                ap_mart = base_res.get("ap_reconciliation_mart", pd.DataFrame())
                net_sum = float(risk_df["revenue_at_risk_net"].sum())
                leg_sum = float(risk_df["revenue_at_risk_legacy"].sum())
                idle_sum = float(risk_df["plant_idle_cost"].sum())
                freight_sum = float(risk_df["expedited_freight_cost"].sum())
                margin_ratio = domain_config.WorkspaceConfig.from_env().ebitda_margin_ratio
                roi_row = {
                    "unreconciled_exposure": leg_sum,
                    "net_exposure": net_sum,
                    "false_alarm_value_cleared": max(0.0, leg_sum - net_sum),
                    "plant_idle_cost": idle_sum,
                    "contribution_margin_at_risk": round(net_sum * margin_ratio, 2),
                    "unrecoverable_stoppage_exposure": round(idle_sum + (net_sum * margin_ratio), 2),
                    "total_stoppage_exposure": net_sum + idle_sum,
                    "estimated_expedite_cost": freight_sum,
                }
            else:
                roi_view_df = timed("view_exposure_summary", f"SELECT * FROM {s}.vw_exposure_summary")
                roi_row = roi_view_df.iloc[0].to_dict() if len(roi_view_df) > 0 else {}
                inv_mart = timed("view_inventory_true_atp", f"SELECT * FROM {s}.vw_inventory_true_atp")
                asn_joined = timed("view_asn_harmonized_lineage", f"SELECT * FROM {s}.vw_asn_harmonized_lineage")
                triage_queue = timed("view_triage_dispatch_queue", f"SELECT * FROM {s}.vw_triage_dispatch_queue")
                ap_mart = timed("view_ap_three_way_reconciliation", f"SELECT * FROM {s}.vw_ap_three_way_reconciliation")

        ts = time.perf_counter()
        sched_df = self.tables["PRODUCTION_SCHEDULES"]
        table_row_counts = {
            t: len(self.tables[t])
            for t in (
                "ASN_LINES_RAW",
                "PURCHASE_ORDER_LINES",
                "ITEM_MASTER",
                "BILL_OF_MATERIALS",
                "PRODUCTION_SCHEDULES",
                "WAREHOUSE_INVENTORY_LEDGER",
                "SUPPLIER_MASTER",
                "SUPPLIER_INVOICES",
                "ASN_PLANNER_OVERRIDES",
                "POLICY_PARAMETERS",
            )
            if t in self.tables
        }
        table_row_counts.setdefault("POLICY_PARAMETERS", 6)

        if len(sched_df) > 0:
            sched_units = pd.to_numeric(sched_df["planned_output_units"], errors="coerce").fillna(0.0)
            val_col = "finished_unit_value" if "finished_unit_value" in sched_df.columns else "finished_unit_value_inr"
            sched_vals = pd.to_numeric(sched_df[val_col], errors="coerce").fillna(0.0)
            total_sched_val = float((sched_units * sched_vals).sum())
        else:
            total_sched_val = 0.0

        false_alarms_cleared_count = (
            int((triage_queue["operational_verdict"] == "FALSE_STARVATION_CLEARED_BY_UDF").sum())
            if len(triage_queue) > 0
            else 0
        )
        unmatched_po_count = (
            int((triage_queue["operational_verdict"] == "UNMATCHED_PO").sum())
            if len(triage_queue) > 0
            else 0
        )
        total_freight = float(roi_row.get("estimated_expedite_cost", 0.0))
        total_idle_loss = float(roi_row.get("plant_idle_cost", 0.0))
        contrib_margin = float(roi_row.get("contribution_margin_at_risk", 0.0))
        unrecov_stop = float(roi_row.get("unrecoverable_stoppage_exposure", 0.0))
        ap_summary = self._summarize_ap_mart(ap_mart)

        financial_roi_mart = {
            "total_scheduled_value": total_sched_val,
            "unreconciled_exposure": float(roi_row.get("unreconciled_exposure", 0.0)),
            "net_exposure": float(roi_row.get("net_exposure", 0.0)),
            "cleared_false_alarms_value": float(roi_row.get("false_alarm_value_cleared", 0.0)),
            "plant_idle_cost": total_idle_loss,
            "contribution_margin_at_risk": contrib_margin,
            "unrecoverable_stoppage_exposure": unrecov_stop,
            "total_stoppage_exposure": float(roi_row.get("total_stoppage_exposure", 0.0)),
            "estimated_expedite_cost": total_freight,
            "false_alarms_cleared_count": false_alarms_cleared_count,
            "unmatched_po_count": unmatched_po_count,
            "ap_total_billed_amount": ap_summary["total_billed_amount"],
            "ap_disputed_cash_amount": ap_summary["disputed_cash_amount"],
            "ap_approved_payable_amount": ap_summary["approved_payable_amount"],
            "ap_flagged_invoice_count": ap_summary["flagged_invoice_count"],
        }
        stages["triage_and_roi_rollup"] = round((time.perf_counter() - ts) * 1000.0, 2)

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        compute_source = "DUCKDB_SIMULATION" if sim_active else "DUCKDB_VIEWS"
        sim_params = {
            "transit_delay_days": int(transit_delay_days),
            "quarantine_defect_pct": float(quarantine_defect_pct),
            "demand_surge_multiplier": float(demand_surge_multiplier),
        }
        telemetry = self._make_telemetry(
            compute_source,
            elapsed_ms,
            stages,
            table_row_counts,
            table_row_counts.get("ASN_LINES_RAW", 0),
            sim_params,
        )

        result = {
            "engine_mode": self.mode,
            "compute_source": compute_source,
            "query_latency_ms": elapsed_ms,
            "inventory_mart": inv_mart,
            "asn_lineage_mart": asn_joined,
            "bom_risk_mart": risk_df,
            "triage_queue": triage_queue,
            "ap_reconciliation_mart": ap_mart,
            "ap_summary": ap_summary,
            "financial_roi_mart": financial_roi_mart,
            "telemetry": telemetry,
        }
        if not sim_active:
            self._baseline_cache = (self._baseline_cache_key(), result)
        return dict(result)

    def _scenario_totals(
        self,
        transit_delay_days: int,
        quarantine_defect_pct: float,
        demand_surge_multiplier: float,
    ) -> Tuple[float, float]:
        with _DUCKDB_LOCK:
            self._ensure_ready()
            self._sync_simulation_parameters(transit_delay_days, quarantine_defect_pct, demand_surge_multiplier)
            row = self._fetch_df(
                f"SELECT COALESCE(SUM(revenue_at_risk_net), 0.0) AS net_risk, "
                f"COALESCE(SUM(total_stoppage_exposure), 0.0) AS exposure "
                f"FROM {self.sql_schema}.vw_bom_line_starvation_risk"
            ).iloc[0]
            return float(row["net_risk"]), float(row["exposure"])

    def compute_simulation_marts(
        self,
        transit_delay_days: int = 0,
        quarantine_defect_pct: float = 0.0,
        demand_surge_multiplier: float = 1.0,
    ) -> Dict[str, Any]:
        """Computes baseline vs disrupted state plus a strictly additive attribution waterfall."""
        baseline = self.compute_analytical_marts(0, 0.0, 1.0)
        simulated = self.compute_analytical_marts(transit_delay_days, quarantine_defect_pct, demand_surge_multiplier)

        base_net = float(baseline["financial_roi_mart"]["net_exposure"])
        sim_net = float(simulated["financial_roi_mart"]["net_exposure"])
        delta_net = sim_net - base_net

        base_exposure = float(baseline["financial_roi_mart"]["total_stoppage_exposure"])
        sim_exposure = float(simulated["financial_roi_mart"]["total_stoppage_exposure"])
        delta_exposure = sim_exposure - base_exposure

        def _min_hours(df: pd.DataFrame) -> float:
            if len(df) == 0 or "hours_to_starvation_harmonized" not in df.columns:
                return float(domain_config.PLANNING_HORIZON_HOURS)
            vals = pd.to_numeric(df["hours_to_starvation_harmonized"], errors="coerce").dropna()
            return float(vals.min()) if len(vals) > 0 else float(domain_config.PLANNING_HORIZON_HOURS)

        base_min_hrs = _min_hours(baseline["bom_risk_mart"])
        sim_min_hrs = _min_hours(simulated["bom_risk_mart"])
        delta_hrs = round(sim_min_hrs - base_min_hrs, 1)

        step1_net, _ = self._scenario_totals(transit_delay_days, 0.0, 1.0)
        step2_net, _ = self._scenario_totals(transit_delay_days, quarantine_defect_pct, 1.0)
        # Restore active scenario parameters on connection
        self._sync_simulation_parameters(transit_delay_days, quarantine_defect_pct, demand_surge_multiplier)

        s0 = round(base_net, 2)
        s1 = round(step1_net, 2)
        s2 = round(step2_net, 2)
        s3 = round(sim_net, 2)

        waterfall_data = [
            {"Stage": "1. Baseline True Shortage", "Amount": s0, "Type": "relative"},
            {"Stage": "2. Logistics Transit Drift", "Amount": round(s1 - s0, 2), "Type": "relative"},
            {"Stage": "3. Quarantine Defect Spike", "Amount": round(s2 - s1, 2), "Type": "relative"},
            {"Stage": "4. Surge Output Demand", "Amount": round(s3 - s2, 2), "Type": "relative"},
            {"Stage": "Total Simulated Exposure", "Amount": s3, "Type": "total"},
        ]

        return {
            "baseline": baseline,
            "simulated": simulated,
            "delta_net_exposure": delta_net,
            "delta_total_exposure": delta_exposure,
            "delta_min_hours_to_halt": delta_hrs,
            "waterfall_data": waterfall_data,
            "simulation_parameters": {
                "transit_delay_days": int(transit_delay_days),
                "quarantine_defect_pct": float(quarantine_defect_pct),
                "demand_surge_multiplier": float(demand_surge_multiplier),
            },
        }

    def _log_audit_event(
        self,
        event_type: str,
        asn_line_id: str,
        resolved_part_num: str,
        normalized_qty: float,
        normalized_uom: str,
        action: str,
        operator_id: str,
    ) -> str:
        audit_df = self.tables.get("AUDIT_LOG_LEDGER")
        if audit_df is None or len(audit_df) == 0:
            prev_hash = GENESIS_HASH
            next_seq = 1
        else:
            prev_hash = str(audit_df.iloc[-1].get("sha256_hash", GENESIS_HASH))
            next_seq = len(audit_df) + 1

        ts_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        event_id = f"AUD-{datetime.now().strftime('%Y%m%d')}-{next_seq:04d}"
        payload = f"{event_id}|{event_type}|{asn_line_id}|{resolved_part_num}|{float(normalized_qty):.2f}|{normalized_uom}|{action}|{operator_id}|{ts_str}|{prev_hash}"
        sha256_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()

        new_audit_row = pd.DataFrame(
            [
                {
                    "event_id": event_id,
                    "event_type": event_type,
                    "asn_line_id": asn_line_id,
                    "resolved_part_num": resolved_part_num,
                    "normalized_qty": float(normalized_qty),
                    "normalized_uom": normalized_uom,
                    "action": action,
                    "operator_id": operator_id,
                    "timestamp": ts_str,
                    "sha256_hash": sha256_hash,
                    "prev_hash": prev_hash,
                }
            ]
        )
        updated_audit = (
            new_audit_row
            if audit_df is None or len(audit_df) == 0
            else pd.concat([audit_df, new_audit_row], ignore_index=True)
        )
        self.tables["AUDIT_LOG_LEDGER"] = updated_audit
        self.data_dir.mkdir(parents=True, exist_ok=True)
        updated_audit.to_csv(self.data_dir / "audit_log_ledger.csv", index=False)

        if self._schema_bootstrapped and self.conn is not None:
            try:
                self.conn.execute(
                    f"""
                    INSERT OR REPLACE INTO {self.sql_schema}.AUDIT_LOG_LEDGER
                        (event_id, event_type, asn_line_id, resolved_part_num, normalized_qty,
                         normalized_uom, action, operator_id, timestamp, sha256_hash, prev_hash)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        event_id,
                        event_type,
                        asn_line_id,
                        resolved_part_num,
                        float(normalized_qty),
                        normalized_uom,
                        action,
                        operator_id,
                        ts_str,
                        sha256_hash,
                        prev_hash,
                    ],
                )
                self._table_snapshots["AUDIT_LOG_LEDGER"] = id(updated_audit)
            except Exception as exc:
                raise DatabaseWriteError(f"Audit event insert failed: {exc}") from exc

        return sha256_hash

    def get_verified_audit_ledger(self) -> Tuple[pd.DataFrame, bool]:
        """Verifies the cryptographic SHA-256 hash chain across all recorded planner actions."""
        self.ensure_data_loaded()
        audit_df = self.tables.get("AUDIT_LOG_LEDGER")
        if audit_df is None or len(audit_df) == 0:
            return pd.DataFrame(), True

        df = audit_df.copy()
        is_valid = True
        statuses = []
        for pos, (_, row) in enumerate(df.iterrows()):
            expected_prev = GENESIS_HASH if pos == 0 else str(df.iloc[pos - 1]["sha256_hash"])
            curr_prev = str(row["prev_hash"])
            if curr_prev != expected_prev:
                is_valid = False
                statuses.append(False)
                continue
            payload = (
                f"{row['event_id']}|{row['event_type']}|{row['asn_line_id']}|"
                f"{row['resolved_part_num']}|{float(row['normalized_qty']):.2f}|"
                f"{row['normalized_uom']}|{row['action']}|{row['operator_id']}|"
                f"{row['timestamp']}|{curr_prev}"
            )
            match = hashlib.sha256(payload.encode("utf-8")).hexdigest() == str(row["sha256_hash"])
            if not match:
                is_valid = False
            statuses.append(match)

        df["chain_verified"] = statuses
        return df, is_valid

    def approve_harmonization_override(
        self,
        asn_line_id: str,
        resolved_part_num: str,
        normalized_qty: float,
        normalized_uom: str,
        normalized_eta_date: str,
        action: str = "PLANNER_APPROVED_EXPEDITE",
        user: str = "materials_planner",
    ) -> float:
        import time

        t0 = time.perf_counter()
        with _DUCKDB_LOCK:
            self._ensure_ready()

            tenant = self.plugins.auth_provider.current_tenant()
            if not self.plugins.auth_provider.can_approve_override(tenant):
                raise DatabaseWriteError(f"User '{tenant.user_id}' lacks override approval permission.")

            ov_df = self.tables["ASN_PLANNER_OVERRIDES"]
            ov_df = ov_df[ov_df["asn_line_id"] != asn_line_id].copy()

            self._log_audit_event(
                event_type="OVERRIDE_APPROVED",
                asn_line_id=asn_line_id,
                resolved_part_num=resolved_part_num,
                normalized_qty=normalized_qty,
                normalized_uom=normalized_uom,
                action=action,
                operator_id=user,
            )

            resolved_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            new_row = pd.DataFrame(
                [
                    {
                        "asn_line_id": asn_line_id,
                        "resolved_part_num": resolved_part_num,
                        "normalized_qty": float(normalized_qty),
                        "normalized_uom": normalized_uom,
                        "normalized_eta_date": normalized_eta_date,
                        "resolution_action": action,
                        "resolved_by": user,
                        "resolved_at": resolved_ts,
                    }
                ]
            )
            updated = new_row if len(ov_df) == 0 else pd.concat([ov_df, new_row], ignore_index=True)
            self.tables["ASN_PLANNER_OVERRIDES"] = updated
            updated.to_csv(self.data_dir / "asn_planner_overrides.csv", index=False)

            try:
                assert self.conn is not None
                self.conn.execute(
                    f"""
                    INSERT OR REPLACE INTO {self.sql_schema}.ASN_PLANNER_OVERRIDES
                        (asn_line_id, resolved_part_num, normalized_qty, normalized_uom,
                         normalized_eta_date, resolution_action, resolved_by, resolved_at)
                    VALUES (?, ?, ?, ?, CAST(? AS DATE), ?, ?, CAST(? AS TIMESTAMP))
                    """,
                    [
                        str(asn_line_id),
                        str(resolved_part_num),
                        float(normalized_qty),
                        str(normalized_uom),
                        str(normalized_eta_date),
                        str(action),
                        str(user),
                        resolved_ts,
                    ],
                )
                self._table_snapshots["ASN_PLANNER_OVERRIDES"] = id(updated)
                self._baseline_cache = None
                self.state_version += 1
            except Exception as exc:
                raise DatabaseWriteError(f"Planner override for {asn_line_id} failed: {exc}") from exc

        for sink in self.plugins.notification_sinks:
            sink.notify_shortage(
                {
                    "event": "OVERRIDE_APPROVED",
                    "asn_line_id": asn_line_id,
                    "resolved_part_num": resolved_part_num,
                    "normalized_qty": float(normalized_qty),
                    "action": action,
                },
                tenant,
            )

        return round((time.perf_counter() - t0) * 1000.0, 2)

    def revert_planner_override(
        self,
        asn_line_id: str,
        user: str = "materials_planner",
    ) -> float:
        import time

        t0 = time.perf_counter()
        with _DUCKDB_LOCK:
            self._ensure_ready()
            ov_df = self.tables["ASN_PLANNER_OVERRIDES"]
            target_rows = ov_df[ov_df["asn_line_id"] == asn_line_id]
            if len(target_rows) == 0:
                return round((time.perf_counter() - t0) * 1000.0, 2)

            reverted = target_rows.iloc[0]
            remaining_ov = ov_df[ov_df["asn_line_id"] != asn_line_id].copy()
            self.tables["ASN_PLANNER_OVERRIDES"] = remaining_ov
            remaining_ov.to_csv(self.data_dir / "asn_planner_overrides.csv", index=False)

            self._log_audit_event(
                event_type="OVERRIDE_REVERTED",
                asn_line_id=asn_line_id,
                resolved_part_num=str(reverted.get("resolved_part_num", "UNKNOWN")),
                normalized_qty=float(reverted.get("normalized_qty", 0.0)),
                normalized_uom=str(reverted.get("normalized_uom", "EA")),
                action="ROLLBACK_REVERT_TO_BASELINE",
                operator_id=user,
            )

            try:
                assert self.conn is not None
                self.conn.execute(
                    f"DELETE FROM {self.sql_schema}.ASN_PLANNER_OVERRIDES WHERE asn_line_id = ?",
                    [asn_line_id],
                )
                self._table_snapshots["ASN_PLANNER_OVERRIDES"] = id(remaining_ov)
                self._baseline_cache = None
                self.state_version += 1
            except Exception as exc:
                raise DatabaseWriteError(f"Revert of override {asn_line_id} failed: {exc}") from exc

        return round((time.perf_counter() - t0) * 1000.0, 2)

    def reset_planner_overrides(self) -> float:
        import time

        t0 = time.perf_counter()
        with _DUCKDB_LOCK:
            self._ensure_ready()
            empty_ov = self._empty_table_df("ASN_PLANNER_OVERRIDES")
            self.tables["ASN_PLANNER_OVERRIDES"] = empty_ov
            empty_ov.to_csv(self.data_dir / "asn_planner_overrides.csv", index=False)

            self._log_audit_event(
                event_type="ALL_OVERRIDES_RESET",
                asn_line_id="ALL",
                resolved_part_num="ALL",
                normalized_qty=0.0,
                normalized_uom="ALL",
                action="SYSTEM_RESET_ALL_OVERRIDES",
                operator_id="materials_planner",
            )

            try:
                assert self.conn is not None
                self.conn.execute(f"DELETE FROM {self.sql_schema}.ASN_PLANNER_OVERRIDES")
                self._table_snapshots["ASN_PLANNER_OVERRIDES"] = id(empty_ov)
                self._baseline_cache = None
                self.state_version += 1
            except Exception as exc:
                raise DatabaseWriteError(f"Planner overrides reset failed: {exc}") from exc

        return round((time.perf_counter() - t0) * 1000.0, 2)

    @staticmethod
    def _excel_safe_df(df: pd.DataFrame) -> pd.DataFrame:
        """Strip tz-aware timestamps cleanly so openpyxl writes every frame without error."""
        safe = df.copy()
        for col in safe.columns:
            dtype = safe[col].dtype
            if pd.api.types.is_datetime64_any_dtype(dtype):
                safe[col] = safe[col].astype(str)
        return safe

    def export_reconciliation_workbook(self) -> bytes:
        """Build a 6-sheet Excel reconciliation & 3-way AP discrepancy workbook from live DuckDB marts."""
        from openpyxl.styles import Font

        with _DUCKDB_LOCK:
            marts = self.compute_analytical_marts()
            audit_df, chain_valid = self.get_verified_audit_ledger()

            ws_cfg = domain_config.WorkspaceConfig.from_env()
            roi = marts.get("financial_roi_mart", {}) or {}
            ap_summary = marts.get("ap_summary", {}) or {}
            inv_df = marts.get("inventory_mart", pd.DataFrame()).copy()
            bom_df = marts.get("bom_risk_mart", pd.DataFrame()).copy()
            triage_df = marts.get("triage_queue", pd.DataFrame()).copy()
            asn_df = marts.get("asn_lineage_mart", pd.DataFrame()).copy()
            ap_df = marts.get("ap_reconciliation_mart", pd.DataFrame()).copy()

            asn_sheet_df = triage_df if len(triage_df) > 0 else asn_df
            if len(asn_sheet_df) > 0 and "po_ordered_qty" in asn_sheet_df.columns and "harmonized_shipped_qty" in asn_sheet_df.columns:
                po_q = pd.to_numeric(asn_sheet_df["po_ordered_qty"], errors="coerce").fillna(0.0)
                ship_q = pd.to_numeric(asn_sheet_df["harmonized_shipped_qty"], errors="coerce").fillna(0.0)
                asn_sheet_df["qty_variance"] = (po_q - ship_q).round(2)

            if len(audit_df) == 0:
                audit_export_df = pd.DataFrame(columns=[*self._TABLE_COLUMNS["AUDIT_LOG_LEDGER"], "chain_verified"])
            else:
                audit_export_df = audit_df

            phantom_units = (
                int(pd.to_numeric(inv_df["phantom_inventory_qty"], errors="coerce").fillna(0.0).sum())
                if len(inv_df) > 0 and "phantom_inventory_qty" in inv_df.columns
                else 0
            )
            phantom_value = (
                float(pd.to_numeric(inv_df["phantom_inventory_value"], errors="coerce").fillna(0.0).sum())
                if len(inv_df) > 0 and "phantom_inventory_value" in inv_df.columns
                else 0.0
            )
            active_threats = (
                int((pd.to_numeric(triage_df["revenue_at_risk_net"], errors="coerce").fillna(0.0) > 0).sum())
                if len(triage_df) > 0 and "revenue_at_risk_net" in triage_df.columns
                else 0
            )
            unmatched_pos = (
                int((triage_df["operational_verdict"] == "UNMATCHED_PO").sum())
                if len(triage_df) > 0 and "operational_verdict" in triage_df.columns
                else 0
            )

            summary_rows = [
                ("Facility / Workspace", ws_cfg.facility_name, "TONOPLAST_FACILITY_NAME"),
                ("Currency Code", ws_cfg.currency_code, f"Display symbol: {ws_cfg.currency_symbol}"),
                ("Timezone", ws_cfg.timezone, "Workspace display timezone"),
                ("DuckDB Schema", self.schema, f"State version {self.state_version}"),
                ("Generated At (UTC)", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"), "Point-in-time snapshot"),
                ("Local Integrity Hash Chain", "VERIFIED" if chain_valid else "MISMATCH", f"{len(audit_df)} audit event(s)"),
                ("Total ASNs Evaluated", len(asn_df), "Rows in ASN_LINES_RAW"),
                ("Exceptions Queued", len(triage_df), "Rows in vw_triage_dispatch_queue"),
                ("Unmatched PO Dispatches", unmatched_pos, "Dispatches missing matching PO line"),
                ("Active Shortage Dispatches", active_threats, "Dispatches linked to line stoppage exposure"),
                ("UOM / SKU Alarms Resolved", int(roi.get("false_alarms_cleared_count", 0)), "Cleared by deterministic UOM/SKU matching"),
                ("Total Scheduled Output Value", float(roi.get("total_scheduled_value", 0.0)), ws_cfg.currency_code),
                ("Unreconciled Pipeline Exposure", float(roi.get("unreconciled_exposure", 0.0)), ws_cfg.currency_code),
                ("Confirmed Net Exposure", float(roi.get("net_exposure", 0.0)), ws_cfg.currency_code),
                ("Resolved Exposure Delta", float(roi.get("cleared_false_alarms_value", 0.0)), ws_cfg.currency_code),
                ("Phantom Stock Units", phantom_units, "SUM(MAX(0, ERP - WMS))"),
                ("Phantom Stock Value Variance", round(phantom_value, 2), ws_cfg.currency_code),
                ("Plant Downtime Exposure", float(roi.get("plant_idle_cost", 0.0)), ws_cfg.currency_code),
                ("Total Stoppage Exposure", float(roi.get("total_stoppage_exposure", 0.0)), ws_cfg.currency_code),
                ("3-Way AP Invoices Audited", int(ap_summary.get("invoice_line_count", 0)), "Rows in SUPPLIER_INVOICES"),
                ("Flagged AP Invoice Lines", int(ap_summary.get("flagged_invoice_count", 0)), "RATE_ABOVE_PO / INVOICE_EXCEEDS_GRN / DUPLICATE_INVOICE / SHORT_DELIVERY"),
                ("Total AP Billed Value", float(ap_summary.get("total_billed_amount", 0.0)), ws_cfg.currency_code),
                ("Blocked AP Cash Leak", float(ap_summary.get("disputed_cash_amount", 0.0)), ws_cfg.currency_code),
                ("Approved Clean AP Payable", float(ap_summary.get("approved_payable_amount", 0.0)), ws_cfg.currency_code),
            ]
            summary_df = pd.DataFrame(summary_rows, columns=["Metric", "Value", "Notes"])

            sheets = {
                "Executive_Summary": summary_df,
                "ASN_Reconciliation": asn_sheet_df,
                "True_ATP_&_Phantom_Stock": inv_df,
                "BOM_Starvation_Risks": bom_df,
                "AP_3Way_Reconciliation": ap_df,
                "SHA256_Audit_Ledger": audit_export_df,
            }

            buf = BytesIO()
            with pd.ExcelWriter(buf, engine="openpyxl") as writer:
                for sheet_name, df in sheets.items():
                    self._excel_safe_df(df).to_excel(writer, sheet_name=sheet_name, index=False)
                bold_font = Font(bold=True)
                for ws in writer.sheets.values():
                    for cell in ws[1]:
                        cell.font = bold_font
                    for col_cells in ws.columns:
                        col_letter = col_cells[0].column_letter
                        max_len = max((len(str(c.value or "")) for c in col_cells), default=12)
                        ws.column_dimensions[col_letter].width = min(max(max_len + 3, 14), 48)
            return buf.getvalue()
