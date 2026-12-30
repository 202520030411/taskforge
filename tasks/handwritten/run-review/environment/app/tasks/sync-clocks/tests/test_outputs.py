import json
from decimal import Decimal
from pathlib import Path

from helpers import *


def test_b():
    assert abs(json.load(open("/app/offsets.json"))["b"] - 12.0) < 0.5


def test_c():
    assert abs(json.load(open("/app/offsets.json"))["c"] + 3.5) < 0.5
