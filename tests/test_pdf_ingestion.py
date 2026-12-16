"""Tests for the optional PDF table extraction extra (issue #12)."""

from __future__ import annotations

import sys

from fastapi.testclient import TestClient
import pytest

from tonoplast.api.server import create_app
from tonoplast.ingestion import load_tabular_file, validate_and_prepare_table

pytest.importorskip("pdfplumber")


def _grid_table_page(rows: list[list[str]], col_w: float = 130.0, row_h: float = 20.0) -> bytes:
    """Content stream drawing a ruled table with one text string per cell."""
    x0, y_top = 40.0, 760.0
    n_cols = len(rows[0])
    ops = ["0.5 w"]
    for i in range(len(rows) + 1):
        y = y_top - i * row_h
        ops.append(f"{x0} {y} m {x0 + n_cols * col_w} {y} l S")
    for j in range(n_cols + 1):
        x = x0 + j * col_w
        ops.append(f"{x} {y_top} m {x} {y_top - len(rows) * row_h} l S")
    for i, row in enumerate(rows):
        for j, cell in enumerate(row):
            ops.append(f"BT /F1 9 Tf {x0 + j * col_w + 4} {y_top - (i + 1) * row_h + 6} Td ({cell}) Tj ET")
    return "\n".join(ops).encode()


def _make_pdf(pages: list[list[list[str]]], col_w: float = 130.0) -> bytes:
    """Minimal valid PDF (one ruled table per page) built without extra dependencies."""
    n = len(pages)
    page_ids = [4 + 2 * i for i in range(n)]
    objs: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: f"<< /Type /Pages /Kids [{' '.join(f'{p} 0 R' for p in page_ids)}] /Count {n} >>".encode(),
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    }
    for pid, rows in zip(page_ids, pages):
        stream = _grid_table_page(rows, col_w=col_w)
        objs[pid] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {pid + 1} 0 R >>"
        ).encode()
        objs[pid + 1] = f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream"
    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for oid in sorted(objs):
        offsets[oid] = len(out)
        out += f"{oid} 0 obj\n".encode() + objs[oid] + b"\nendobj\n"
    xref = len(out)
    size = max(objs) + 1
    out += f"xref\n0 {size}\n0000000000 65535 f \n".encode()
    for oid in range(1, size):
        out += f"{offsets[oid]:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


HEADER = ["PO Number", "Supplier SKU", "Qty", "UOM"]
PDF_BYTES = _make_pdf(
    [
        [HEADER, ["PO-DEMO-1", "0004521", "120", "EA"], ["PO-DEMO-1", "SKU-B", "2", "BOX"]],
        [HEADER, ["PO-DEMO-2", "SKU-C", "40", "KG"]],
    ]
)


def test_pdf_tables_extract_verbatim_with_page_citations() -> None:
    df = load_tabular_file(PDF_BYTES, filename="dispatch_challan.pdf")
    assert list(df.columns) == HEADER
    assert df.values.tolist() == [
        ["PO-DEMO-1", "0004521", "120", "EA"],
        ["PO-DEMO-1", "SKU-B", "2", "BOX"],
        ["PO-DEMO-2", "SKU-C", "40", "KG"],
    ]
    assert df.attrs["source_pages"] == [1, 1, 2]

    rep = validate_and_prepare_table(df, "ASN_LINES_RAW")
    assert rep.is_valid is True
    assert rep.rows_loaded == 3
    assert rep.dataframe.iloc[0]["raw_supplier_sku"] == "0004521"


def test_pdf_blank_and_duplicate_headers_across_pages() -> None:
    hdr = ["PO Number", "", "Supplier SKU", "Qty", "UOM", ""]
    pdf_bytes = _make_pdf(
        [
            [hdr, ["PO-1", "", "SKU-1", "10", "EA", ""]],
            [hdr, ["PO-2", "", "SKU-2", "20", "EA", ""]],
        ],
        col_w=85.0,
    )
    df = load_tabular_file(pdf_bytes, filename="blank_cols.pdf")
    assert list(df.columns) == ["PO Number", "column_2", "Supplier SKU", "Qty", "UOM", "column_6"]
    assert df.attrs["source_pages"] == [1, 2]
    rep = validate_and_prepare_table(df, "ASN_LINES_RAW")
    assert rep.is_valid is True
    assert rep.rows_loaded == 2


def test_pdf_upload_via_api_and_missing_extra(tmp_path, monkeypatch) -> None:
    api = create_app(data_dir=str(tmp_path), db_path=":memory:", demo_mode=False, shared=False)
    with TestClient(api) as client:
        r = client.post(
            "/api/v1/ingest/ASN_LINES_RAW",
            files={"file": ("challan.pdf", PDF_BYTES, "application/pdf")},
        )
        assert r.status_code == 200, r.text
        assert r.json()["rows_loaded"] == 3

        no_table = client.post(
            "/api/v1/ingest/ASN_LINES_RAW",
            files={"file": ("blank.pdf", _make_pdf([[[""]]]), "application/pdf")},
        )
        assert no_table.status_code == 400
        assert "No tables found" in no_table.json()["detail"]

        monkeypatch.setitem(sys.modules, "pdfplumber", None)
        missing = client.post(
            "/api/v1/ingest/ASN_LINES_RAW",
            files={"file": ("challan.pdf", PDF_BYTES, "application/pdf")},
        )
        assert missing.status_code == 400
        assert "tonoplast[pdf]" in missing.json()["detail"]
