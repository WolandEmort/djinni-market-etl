from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from bs4 import BeautifulSoup

import extract

FULL_SALARIES_HTML = """
<html>
  <body>
    <div id="candidates_card">
      <div class="fs-1">1\xa0250</div>
      <div class="text-diff">↑ 45</div>
      <div class="row">
        <small>Середні очікування</small>
        <div class="col-auto">$2\xa0000 - $3\xa0500</div>
      </div>
      <div class="row">
        <small>Пропозицій в середньому</small>
        <div class="col-auto">1.4</div>
      </div>
    </div>
    <div id="jobs_card">
      <div class="fs-1">320</div>
      <div class="text-diff">↓ 12</div>
      <div class="row">
        <small>Середня вилка</small>
        <div class="col-auto">$2\xa0500 - $4\xa0000</div>
      </div>
      <div class="row">
        <small>Відгуків в середньому</small>
        <div class="col-auto">42.5</div>
      </div>
    </div>
    <div id="djinni_index_card">
      <div class="fs-1">0.25</div>
      <div class="text-diff">↓0.05</div>
      <script type="module">
        const chartData = { applies: 1200, pokes: 300 };
      </script>
    </div>
  </body>
</html>
"""


def _make_response(status_code=200, text="", headers=None, url="https://djinni.co/salaries/"):
    return SimpleNamespace(
        status_code=status_code,
        text=text,
        content=text.encode("utf-8"),
        headers=headers or {},
        url=url,
    )


def test_safe_get_text_strips_spaces_and_nbsp():
    soup = BeautifulSoup("<div class='val'> 1\xa0250 </div>", "html.parser")
    assert extract.safe_get_text(soup, ".val") == "1250"
    assert extract.safe_get_text(soup, ".missing") is None
    assert extract.safe_get_text(soup, ".missing", default="0") == "0"


def test_parse_salaries_page_full_html():
    parsed = extract.parse_salaries_page(FULL_SALARIES_HTML)

    assert parsed == {
        "candidates_count": "1250",
        "candidates_diff": "↑45",
        "candidates_expected_salary": "$2 000 - $3 500",
        "candidates_avg_pokes": "1.4",
        "jobs_count": "320",
        "jobs_diff": "↓12",
        "jobs_salary_range": "$2 500 - $4 000",
        "jobs_avg_applies": "42.5",
        "djinni_index": "0.25",
        "index_diff": "-0.05",
        "index_applies_total": "1200",
        "index_pokes_total": "300",
    }


def test_parse_salaries_page_up_arrow_and_empty_html():
    up_html = '<div id="djinni_index_card"><div class="text-diff">↑0.12</div></div>'
    assert extract.parse_salaries_page(up_html)["index_diff"] == "+0.12"

    empty_parsed = extract.parse_salaries_page("<html><body></body></html>")
    assert len(empty_parsed) == 12
    assert all(value is None for value in empty_parsed.values())


def test_fetch_with_retry_success_first_attempt(monkeypatch):
    sleep_mock = MagicMock()
    monkeypatch.setattr(extract.time, "sleep", sleep_mock)

    session = MagicMock()
    expected = _make_response(status_code=200, text="ok")
    session.get.return_value = expected

    result = extract.fetch_with_retry(session, "https://example.com")

    assert result is expected
    session.get.assert_called_once()
    sleep_mock.assert_not_called()


def test_fetch_with_retry_handles_429_retry_after(monkeypatch):
    sleep_mock = MagicMock()
    monkeypatch.setattr(extract.time, "sleep", sleep_mock)

    session = MagicMock()
    resp_429 = _make_response(status_code=429, headers={"Retry-After": "3"})
    resp_200 = _make_response(status_code=200, text="ok")
    session.get.side_effect = [resp_429, resp_200]

    result = extract.fetch_with_retry(session, "https://example.com", max_retries=3)

    assert result is resp_200
    assert session.get.call_count == 2
    sleep_mock.assert_called_once_with(3.0)


def test_fetch_with_retry_returns_none_after_exhausting_retries(monkeypatch):
    sleep_mock = MagicMock()
    monkeypatch.setattr(extract.time, "sleep", sleep_mock)

    session = MagicMock()
    session.get.side_effect = [
        _make_response(status_code=500),
        RuntimeError("network error"),
        _make_response(status_code=503),
    ]

    result = extract.fetch_with_retry(session, "https://example.com", max_retries=3, delay=0.5)

    assert result is None
    assert session.get.call_count == 3
    assert sleep_mock.call_count == 3


class _DummySession:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def close(self):
        pass


@pytest.mark.parametrize(
    "base_response",
    [
        None,
        _make_response(text="<html><body>English page</body></html>"),
        _make_response(text="<html><body>Пропозицій в середньому</body></html>"),
        _make_response(
            text=(
                "<html><body>Пропозицій в середньому"
                '<select name="category"><option value=""></option></select>'
                "</body></html>"
            )
        ),
    ],
)
def test_extract_data_raises_on_invalid_base_page(monkeypatch, base_response):
    monkeypatch.setattr(extract.requests, "Session", lambda **kwargs: _DummySession())
    monkeypatch.setattr(extract, "fetch_with_retry", lambda *args, **kwargs: base_response)

    with pytest.raises(RuntimeError):
        extract.extract_data(["0"], [""])


def test_extract_data_maps_fields_and_collects_rows(monkeypatch):
    base_html = (
        "<html><body>Пропозицій в середньому"
        '<select name="category"><option value=""></option><option value="Python">Python</option></select>'
        "</body></html>"
    )

    def fake_fetch(session, url, params=None, **kwargs):
        if params is None:
            return _make_response(text=base_html)
        return _make_response(text=FULL_SALARIES_HTML)

    monkeypatch.setattr(extract.requests, "Session", lambda **kwargs: _DummySession())
    monkeypatch.setattr(extract, "fetch_with_retry", fake_fetch)
    monkeypatch.setattr(extract.time, "sleep", lambda _: None)

    rows = extract.extract_data(["0", "2", "5"], ["", "full_remote"], max_workers=2)

    assert len(rows) == 6
    assert {r["Experience_Years"] for r in rows} == {"< 1", "2", "5+"}
    assert {r["Work_Format"] for r in rows} == {"All", "full_remote"}
    assert all(r["Category"] == "Python" for r in rows)
    assert all(r["candidates_count"] == "1250" for r in rows)


def test_extract_data_enforces_skipped_threshold(monkeypatch):
    options = "".join(f'<option value="Cat{i}">Cat{i}</option>' for i in range(20))
    base_html = f'<html><body>Пропозицій в середньому<select name="category">{options}</select></body></html>'

    def fetch_5_percent_failed(session, url, params=None, **kwargs):
        if params is None:
            return _make_response(text=base_html)
        if params["category"] == "Cat0":
            return None
        return _make_response(text=FULL_SALARIES_HTML)

    def fetch_10_percent_failed(session, url, params=None, **kwargs):
        if params is None:
            return _make_response(text=base_html)
        if params["category"] in {"Cat0", "Cat1"}:
            return None
        return _make_response(text=FULL_SALARIES_HTML)

    monkeypatch.setattr(extract.requests, "Session", lambda **kwargs: _DummySession())
    monkeypatch.setattr(extract.time, "sleep", lambda _: None)

    monkeypatch.setattr(extract, "fetch_with_retry", fetch_5_percent_failed)
    rows = extract.extract_data(["1"], [""], max_workers=2)
    assert len(rows) == 19

    monkeypatch.setattr(extract, "fetch_with_retry", fetch_10_percent_failed)
    with pytest.raises(RuntimeError, match="Incomplete snapshot"):
        extract.extract_data(["1"], [""], max_workers=2)
