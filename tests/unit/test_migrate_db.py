"""The one-off TinyDB import (migrate_db.py): what it takes and what it refuses."""
import json

import pytest

from db import create_backend
from migrate_db import migrate


@pytest.fixture
def run(tmp_path):
    """Import a TinyDB payload; returns (exit code, target path)."""
    def _run(payload, target_bytes=None):
        source, target = tmp_path / 'db.json', tmp_path / 'buzzdrop.db'
        source.write_text(json.dumps(payload), encoding='utf-8')
        if target_bytes is not None:
            target.write_bytes(target_bytes)
        return migrate(str(source), str(target)), target
    return _run


def _files(target):
    backend = create_backend(f'sqlite:///{target}')
    try:
        return backend.files.all()
    finally:
        backend.close()


@pytest.mark.parametrize('count', [0, 1, 2])
def test_every_document_keeps_its_id(run, count):
    code, target = run({'files': {str(n): {'id': f'file-{n}'} for n in range(1, count + 1)}})
    assert code == 0
    assert [(f['doc_id'], f['id']) for f in _files(target)] == [
        (n, f'file-{n}') for n in range(1, count + 1)]


@pytest.mark.parametrize('doc_id', ['', '-1', '1.5', 'one'])
def test_a_document_id_that_is_not_a_number_is_refused_before_the_target_exists(run, doc_id):
    code, target = run({'files': {doc_id: {'id': 'file-1'}}})
    assert code == 1
    assert not target.exists()


# SQLite's largest INTEGER, and the first number past it. The superscript is a
# digit to str.isdigit() and not to int().
MAX_SQLITE_INTEGER = 2**63 - 1


def test_the_largest_document_id_is_kept(run):
    code, target = run({'files': {str(MAX_SQLITE_INTEGER): {'id': 'file-1'}}})
    assert code == 0
    assert [f['doc_id'] for f in _files(target)] == [MAX_SQLITE_INTEGER]


@pytest.mark.parametrize('doc_id', [str(MAX_SQLITE_INTEGER + 1), '²'])
def test_a_document_id_the_database_cannot_hold_leaves_no_target_behind(run, doc_id):
    code, target = run({'files': {'1': {'id': 'file-1'}, doc_id: {'id': 'file-2'}}})
    assert code == 1
    assert not target.exists()


@pytest.mark.parametrize('target_bytes, code', [(b'', 0), (b'x', 1)])
def test_only_an_empty_target_is_written_to(run, target_bytes, code):
    result, target = run({'files': {}}, target_bytes)
    assert result == code
    if code:
        assert target.read_bytes() == target_bytes
