import numpy as np
import pandas as pd
import pytest

from transform import parse_salary_range, transform_data


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("$2000 - $3500", (2000.0, 3500.0, 2750.0)),
        ("$1500 – $2500", (1500.0, 2500.0, 2000.0)),
        ("$1500", (1500.0, 1500.0, 1500.0)),
        ("1000 / 2000 / 3000", (1000.0, 2000.0, 1500.0)),
    ],
)
def test_parse_salary_range_valid(raw, expected):
    assert parse_salary_range(raw) == expected


@pytest.mark.parametrize("raw", [None, np.nan, "", "N/A", "$0", "$0 - $0"])
def test_parse_salary_range_empty_or_zero(raw):
    s_min, s_max, s_mid = parse_salary_range(raw)
    assert np.isnan(s_min)
    assert np.isnan(s_max)
    assert np.isnan(s_mid)


def test_transform_data_empty_input():
    df = transform_data([])
    assert isinstance(df, pd.DataFrame)
    assert df.empty


def test_transform_data_normalizes_columns_diffs_numerics_and_salaries():
    raw_data = [
        {
            "snapshot_date": "2026-12-21",
            "Category": "Python",
            "Experience_Years": "2",
            "Work_Format": "All",
            "candidates_count": "1250",
            "candidates_diff": "↑1,200",
            "candidates_expected_salary": "$2000 - $3500",
            "candidates_avg_pokes": "1.5",
            "jobs_count": "300",
            "jobs_diff": "↓15",
            "jobs_salary_range": "$3000",
            "jobs_avg_applies": "—",
            "djinni_index": "0.24",
            "index_diff": "−0.05",
            "index_applies_total": "1000",
            "index_pokes_total": "240",
        }
    ]

    df = transform_data(raw_data)

    assert all(col == col.lower() for col in df.columns)
    assert "candidates_expected_salary" not in df.columns
    assert "jobs_salary_range" not in df.columns

    row = df.iloc[0]
    assert row["category"] == "Python"
    assert row["candidates_count"] == 1250
    assert row["candidates_diff"] == 1200
    assert row["jobs_diff"] == -15
    assert row["index_diff"] == pytest.approx(-0.05)
    assert pd.isna(row["jobs_avg_applies"])

    assert row["cand_salary_min"] == 2000.0
    assert row["cand_salary_max"] == 3500.0
    assert row["cand_salary_mid"] == 2750.0
    assert row["jobs_salary_min"] == 3000.0
    assert row["jobs_salary_max"] == 3000.0
    assert row["jobs_salary_mid"] == 3000.0
