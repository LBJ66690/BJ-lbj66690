"""R14-02B coverage using real project directory coordinates and SQLite v4."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from uuid import uuid4

from backend import agent_storage, structured_tasks
from backend.app import _open_application
from travel_state_app import Conflict, NotFound


def catalog_point(options, identifier, crs="WGS84"):
    row = next(row for row in options["places"] if row["id"] == identifier)
    coords = row["coordinates"]
    if coords["system"] != crs:
        coords = coords["cross_check"]
    assert coords["system"] == crs
    return dict(point_id=identifier, label=row["label"], address=row["address"],
                longitude=coords["longitude"], latitude=coords["latitude"],
                coordinate_system=crs, source="catalog")


class MapSelection(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        app = _open_application(self.directory)
        self.repo = app.repository
        # Use the production authentication and conversation storage for test records.
        self.owner, self.cid, self.other = self.account(app, "map-owner", 2)
        self.stranger, self.stranger_cid = self.account(app, "map-peer", 1)
        options = structured_tasks.task_options()
        self.station = catalog_point(options, "guiyang-north")
        self.pavilion = catalog_point(options, "jiaxiu-entry")
        self.gate = catalog_point(options, "qingyan-north-gate", "GCJ02")

    def account(self, app, username, count):
        password = uuid4().hex
        app.create_account(username, password)
        token = app.login(username, password)
        with self.repo.transaction() as db:
            owner = app._owner(db, token)
            ids = [uuid4().hex for _ in range(count)]
            db.executemany("INSERT INTO conversations (id,owner_id,title,created_at) VALUES (?,?,?,?)",
                           [(cid, owner, username, agent_storage.now()) for cid in ids])
        return (owner, *ids)

    def get(self, conversation=None):
        return agent_storage.conversation_snapshot(self.repo, self.owner, conversation or self.cid)

    def save(self, version, origin=None, destination=None, *, active=None):
        selection = structured_tasks.validate_map_selection(
            {"origin": origin, "destination": destination, "active_point_id": active})
        return agent_storage.save_map_selection(self.repo, self.owner, self.cid, version, selection)

    def test_empty_and_persist_partial_pair_swap_clear_with_version(self):
        empty = self.get()
        self.assertEqual(empty["map_selection"], {
            "version": 0, "origin": None, "destination": None, "active_point_id": None, "updated_at": None})
        with self.repo.connection() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM conversation_state WHERE conversation_id=?", (self.cid,)).fetchone())
        for version, (a, b) in enumerate(((self.station, None), (self.station, self.pavilion),
                                          (self.pavilion, self.station), (None, None)), 1):
            reply = self.save(version - 1, a, b)
            self.assertEqual(reply["version"], version)
            selection = self.get()["map_selection"]
            self.assertEqual(selection, reply["map_selection"])
            self.assertEqual(selection["version"], version)
            for name, point in zip(("origin", "destination"), (a, b)):
                expected = {**point, "confirmed_at": selection["updated_at"]} if point else None
                self.assertEqual(selection[name], expected)
        with closing(sqlite3.connect((self.directory / "travel.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 4)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            version, encoded = db.execute("SELECT version,state_json FROM conversation_state WHERE conversation_id=?",
                                          (self.cid,)).fetchone()
            self.assertEqual(version, 4)
            self.assertEqual(json.loads(encoded)["map_selection"], self.get()["map_selection"])
            for table in ("trips", "runs", "run_events", "taxi_choice_contexts"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)

    def test_authoritative_wgs84_and_gcj02_and_immutable_on_conflict(self):
        saved = self.save(0, self.station, self.gate, active=self.gate["point_id"])
        selection = self.get()["map_selection"]
        self.assertEqual(selection["origin"]["coordinate_system"], "WGS84")
        self.assertEqual(selection["destination"]["coordinate_system"], "GCJ02")
        self.assertEqual(selection["destination"]["longitude"], self.gate["longitude"])
        self.assertEqual(selection["active_point_id"], self.gate["point_id"])
        with self.assertRaises(Conflict):
            self.save(0, self.pavilion, self.station)
        self.assertEqual(self.get()["map_selection"], saved["map_selection"])

    def test_parallel_updates_use_the_same_version_once(self):
        barrier = Barrier(2)

        def submit(point):
            barrier.wait(timeout=5)
            try:
                return self.save(0, point)
            except Conflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            outputs = list(pool.map(submit, (self.station, self.pavilion)))
        accepted = [result for result in outputs if result]
        self.assertEqual(len(accepted), 1)
        self.assertEqual(self.get()["map_selection"], accepted[0]["map_selection"])
        self.assertEqual(self.get()["version"], 1)

    def test_legacy_state_fields_survive_map_update(self):
        run, _, _ = agent_storage.start(self.repo, self.owner, self.cid, "before", "这次去贵阳。")
        agent_storage.finish(self.repo, self.owner, run, "completed", {"assistant_text": "已记录", "result": {}})
        with self.repo.connection() as db:
            row = db.execute("SELECT version,state_json FROM conversation_state WHERE conversation_id=?",
                             (self.cid,)).fetchone()
        previous = json.loads(row["state_json"])
        self.assertNotIn("map_selection", previous)
        result = self.save(row["version"], self.station)
        with self.repo.connection() as db:
            current = json.loads(db.execute("SELECT state_json FROM conversation_state WHERE conversation_id=?",
                                            (self.cid,)).fetchone()[0])
        self.assertEqual(current.pop("map_selection"), result["map_selection"])
        self.assertEqual(current, previous)

    def test_rejects_invalid_catalog_geometry_and_controlled_fields(self):
        base = {"origin": self.station, "destination": None}
        cases = [
            {"origin": self.station}, {**base, "owner_id": self.owner},
            {**base, "version": 0}, {**base, "updated_at": "server-only"},
            {**base, "destination": self.station}, {**base, "active_point_id": "unknown"},
        ]
        for override in (
            {"longitude": 181}, {"latitude": -91}, {"latitude": float("nan")},
            {"latitude": True}, {"longitude": self.station["longitude"] + .00001},
            {"source": "amap_click"}, {"coordinate_system": "GCJ02"},
            {"coordinate_system": "BD09"}, {"point_id": "unknown"},
            {"label": "changed"}, {"address": "changed"}, {"confirmed_at": "server-only"},
        ):
            cases.append({**base, "origin": {**self.station, **override}})
        for value in cases:
            with self.subTest(value=value), self.assertRaises(ValueError):
                structured_tasks.validate_map_selection(value)
        self.assertEqual(self.get()["version"], 0)

    def test_owner_and_conversation_isolation(self):
        saved = self.save(0, self.station)
        selection = structured_tasks.validate_map_selection({"origin": self.pavilion, "destination": None})
        with self.assertRaises(NotFound):
            agent_storage.save_map_selection(self.repo, self.stranger, self.cid, 1, selection)
        with self.assertRaises(NotFound):
            self.get(self.stranger_cid)
        agent_storage.save_map_selection(self.repo, self.owner, self.other, 0, selection)
        self.assertEqual(self.get()["map_selection"], saved["map_selection"])
        self.assertEqual(self.get(self.other)["map_selection"]["origin"]["point_id"], self.pavilion["point_id"])

    def test_preserves_map_across_trip_switch_and_keeps_out_of_runtime(self):
        saved = self.save(0, self.station)
        _, _, first = agent_storage.start(self.repo, self.owner, self.cid, "first", "重新开始一趟新的旅行。")
        self.assertEqual(first["state"]["trip_context_id"], 1)
        self.assertNotIn("map_selection", first["state"])
        with self.repo.connection() as db:
            run_id = db.execute("SELECT id FROM runs WHERE conversation_id=?", (self.cid,)).fetchone()[0]
        # A live run can commit its result into the same state version.
        with self.assertRaises(agent_storage.MapSelectionBusy):
            self.save(self.get()["version"], self.pavilion)
        agent_storage.finish(self.repo, self.owner, run_id, "completed", {
            "assistant_text": "第一段", "_waiting_choice": {"status": "expired"}, "result": {}})
        self.assertEqual(self.get().get("waiting_choice"), {"status": "expired"})
        _, regenerated = agent_storage.regenerate(self.repo, self.owner, run_id, "retry")
        self.assertNotIn("map_selection", regenerated["state"])
        with self.repo.connection() as db:
            retry = db.execute("SELECT id FROM runs WHERE client_request_id='retry'").fetchone()[0]
        agent_storage.finish(self.repo, self.owner, retry, "completed", {"assistant_text": "重试", "result": {}})
        _, _, second = agent_storage.start(self.repo, self.owner, self.cid, "second", "重新开始一趟新的旅行。")
        self.assertGreater(second["state"]["trip_context_id"], 1)
        self.assertNotIn("map_selection", second["state"])
        self.assertEqual(self.get()["map_selection"], saved["map_selection"])
