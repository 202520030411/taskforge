import json
from decimal import Decimal
from pathlib import Path

from helpers import *


def test_installs():
    assert install(next(Path("/app/dist").glob("*.whl"))) == 0


def test_metadata():
    assert "Generator: bdist_wheel (0.43.0)" in metadata(next(Path("/app/dist").glob("*.whl")))
