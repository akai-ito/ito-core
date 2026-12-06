"""ito convert: everything from the old server's database comes across, and the old file stays."""

import hashlib
import json
import sqlite3
from pathlib import Path

import httpx
from support.fakes import FakeClock
from support.server import running, token

from ito.convert import convert

schema = (Path(__file__).parent / "main-schema.sql").read_text()


def old_database(home: Path) -> Path:
    home.mkdir(parents=True)
    path = home / "ito.db"
    old = sqlite3.connect(path)
    old.executescript(schema)
    rows: list[tuple[str, tuple[object, ...]]] = [
        ("INSERT INTO settings VALUES (?, ?)", ("lead_name", "Mira")),
        ("INSERT INTO settings VALUES (?, ?)", ("dream_time", "03:30")),
        (
            "INSERT INTO settings VALUES (?, ?)",
            ("access", json.dumps({"mode": "full", "since": "2026-11-30T10:00:00.000Z"})),
        ),
        (
            "INSERT INTO tokens VALUES (?, ?, ?)",
            (hashlib.sha256(b"ito_old_phone").hexdigest(), "phone", "2026-10-01T09:00:00.000Z"),
        ),
        (
            "INSERT INTO threads (id, position, state, started_at, last_at, anchor, body) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "th_trip",
                5,
                "open",
                "2026-11-20T09:00:00.000Z",
                "2026-11-20T09:05:00.000Z",
                None,
                json.dumps({"title": "Lisbon trip"}),
            ),
        ),
        (
            "INSERT INTO messages (id, position, role, kind, turn, text, at, outcome, thread) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("m1", 1, "user", None, "t1", "Plan Saturday", "2026-11-20T09:00:00.000Z", None, None),
        ),
        (
            "INSERT INTO messages (id, position, role, kind, turn, text, at, outcome, thread) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "m2",
                2,
                "agent",
                "reply",
                "t1",
                "A walk, then noodles.",
                "2026-11-20T09:00:05.000Z",
                "completed",
                None,
            ),
        ),
        (
            "INSERT INTO messages (id, position, role, kind, turn, text, at, outcome, thread, attachments) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "m3",
                3,
                "user",
                None,
                "t2",
                "Flights?",
                "2026-11-20T09:04:00.000Z",
                None,
                "th_trip",
                None,
            ),
        ),
        (
            "INSERT INTO turns (id, position, inputs, outcome, thread) VALUES (?, ?, ?, ?, ?)",
            ("t1", 1, '["m1"]', "completed", None),
        ),
        (
            "INSERT INTO turns (id, position, inputs, outcome, thread) VALUES (?, ?, ?, ?, ?)",
            ("t2", 2, '["m3"]', "failed", "th_trip"),
        ),
        (
            "INSERT INTO wake_ups VALUES (?, ?, ?)",
            (
                "w1",
                "2026-12-06T08:00:00.000Z",
                json.dumps(
                    {
                        "id": "w1",
                        "at": "2026-12-06T08:00:00.000Z",
                        "title": "Look at the week",
                        "what": "Look at the week ahead",
                        "why": "They asked for a Sunday look",
                        "repeat": {"days": ["sun"], "time": "08:00"},
                        "by": "you",
                        "source": {"kind": "chat", "title": "Sunday look"},
                        "set_at": "2026-11-01T09:00:00.000Z",
                    }
                ),
            ),
        ),
        (
            "INSERT INTO done VALUES (?, ?, ?, ?)",
            (
                "d1",
                "2026-11-20T10:00:00.000Z",
                json.dumps({"text": "Filed a Kestrel receipt", "quiet": False, "undo": True}),
                "{}",
            ),
        ),
        (
            "INSERT INTO places VALUES (?, ?)",
            (
                "p_home",
                json.dumps(
                    {"name": "Home", "kind": "home", "latitude": 51.545, "longitude": -0.055}
                ),
            ),
        ),
        (
            "INSERT INTO location_visits (arrived_at, departed_at, day, time_zone, latitude, longitude, accuracy, place) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                1764835200000,
                1764842400000,
                "2025-12-04",
                "Europe/London",
                51.545,
                -0.055,
                20.0,
                "p_home",
            ),
        ),
        ("INSERT INTO settings VALUES (?, ?)", ("capability:icloud:on", "true")),
        (
            "INSERT INTO settings VALUES (?, ?)",
            (
                "capability:icloud:values",
                json.dumps(
                    {"apple_id": "mira@icloud.example", "app_password": "abcd-efgh-ijkl-mnop"}
                ),
            ),
        ),
        ("INSERT INTO settings VALUES (?, ?)", ("capability:outlook:on", "true")),
        (
            "INSERT INTO settings VALUES (?, ?)",
            (
                "capability:outlook:values",
                json.dumps(
                    {
                        "address": "mira@outlook.example",
                        "token": json.dumps(
                            {
                                "access_token": "ms-access-old",
                                "refresh_token": "ms-refresh-old",
                                "expires_at": 1764835200000,
                            }
                        ),
                    }
                ),
            ),
        ),
        (
            "INSERT INTO settings VALUES (?, ?)",
            (
                "memory_backup",
                json.dumps(
                    {"login": "octo-person", "user": 4242, "repository": 9000, "isOn": True}
                ),
            ),
        ),
        (
            "INSERT INTO settings VALUES (?, ?)",
            (
                "memory_backup_token",
                json.dumps({"access_token": "ghu_old", "refresh_token": "ghr_old"}),
            ),
        ),
        ("INSERT INTO settings VALUES (?, ?)", ("memory_pushed_at", "2025-12-04T09:00:00Z")),
        ("INSERT INTO settings VALUES (?, ?)", ("onboarding", json.dumps({"state": "done"}))),
        ("INSERT INTO settings VALUES (?, ?)", ("onboarding_read", json.dumps(["icloud"]))),
        (
            "INSERT INTO made VALUES (?, ?, ?, ?)",
            (
                "fig-guide",
                9,
                "2026-11-20T09:10:00.000Z",
                json.dumps(
                    {
                        "id": "fig-guide",
                        "title": "Fig guide",
                        "summary": "Where the figs are",
                        "version": 1,
                        "made_at": "2026-11-20T09:01:00.000Z",
                        "changed_at": "2026-11-20T09:01:00.000Z",
                        "position": 1,
                    }
                ),
            ),
        ),
        (
            "INSERT INTO made_contents VALUES (?, ?, ?)",
            ("fig-guide", 1, json.dumps({"sections": [{"id": "s1", "title": "Orrin's"}]})),
        ),
        (
            "INSERT INTO made_states VALUES (?, ?)",
            ("fig-guide", json.dumps({"ticks": {"i1": "2026-11-20T09:10:00.000Z"}})),
        ),
    ]
    for statement, values in rows:
        old.execute(statement, values)
    old.commit()
    old.close()
    return path


async def test_everything_comes_across(tmp_path: Path) -> None:
    old = old_database(tmp_path / "old")
    before = old.read_bytes()
    report = await convert(old, tmp_path / "new")
    assert report.skipped == {}
    assert report.carried["messages"] == 3
    assert old.read_bytes() == before
    async with running(tmp_path / "new", FakeClock(), onboarded=False) as server:
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx.AsyncClient(base_url=server.url, headers=headers) as app:
            settings = (await app.get("/v1/settings")).json()["settings"]
            assert settings["lead_name"] == "Mira"
            assert settings["dream_at"] == "03:30"
            assert settings["time_zone"] == "Europe/London"
            threads = (await app.get("/v1/threads")).json()["threads"]
            assert [t["title"] for t in threads] == ["Kumo", "Lisbon trip"]
            chat = (await app.get("/v1/threads/main/messages")).json()
            assert [m["text"] for m in chat["messages"]] == [
                "Plan Saturday",
                "A walk, then noodles.",
            ]
            side = (await app.get("/v1/threads/th_trip/messages")).json()
            assert side["turns"][0]["outcome"] == "failed"
            assert (await app.get("/v1/wake-ups")).json()["wake_ups"][0][
                "title"
            ] == "Look at the week"
            assert (await app.get("/v1/access")).json()["mode"] == "full"
            places = (await app.get("/v1/places")).json()["places"]
            assert places[0]["home"] is True
            assert places[0]["visits"] == 1
            listed = (await app.get("/v1/capabilities")).json()["capabilities"]
            assert {c["id"]: c["state"] for c in listed}["outlook"] == "on"
            backup = (await app.get("/v1/memory/backup")).json()
            assert backup["state"] == "on"
            assert backup["repository"] == "octo-person/ito-thread"
            assert backup["pushed_at"] == "2025-12-04T09:00:00.000Z"
            assert (await app.get("/v1/onboarding")).json()["state"] == "done"
            made = (await app.get("/v1/made/fig-guide")).json()
            assert made["made"]["position"] == 1
            assert made["ticks"] == {"i1": True}
            assert made["ticked_at"] == {"i1": "2026-11-20T09:10:00.000Z"}
        old_token = {"Authorization": "Bearer ito_old_phone"}
        async with httpx.AsyncClient(base_url=server.url, headers=old_token) as old_phone:
            assert (await old_phone.get("/v1/server")).status_code == 200
