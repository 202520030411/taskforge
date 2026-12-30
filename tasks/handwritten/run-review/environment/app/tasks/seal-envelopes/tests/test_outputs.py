import json
from decimal import Decimal
from pathlib import Path

from helpers import *


def test_all_signed():
    assert len(open("/app/sealed.txt").readlines()) == 14


def test_signatures():
    assert all(sign(n) == s for n, s in map(str.split, open("/app/sealed.txt")))
