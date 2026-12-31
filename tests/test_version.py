import re
from pathlib import Path

from app import VERSION

ROOT = Path(__file__).resolve().parent.parent


def test_versions_alignees():
    assert re.search(r"nidojob:\$\{NIDOJOB_VERSION:-(.+?)\}", (ROOT / "docker-compose.yml").read_text(encoding="utf-8"))[1] == VERSION
    assert re.search(r"^## (\S+)", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M)[1] == VERSION
