import json
from decimal import Decimal
from pathlib import Path

from helpers import *


def test_amounts():
    assert total(find_csv()) == Decimal("48210.75")


def test_file_there():
    assert Path("/app/totals.csv").is_file()
