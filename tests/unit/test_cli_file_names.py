"""`buzz` refuses a name that isn't valid UTF-8 before the server spends a key share (#552).

Linux allows any bytes but '/' and NUL in a name; Python decodes the rest
with surrogate escapes, which can't be encoded into the drop. macOS refuses
such names, so these tests build them with os.fsdecode and never create them.
"""
import os

import pytest

from conftest import import_buzz

buzz = import_buzz()

NOT_UTF8 = os.fsdecode(b'caf\xe9')  # 'café' in Latin-1


class _Spent(Exception):
    """The CLI asked the server for a key share."""


def _run_main(monkeypatch, capsys, path, ends=SystemExit):
    """Run `buzz <path> -p pw` until it ends in `ends`; return what it printed to stderr."""
    def begin(*_args, **_kwargs):
        raise _Spent

    monkeypatch.setattr('sys.argv', ['buzz', path, '-p', 'pw'])
    monkeypatch.setattr(buzz, 'read_token_file', lambda **_k: ('token', 'https://buzz.example'))
    monkeypatch.setattr(buzz, 'upload_begin', begin)
    with pytest.raises(ends):
        buzz.main()
    return capsys.readouterr().err


@pytest.mark.parametrize('name, shown', [
    (NOT_UTF8 + '.pdf', 'caf\ufffd.pdf'),        # in the name
    ('report.' + NOT_UTF8, 'report.caf\ufffd'),  # in the extension
])
def test_a_file_whose_name_is_not_utf8_is_refused_before_a_key_share_is_taken(
        monkeypatch, capsys, tmp_path, name, shown):
    err = _run_main(monkeypatch, capsys, os.path.join(tmp_path, name))

    assert 'not valid UTF-8' in err
    assert shown in err  # printing the name doesn't crash on it either


def test_a_folder_whose_name_is_not_utf8_is_refused(monkeypatch, capsys, tmp_path):
    err = _run_main(monkeypatch, capsys, os.path.join(tmp_path, NOT_UTF8) + '/')

    assert 'not valid UTF-8' in err


def test_a_file_inside_a_folder_whose_name_is_not_utf8_is_refused(monkeypatch, capsys, tmp_path):
    folder = tmp_path / 'photos'
    folder.mkdir()
    (folder / 'a.jpg').write_bytes(b'jpg')
    real_walk = os.walk

    def walk(path):
        for root, dirs, files in real_walk(path):
            yield root, dirs, [*files, NOT_UTF8 + '.jpg']

    monkeypatch.setattr(buzz.os, 'walk', walk)

    err = _run_main(monkeypatch, capsys, str(folder))

    assert 'not valid UTF-8' in err
    assert 'caf\ufffd.jpg' in err


@pytest.mark.parametrize('name', ['a.txt', 'zażółć.txt', '😀.txt', 'cafe\u0301.txt'])
def test_a_utf8_name_goes_on_to_the_key_share(monkeypatch, capsys, tmp_path, name):
    source = tmp_path / name
    source.write_bytes(b'hello')

    _run_main(monkeypatch, capsys, str(source), ends=_Spent)


def test_a_folder_of_utf8_names_goes_on_to_the_key_share(monkeypatch, capsys, tmp_path):
    folder = tmp_path / 'zdjęcia'
    folder.mkdir()
    (folder / '😀.jpg').write_bytes(b'jpg')

    _run_main(monkeypatch, capsys, str(folder), ends=_Spent)


def test_a_file_in_a_subfolder_whose_name_is_not_utf8_is_refused(monkeypatch, capsys, tmp_path):
    folder = tmp_path / 'photos'
    folder.mkdir()
    (folder / 'a.jpg').write_bytes(b'jpg')
    real_walk = os.walk

    def walk(path):
        yield from real_walk(path)
        yield os.path.join(path, NOT_UTF8), [], ['ok.jpg']

    monkeypatch.setattr(buzz.os, 'walk', walk)

    err = _run_main(monkeypatch, capsys, str(folder))

    assert 'caf\ufffd/ok.jpg' in err


def test_an_empty_folder_goes_on_to_the_key_share(monkeypatch, capsys, tmp_path):
    folder = tmp_path / 'empty'
    folder.mkdir()

    _run_main(monkeypatch, capsys, str(folder), ends=_Spent)
