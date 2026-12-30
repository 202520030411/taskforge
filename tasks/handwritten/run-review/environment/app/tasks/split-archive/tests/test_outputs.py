import json
from decimal import Decimal
from pathlib import Path

from helpers import *


def test_size():
    assert all(p.stat().st_size <= 5_000_000 for p in Path("/app/parts").iterdir())


def test_joined():
    assert digest(sorted(Path("/app/parts").iterdir())) == digest([Path("/tests/big.tar")])
