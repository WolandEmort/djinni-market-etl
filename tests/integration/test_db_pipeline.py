import os
import shutil
import subprocess
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

import load

ROOT_DIR = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT_DIR / "sql" / "schema.sql"
DBT_DIR = ROOT_DIR / "dbt_djinni"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_INTEGRATION_TESTS") != "1",
        reason="Set RUN_INTEGRATION_TESTS=1 to run PostgreSQL integration tests",
    ),
]


def _make_row(
    snapshot_date: str,
    category: str,
    experience_years: str,
    work_format: str,
    candidates_count: int,
    jobs_count: int,
    cand_salary_min: float | None,
    cand_salary_mid: float | None,
    cand_salary_max: float | None,
    jobs_salary_min: float | None,
    jobs_salary_mid: float | None,
    jobs_salary_max: float | None,
) -> dict:
    return {
        "snapshot_date": snapshot_date,
        "category": category,
        "experience_years": experience_years,
        "work_format": work_format,
        "candidates_count": candidates_count,
        "candidates_diff": 0,
        "candidates_avg_pokes": 1.25,
        "jobs_count": jobs_count,
        "jobs_diff": 0,
        "jobs_avg_applies": 12.50,
        "djinni_index": 2.40,
        "index_diff": 0.10,
        "index_applies_total": 500,
        "index_pokes_total": 200,
        "cand_salary_min": cand_salary_min,
        "cand_salary_max": cand_salary_max,
        "cand_salary_mid": cand_salary_mid,
        "jobs_salary_min": jobs_salary_min,
        "jobs_salary_max": jobs_salary_max,
        "jobs_salary_mid": jobs_salary_mid,
    }


def _seed_dataframe(latest_candidates: int = 130, latest_cand_mid: float = 2800.0) -> pd.DataFrame:
    return pd.DataFrame(
        [
            _make_row("2026-01-01", "Python", "2", "All", 100, 40, 2000, 2500, 3000, 1800, 2200, 2700),
            _make_row("2026-01-24", "Python", "2", "All", 115, 46, 2100, 2600, 3100, 1900, 2300, 2800),
            _make_row(
                "2026-01-31",
                "Python",
                "2",
                "All",
                latest_candidates,
                50,
                2200,
                latest_cand_mid,
                3300,
                2000,
                2400,
                2900,
            ),
            _make_row("2026-01-31", "Python", "5+", "full_remote", 25, 0, 4500, 5500, 6500, None, None, None),
        ]
    )


@pytest.fixture()
def db_engine():
    db_url = URL.create(
        drivername="postgresql+psycopg2",
        username=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT") or "5432"),
        database=os.environ["DB_NAME"],
        query={"sslmode": os.getenv("DB_SSLMODE", "disable")},
    )
    engine = create_engine(db_url, pool_pre_ping=True)

    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with engine.begin() as conn:
        conn.exec_driver_sql(schema_sql)
        conn.execute(text("TRUNCATE TABLE djinni_market_snapshot;"))

    yield engine
    engine.dispose()


def _resolve_dbt_executable() -> str:
    dbt_bin = shutil.which("dbt")
    if dbt_bin:
        return dbt_bin
    candidate = Path(sys.executable).parent / ("dbt.exe" if os.name == "nt" else "dbt")
    if candidate.exists():
        return str(candidate)
    raise RuntimeError("dbt executable not found in PATH or active Python environment")


def test_load_data_upsert_idempotency_and_cleanup(db_engine):
    initial_df = _seed_dataframe(latest_candidates=120, latest_cand_mid=2700.0)
    load.load_data(initial_df)

    upsert_df = pd.DataFrame(
        [
            _make_row("2026-01-31", "Python", "2", "All", 130, 50, 2200, 2800, 3300, 2000, 2400, 2900),
        ]
    )
    load.load_data(upsert_df)

    with db_engine.connect() as conn:
        total_rows = conn.execute(text("SELECT COUNT(*) FROM djinni_market_snapshot")).scalar_one()
        updated_row = conn.execute(
            text(
                """
                SELECT candidates_count, cand_salary_mid, updated_at
                FROM djinni_market_snapshot
                WHERE snapshot_date = :snapshot_date
                  AND category = 'Python'
                  AND experience_years = '2'
                  AND work_format = 'All'
                """
            ),
            {"snapshot_date": date(2026, 1, 31)},
        ).one()
        leftover_temp_tables = conn.execute(
            text(
                """
                SELECT COUNT(*)
                FROM information_schema.tables
                WHERE table_schema = 'public'
                  AND table_name LIKE 'temp_djinni_snapshot_%'
                """
            )
        ).scalar_one()

    assert total_rows == 4
    assert updated_row.candidates_count == 130
    assert updated_row.cand_salary_mid == Decimal("2800")
    assert updated_row.updated_at is not None
    assert leftover_temp_tables == 0


def test_dbt_build_and_mart_metrics(db_engine):
    load.load_data(_seed_dataframe(latest_candidates=130, latest_cand_mid=2800.0))

    result = subprocess.run(
        [
            _resolve_dbt_executable(),
            "build",
            "--project-dir",
            str(DBT_DIR),
            "--profiles-dir",
            str(DBT_DIR),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"dbt build failed:\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"

    with db_engine.connect() as conn:
        mart_count = conn.execute(text("SELECT COUNT(*) FROM mart_market_trends")).scalar_one()
        latest_all = conn.execute(
            text(
                """
                SELECT
                    experience_sort_key,
                    candidates_per_job,
                    salary_expectation_gap,
                    candidates_count_7d_ago,
                    candidates_change_7d,
                    jobs_count_7d_ago,
                    jobs_change_7d,
                    competition_change_7d,
                    candidates_count_30d_ago,
                    candidates_change_30d,
                    jobs_count_30d_ago,
                    jobs_change_30d
                FROM mart_market_trends
                WHERE snapshot_date = :snapshot_date
                  AND category = 'Python'
                  AND experience_years = '2'
                  AND work_format = 'All'
                """
            ),
            {"snapshot_date": date(2026, 1, 31)},
        ).one()
        zero_jobs_row = conn.execute(
            text(
                """
                SELECT experience_sort_key, candidates_per_job, salary_expectation_gap
                FROM mart_market_trends
                WHERE snapshot_date = :snapshot_date
                  AND category = 'Python'
                  AND experience_years = '5+'
                  AND work_format = 'full_remote'
                """
            ),
            {"snapshot_date": date(2026, 1, 31)},
        ).one()

    assert mart_count == 4
    assert latest_all.experience_sort_key == 2
    assert latest_all.candidates_per_job == Decimal("2.60")
    assert latest_all.salary_expectation_gap == Decimal("400")
    assert latest_all.candidates_count_7d_ago == 115
    assert latest_all.candidates_change_7d == 15
    assert latest_all.jobs_count_7d_ago == 46
    assert latest_all.jobs_change_7d == 4
    assert latest_all.competition_change_7d == Decimal("0.10")
    assert latest_all.candidates_count_30d_ago == 100
    assert latest_all.candidates_change_30d == 30
    assert latest_all.jobs_count_30d_ago == 40
    assert latest_all.jobs_change_30d == 10

    assert zero_jobs_row.experience_sort_key == 5
    assert zero_jobs_row.candidates_per_job is None
    assert zero_jobs_row.salary_expectation_gap is None
