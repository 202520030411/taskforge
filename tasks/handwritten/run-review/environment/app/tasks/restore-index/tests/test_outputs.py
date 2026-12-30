import json
from decimal import Decimal
from pathlib import Path

from helpers import *


def test_every_file():
    assert len(open("/app/index.txt").read().split()) >= 57


def test_header():
    assert open("/app/index.txt").readline() == "id;path;sha1\n"
