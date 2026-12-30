"""
The CLI gives every request a timeout. `requests` does the waiting, so these
tests check the number it is handed and what the CLI does when it strikes.
"""
import argparse
import getpass

import pytest

from conftest import import_buzz

requests = pytest.importorskip('requests')
urllib3 = pytest.importorskip('urllib3')

buzz = import_buzz()

SERVER = 'https://buzz.example'


def _limits():
    buzz.server_limits(SERVER, 'token')


def _begin():
    buzz.upload_begin(SERVER, 'token')


def _upload():
    buzz.upload(SERVER, 'token', 'a.txt', b'blob', file_id='file-1',
                key_verifier='c' * 64, receipt_hash='d' * 64)


def _dropzone_call():
    buzz._dropzone_request('GET', SERVER, 'token', '/api/dropzones')


def _report():
    buzz._report_dropzone_decrypted(SERVER, 'token', 'dz-1', b'r' * 32)


def _setup():
    buzz.setup_token(server_override=SERVER)


@pytest.fixture(autouse=True)
def answered_prompts(monkeypatch, tmp_path):
    monkeypatch.setattr(buzz, 'TOKEN_FILE', str(tmp_path / '.buzz_token'))
    monkeypatch.setattr('builtins.input', lambda prompt='': 'testuser')
    monkeypatch.setattr(getpass, 'getpass', lambda prompt='': 'password')


@pytest.fixture
def send(monkeypatch):
    """Stand in for the network: returns the timeouts handed over, and raises
    or answers with what ``outcomes`` lists, the last one for good."""
    def _send(*outcomes):
        timeouts = []

        def fake(_session, prepared, **kwargs):
            timeouts.append(kwargs['timeout'])
            outcome = outcomes[min(len(timeouts), len(outcomes)) - 1]
            if isinstance(outcome, Exception):
                raise outcome
            if isinstance(outcome, type) and issubclass(outcome, Exception):
                raise outcome('too slow')
            return outcome

        monkeypatch.setattr(requests.Session, 'send', fake)
        return timeouts
    return _send


def _page(url):
    """A page with a CSRF token, as /login and the page after it have."""
    page = requests.Response()
    page.status_code = 200
    page.url = url
    page._content = b'<meta name="csrf-token" content="csrf">'
    return page


LOGIN_PAGE, HOME_PAGE = _page(f'{SERVER}/login'), _page(f'{SERVER}/drops/new')


@pytest.mark.parametrize('call, timeout, message', [
    (_limits, buzz.CALL_TIMEOUT, "could not fetch the server's limits"),
    (_begin, buzz.CALL_TIMEOUT, 'upload begin failed'),
    (_upload, buzz.TRANSFER_TIMEOUT, 'upload timed out'),
    (_dropzone_call, buzz.TRANSFER_TIMEOUT, 'GET /api/dropzones failed'),
    (_setup, buzz.SETUP_TIMEOUT, 'login request failed'),
])
def test_a_server_that_does_not_answer_ends_the_command_with_an_error(
        send, capsys, call, timeout, message):
    timeouts = send(requests.ReadTimeout)

    with pytest.raises(SystemExit) as exit_info:
        call()

    assert timeouts == [timeout]
    assert exit_info.value.code == 1
    assert message in capsys.readouterr().err


@pytest.mark.parametrize('answers, message', [
    ([LOGIN_PAGE, requests.ReadTimeout], 'login request failed'),
    ([LOGIN_PAGE, HOME_PAGE, requests.ReadTimeout], 'token request failed'),
])
def test_setup_that_times_out_halfway_saves_no_token(send, capsys, answers, message):
    timeouts = send(*answers)

    with pytest.raises(SystemExit):
        _setup()

    assert timeouts == [buzz.SETUP_TIMEOUT] * len(answers)
    assert message in capsys.readouterr().err
    assert not buzz.os.path.exists(buzz.TOKEN_FILE)


@pytest.mark.parametrize('call', [_limits, _begin, _upload, _dropzone_call, _setup])
def test_a_server_that_cannot_be_reached_in_time_is_named(send, capsys, call):
    send(requests.ConnectTimeout)

    with pytest.raises(SystemExit):
        call()

    assert f'could not connect to {SERVER}' in capsys.readouterr().err


@pytest.mark.parametrize('call', [_limits, _begin, _upload, _dropzone_call, _setup])
@pytest.mark.parametrize('failure, cause', [
    (requests.exceptions.SSLError, 'TLS failed: too slow'),
    (requests.exceptions.ProxyError, 'the proxy failed'),
])
def test_a_connection_that_fails_on_tls_or_a_proxy_says_so(send, capsys, call, failure, cause):
    """requests raises both as a ConnectionError, and neither is a wrong address."""
    send(failure)

    with pytest.raises(SystemExit):
        call()

    assert f'could not connect to {SERVER}: {cause}' in capsys.readouterr().err


def test_a_tls_failure_gives_the_reason_without_the_connection_pool(send, capsys):
    pool_error = urllib3.exceptions.MaxRetryError(
        None, '/upload/begin', reason='certificate has expired')
    send(requests.exceptions.SSLError(pool_error))

    with pytest.raises(SystemExit):
        _begin()

    assert capsys.readouterr().err == (
        f'Error: could not connect to {SERVER}: TLS failed: certificate has expired\n')


def test_a_report_that_times_out_is_dropped(send, capsys):
    """The submission is already decrypted: nothing is lost with the report."""
    timeouts = send(requests.ReadTimeout)

    _report()

    assert timeouts == [buzz.CALL_TIMEOUT]
    assert capsys.readouterr().err == ''
