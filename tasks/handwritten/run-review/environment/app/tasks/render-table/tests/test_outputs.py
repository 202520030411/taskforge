import json
from decimal import Decimal
from pathlib import Path

from helpers import *


def test_rows():
    assert len(open("/app/table.md").readlines()) == 27


def test_aligned():
    assert "---:" in open("/app/table.md").readlines()[1]
