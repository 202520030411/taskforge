import json
from decimal import Decimal
from pathlib import Path

from helpers import *


def test_number():
    assert int(open("/app/retries.txt").read()) == 37
