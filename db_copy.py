"""SQLite helpers shared by the controller check and the recovery exercises."""

import sqlite3
from contextlib import closing
from pathlib import Path


def copy_database(source, destination):
    source = Path(source).resolve()
    destination = Path(destination).resolve()
    if destination.exists():
        raise FileExistsError(destination)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original:
        with closing(sqlite3.connect(destination)) as copy:
            original.backup(copy)
