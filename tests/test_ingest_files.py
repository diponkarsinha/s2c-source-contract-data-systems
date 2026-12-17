import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from ingest_files import landing_path, plan


def test_landing_path_uses_date_from_file_name():
    assert landing_path("data/initial/sap/po_items/sap_po_items_ekpo_20261031.csv") == (
        "2026/10/31",
        "sap/po_items/2026/10/31/sap_po_items_ekpo_20261031.csv",
    )


def test_file_without_date_is_rejected():
    with pytest.raises(ValueError, match="no YYYYMMDD"):
        landing_path("data/incoming/sap/po_items/po_items.csv")


def test_plan_groups_by_date_and_skips_non_data_files():
    files = [
        "data/incoming/.gitkeep",
        "README.md",
        "data/incoming/sap/po_items/sap_po_items_ekpo_20261101.csv",
        "data/incoming/sap/invoices/sap_invoices_rseg_20261101.parquet",
        "data/incoming/sap/po_items/sap_po_items_ekpo_20261102.csv",
    ]
    result = plan(files)
    assert list(result) == ["2026/11/01", "2026/11/02"]
    assert len(result["2026/11/01"]) == 2


def test_generated_folder_is_delivered(tmp_path, monkeypatch):
    from ingest_files import folder_files

    target = tmp_path / "data" / "generated" / "sap" / "po_items"
    target.mkdir(parents=True)
    (target / "sap_po_items_ekpo_20261101.csv").write_text("x")
    monkeypatch.chdir(tmp_path)
    files = folder_files("data/generated")
    assert files == ["data/generated/sap/po_items/sap_po_items_ekpo_20261101.csv"]
    assert plan(files) == {
        "2026/11/01": [
            (files[0], "sap/po_items/2026/11/01/sap_po_items_ekpo_20261101.csv")
        ]
    }
