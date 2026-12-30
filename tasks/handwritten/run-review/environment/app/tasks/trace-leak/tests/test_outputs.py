import json
from decimal import Decimal
from pathlib import Path

from helpers import *


def test_line():
    assert int(open("/app/leak.txt").read()) == 212
