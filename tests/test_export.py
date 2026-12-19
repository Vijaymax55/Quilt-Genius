"""Phase 6: the export runs and the codebook leaves no column undefined."""
import csv

import pyarrow.parquet as pq

from scripts.export import export
from tests.conftest import solve


def test_export_codebook_is_complete_and_arms_are_neutral(tmp_path, participant_factory, client_for):
    code = participant_factory("A")
    c = client_for(code)
    solve(c, code)
    result = export(tmp_path)
    assert all(r["definition"].strip() for r in result["codebook"])
    assert (tmp_path / "events.parquet").exists() and (tmp_path / "derived_concept.csv").exists()
    cols = pq.read_table(tmp_path / "participants.parquet").column_names
    assert "code" not in cols                       # login codes never leave the app
    arms = {r["arm_code"] for r in csv.DictReader(open(tmp_path / "participants.csv")) if r["arm_code"]}
    assert arms <= {"P1", "P2", "P3", "P4"}
    text = "".join(p.read_text() for p in tmp_path.glob("*.csv"))
    assert code not in text
