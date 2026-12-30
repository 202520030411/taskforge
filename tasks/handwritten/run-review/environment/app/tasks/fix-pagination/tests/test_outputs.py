import json
from decimal import Decimal
from pathlib import Path

from helpers import *


def test_last_page():
    assert pages(20, 10)[-1] == list(range(10, 20))


def test_other_sizes():
    assert len(pages(21, 10)) == 3
