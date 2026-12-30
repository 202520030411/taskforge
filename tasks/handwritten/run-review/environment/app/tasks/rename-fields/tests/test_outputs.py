import json
from decimal import Decimal
from pathlib import Path

from helpers import *


def test_new_names():
    rows = json.load(open("/app/records.json"))
    assert all("time" in r and "user" in r for r in rows)


def test_old_names_gone():
    rows = json.load(open("/app/records.json"))
    assert not any("ts" in r or "usr" in r for r in rows)
