"""Files the dashboard reads while it saves are there whole or not at all."""

import pandas as pd

from trading_os import chart_marks
from trading_os.store import write_whole


def test_a_reader_never_sees_a_file_being_written(tmp_path, monkeypatch):
    chart_marks.add_anchor(tmp_path, "XYZ", "2026-06-01")
    real, seen = pd.DataFrame.to_parquet, []

    def slow(self, path, **options):
        path.write_bytes(b"half a file")
        seen.append(len(chart_marks.current(tmp_path, "XYZ")))  # read in the middle of the save
        real(self, path, **options)

    monkeypatch.setattr(pd.DataFrame, "to_parquet", slow)
    chart_marks.add_anchor(tmp_path, "XYZ", "2026-06-02")
    assert seen == [1]
    assert len(chart_marks.current(tmp_path, "XYZ")) == 2
    assert not list(tmp_path.rglob("*.tmp"))


def test_same_name_and_content(tmp_path):
    frame = pd.DataFrame({"a": [1, 2]})
    write_whole(frame, tmp_path / "x.parquet")
    assert [f.name for f in tmp_path.iterdir()] == ["x.parquet"]
    pd.testing.assert_frame_equal(pd.read_parquet(tmp_path / "x.parquet"), frame)
