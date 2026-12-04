import json
import threading
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from contracts import BusinessError, Unavailable
from lamp.service import json_server, request_json, serve_lamp
from recipes.service import serve_desk


@contextmanager
def running(server):
    worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01})
    with server:
        worker.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}'
        finally:
            server.shutdown()
            worker.join()


def sample(name='late-shift'):
    path = Path(__file__).resolve().parents[1] / 'samples' / f'{name}.json'
    return json.loads(path.read_text(encoding='utf-8'))


def scenario(case_id, inputs, expected, actual, downstream_expected, downstream_actual,
             code_paths, oracle):
    record = {'case_id': case_id, 'input': inputs, 'expected': expected, 'actual': actual,
              'downstream_expected': downstream_expected, 'downstream_actual': downstream_actual,
              'code_paths': code_paths, 'oracle': oracle}
    print('POINTWISE_SCENARIO ' + json.dumps(record, ensure_ascii=False, sort_keys=True), flush=True)


class DeliveryLink:
    def __init__(self, upstream):
        self.upstream = upstream
        self.holds = set()
        self.losses = set()
        self.held = {}
        self.lock = threading.Lock()

    def hold_next(self, path):
        with self.lock:
            self.holds.add(path)

    def lose_next_reply(self, path):
        with self.lock:
            self.losses.add(path)

    def take_held(self, path):
        with self.lock:
            return self.held[path].pop(0)

    def forward(self, path, body):
        with self.lock:
            if path in self.holds:
                self.holds.remove(path)
                self.held.setdefault(path, []).append(body)
                raise Unavailable('delivery_held')
            lose_reply = path in self.losses
            self.losses.discard(path)
        result = request_json(self.upstream, path, body)
        if lose_reply:
            # The upstream response was read after commit. Close the caller's connection empty.
            return None
        return result


class Lab:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.transport = ExitStack()
        self.desk_process = ExitStack()
        self.desk_url = None

    def __enter__(self):
        try:
            self.start_transport()
            self.start_desk()
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *exc):
        self.stop_desk()
        self.transport.close()

    def start_transport(self):
        self.lamp_url = self.transport.enter_context(running(serve_lamp(self.directory / 'lamp.sqlite', 0)))
        self.link = DeliveryLink(self.lamp_url)
        server = json_server(('127.0.0.1', 0), self.link.forward)
        self.link_url = self.transport.enter_context(running(server))

    def start_desk(self):
        server = serve_desk(self.directory / 'desk.sqlite', self.link_url, 0)
        self.desk_url = self.desk_process.enter_context(running(server))

    def stop_desk(self):
        self.desk_process.close()
        self.desk_url = None

    def reopen(self):
        self.stop_desk()
        self.transport.close()
        self.start_transport()
        self.start_desk()

    def desk(self, path, body):
        return request_json(self.desk_url, path, body)

    def lamp(self, path, body):
        return request_json(self.lamp_url, path, body)

    def send(self, path, body):
        return request_json(self.link_url, path, body)

    def release(self, path):
        return self.send(path, self.link.take_held(path))

    def proof_and_freeze(self, body):
        proof = self.desk('/proof', body)
        recipe = self.desk('/freeze', {'batch_id': body['batch_id']})
        return proof, recipe

    def issue(self, recipe, paper_id='P'):
        return self.desk('/issue', issue_body(recipe, paper_id))

    def prepare(self, target=(3, 2), paper_id='P', batch_id='late-shift'):
        body = sample()
        body['batch_id'] = batch_id
        body['readings'] = {'left': body['zero'] + target[0], 'right': body['zero'] + target[1]}
        _, recipe = self.proof_and_freeze(body)
        return self.issue(recipe, paper_id)

    def flash(self, issued, operation_id, mask='full', recipe=None):
        return self.send('/flash', flash_body(issued, operation_id, mask, recipe))

    def snapshot(self, issued):
        return self.lamp('/snapshot', {'paper_id': issued['mount']['paper_id']})


def issue_body(recipe, paper_id='P'):
    return {'recipe_id': recipe['recipe_id'], 'paper_id': paper_id,
            'face': 'front', 'load_ref': f'tray-{paper_id}'}


def flash_body(issued, operation_id, mask='full', recipe=None):
    return {'mount': issued['mount'], 'recipe_id': (recipe or issued['recipe'])['recipe_id'],
            'operation_id': operation_id, 'mask': mask}


def amend_body(issued, operation_id='A1', target=(2, 2)):
    return {'paper_id': issued['mount']['paper_id'], 'operation_id': operation_id,
            'target': list(target)}


def handoff_body(issued, handoff_id='D1'):
    return {'mount': issued['mount'], 'handoff_id': handoff_id}


class WorkshopCase(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory(prefix='darkroom-test-'))
        self.lab = self.enterContext(Lab(directory))

    def assert_error(self, status, code, call, path, body):
        with self.assertRaises(BusinessError) as failure:
            call(path, body)
        self.assertEqual((failure.exception.status, failure.exception.code), (status, code))
