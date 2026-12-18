"""The image's gunicorn settings (ADR-0003)."""
import os
import runpy

import pytest

CONF = os.path.join(os.path.dirname(__file__), '..', '..', 'gunicorn.conf.py')


def test_there_is_1_worker(monkeypatch):
    """Rate limits are counted per process: a second worker would double them."""
    monkeypatch.setenv('WEB_CONCURRENCY', '4')
    assert runpy.run_path(CONF)['workers'] == 1


def test_the_worker_serves_more_than_one_request_at_once():
    settings = runpy.run_path(CONF)
    assert settings['worker_class'] == 'gthread'
    assert settings['threads'] > 1


@pytest.mark.parametrize('port, bind', [(None, '0.0.0.0:5000'), ('8080', '0.0.0.0:8080')])
def test_it_listens_on_the_hosts_port(monkeypatch, port, bind):
    monkeypatch.delenv('PORT', raising=False)
    if port is not None:
        monkeypatch.setenv('PORT', port)
    assert runpy.run_path(CONF)['bind'] == bind
