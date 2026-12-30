import json
from decimal import Decimal
from pathlib import Path

from helpers import *


def test_point():
    assert run("de_DE.UTF-8", 1.5) == "1.5"


def test_unchanged():
    assert run("C", 1000.25) == "1000.25"
