"""The scan of the server's refusals sees each shape one is written in, or
says that it can't (#579): a refusal it missed would be on no list."""
import pytest

from refusal_scan import Refusal, RefusalScan, Unreadable

# What the snippets below use, as app.py has it.
SHARED = '''
from werkzeug.exceptions import Conflict

_GONE = {'error': 'Gone', 'code': 'gone'}
_UNCODED = {'error': 'Gone'}
CODES = {1: 'one', 2: 'two'}

class Refused(Exception):
    def __init__(self, error, code):
        self.code = code

class Answer(NamedTuple):
    error: str
    code: str
    status: int

ANSWERS = {'gone': Answer('Gone', 'gone', 410)}

def _refuse(error, code, status=400):
    return {'error': error, 'code': code}, status

def _check():
    raise Refused('No', 'refused')

class Helper:
    def refuse(self):
        return {'error': 'No', 'code': 'from_a_method'}, 409

helper = Helper()
'''


def scan(body):
    lines = ''.join(f'    {line}\n' for line in body.splitlines())
    return RefusalScan({'app.py': f'{SHARED}\ndef view(flag, **fields):\n{lines}'})


@pytest.mark.parametrize('body, refusals', [
    ("return {'error': 'No', 'code': 'new'}, 403", {('new', 403)}),
    ("return {'error': 'No', 'code': 'a' if flag else 'b'}, 403", {('a', 403), ('b', 403)}),
    ("return {**_GONE, 'code': 'new'}, 403", {('new', 403)}),
    ('return _GONE, 410', {('gone', 410)}),
    ("return _refuse('No', 'new')", {('new', 400)}),
    ("return _refuse('No', 'new', 409)", {('new', 409)}),
    ("return _refuse('No', status=409, code='new')", {('new', 409)}),
    ("code = 'a' if flag else 'b'\nreturn _refuse('No', code)", {('a', 400), ('b', 400)}),
    ("code: str = 'new'\nreturn _refuse('No', code)", {('new', 400)}),
    ("error, code = 'No', 'new'\nreturn _refuse(error, code)", {('new', 400)}),
    ("return _refuse('No', CODES.get(flag, 'other'))", {('one', 400), ('two', 400), ('other', 400)}),
    ("return _refuse('No', CODES[flag])", {('one', 400), ('two', 400)}),
    ("answer = ANSWERS['gone']\nreturn _refuse(answer.error, answer.code, answer.status)", {('gone', 410)}),
    ("try:\n    _check()\nexcept Refused as exc:\n    return {'error': 'No', 'code': exc.code}, 422",
     {('refused', 422)}),
    ('return helper.refuse()', {('from_a_method', 409)}),
    ("return {'tokens': []}, 200", set()),
    ("return render_template('error.html'), 404", set()),
])
def test_reads_a_refusal(body, refusals):
    assert scan(body).refusals_of('view') == {Refusal(*refusal) for refusal in refusals}


@pytest.mark.parametrize('body', [
    "return {'error': 'No'}, 400",
    'return _UNCODED, 400',
    "return {'message': 'No'}, 400",
    "return {'message': 'No'}, fields['status']",
    "return 'No', 400",
    "return jsonify(message='No'), 400",
    "return jsonify(error='No', code='new'), 400",
    "body = {}\nbody['error'] = 'No'\nreturn body",
    "return {'error': 'No', 'code': str(flag)}, 400",
    "for code in flag:\n    return _refuse('No', code)",
    "return _refuse(*flag)",
    "return _refuse('No', code)",
    'abort(409)',
    'raise Conflict()',
])
def test_says_what_it_cannot_read(body):
    with pytest.raises(Unreadable):
        scan(body).refusals_of('view')


def test_names_a_refusal_no_route_reaches():
    hook = RefusalScan({'app.py': "def hook():\n    return {'error': 'No', 'code': 'new'}, 400\n"
                                  'def view():\n    return {}\n'})

    assert hook.written_outside({'view'}) == ["app.py:2: {'error': 'No', 'code': 'new'}"]
    assert hook.written_outside({'view', 'hook'}) == []
