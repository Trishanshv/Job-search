import json
from pathlib import Path

import pytest


def read_fixture(name):
    return (Path(__file__).parent / "fixtures" / name).read_text(encoding="utf-8")


@pytest.fixture
def board_payload():
    return json.loads(read_fixture("greenhouse_board.json"))


@pytest.fixture
def lever_payload():
    return json.loads(read_fixture("lever_board.json"))


@pytest.fixture
def ashby_payload():
    return json.loads(read_fixture("ashby_board.json"))
