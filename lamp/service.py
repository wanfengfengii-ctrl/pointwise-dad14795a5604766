import argparse
import http.client
import json
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from contracts import BusinessError, Unavailable, connect, dump, identifier, object_value
from lamp.activation import accept_amendment, confirm_initial_recipe
from lamp.exposure import FlashCommand, accept_flash
from lamp.journal import LampJournal
from lamp.view import lookup_outcome, read_snapshot
from paper.mount import MountIdentity
from recipes.freeze import FrozenRecipe


def _invalid_constant(value):
    raise ValueError(f'invalid JSON constant {value}')


def json_server(address, dispatch):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_POST(self):
            try:
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if length <= 0:
                        raise ValueError('empty request body')
                    body = json.loads(self.rfile.read(length), parse_constant=_invalid_constant)
                except (ValueError, UnicodeError) as error:
                    raise BusinessError('invalid_json', 400) from error
                result = dispatch(self.path, object_value(body, 'body'))
                if result is None:
                    self.close_connection = True
                    return
                status = 200
            except BusinessError as error:
                status = error.status
                result = {'error': error.code}
            data = dump(result).encode('utf-8')
            try:
                self.send_response(status)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

    return ThreadingHTTPServer(address, Handler)


def request_json(base_url, path, body):
    endpoint = urlsplit(base_url)
    if (endpoint.scheme != 'http' or endpoint.hostname != '127.0.0.1'
            or endpoint.path not in ('', '/') or endpoint.query or endpoint.fragment
            or endpoint.username is not None or endpoint.password is not None):
        raise ValueError('a loopback HTTP origin is required')
    with closing(http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=5)) as client:
        try:
            client.request('POST', path, body=dump(body).encode('utf-8'),
                           headers={'Content-Type': 'application/json'})
            with client.getresponse() as response:
                status = response.status
                payload = json.loads(response.read(), parse_constant=_invalid_constant)
        except (OSError, http.client.HTTPException, ValueError) as error:
            raise Unavailable() from error
    if not isinstance(payload, dict):
        raise Unavailable('invalid_service_reply')
    if status >= 500:
        raise Unavailable(payload.get('error', 'lamp_unavailable'))
    if status != 200:
        raise BusinessError(payload.get('error', 'http_error'), status)
    return payload


class LampApplication:
    def __init__(self, database):
        self.database = database
        with closing(connect(database)) as db:
            LampJournal(db).initialize()

    def local_flash(self, body):
        command = FlashCommand.from_payload(body, local=True)
        with closing(connect(self.database)) as db:
            return accept_flash(LampJournal(db), command)

    def handle_json(self, path, body):
        if path == '/local-flash':
            return self.local_flash(body)
        with closing(connect(self.database)) as db:
            journal = LampJournal(db)
            if path == '/mount':
                mount = MountIdentity.from_payload(body.get('mount'))
                recipe = FrozenRecipe.from_payload(body.get('recipe')).as_payload()
                return confirm_initial_recipe(journal, mount, recipe)
            if path == '/flash':
                return accept_flash(journal, FlashCommand.from_payload(body))
            if path == '/activate':
                return accept_amendment(journal, body)
            if path == '/snapshot':
                paper_id = identifier(body.get('paper_id'), 'paper_id')
                return read_snapshot(journal, paper_id).as_payload()
            if path == '/outcome':
                operation_id = identifier(body.get('operation_id'), 'operation_id')
                return {'outcome': lookup_outcome(journal, body.get('kind'), operation_id)}
        raise BusinessError('route_not_found', 404)


def serve_lamp(database, port):
    application = LampApplication(database)
    return json_server(('127.0.0.1', port), application.handle_json)


def main():
    parser = argparse.ArgumentParser(description='Run the workshop lamp service')
    parser.add_argument('--db', required=True)
    parser.add_argument('--port', type=int, default=8766)
    args = parser.parse_args()
    with serve_lamp(args.db, args.port) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


if __name__ == '__main__':
    main()
