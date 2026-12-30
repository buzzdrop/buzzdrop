"""Every refusal has a `code`, and every client has an answer for it (#579).

tests/parity/refusals.json lists, for each JSON route, the codes it refuses
with and the words the page that calls it answers with. Here that list is held
to the code: a route or a `code` added to the server fails until the list has
it. tests/js/dom/refusals.test.js then holds each page to the list, so a code
with no words fails there, unless the list says why the page explains it
generically.
"""
import argparse
import ast
import json
from pathlib import Path

import pytest

from app import HTTP_ERROR_CODES, app
from conftest import import_buzz

buzz = import_buzz()

ROOT = Path(__file__).parents[2]
# What refuses: the routes with what they call, and their guards.
SOURCES = ('app.py', *(str(path.relative_to(ROOT)) for path in sorted((ROOT / 'auth').rglob('*.py'))))
# The calls that are given a code, and which argument it is.
CODE_ARGUMENT = {'_fail': 1, 'SubmitRefusal': 1, 'NotificationPreferenceError': 1}
RATE_LIMITED = 'rate_limited'  # handle_rate_limit, for a route with a limit

REFUSALS = json.loads((ROOT / 'tests' / 'parity' / 'refusals.json').read_text(encoding='utf-8'))
CONTRACT = json.loads(
    (ROOT / 'tests' / 'js' / 'fixtures' / 'protocol-contract.json').read_text(encoding='utf-8'))


def _definitions():
    """Every top-level function, class and constant of SOURCES, by name."""
    found = {}
    for source in SOURCES:
        for node in ast.parse((ROOT / source).read_text(encoding='utf-8')).body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                found[node.name] = node
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        found[target.id] = node
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                found[node.target.id] = node
    return found


DEFINITIONS = _definitions()


def _keys(node):
    """A dict literal's values, by their constant keys."""
    return {key.value: value for key, value in zip(node.keys, node.values)
            if isinstance(key, ast.Constant)}


def _refusals_in(node):
    """The JSON refusals written in ``node``: the dict literals with an `error`."""
    for part in ast.walk(node):
        if isinstance(part, ast.Call) and any(keyword.arg == 'error' for keyword in part.keywords):
            raise AssertionError(f'line {part.lineno}: write a refusal as a dict literal, which this test reads')
    return [keys for part in ast.walk(node) if isinstance(part, ast.Dict)
            for keys in [_keys(part)] if 'error' in keys]


def _codes_written_in(node):
    """The codes ``node`` spells out. One passed on, as `code` or `exc.code`,
    is found where it is spelled out: in a call of CODE_ARGUMENT."""
    values = [keys['code'] for keys in _refusals_in(node) if 'code' in keys]
    for part in ast.walk(node):
        if isinstance(part, ast.Call) and isinstance(part.func, ast.Name) and part.func.id in CODE_ARGUMENT:
            values.append(part.args[CODE_ARGUMENT[part.func.id]])
        elif isinstance(part, ast.Assign) and getattr(part.targets[0], 'id', None) == 'code' and isinstance(part.value, ast.Constant):
            values.append(part.value)
    for value in values:
        if isinstance(value, ast.Constant):
            yield value.value
        else:
            passed_on = getattr(value, 'id', None) == 'code' or getattr(value, 'attr', None) == 'code'
            assert passed_on, f'line {value.lineno}: teach this test to read the code {ast.unparse(value)}'


def _codes_of(name, seen):
    """The codes the definition ``name`` spells out, and those of all it uses."""
    if name in seen or name not in DEFINITIONS:
        return set()
    seen.add(name)
    node = DEFINITIONS[name]
    codes = set(_codes_written_in(node))
    for part in ast.walk(node):
        if isinstance(part, ast.Name):
            codes |= _codes_of(part.id, seen)
    return codes


def _is_rate_limited(view):
    return any(isinstance(part, ast.Name) and part.id == 'limiter'
               for decorator in DEFINITIONS[view].decorator_list for part in ast.walk(decorator))


def _routes():
    """Each route that refuses in JSON, as 'METHOD /rule', with its codes."""
    routes = {}
    for rule in app.url_map.iter_rules():
        if rule.endpoint == 'static':  # Flask's own
            continue
        assert rule.endpoint in DEFINITIONS, f'{rule.endpoint}: add the module that defines it to SOURCES'
        codes = _codes_of(rule.endpoint, set())
        if codes and _is_rate_limited(rule.endpoint):
            codes.add(RATE_LIMITED)
        for method in rule.methods - {'HEAD', 'OPTIONS'}:
            if codes:
                routes[f'{method} {rule.rule}'] = codes
    return routes


ROUTES = _routes()


def test_every_json_refusal_has_a_code():
    missing = [f'line {keys["error"].lineno}: {ast.unparse(keys["error"])}'
               for node in DEFINITIONS.values() for keys in _refusals_in(node) if 'code' not in keys]
    assert missing == []


def test_the_list_has_every_route_that_refuses_in_json():
    assert set(REFUSALS['routes']) == set(ROUTES)


@pytest.mark.parametrize('route', sorted(ROUTES))
def test_the_list_has_every_code_a_route_refuses_with(route):
    listed = REFUSALS['routes'].get(route, {})
    if 'unshown' in listed:
        assert set(listed) == {'unshown'} and listed['unshown'], 'say why no page shows it'
        return
    codes = set(listed.get('codes', {}))
    assert ROUTES[route] - codes == set(), 'not on the list'
    # The 413 handler's, for which the two pages that send files have words.
    assert codes - ROUTES[route] <= {'file_too_large'}, 'no longer answered'


def test_the_list_has_every_code_any_route_may_answer():
    """What the handlers of the errors no route answers itself refuse with."""
    handlers = [node.name for node in DEFINITIONS.values() if isinstance(node, ast.FunctionDef)
                and any('errorhandler' in ast.unparse(decorator) for decorator in node.decorator_list)]
    # handle_http_error's: by status, or http_error.
    codes = set(HTTP_ERROR_CODES.values()) | {'http_error'}
    for handler in handlers:
        codes |= _codes_of(handler, set())
    assert set(REFUSALS['any_route']['codes']) == codes - {RATE_LIMITED}


def _recorded_refusals():
    """(route, code, status) of each refusal the protocol contract records."""
    adapter = app.url_map.bind('localhost')
    for scenario in CONTRACT['scenarios']:
        for step in scenario['steps']:
            body = step['response'].get('json')
            if isinstance(body, dict) and 'code' in body:
                method = step['request']['method']
                path = ''.join(part if isinstance(part, str) else 'id' for part in step['request']['path'])
                rule, _ = adapter.match(path, method=method, return_rule=True)
                yield f'{method} {rule.rule}', body['code'], step['response']['status']


def test_the_list_has_each_status_app_py_was_recorded_answering():
    wrong = [(route, code, status) for route, code, status in _recorded_refusals()
             if 'codes' in REFUSALS['routes'][route]
             and REFUSALS['routes'][route]['codes'][code]['status'] != status]
    assert wrong == []


# --- buzz ------------------------------------------------------------------------

ERROR = 'What the server says'
WS = 'ee' * buzz._WRAPPED_KEY_LEN
ZONE = {'salt': 'aa' * buzz._SALT_LEN, 'status': 'active', 'link_consumed_at': 'then',
        'submission': {'type': 'text', 'wk': WS}}


class _Answer:
    def __init__(self, status, body):
        self.status_code = status
        self.ok = status < 400
        self._body = body

    def json(self):
        return self._body


def _zone_command(run):
    """A `buzz dropzone` command, refused by the route whose path ends as given."""
    def refused(monkeypatch, route, refusal):
        method, rule = route.split(' ')
        path = rule.replace('<dropzone_id>', 'dz-1')

        def answer(asked_method, _server, _token, asked_path, **_kwargs):
            if (asked_method, asked_path) == (method, path):
                return refusal
            return _Answer(200, {'ws': WS} if asked_path.endswith('/release') else ZONE)
        monkeypatch.setattr(buzz, '_dropzone_request', answer)
        monkeypatch.setattr(buzz, 'read_token_file', lambda **_kwargs: ('token', 'https://buzz.example'))
        run(argparse.Namespace(
            server=None, insecure=False, password='maple-orbit-violin-cactus-ember-lagoon',
            notify=False, expiry=None, memo=None, dropzone_id='dz-1', output=None))
    return refused


def _upload(monkeypatch, _route, refusal):
    monkeypatch.setattr(buzz._requests().Session, 'send', lambda *_args, **_kwargs: refusal)
    buzz.upload('https://buzz.example', 'token', 'a.txt', b'sealed', 'id', 'cc' * 32, 'dd' * 32)


def _call(verb, call):
    def refused(monkeypatch, _route, refusal):
        monkeypatch.setattr(buzz._requests(), verb, lambda *_args, **_kwargs: refusal)
        call('https://buzz.example', 'token')
    return refused


# The routes `buzz` calls with its token, and what calls them. The token
# setup's POST /api/token is in tests/integration/test_cli_setup_token.py.
CLI_CALLS = {
    'GET /api/limits': _call('get', buzz.server_limits),
    'POST /upload/begin': _call('post', buzz.upload_begin),
    'POST /upload': _upload,
    'POST /api/dropzones': _zone_command(buzz.cmd_dropzone_create),
    'GET /api/dropzones': _zone_command(buzz.cmd_dropzone_list),
    'GET /api/dropzones/<dropzone_id>': _zone_command(buzz.cmd_dropzone_collect),
    'POST /dropzones/<dropzone_id>/release': _zone_command(buzz.cmd_dropzone_collect),
    'GET /dropzones/<dropzone_id>/submission': _zone_command(buzz.cmd_dropzone_collect),
    'POST /dropzones/<dropzone_id>/delete': _zone_command(buzz.cmd_dropzone_delete),
}
# A Bearer client has no session, so it never gets these.
SESSION_CODES = {'csrf_failed', 'login_required'}
# What `buzz` says in words of its own, by code; any other is printed as it came.
CLI_WORDS = {
    'protocol_mismatch': 'the share protocol versions differ',
    'not_found': 'dropzone not found',
    'incorrect_password': 'incorrect password (2 attempts remaining)',
    'no_submission': 'no submission has arrived yet',
    'released': 'already released',
    'expired': 'this dropzone has expired',
    'collected': 'already collected',
    'claimed': 'did not accept the collect ticket',
    'locked': 'this dropzone is locked',
    'forbidden': 'dropzone is not released',
}
# The two of those that depend on the route as well.
PRINTED_AS_IT_CAME = {
    ('POST /dropzones/<dropzone_id>/release', 'not_found'),
    ('GET /dropzones/<dropzone_id>/submission', 'not_found'),
}
STATUSES = {'GET /api/limits': 401, 'GET /api/dropzones': 401}  # routes no page shows


@pytest.mark.parametrize('route, code', [
    (route, code) for route in CLI_CALLS for code in sorted(ROUTES[route] - SESSION_CODES)])
def test_the_cli_has_an_answer_for_every_code(monkeypatch, capsys, route, code):
    listed = REFUSALS['routes'][route].get('codes', {}).get(code, {})
    status = listed.get('status') or STATUSES[route]
    refusal = _Answer(status, {'error': ERROR, 'code': code, **listed.get('fields', {})})

    with pytest.raises(SystemExit) as exit_:
        CLI_CALLS[route](monkeypatch, route, refusal)

    assert exit_.value.code == 1
    said = capsys.readouterr().err
    as_it_came = f'Server returned {status}: {ERROR} ({code})'
    if code == 'invalid_token':
        assert 'authentication failed' in said or as_it_came in said
    elif code == 'rate_limited' and route.endswith('/release'):
        assert 'too many tries in a short time' in said
    elif code in CLI_WORDS and (route, code) not in PRINTED_AS_IT_CAME:
        assert CLI_WORDS[code] in said
    else:
        assert as_it_came in said
