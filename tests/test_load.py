from contextlib import contextmanager
from unittest.mock import MagicMock

import pandas as pd
import pytest

import load


def _sample_df():
    return pd.DataFrame(
        [
            {
                "snapshot_date": "2026-12-21",
                "category": "Python",
                "experience_years": "2",
                "work_format": "All",
                "candidates_count": 100,
            }
        ]
    )


def _set_db_env(monkeypatch, port="5433", sslmode="disable"):
    monkeypatch.setenv("DB_USER", "postgres")
    monkeypatch.setenv("DB_PASSWORD", "secret")
    monkeypatch.setenv("DB_HOST", "localhost")
    monkeypatch.setenv("DB_NAME", "djinni_db")
    if port is None:
        monkeypatch.delenv("DB_PORT", raising=False)
    else:
        monkeypatch.setenv("DB_PORT", port)
    if sslmode is None:
        monkeypatch.delenv("DB_SSLMODE", raising=False)
    else:
        monkeypatch.setenv("DB_SSLMODE", sslmode)


def _make_mock_engine(conn_mock):
    engine = MagicMock()

    @contextmanager
    def begin():
        yield conn_mock

    engine.begin.side_effect = begin
    return engine


def test_load_data_exits_on_empty_dataframe(monkeypatch):
    create_engine_mock = MagicMock()
    monkeypatch.setattr(load, "create_engine", create_engine_mock)

    with pytest.raises(SystemExit) as exc:
        load.load_data(pd.DataFrame())

    assert exc.value.code == 1
    create_engine_mock.assert_not_called()


def test_load_data_exits_when_required_env_missing(monkeypatch):
    for var in ("DB_USER", "DB_PASSWORD", "DB_NAME", "DB_HOST"):
        monkeypatch.delenv(var, raising=False)

    with pytest.raises(SystemExit) as exc:
        load.load_data(_sample_df())

    assert exc.value.code == 1


@pytest.mark.parametrize("port", ["", None])
@pytest.mark.parametrize("sslmode", ["", None])
def test_load_data_defaults_empty_port_and_sslmode(monkeypatch, port, sslmode):
    _set_db_env(monkeypatch, port=port, sslmode=sslmode)
    conn_mock = MagicMock()
    engine_mock = _make_mock_engine(conn_mock)
    create_engine_mock = MagicMock(return_value=engine_mock)

    monkeypatch.setattr(load, "create_engine", create_engine_mock)
    monkeypatch.setattr(pd.DataFrame, "to_sql", MagicMock())

    load.load_data(_sample_df())

    db_url = create_engine_mock.call_args.args[0]
    assert db_url.port == 5432
    assert db_url.query == {"sslmode": "require"}


def test_load_data_executes_upsert_and_drops_temp_table(monkeypatch):
    _set_db_env(monkeypatch, port="5433", sslmode="disable")
    conn_mock = MagicMock()
    engine_mock = _make_mock_engine(conn_mock)
    create_engine_mock = MagicMock(return_value=engine_mock)
    to_sql_mock = MagicMock()

    monkeypatch.setattr(load, "create_engine", create_engine_mock)
    monkeypatch.setattr(load.time, "time", lambda: 1700000000)
    monkeypatch.setattr(pd.DataFrame, "to_sql", to_sql_mock)

    load.load_data(_sample_df())

    db_url = create_engine_mock.call_args.args[0]
    assert db_url.port == 5433
    assert db_url.query == {"sslmode": "disable"}

    to_sql_mock.assert_called_once()
    assert to_sql_mock.call_args.args[0] == "temp_djinni_snapshot_1700000000"
    assert to_sql_mock.call_args.kwargs == {"if_exists": "replace", "index": False}

    assert conn_mock.execute.call_count == 2
    upsert_sql = str(conn_mock.execute.call_args_list[0].args[0])
    drop_sql = str(conn_mock.execute.call_args_list[1].args[0])
    assert "INSERT INTO djinni_market_snapshot" in upsert_sql
    assert "ON CONFLICT (snapshot_date, category, experience_years, work_format)" in upsert_sql
    assert "FROM temp_djinni_snapshot_1700000000" in upsert_sql
    assert drop_sql == "DROP TABLE temp_djinni_snapshot_1700000000;"


def test_load_data_exits_on_db_error(monkeypatch):
    _set_db_env(monkeypatch)
    conn_mock = MagicMock()
    conn_mock.execute.side_effect = RuntimeError("connection lost")
    engine_mock = _make_mock_engine(conn_mock)

    monkeypatch.setattr(load, "create_engine", MagicMock(return_value=engine_mock))
    monkeypatch.setattr(pd.DataFrame, "to_sql", MagicMock())

    with pytest.raises(SystemExit) as exc:
        load.load_data(_sample_df())

    assert exc.value.code == 1
