import json
import sqlite3
from contextlib import contextmanager


class BusinessError(Exception):
    def __init__(self, code, status=409, extra=None):
        super().__init__(code)
        self.code = code
        self.status = status
        self.extra = extra


class Unavailable(BusinessError):
    def __init__(self, code='lamp_unavailable'):
        super().__init__(code, 503)


def object_value(value, label):
    if not isinstance(value, dict):
        raise BusinessError(f'invalid_{label}', 400)
    return value


def identifier(value, label):
    if not isinstance(value, str) or not value.strip():
        raise BusinessError(f'invalid_{label}', 400)
    try:
        value.encode('utf-8')
    except UnicodeError as error:
        raise BusinessError(f'invalid_{label}', 400) from error
    return value


def dose_pair(value, label):
    if (not isinstance(value, (list, tuple)) or len(value) != 2
            or any(type(n) is not int or n < 0 for n in value)):
        raise BusinessError(f'invalid_{label}', 400)
    return tuple(value)


def dump(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def connect(path):
    db = sqlite3.connect(path, isolation_level=None, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    return db


@contextmanager
def transaction(db, *, writing=True):
    db.execute('BEGIN IMMEDIATE' if writing else 'BEGIN')
    with db:
        yield
