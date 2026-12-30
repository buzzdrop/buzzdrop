"""Every refusal has a `code`, and every client has an answer for it (#579).

tests/parity/refusals.json lists, for each JSON route, the codes it refuses
with, their statuses and the words the page that calls it answers with. Here
that list is held to the server's source, read by tests/refusal_scan.py: a
route, a `code` or a status changed in the server fails until the list has it.
tests/js/dom/refusals.test.js then holds each page to the list, and
test_cli_refusals.py `buzz`.
"""
import ast
import json
from pathlib import Path

import pytest

from app import app
from refusal_scan import FIRST_ERROR_STATUS, Refusal, RefusalScan

ROOT = Path(__file__).parents[2]
RATE_LIMITED = Refusal('rate_limited', 429)  # handle_rate_limit, for a route with a limit
TOO_LARGE = Refusal('file_too_large', 413)  # handle_large_file, for the pages that send files

REFUSALS = json.loads((ROOT / 'tests' / 'parity' / 'refusals.json').read_text(encoding='utf-8'))
CONTRACT = json.loads(
    (ROOT / 'tests' / 'js' / 'fixtures' / 'protocol-contract.json').read_text(encoding='utf-8'))
# Every module of the server.
SCAN = RefusalScan({
    str(path.relative_to(ROOT)): path.read_text(encoding='utf-8')
    for path in sorted([*ROOT.glob('*.py'), *(ROOT / 'auth').rglob('*.py'), *(ROOT / 'db').rglob('*.py')])})


def _decorators(name):
    return SCAN.definitions[name].decorator_list


ENDPOINTS = {rule.endpoint for rule in app.url_map.iter_rules()} - {'static'}  # Flask's own
HANDLERS = {name for name, node in SCAN.definitions.items() if isinstance(node, ast.FunctionDef)
            and any('errorhandler' in ast.unparse(decorator) for decorator in _decorators(name))}


def _is_rate_limited(view):
    return any(isinstance(part, ast.Name) and part.id == 'limiter'
               for decorator in _decorators(view) for part in ast.walk(decorator))


def _routes():
    """Each route that refuses in JSON, as 'METHOD /rule', with its refusals."""
    routes = {}
    for rule in app.url_map.iter_rules():
        if rule.endpoint not in ENDPOINTS:
            continue
        refusals = SCAN.refusals_of(rule.endpoint)
        if refusals and _is_rate_limited(rule.endpoint):
            refusals.add(RATE_LIMITED)
        for method in rule.methods - {'HEAD', 'OPTIONS'}:
            if refusals:
                routes[f'{method} {rule.rule}'] = refusals
    return routes


ROUTES = _routes()


def test_every_refusal_is_one_a_route_or_a_handler_answers():
    """A refusal the scan can't connect to a route would be on no list."""
    assert SCAN.written_outside(ENDPOINTS | HANDLERS) == []


def test_the_list_has_every_route_that_refuses_in_json():
    assert set(REFUSALS['routes']) == set(ROUTES)


@pytest.mark.parametrize('route', sorted(ROUTES))
def test_the_list_has_every_refusal_of_a_route(route):
    listed = {Refusal(code, entry['status']) for code, entry in REFUSALS['routes'][route]['codes'].items()}

    assert ROUTES[route] - listed == set(), 'not on the list'
    assert listed - ROUTES[route] <= {TOO_LARGE}, 'no longer answered'


@pytest.mark.parametrize('route', [route for route, listed in REFUSALS['routes'].items() if 'unshown' in listed])
def test_a_route_no_page_shows_says_why(route):
    listed = REFUSALS['routes'][route]

    assert listed['unshown']
    assert all(set(entry) == {'status'} for entry in listed['codes'].values())


def test_the_list_has_every_code_any_route_may_answer():
    """What the handlers of the errors no route answers itself refuse with."""
    refusals = set().union(*(SCAN.refusals_of(handler) for handler in HANDLERS))

    assert {RATE_LIMITED, TOO_LARGE} <= refusals
    assert set(REFUSALS['any_route']['codes']) == {refusal.code for refusal in refusals - {RATE_LIMITED}}


def test_the_list_has_each_refusal_the_server_was_recorded_answering():
    """The scan's reading, held to what the protocol contract recorded."""
    adapter = app.url_map.bind('localhost')
    wrong = []
    for scenario in CONTRACT['scenarios']:
        for step in scenario['steps']:
            body, status = step['response'].get('json'), step['response']['status']
            if status < FIRST_ERROR_STATUS or not isinstance(body, dict):
                continue
            method = step['request']['method']
            path = ''.join(part if isinstance(part, str) else 'id' for part in step['request']['path'])
            rule, _ = adapter.match(path, method=method, return_rule=True)
            route = f'{method} {rule.rule}'
            if REFUSALS['routes'][route]['codes'].get(body.get('code'), {}).get('status') != status:
                wrong.append((route, body, status))
    assert wrong == []
