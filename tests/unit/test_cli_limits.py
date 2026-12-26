"""`buzz` learns the server's type and size limits before it encrypts or uploads (#569)."""
import pytest

from conftest import import_buzz

buzz = import_buzz()

# A small whole-request cap for the fake server: large enough that a short
# file fits, small enough that boundary fixtures stay in memory.
REQUEST_BYTES = 4096


class _Spent(Exception):
    """The CLI asked the server for a key share."""


def _run_main(monkeypatch, capsys, path, limits, extra_args=(), ends=SystemExit):
    """Run `buzz` until it ends in `ends`; return what it printed to stderr."""
    def begin(*_args, **_kwargs):
        raise _Spent

    monkeypatch.setattr('sys.argv', ['buzz', str(path), '-p', 'kX9!mQ2%41zR7&wT', *extra_args])
    monkeypatch.setattr(buzz, 'read_token_file', lambda **_k: ('token', 'https://buzz.example'))
    monkeypatch.setattr(buzz, 'server_limits', lambda *_a, **_k: limits)
    monkeypatch.setattr(buzz, 'upload_begin', begin)
    with pytest.raises(ends):
        buzz.main()
    return capsys.readouterr().err


def _limits(max_request_bytes=REQUEST_BYTES, extensions=('txt', 'pdf')):
    return {
        'allowed_extensions': list(extensions),
        'max_request_bytes': max_request_bytes,
    }


def test_a_type_the_server_refuses_stops_before_a_key_share(monkeypatch, capsys, tmp_path):
    source = tmp_path / 'report.exe'
    source.write_bytes(b'exe')

    err = _run_main(monkeypatch, capsys, source, _limits())

    assert 'does not accept .exe files' in err


def test_a_server_allowing_no_extensions_says_none(monkeypatch, capsys, tmp_path):
    source = tmp_path / 'report.txt'
    source.write_bytes(b'txt')

    err = _run_main(monkeypatch, capsys, source, _limits(extensions=()))

    assert 'Allowed extensions: none' in err


def test_a_zip_the_server_refuses_stops_before_zipping(monkeypatch, capsys, tmp_path):
    source = tmp_path / 'report.exe'
    source.write_bytes(b'exe')

    def zipping(_path):
        raise AssertionError('the file was zipped before the type check')

    monkeypatch.setattr(buzz, '_zip_path', zipping)
    err = _run_main(monkeypatch, capsys, source, _limits(), extra_args=('-z',))

    assert 'does not accept .zip files' in err


def test_an_uppercase_extension_counts_as_its_lowercase_form(monkeypatch, capsys, tmp_path):
    source = tmp_path / 'report.TXT'
    source.write_bytes(b'x')

    _run_main(monkeypatch, capsys, source, _limits(), ends=_Spent)


def test_the_largest_file_that_fits_goes_on_to_the_key_share(monkeypatch, capsys, tmp_path):
    source = tmp_path / 'report.txt'
    longest = buzz.max_drop_file_bytes(REQUEST_BYTES, source.name)
    source.write_bytes(b'x' * longest)

    _run_main(monkeypatch, capsys, source, _limits(), ends=_Spent)


def test_a_file_one_byte_too_large_stops_before_a_key_share(monkeypatch, capsys, tmp_path):
    source = tmp_path / 'report.txt'
    longest = buzz.max_drop_file_bytes(REQUEST_BYTES, source.name)
    source.write_bytes(b'x' * (longest + 1))

    err = _run_main(monkeypatch, capsys, source, _limits())

    assert 'too large for this server' in err


def test_the_largest_zip_that_fits_goes_on_to_the_key_share(monkeypatch, capsys, tmp_path):
    source = tmp_path / 'report.txt'
    source.write_bytes(b'x')
    limits = _limits(extensions=('zip',))
    longest = buzz.max_drop_file_bytes(
        limits['max_request_bytes'], buzz._zip_name(str(source)))
    monkeypatch.setattr(buzz, '_zip_path', lambda _path: b'x' * longest)

    _run_main(monkeypatch, capsys, source, limits, extra_args=('-z',), ends=_Spent)


def test_a_too_large_file_is_refused_before_it_is_read(monkeypatch, capsys, tmp_path):
    source = tmp_path / 'report.txt'
    source.write_bytes(b'x')
    longest = buzz.max_drop_file_bytes(REQUEST_BYTES, source.name)
    real_getsize = buzz.os.path.getsize
    monkeypatch.setattr(
        buzz.os.path, 'getsize',
        lambda path: longest + 1 if path == str(source) else real_getsize(path))

    def reading(*_args, **_kwargs):
        raise AssertionError('the file was read before the size check')

    monkeypatch.setattr('builtins.open', reading)
    err = _run_main(monkeypatch, capsys, source, _limits())

    assert 'too large for this server' in err


def test_a_zip_one_byte_too_large_stops_before_a_key_share(monkeypatch, capsys, tmp_path):
    source = tmp_path / 'report.txt'
    source.write_bytes(b'x')
    limits = _limits(extensions=('zip',))
    longest = buzz.max_drop_file_bytes(
        limits['max_request_bytes'], buzz._zip_name(str(source)))
    monkeypatch.setattr(buzz, '_zip_path', lambda _path: b'x' * (longest + 1))

    err = _run_main(monkeypatch, capsys, source, limits, extra_args=('-z',))

    assert 'too large for this server' in err


def _request_bytes_holding_empty_file(name):
    """The whole-request cap at which max_drop_file_bytes is exactly zero."""
    room = REQUEST_BYTES
    return room - buzz.max_drop_file_bytes(room, name)


def test_an_empty_file_at_the_exact_smallest_request_limit_goes_on(monkeypatch, capsys, tmp_path):
    source = tmp_path / 'report.txt'
    source.write_bytes(b'')
    max_request = _request_bytes_holding_empty_file(source.name)

    _run_main(monkeypatch, capsys, source, _limits(max_request), ends=_Spent)


def test_an_empty_file_one_byte_below_the_smallest_request_limit_is_refused(
        monkeypatch, capsys, tmp_path):
    source = tmp_path / 'report.txt'
    source.write_bytes(b'')
    max_request = _request_bytes_holding_empty_file(source.name) - 1

    err = _run_main(monkeypatch, capsys, source, _limits(max_request))

    assert 'even an empty file' in err


def test_an_older_server_without_limits_still_reaches_upload_begin(monkeypatch, capsys, tmp_path):
    source = tmp_path / 'report.exe'
    source.write_bytes(b'exe')

    _run_main(monkeypatch, capsys, source, None, ends=_Spent)


def test_the_name_and_multipart_filename_count_as_utf8():
    room = REQUEST_BYTES
    assert buzz.max_drop_file_bytes(room, 'report.txt') - buzz.max_drop_file_bytes(room, 'ręport.txt') == 1
    assert buzz.max_drop_file_bytes(room, 'report.txt') - buzz.max_drop_file_bytes(room, 'report.żxt') == 2


class _LimitsAnswer:
    def __init__(self, body, status_code=200):
        self._body = body
        self.status_code = status_code
        self.ok = status_code < 400

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


def _limits_against(monkeypatch, answer):
    """Run server_limits against a server answering this way; return the request it saw."""
    import requests
    seen = {}

    def get(url, headers, timeout):
        seen.update(url=url, headers=headers, timeout=timeout)
        return answer

    monkeypatch.setattr(requests, 'get', get)
    return buzz.server_limits('https://buzz.example', 'token'), seen


def test_server_limits_asks_api_limits_with_the_bearer_token(monkeypatch):
    body = {'allowed_extensions': ['txt'], 'max_request_bytes': REQUEST_BYTES}

    answer, seen = _limits_against(monkeypatch, _LimitsAnswer(body))

    assert answer == body
    assert seen['url'] == 'https://buzz.example/api/limits'
    assert seen['headers']['Authorization'] == 'Bearer token'
    assert seen['timeout'] == buzz.CALL_TIMEOUT


def test_server_limits_tolerates_an_older_servers_404(monkeypatch):
    answer, _seen = _limits_against(monkeypatch, _LimitsAnswer({}, status_code=404))

    assert answer is None


@pytest.mark.parametrize('body', [
    {},
    {'allowed_extensions': 'txt', 'max_request_bytes': REQUEST_BYTES},
    {'allowed_extensions': ['txt'], 'max_request_bytes': 0},
    {'allowed_extensions': ['txt'], 'max_request_bytes': -1},
    {'allowed_extensions': ['txt'], 'max_request_bytes': True},
])
def test_server_limits_refuses_a_malformed_answer(monkeypatch, capsys, body):
    with pytest.raises(SystemExit):
        _limits_against(monkeypatch, _LimitsAnswer(body))

    assert 'malformed /api/limits response' in capsys.readouterr().err


def test_server_limits_accepts_a_one_byte_request_limit(monkeypatch):
    body = {'allowed_extensions': ['txt'], 'max_request_bytes': 1}

    answer, _seen = _limits_against(monkeypatch, _LimitsAnswer(body))

    assert answer == body


def test_the_cli_and_the_browser_keep_the_same_form_room():
    """DROP_FORM_BYTES is deliberately conservative in both clients."""
    import os
    import re
    js_path = os.path.join(
        os.path.dirname(__file__), '..', '..', 'static', 'js', 'features',
        'share-protocol', 'share-protocol.js')
    with open(js_path, encoding='utf-8') as source:
        in_js = re.search(r'export const DROP_FORM_BYTES = (\d+);', source.read())
    assert in_js, 'share-protocol.js no longer exports DROP_FORM_BYTES as a number'
    assert buzz.DROP_FORM_BYTES == int(in_js.group(1))
