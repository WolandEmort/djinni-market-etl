from types import SimpleNamespace
from unittest.mock import MagicMock

import pandas as pd
import pytest

import main


@pytest.mark.parametrize(
    ("format_arg", "expected"),
    [
        ("all", [""]),
        ("remote", ["full_remote"]),
        ("both", ["", "full_remote"]),
    ],
)
def test_get_work_formats(format_arg, expected):
    assert main.get_work_formats(format_arg) == expected


def test_parse_args_defaults_and_custom(monkeypatch):
    monkeypatch.setattr("sys.argv", ["main.py"])
    args = main.parse_args()
    assert args.exp == "0,1,2,3,5"
    assert args.format == "both"

    monkeypatch.setattr("sys.argv", ["main.py", "--exp", "1,3", "--format", "remote"])
    custom = main.parse_args()
    assert custom.exp == "1,3"
    assert custom.format == "remote"


def test_main_filters_exp_and_runs_pipeline(monkeypatch):
    extract_mock = MagicMock(return_value=[{"Category": "Python"}])
    df = pd.DataFrame([{"category": "Python"}])
    transform_mock = MagicMock(return_value=df)
    load_mock = MagicMock()

    monkeypatch.setattr(main, "parse_args", lambda: SimpleNamespace(exp="0, 99, 5", format="remote"))
    monkeypatch.setattr(main, "extract_data", extract_mock)
    monkeypatch.setattr(main, "transform_data", transform_mock)
    monkeypatch.setattr(main, "load_data", load_mock)

    main.main()

    extract_mock.assert_called_once_with(["0", "5"], ["full_remote"])
    transform_mock.assert_called_once_with([{"Category": "Python"}])
    load_mock.assert_called_once_with(df)


def test_main_falls_back_to_default_exp_when_invalid(monkeypatch):
    extract_mock = MagicMock(return_value=[])
    monkeypatch.setattr(main, "parse_args", lambda: SimpleNamespace(exp="invalid,99", format="all"))
    monkeypatch.setattr(main, "extract_data", extract_mock)
    monkeypatch.setattr(main, "transform_data", MagicMock(return_value=pd.DataFrame()))
    monkeypatch.setattr(main, "load_data", MagicMock())

    main.main()

    extract_mock.assert_called_once_with(["0", "1", "2", "3", "5"], [""])


def test_main_exits_on_pipeline_error(monkeypatch):
    monkeypatch.setattr(main, "parse_args", lambda: SimpleNamespace(exp="0", format="all"))
    monkeypatch.setattr(main, "extract_data", MagicMock(side_effect=RuntimeError("boom")))

    with pytest.raises(SystemExit) as exc:
        main.main()

    assert exc.value.code == 1
