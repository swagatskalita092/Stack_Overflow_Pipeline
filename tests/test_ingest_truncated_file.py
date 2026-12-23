"""A cut-off survey file must stop at ingest, not reach a release.

Phase D injection 1 was cut inside its last row and got published: pandas fills
the missing fields with NaN, so the row count does not change. No database is
needed here.
"""

import io
import sys
import zipfile
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "scripts" / "chaos"))

import ingest_survey  # noqa: E402
from _common import fixture_survey_csv_text  # noqa: E402

GOOD = fixture_survey_csv_text()
INJECTION_1 = fixture_survey_csv_text(truncate_mid_row=True)
QUOTED = 'ResponseId,DevType,Country\n1,"Developer, back-end",Germany\n2,"Line one\nline two",India\n'


def load(text: str) -> pd.DataFrame:
    return ingest_survey._frame_from_download(text.encode("utf-8"))


def test_a_complete_file_still_loads():
    assert len(load(GOOD)) == len(GOOD.splitlines()) - 1
    assert len(load(QUOTED)) == 2  # commas and line breaks inside quotes are fine


def test_the_file_from_injection_1_is_refused():
    with pytest.raises(ValueError, match="incomplete"):
        load(INJECTION_1)


def test_the_same_file_inside_a_zip_is_refused():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("survey_results_public.csv", INJECTION_1)
    with pytest.raises(ValueError, match="incomplete"):
        ingest_survey._frame_from_download(buf.getvalue())


def test_without_the_check_pandas_hides_the_cut(monkeypatch):
    """The broken twin: same number of rows, no error."""
    monkeypatch.setattr(ingest_survey, "_check_rows_complete", lambda stream: None)
    assert len(load(INJECTION_1)) == len(load(GOOD))


def test_every_cut_inside_the_last_row_is_refused():
    start = QUOTED.rindex("\n2,") + 1
    for end in range(start + 1, len(QUOTED)):
        with pytest.raises(ValueError, match="incomplete"):
            load(QUOTED[:end])


def test_a_short_row_in_the_middle_is_refused():
    with pytest.raises(ValueError, match="line 3 has 2 fields, expected 3"):
        load("a,b,c\n1,2,3\n4,5\n6,7,8\n")


def test_a_refused_file_never_touches_the_database(monkeypatch, tmp_path):
    path = tmp_path / "cut.csv"
    path.write_text(INJECTION_1, encoding="utf-8")
    monkeypatch.setattr(ingest_survey, "_load_to_postgres", lambda *a: pytest.fail("the file was loaded"))
    with pytest.raises(ValueError, match="incomplete"):
        ingest_survey.run(survey_year=2024, source_path=str(path))


def test_known_gap_a_cut_exactly_between_two_rows_still_loads():
    lines = GOOD.splitlines(keepends=True)
    assert len(load("".join(lines[:-1]))) == len(lines) - 2
