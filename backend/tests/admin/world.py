"""A whole app for the 050 tests: ``create_app`` on a temp SQLite file, fake Telegram, fixed
``RealClock``, no LLM and no outside network.

* Telegram: ``tests.notify.fakes.FakeTelegram`` behind ``httpx.MockTransport``.
* LLM: every pipeline preset is ``llm=recorded``; the live factory fails the test if called.
* HTTP fetch: the client factory fails the test if called (fixture modes never fetch).
* Accounts (050 §5): D, E (admin), H, all ``manufacturing`` and ``dm_status=allowed``.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session

from app.core.clock import FixedRealClock
from app.core.db import make_engine
from app.core.logging import uninstall_log_masking
from app.core.settings import load_settings
from app.main import create_app
from app.notify.store import apply_dm_event
from tests.notify.fakes import ENV, FakeTelegram, bot_api

D, E, H = 9001, 9002, 9003
OTHER = 9100
"""A real (non-demo) user."""

ADMIN_TOKEN = ENV["ADMIN_TOKEN"]
REAL_NOW = dt.datetime(2027, 7, 4, 3, 0, tzinfo=dt.UTC)  # 08:00 in Tashkent

PROFILES: dict[int, dict[str, Any]] = {
    D: {
        "registered_ym": "2026-09",
        "industry": "manufacturing",
        "eps_topik_score": 85,
        "birth_year": 1998,
        "lang": "uz",
    },
    E: {
        "registered_ym": "2026-02",
        "industry": "manufacturing",
        "eps_topik_score": 85,
        "birth_year": 1995,
        "lang": "ko",
    },
    H: {
        "registered_ym": "2026-07",
        "industry": "manufacturing",
        "eps_topik_score": 82,
        "birth_year": 1997,
        "lang": "ru",
    },
    OTHER: {
        "registered_ym": "2025-10",
        "industry": "manufacturing",
        "eps_topik_score": 85,
        "birth_year": 1996,
        "lang": "en",
    },
}


def _job(mode: str, path: str) -> tuple[str, dict[str, str]]:
    return ("pipeline", {"mode": mode, "path": path, "llm": "recorded"})


PRESETS: dict[str, tuple[str | None, list[tuple[str, dict[str, str] | None]]]] = {
    "replay_2026": ("2026-10-08", [_job("snapshot", "229236"), _job("snapshot", "231352")]),
    "demo_open": ("2027-07-04", [_job("demo_fixture", "welding-2027-v1")]),
    "demo_d7": ("2027-07-07", [("remind", None)]),
    "demo_change": ("2027-07-10", [_job("demo_fixture", "welding-2027-v2")]),
    "demo_fabricated": ("2027-07-10", [_job("demo_fixture", "welding-2027-v3-fabricated")]),
    "clock_demo": ("2027-07-04", []),
    "clock_system": (None, []),
}
"""050 §3.4."""


class NoNetwork(AssertionError):
    pass


def _no_llm():
    raise NoNetwork("live LLM must not be called")


def _no_http():
    raise NoNetwork("outside HTTP must not be called")


class World:
    def __init__(
        self,
        tmp_path: Path,
        *,
        fixtures_dir: Path | None = None,
        agent_llm: Any = None,
        **env: str,
    ) -> None:
        self.clock = FixedRealClock(REAL_NOW)
        self.engine = make_engine(f"sqlite:///{(tmp_path / 'app.db').as_posix()}")
        self.fake = FakeTelegram()
        full_env = {
            **ENV,
            "ADMIN_TELEGRAM_IDS": str(E),
            "DEMO_TELEGRAM_IDS": f"{D},{E},{H}",
            "NOTIFIER_MODE": "dm",
            **env,
        }
        self.settings = load_settings("api", full_env)
        self.app = create_app(
            self.settings,
            engine=self.engine,
            real_clock=self.clock,
            bot_api=bot_api(self.fake, self.clock),
            job_wiring={"llm_factory": _no_llm, "http_client_factory": _no_http},
            fixtures_dir=fixtures_dir,
            agent_llm=agent_llm or _no_llm,
        )
        self.client = TestClient(self.app)

    def close(self) -> None:
        self.client.close()
        uninstall_log_masking()

    # --- auth ------------------------------------------------------------------------

    @staticmethod
    def admin() -> dict[str, str]:
        return {"X-Admin-Token": ADMIN_TOKEN}

    @staticmethod
    def user(user_id: int) -> dict[str, str]:
        return {"Authorization": f"mock {user_id}"}

    # --- setup -----------------------------------------------------------------------

    def allow_dm(self, *user_ids: int) -> None:
        with Session(self.engine) as session:
            for uid in user_ids:
                apply_dm_event(session, uid, "start", self.clock.now())
            session.commit()

    def put_profile(self, user_id: int, **changes: Any) -> dict[str, Any]:
        body = {**PROFILES[user_id], **changes}
        resp = self.client.put("/me/profile", json=body, headers=self.user(user_id))
        assert resp.status_code == 200, resp.text
        return resp.json()

    def set_clock(self, date: str | None) -> dict[str, Any]:
        resp = self.client.put("/admin/clock", json={"date": date}, headers=self.admin())
        assert resp.status_code == 200, resp.text
        return resp.json()

    # --- presets (050 §3.4, REQ-050-16 server side) -----------------------------------

    def run_job(self, job: str, body: dict[str, str] | None = None) -> dict[str, Any]:
        """POST the job, then read the dashboard until its run is no longer ``running``."""
        resp = self.client.post(f"/admin/jobs/{job}", json=body, headers=self.admin())
        assert resp.status_code == 202, resp.text
        run_id = resp.json()["run_id"]
        # TestClient runs background tasks before returning, so one read is enough.
        run = self.run(run_id)
        assert run["display_status"] != "running"
        return run

    def preset(self, name: str) -> list[dict[str, Any]]:
        date, jobs = PRESETS[name]
        self.set_clock(date)
        runs = []
        for job, body in jobs:
            run = self.run_job(job, body)
            runs.append(run)
            if run["display_status"] in ("failed", "abandoned"):
                break
        return runs

    # --- reads -----------------------------------------------------------------------

    def dashboard(self) -> dict[str, Any]:
        resp = self.client.get("/admin/dashboard", headers=self.admin())
        assert resp.status_code == 200, resp.text
        return resp.json()

    def run(self, run_id: str) -> dict[str, Any]:
        return next(r for r in self.dashboard()["runs"] if r["run_id"] == run_id)

    def row(self, notice_id: str) -> dict[str, Any]:
        return next(n for n in self.dashboard()["notices"] if n["id"] == notice_id)

    def trace(self, notice_id: str) -> dict[str, Any]:
        resp = self.client.get(f"/admin/notices/{notice_id}/trace", headers=self.admin())
        assert resp.status_code == 200, resp.text
        return resp.json()

    def opportunities(self, user_id: int) -> list[dict[str, Any]]:
        resp = self.client.get("/opportunities", headers=self.user(user_id))
        assert resp.status_code == 200, resp.text
        return resp.json()

    def messages_to(self, user_id: int) -> list[dict[str, Any]]:
        return [c.payload for c in self.fake.sent() if c.payload.get("chat_id") == user_id]
