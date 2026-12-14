"""Temporary ``fixtures/`` trees for admin tests, built from the committed ``[DEMO]`` fixtures.

``demo_fixtures(root)`` makes ``root/notices/demo/`` with:

* ``v1``, ``v2``, ``v3`` (the scenario's v1, v2, v3-fabricated);
* ``info``: v1's page with an LLM output that is not an opportunity (``kind=info``);
* ``broken``: v1's page plus one line, with an unreadable ``llm.json`` (``extract_failed``).

``root/notices/real/`` holds copies of the real snapshots 229236 and 231352.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from tests.conftest import FIXTURES

SOURCE = FIXTURES / "notices"


def _copy(src: Path, dst: Path) -> Path:
    shutil.copytree(src, dst)
    return dst


def demo_fixtures(root: Path) -> Path:
    demo = root / "notices" / "demo"
    demo.mkdir(parents=True)
    for name, src in (
        ("v1", "welding-2027-v1"),
        ("v2", "welding-2027-v2"),
        ("v3", "welding-2027-v3-fabricated"),
    ):
        _copy(SOURCE / "demo" / src, demo / name)

    info = _copy(SOURCE / "demo" / "welding-2027-v1", demo / "info")
    (info / "llm.json").write_text(
        json.dumps(
            {
                "is_opportunity": False,
                "window_quote": None,
                "deadline_may_change_quote": None,
                "submit_where_quote": None,
                "conditions": [],
                "documents": [],
            }
        ),
        encoding="utf-8",
    )

    broken = _copy(SOURCE / "demo" / "welding-2027-v1", demo / "broken")
    page = (broken / "page.html").read_text("utf-8")
    page = page.replace("</p></div></div>", "</p><p>One more line.</p></div></div>")
    (broken / "page.html").write_text(page, encoding="utf-8")
    (broken / "llm.json").write_text("{not json", encoding="utf-8")

    real = root / "notices" / "real"
    real.mkdir(parents=True)
    for notice in ("229236", "231352"):
        _copy(SOURCE / "real" / notice, real / notice)
    return root
