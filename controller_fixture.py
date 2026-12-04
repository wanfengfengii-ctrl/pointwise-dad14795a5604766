"""Persistent synthetic lamp controller with an opaque register and a pulse trace."""

import argparse
import json
from contextlib import closing

from contracts import BusinessError, connect, dose_pair, dump, identifier, object_value, transaction
from lamp.service import json_server


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS controller_register (
            controller_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, record TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS controller_pulses (
            controller_id TEXT NOT NULL REFERENCES controller_register(controller_id),
            sequence INTEGER NOT NULL, body TEXT NOT NULL,
            PRIMARY KEY (controller_id, sequence)
        );
    """)


def snapshot(db, controller_id):
    row = db.execute(
        "SELECT revision, record FROM controller_register WHERE controller_id = ?", (controller_id,)
    ).fetchone()
    pulses = db.execute(
        "SELECT body FROM controller_pulses WHERE controller_id = ? ORDER BY sequence",
        (controller_id,),
    )
    events = [json.loads(pulse["body"]) for pulse in pulses]
    return {
        "controller_id": controller_id,
        "revision": row["revision"] if row else 0,
        "record": json.loads(row["record"]) if row else None,
        "sequence": events[-1]["sequence"] if events else 0,
        "events": events,
    }


def parse_pulse(body):
    if "pulse" not in body:
        return None
    pulse = object_value(body["pulse"], "pulse")
    increment = list(dose_pair(pulse.get("increment"), "increment"))
    if increment == [0, 0]:
        raise BusinessError("invalid_increment", 400)
    return {
        "station_id": identifier(pulse.get("station_id"), "station_id"),
        "increment": increment,
        "evidence": object_value(pulse.get("evidence"), "evidence"),
    }


def dispatch(db, path, body):
    if path not in ("/read", "/apply"):
        raise BusinessError("route_not_found", 404)
    controller_id = identifier(body.get("controller_id"), "controller_id")
    if path == "/read":
        with transaction(db, writing=False):
            return snapshot(db, controller_id)

    expected = body.get("expected_revision")
    if type(expected) is not int or expected < 0:
        raise BusinessError("invalid_expected_revision", 400)
    record = object_value(body.get("record"), "record")
    pulse = parse_pulse(body)
    with transaction(db):
        before = snapshot(db, controller_id)
        if expected != before["revision"]:
            raise BusinessError("controller_revision_conflict")
        db.execute(
            """INSERT INTO controller_register VALUES (?, ?, ?)
            ON CONFLICT(controller_id) DO UPDATE SET revision=excluded.revision, record=excluded.record""",
            (controller_id, expected + 1, dump(record)),
        )
        if pulse is not None:
            sequence = before["sequence"] + 1
            db.execute(
                "INSERT INTO controller_pulses VALUES (?, ?, ?)",
                (controller_id, sequence, dump({"sequence": sequence, **pulse})),
            )
        return snapshot(db, controller_id)


def serve_controller(database, port):
    with closing(connect(database)) as db:
        initialize(db)

    def handle(path, body):
        with closing(connect(database)) as db:
            return dispatch(db, path, body)

    return json_server(("127.0.0.1", port), handle)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    with serve_controller(args.db, args.port) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


if __name__ == "__main__":
    main()
