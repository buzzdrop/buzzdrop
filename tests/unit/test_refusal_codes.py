"""Every refusal has a `code`, and every client has an answer for it (#579).

tests/parity/refusals.json lists, for each JSON route, the codes it refuses
with and the words the page that calls it answers with. Here that list is held
to the code: a route or a `code` added to the server fails until the list has
it. tests/js/dom/refusals.test.js then holds each page to the list, so a code
with no words fails there, unless the list says why the page explains it
generically.
"""
import ast
import json
from pathlib import Path

import pytest

from app import HTTP_ERROR_CODES, app
from conftest import import_buzz

buzz = import_buzz()

ROOT = Path(__file__).parents[2]
# What refuses: the routes with what they call, and their guards.
SOURCES = ('app.py', 'auth/decorators.py')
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
    return found


DEFINITIONS = _definitions()


def _keys(node):
    """A dict literal's values, by their constant keys."""
    return {key.value: value for key, value in zip(node.keys, node.values)
            if isinstance(key, ast.Constant)}


def _refusals_in(node):
    """The JSON refusals written in ``node``: the dict literals with an `error`."""
    return [keys for part in ast.walk(node) if isinstance(part, ast.Dict)
            for keys in [_keys(part)] if 'error' in keys]


def _codes_written_in(node):
    """The codes ``node`` spells out. One passed on, as `code` or `exc.code`,
    is found where it is spelled out: in a call of CODE_ARGUMENT."""
    values = [keys['code'] for keys in _refusals_in(node) if 'code' in keys]
    for part in ast.walk(node):
        if isinstance(part, ast.Call) and isinstance(part.func, ast.Name) and part.func.id in CODE_ARGUMENT:
            values.append(part.args[CODE_ARGUMENT[part.func.id]])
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
        if rule.endpoint not in DEFINITIONS:  # Flask's own static route
            continue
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
    # A page may have words of its own for what an error handler answers.
    assert codes - ROUTES[route] <= set(REFUSALS['any_route']['codes']), 'no longer answered'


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
    wrong = [recorded for recorded in _recorded_refusals()
             for route, code, status in [recorded]
             if 'codes' in REFUSALS['routes'][route]
             and REFUSALS['routes'][route]['codes'][code]['status'] != status]
    assert wrong == []


class _Refusal:
    def __init__(self, status, code):
        self.status_code = status
        self._body = {'error': 'Why not', 'code': code}

    def json(self):
        return self._body


@pytest.mark.parametrize('code', sorted(set().union(*ROUTES.values())))
def test_the_cli_shows_every_code(code):
    assert buzz._refusal_text(_Refusal(400, code)) == f'Server returned 400: Why not ({code})'
