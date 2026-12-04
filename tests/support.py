import json
import threading
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from contracts import BusinessError, Unavailable
from controller_fixture import serve_controller
from db_copy import copy_database
from lamp.http import json_server, request_json
from lamp.service import serve_lamp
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


def trial_issue_body(recipe, paper_id='TP', controller_id='ctrl-head'):
    return {'recipe_id': recipe['recipe_id'], 'paper_id': paper_id, 'face': 'front',
            'load_ref': f'tray-{paper_id}', 'controller_id': controller_id}


def trial_flash_body(issued, operation_id, mask='full', local=False):
    body = {'mount': issued['mount'], 'operation_id': operation_id, 'mask': mask}
    if not local:
        body['recipe_id'] = issued['recipe']['recipe_id']
    return body


def takeover_body(issued, takeover_id='take-1', controller_id='ctrl-head'):
    return {'mount': issued['mount'], 'controller_id': controller_id,
            'takeover_id': takeover_id}


class TrialLab:
    """Main station, one replacement station, a shared controller and a desk."""

    def __init__(self, directory, target=(3, 2), paper_id='TP', controller_id='ctrl-head'):
        self.directory = Path(directory)
        self.target = target
        self.paper_id = paper_id
        self.controller_id = controller_id
        self.stack = ExitStack()

    def __enter__(self):
        self.controller_url = self.stack.enter_context(running(
            serve_controller(self.directory / 'controller.sqlite', 0)))
        self.main_url = self.stack.enter_context(running(serve_lamp(
            self.directory / 'main.sqlite', 0, 'main', self.controller_url)))
        self.desk_url = self.stack.enter_context(running(serve_desk(
            self.directory / 'desk.sqlite', self.main_url, 0)))
        return self

    def __exit__(self, *exc):
        self.stack.close()

    def controller(self, path, body):
        return request_json(self.controller_url, path, body)

    def main(self, path, body):
        return request_json(self.main_url, path, body)

    def desk(self, path, body):
        return request_json(self.desk_url, path, body)

    def read_controller(self):
        return self.controller('/read', {'controller_id': self.controller_id})

    def prepare_paper(self, target=None):
        if target is not None:
            self.target = target
        body = sample()
        body['readings'] = {'left': body['zero'] + self.target[0],
                            'right': body['zero'] + self.target[1]}
        proof = self.desk('/proof', body)
        recipe = self.desk('/freeze', {'batch_id': proof['batch_id']})
        issued = self.desk('/issue', trial_issue_body(recipe, self.paper_id, self.controller_id))
        self.recipe = recipe
        return issued

    def backup(self, station_id='backup'):
        source = self.directory / 'main.sqlite'
        destination = self.directory / f'{station_id}.sqlite'
        copy_database(source, destination)
        url = self.stack.enter_context(running(serve_lamp(
            destination, 0, station_id, self.controller_url)))
        return url

    def station(self, url, path, body):
        return request_json(url, path, body)

    def held_controller_link(self, path, match, intercept):
        from check_controller import ControllerLink
        link = ControllerLink(self.controller_url)
        link.intercept_once(path, match, intercept)
        proxy = self.stack.enter_context(running(json_server(
            ('127.0.0.1', 0), link.forward)))
        return link, proxy

    def hold_prepare(self, issued, operation_id='X', mask='left'):
        """Start a lamp station whose controller link holds the prepare write."""
        import threading
        from concurrent.futures import ThreadPoolExecutor
        arrived = threading.Event()
        release = threading.Event()

        def hold(body, deliver):
            arrived.set()
            if not release.wait(4):
                raise Unavailable('held_prepare_expired')
            return deliver()

        _, proxy = self.held_controller_link(
            '/apply', lambda body: 'pulse' in body, hold)
        held_db = self.directory / 'held.sqlite'
        copy_database(self.directory / 'main.sqlite', held_db)
        held_url = self.stack.enter_context(running(serve_lamp(
            held_db, 0, 'main', proxy)))
        worker = ThreadPoolExecutor(max_workers=1)
        future = worker.submit(request_json, held_url, '/flash',
                               trial_flash_body(issued, operation_id, mask))
        if not arrived.wait(3):
            raise AssertionError('prepare request never reached the controller link')
        return worker, future, release

    def lamp_with_held_controller_read(self, source_db, station_id='backup'):
        """A lamp station whose first controller /read fails once."""
        def fail_once(body, deliver):
            raise Unavailable()

        _, proxy = self.held_controller_link('/read', lambda body: True, fail_once)
        held_db = self.directory / f'{station_id}-held.sqlite'
        copy_database(source_db, held_db)
        return self.stack.enter_context(running(serve_lamp(
            held_db, 0, station_id, proxy)))

    def prepare_cutpoint_with_dying_station(self, issued, operation_id='X', mask='full'):
        """A main station that commits the prepared cutpoint, then never pulses."""
        import threading
        from concurrent.futures import ThreadPoolExecutor
        died = threading.Event()

        def drop_pulse(body, deliver):
            died.set()
            raise Unavailable('station_went_down')

        _, proxy = self.held_controller_link('/apply', lambda body: 'pulse' in body, drop_pulse)
        held_db = self.directory / 'dying.sqlite'
        copy_database(self.directory / 'main.sqlite', held_db)
        held_url = self.stack.enter_context(running(serve_lamp(
            held_db, 0, 'main', proxy)))
        worker = ThreadPoolExecutor(max_workers=1)
        future = worker.submit(request_json, held_url, '/flash',
                               trial_flash_body(issued, operation_id, mask))
        if not died.wait(3):
            raise AssertionError('the dying station never reached the pulse apply')
        return worker, future


class TrialCase(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(TemporaryDirectory(prefix='darkroom-trial-'))
        self.lab = self.enterContext(TrialLab(self.directory))

    def assert_error(self, status, code, call, *args):
        with self.assertRaises(BusinessError) as failure:
            call(*args)
        self.assertEqual((failure.exception.status, failure.exception.code), (status, code))
        return failure.exception

    def hold_prepare(self, issued, operation_id='X', mask='left'):
        return self.lab.hold_prepare(issued, operation_id, mask)

    def lamp_with_held_controller_read(self, source_db, station_id='backup'):
        return self.lab.lamp_with_held_controller_read(source_db, station_id)

    def prepare_cutpoint_with_dying_station(self, issued, operation_id='X', mask='full'):
        return self.lab.prepare_cutpoint_with_dying_station(issued, operation_id, mask)
