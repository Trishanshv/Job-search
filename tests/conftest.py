import json
from pathlib import Path

import pytest


@pytest.fixture
def board_payload():
    fixture = Path(__file__).parent / "fixtures" / "greenhouse_board.json"
    return json.loads(fixture.read_text(encoding="utf-8"))
