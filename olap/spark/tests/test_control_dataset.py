from __future__ import annotations

import importlib.util
from pathlib import Path

CONTROL_DIR = Path(__file__).resolve().parents[2] / "control-dataset"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_control_dataset_matches_independent_expected_csvs(spark) -> None:
    gen = _load_module("generate_control_dataset", CONTROL_DIR / "generate_control_dataset.py")
    cmp_mod = _load_module("compare_control_output", CONTROL_DIR / "compare_control_output.py")

    data_dir = CONTROL_DIR / "data"
    # Verify committed CSVs & raw JSONL are deterministic and up-to-date
    for rel_path, expected_content in gen.render_outputs().items():
        assert (data_dir / rel_path).read_text(encoding="utf-8") == expected_content

    result = cmp_mod.compare_control_dataset(spark, data_dir)
    assert result["status"] == "PASS"
    assert result["facts_verified"] == 8
    assert result["rejected_verified"] == 4
    assert result["kpi_groups_verified"] == 2
