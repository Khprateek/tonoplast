# Case Study: Blocking 30.5% Invoice Overbilling & Clearing False Production Halts in DuckDB

> **Reproducible Reference Benchmark (`seed=202610`)** — Every figure in this case study is generated deterministically from Tonoplast's built-in anonymized manufacturing model (`tonoplast.data_generator`) and can be reproduced locally in under 10 seconds via `tonoplast audit --demo` or `tonoplast serve --demo`.

---

## Executive Summary

Mid-size discrete manufacturers typically run two disconnected spreadsheet reconciliation loops every Monday morning:

1. **Inbound Logistics & Production Readiness**: Supplier dispatches (ASNs) arrive as emails, CSVs, and portal extracts using pack units (`BOX_100`, `BAG_250`, `CRATE_50`, `MT`), vendor SKU aliases (`6204ZZ`, `DUC-HUB-14`), and mixed regional dates (`MM/DD/YYYY`, `DD/MM/YYYY`, Unix epochs). Legacy ERP gate rules quarantine these dispatches, triggering false assembly-line stoppage alarms while hiding genuine physical warehouse deficits.
2. **Pre-Payment Accounts Payable (AP) Verification**: Suppliers submit invoices referencing PO totals, unapproved rate increases, unreceived split-shipment quantities, or duplicate invoice transmissions.

Running **Tonoplast Community** (`DuckDB` columnar SQL + deterministic Python UDFs) against the 4-line **Chakan Plant Reference Model** (`4` active assembly lines, `378.75 M` scheduled output, `500` ASN rows, `11` supplier invoice lines across `32.114 M` billed):

| Reconciliation Loop | Baseline / Unreconciled | Tonoplast Verified Outcome |
| :--- | ---: | ---: |
| **3-Way AP Audit (`PO ↔ GRN ↔ Invoice`)** | `32,114,000.00` billed across `11` invoice lines | **`9,790,500.00` (30.5%) blocked pre-payment**; `22,323,500.00` approved |
| **Dispatch & BOM Shortage Exposure** | `260,500,000.00` unreconciled pipeline alarm | **`207,595,000.00` false alarms cleared**; `52,905,000.00` true net risk isolated |
| **Warehouse True ATP Reconciliation** | `ERP` book counts overstated physical bins | **`13,855` phantom units (`11,841,000.00`) isolated** before scheduling |

*(Numbers above are currency-neutral units in the default `seed=202610` workspace; e.g., `Rs 97.91 L` blocked AP cash leak and `Rs 20.76 Cr` false stoppage alarms cleared in `INR`, or configure `TONOPLAST_CURRENCY_CODE=USD` for your plant.)*

---

## Part 1: 3-Way AP Pre-Payment Cash Defense (`vw_ap_three_way_reconciliation`)

Traditional AP spreadsheets break whenever suppliers bill in packaging or weight UOMs (`BOX_200`, `BAG_250`, `MT`) against `EA` or `KG` purchase orders. Tonoplast normalizes **both** invoice quantities and invoice unit prices into canonical `ITEM_MASTER` / PO units first, links deduplicated GRN/ASN receipts, and checks duplicates before releasing payment:

$$\text{Disputed Cash} = \text{Qty Overbill} + \text{Rate Overcharge on Billable GRN} \quad (\text{or } 100\% \text{ on Duplicate / Unmatched PO})$$

### Audit Breakdown (`32,114,000.00` Billed → `9,790,500.00` Blocked)

| Invoice # | PO # | Part SKU | Submitted Billed Qty / Rate | Harmonized vs GRN Receipt | PO Rate | Disputed Cash Blocked | Approved Payable | Verdict |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | ---: | :--- |
| `VINV-2026-9003` *(dup)* | `PO-2026-8804` | `ENG-CRK-5140-01` | `200 EA @ 28,500` | `200 / 200 EA` | `28,500` | **`5,700,000.00`** | `0.00` | `DUPLICATE_INVOICE` |
| `VINV-2026-9007` | `PO-2026-8810` | `AXL-HUB-DUC-14` | `600 EA @ 6,200` | `600 billed / 180 EA GRN (3.312 MT)` | `6,200` | **`2,604,000.00`** | `1,116,000.00` | `INVOICE_EXCEEDS_GRN` |
| `VINV-2026-9005` | `PO-2026-8806` | `ENG-INJ-PZO-22` | `1,000 EA @ 9,450` | `1,000 / 1,000 EA` | `8,900` | **`550,000.00`** | `8,900,000.00` | `RATE_ABOVE_PO` |
| `VINV-2026-9009` | `PO-2026-8813` | `EVC-STA-LAM-01` | `4.0 MT @ 335,000/MT` | `4,000 billed / 3,150 KG GRN (3.15 MT)` | `310/KG` | **`363,500.00`** | `976,500.00` | `RATE_ABOVE_PO` *(+ Qty Overbill)* |
| `VINV-2026-9001` | `PO-2026-8801` | `ENG-BRG-6204-01` | `3,000 EA @ 420` | `3,000 billed / 2,200 EA GRN (22 BOX_100)` | `420` | **`336,000.00`** | `924,000.00` | `INVOICE_EXCEEDS_GRN` |
| `VINV-2026-9010` | `PO-2026-9999-UNLINKED` | `CST-MANIFOLD-99` | `50 EA @ 3,700` | `50 billed / 0 GRN (No PO)` | `—` | **`185,000.00`** | `0.00` | `UNMATCHED_PO` |
| `VINV-2026-9002` | `PO-2026-8802` | `ENG-BLT-M12-109` | `26 BAG_250 @ 19,000` | `6,500 / 6,500 EA` (`76/EA`) | `68/EA` | **`52,000.00`** | `442,000.00` | `RATE_ABOVE_PO` |
| `VINV-2026-9003` | `PO-2026-8804` | `ENG-CRK-5140-01` | `200 EA @ 28,500` | `200 / 200 EA` | `28,500` | `0.00` | `5,700,000.00` | `CLEAN_3WAY_MATCH` |
| `VINV-2026-9006` | `PO-2026-8803` | `ENG-CRD-42CR-04` | `1,100 EA @ 2,450` | `1,100 / 1,100 EA` (`2,000 PO open`) | `2,450` | `0.00` | `2,695,000.00` | `SHORT_DELIVERY_VARIANCE` |
| `VINV-2026-9011` | `PO-2026-8816` | `RAW-STL-42CR-B` | `10.0 MT @ 118,000/MT` | `10,000 / 10,000 KG` (`118/KG`) | `118/KG` | `0.00` | `1,180,000.00` | `CLEAN_3WAY_MATCH` |
| `VINV-2026-9008` | `PO-2026-8812` | `AXL-SEL-FKM-85` | `10 BOX_200 @ 39,000` | `2,000 / 2,000 EA` (`195/EA`) | `195/EA` | `0.00` | `390,000.00` | `CLEAN_3WAY_MATCH` |

### Why UOM-Aware 3-Way Matching Matters
- **Zero False Positives on Pack/Weight Bills**: `VINV-2026-9008` (`10 BOX_200 @ 39,000`) and `VINV-2026-9011` (`10.0 MT @ 118,000`) pass cleanly as `CLEAN_3WAY_MATCH` because Tonoplast resolves `39,000 / 200 = 195/EA` and `118,000 / 1000 = 118/KG`.
- **No Double-Counting on Combined Rate + Qty Variance (`VINV-2026-9009`)**: Supplier billed `4.0 MT` (`4,000 KG`) when `3.15 MT` (`3,150 KG`) arrived, at `335/KG` vs PO `310/KG`. Tonoplast isolates `850 KG × 335 = 284,750.00` (`qty_overbill_amount`) + `3,150 KG × (335 - 310) = 78,750.00` (`rate_overcharge_amount`) = **`363,500.00`**, leaving exactly `3,150 × 310 = 976,500.00` approved payable.
- **Weight-to-Piece GRN Linkage (`VINV-2026-9007`)**: Supplier shipped `3.312 MT` (`180` hubs @ `18.4 kg/hub`) on `ASN-L-9011` and invoiced the full `600 EA` PO quantity. Without weight-to-piece harmonization, AP sees a valid PO match and overpays `420 EA × 6,200 = 2,604,000.00`.

---

## Part 2: Operational Shortage & True ATP Recovery

At the same time, the inbound ASN and BOM explosion views resolve the Monday-morning dispatch queue:

1. **False Stoppage Alarms Cleared (`207,595,000.00`)**: Dispatches quarantined for stripped hyphens (`ENGGSKMLS06`), Unix epoch ETAs (`1791763200`), or pack conversions (`15 BOX_100 = 1,500 EA`, `10 BOX_200 = 2,000 EA`) are linked back to production lines (`LINE-01-EURO6`..`LINE-04-EVDRIVE`).
2. **Phantom Stock Isolated (`13,855` units / `11,841,000.00`)**: Physical cycle counts and QA holds (`vw_inventory_true_atp`) remove unpickable ERP book stock before computing net BOM deficits (`52,905,000.00` net exposure + `26,283,000.00` downtime burn).
3. **Duplicate ASN Retransmissions Suppressed**: Duplicate `ASN-NSK-1180` (`1.200 MT`) is deduplicated via `transmission_seq = 1` so inbound supply is never double-counted.

---

## Reproduce This Case Study Locally

### 1. Run via CLI & Inspect the 6-Sheet Audit Workbook

```bash
# Headless DuckDB audit exporting the 6-sheet Excel pack (including AP_3Way_Reconciliation)
tonoplast audit --demo --out tonoplast_case_study_pack.xlsx --json
```

### 2. Explore Interactively in the Cockpit UI & REST API

```bash
tonoplast serve --demo
```

- Open **Tab 6 (`6. 3-Way AP Audit`)** at `http://localhost:8000` to inspect every blocked invoice, filter disputed lines, and export `tonoplast_ap_discrepancies.csv`.
- Query the REST API at `http://localhost:8000/api/v1/ap-discrepancies?flagged_only=true`.
- To audit **your own** ERP spreadsheets (SAP MB52/ME2N/MIRO, TallyPrime, Zoho, or custom CSV/XLSX), open **Tab 3 (`3. Import & Templates`)**, upload any sheet, and map custom columns interactively without touching Python.
