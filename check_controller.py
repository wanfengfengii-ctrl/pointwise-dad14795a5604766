"""Run a controller port check and provide fault controls for request exercises."""

import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock

from contracts import BusinessError, Unavailable
from controller_fixture import serve_controller
from lamp.service import json_server, request_json
from tests.support import running


def copy_database(source, destination):
    source = Path(source).resolve()
    destination = Path(destination).resolve()
    if destination.exists():
        raise FileExistsError(destination)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original:
        with closing(sqlite3.connect(destination)) as copy:
            original.backup(copy)


class ControllerLink:
    def __init__(self, upstream):
        self.upstream = upstream
        self.rules = []
        self.lock = Lock()

    def intercept_once(self, path, match, intercept):
        """Call intercept(body, deliver) for the first matching request."""
        with self.lock:
            self.rules.append((path, match, intercept))

    def forward(self, path, body):
        with self.lock:
            match_index = next((index for index, rule in enumerate(self.rules)
                                if rule[0] == path and rule[1](body)), None)
            intercept = self.rules.pop(match_index)[2] if match_index is not None else None

        def deliver():
            return request_json(self.upstream, path, body)

        return deliver() if intercept is None else intercept(body, deliver)


class ControllerPortCheck(unittest.TestCase):
    def test_pause_loss_and_persistent_pulse_trace(self):
        directory = Path(self.enterContext(TemporaryDirectory(prefix="controller-check-")))
        database = directory / "controller.sqlite"
        address = {"controller_id": "fixture-head"}
        record = {"caption": "observed"}
        pulse = {"station_id": "stand", "increment": [1, 0], "evidence": {"sample": "left"}}
        arrived = Event()
        release = Event()

        def pause(body, deliver):
            arrived.set()
            if not release.wait(4):
                raise Unavailable("fixture_pause_expired")
            return deliver()

        def drop_reply(body, deliver):
            deliver()
            return None

        def omit_event(body, deliver):
            received = deliver()
            return {**received, "events": []}

        with running(serve_controller(database, 0)) as controller:
            link = ControllerLink(controller)
            with running(json_server(("127.0.0.1", 0), link.forward)) as proxy:
                empty = request_json(controller, "/read", address)
                self.assertEqual((empty["revision"], empty["sequence"], empty["record"]), (0, 0, None))
                first_write = {**address, "expected_revision": 0, "record": record}
                staged = request_json(controller, "/apply", first_write)
                self.assertEqual((staged["revision"], staged["sequence"]), (1, 0))

                request = {**address, "expected_revision": 1, "record": record, "pulse": pulse}
                link.intercept_once("/apply", lambda body: "pulse" in body, pause)
                with ThreadPoolExecutor(max_workers=1) as worker:
                    held = worker.submit(request_json, proxy, "/apply", request)
                    try:
                        self.assertTrue(arrived.wait(3), "pulse request did not reach link")
                        self.assertEqual(request_json(controller, "/read", address), staged)
                        edited = request_json(controller, "/apply", {
                            **address, "expected_revision": 1, "record": {"caption": "edited"},
                        })
                    finally:
                        release.set()
                    with self.assertRaises(BusinessError) as failure:
                        held.result(timeout=5)
                    self.assertEqual((failure.exception.status, failure.exception.code),
                                     (409, "controller_revision_conflict"))
                    self.assertEqual(request_json(controller, "/read", address), edited)

                link.intercept_once("/apply", lambda body: "pulse" in body, drop_reply)
                with self.assertRaises(Unavailable):
                    request_json(proxy, "/apply", {**request, "expected_revision": 2})
                actual = request_json(controller, "/read", address)
                self.assertEqual(actual["record"], record)
                self.assertEqual((actual["revision"], actual["sequence"]), (3, 1))
                self.assertEqual(actual["events"], [{"sequence": 1, **pulse}])
                link.intercept_once("/read", lambda body: body == address, omit_event)
                received = request_json(proxy, "/read", address)
                self.assertEqual((received["sequence"], received["events"]), (1, []))
                self.assertEqual(request_json(proxy, "/read", address), actual)

        copied = directory / "copy.sqlite"
        copy_database(database, copied)
        for path in (database, copied):
            with running(serve_controller(path, 0)) as reopened:
                self.assertEqual(request_json(reopened, "/read", address), actual)


if __name__ == "__main__":
    unittest.main()
