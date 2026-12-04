import http.client
import json
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from contracts import BusinessError, Unavailable, dump, object_value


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
                if error.extra:
                    result.update(error.extra)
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
        raise BusinessError(payload.get('error', 'http_error'), status,
                            {key: value for key, value in payload.items() if key != 'error'})
    return payload
