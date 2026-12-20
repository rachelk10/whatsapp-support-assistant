import json
import logging
import sys

from app.logging import JsonFormatter


def test_exception_text_is_not_logged():
    try:
        raise ValueError("customer phone 0501234567")
    except ValueError:
        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "failed", (), sys.exc_info())
    line = JsonFormatter().format(record)
    assert "0501234567" not in line
    assert json.loads(line)["exception"] == "ValueError"


async def test_query_string_is_not_logged(client, caplog):
    with caplog.at_level(logging.INFO, logger="app.request"):
        await client.get("/health?search=0501234567")
    records = [r for r in caplog.records if r.name == "app.request"]
    assert len(records) == 1
    assert records[0].fields["path"] == "/health"
    assert "0501234567" not in JsonFormatter().format(records[0])
