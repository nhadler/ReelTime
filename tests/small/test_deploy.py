"""The gunicorn options both deployments start the web service with."""

import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
# gunicorn's --timeout when none is given.
TIMEOUT = 30


@pytest.mark.parametrize(
    "path",
    ["deploy/docker-entrypoint.sh", "deploy/systemd/reeltime.service"],
)
def test_a_worker_stops_waiting_before_it_would_be_killed(path: str) -> None:
    text = (ROOT / path).read_text()
    waits = re.search(r"^\s+--graceful-timeout (\d+) ", text, re.MULTILINE)
    assert waits is not None
    # A worker waiting for its connections sends no sign of life, and
    # gunicorn kills one that's silent for --timeout.
    assert re.search(r"^\s+--timeout ", text, re.MULTILINE) is None
    assert int(waits[1]) <= TIMEOUT - 5
