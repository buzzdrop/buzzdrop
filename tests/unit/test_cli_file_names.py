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
HALF_A_LETTER = os.fsdecode('ż'.encode('utf-8')[:1])  # the first of its two bytes


class _Spent(Exception):
    """The CLI asked the server for a key share."""


def _run_main(monkeypatch, capsys, path, ends=SystemExit):
    """Run `buzz <path> -p <a strong password>` until it ends in `ends`; return what it printed to stderr."""
    def begin(*_args, **_kwargs):
        raise _Spent

    monkeypatch.setattr('sys.argv', ['buzz', path, '-p', 'kX9!mQ2%41zR7&wT'])
    monkeypatch.setattr(buzz, 'read_token_file', lambda **_k: ('token', 'https://buzz.example'))
    monkeypatch.setattr(buzz, 'server_limits', lambda *_a, **_k: None)
    monkeypatch.setattr(buzz, 'upload_begin', begin)
    with pytest.raises(ends):
        buzz.main()
    return capsys.readouterr().err


def _pretend_it_exists(monkeypatch, path, is_dir=False):
    """Make `path`, which can't be created here, exist for the CLI."""
    real_exists, real_isdir = os.path.exists, os.path.isdir
    monkeypatch.setattr(buzz.os.path, 'exists', lambda p: p == path or real_exists(p))
    monkeypatch.setattr(buzz.os.path, 'isdir', lambda p: (p == path and is_dir) or real_isdir(p))


def _photos_also_holding(monkeypatch, tmp_path, subfolder, name):
    """A real folder photos/ with a.jpg; its walk also finds `name` in `subfolder` ('' for itself)."""
    folder = tmp_path / 'photos'
    folder.mkdir()
    (folder / 'a.jpg').write_bytes(b'jpg')
    real_walk = os.walk

    def walk(path):
        yield from real_walk(path)
        yield os.path.join(path, subfolder), [], [name]

    monkeypatch.setattr(buzz.os, 'walk', walk)
    return folder


@pytest.mark.parametrize('name, shown', [
    (NOT_UTF8 + '.pdf', 'caf\ufffd.pdf'),                 # in the name
    ('report.' + NOT_UTF8, 'report.caf\ufffd'),           # in the extension
    ('za' + HALF_A_LETTER + '.pdf', 'za\ufffd.pdf'),      # a letter cut in the middle
])
def test_a_file_whose_name_is_not_utf8_is_refused_before_a_key_share_is_taken(
        monkeypatch, capsys, tmp_path, name, shown):
    path = os.path.join(tmp_path, name)
    _pretend_it_exists(monkeypatch, path)

    err = _run_main(monkeypatch, capsys, path)

    assert 'not valid UTF-8' in err
    assert shown in err  # printing the name doesn't crash on it either


def test_a_missing_file_whose_name_is_not_utf8_is_not_found(monkeypatch, capsys, tmp_path):
    err = _run_main(monkeypatch, capsys, os.path.join(tmp_path, NOT_UTF8 + '.pdf'))

    assert 'not found' in err
    assert 'caf\ufffd.pdf' in err


def test_a_folder_whose_name_is_not_utf8_is_refused(monkeypatch, capsys, tmp_path):
    path = os.path.join(tmp_path, NOT_UTF8) + '/'
    _pretend_it_exists(monkeypatch, path, is_dir=True)

    err = _run_main(monkeypatch, capsys, path)

    assert 'the name caf\ufffd is not valid UTF-8' in err  # the folder to rename, not its .zip


@pytest.mark.parametrize('path, sent_as', [
    ('.', 'photos.zip'),
    ('./', 'photos.zip'),
    ('..', 'album.zip'),
    ('../photos/', 'photos.zip'),
])
def test_a_zipped_folder_is_sent_under_its_own_name(monkeypatch, tmp_path, path, sent_as):
    folder = tmp_path / 'album' / 'photos'
    folder.mkdir(parents=True)
    monkeypatch.chdir(folder)

    assert buzz._zip_name(path) == sent_as


def test_the_current_folder_whose_name_is_not_utf8_is_refused(monkeypatch, capsys, tmp_path):
    folder = tmp_path / 'photos'
    folder.mkdir()
    (folder / 'a.jpg').write_bytes(b'jpg')
    monkeypatch.chdir(folder)
    # `buzz .` names the archive's entries after the folder's real name.
    real_abspath = os.path.abspath
    monkeypatch.setattr(buzz.os.path, 'abspath', lambda p: real_abspath(p).replace(
        str(folder), os.path.join(tmp_path, NOT_UTF8)))

    err = _run_main(monkeypatch, capsys, '.')

    assert 'the name caf\ufffd is not valid UTF-8' in err


def test_a_file_inside_a_folder_whose_name_is_not_utf8_is_refused(monkeypatch, capsys, tmp_path):
    folder = _photos_also_holding(monkeypatch, tmp_path, '', NOT_UTF8 + '.jpg')

    err = _run_main(monkeypatch, capsys, str(folder))

    assert 'not valid UTF-8' in err
    assert 'caf\ufffd.jpg' in err


def test_a_file_in_a_subfolder_whose_name_is_not_utf8_is_refused(monkeypatch, capsys, tmp_path):
    folder = _photos_also_holding(monkeypatch, tmp_path, NOT_UTF8, 'ok.jpg')

    err = _run_main(monkeypatch, capsys, str(folder))

    assert 'caf\ufffd/ok.jpg' in err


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


def test_an_empty_folder_goes_on_to_the_key_share(monkeypatch, capsys, tmp_path):
    folder = tmp_path / 'empty'
    folder.mkdir()

    _run_main(monkeypatch, capsys, str(folder), ends=_Spent)


@pytest.mark.parametrize('name', ['README', '.pdf', 'report.'])
def test_a_name_with_no_real_extension_is_told_when_zipping_helps(monkeypatch, capsys, tmp_path, name):
    source = tmp_path / name
    source.write_bytes(b'x')

    err = _run_main(monkeypatch, capsys, str(source))

    assert f'{name} has no real extension' in err
    assert 'zip it (-z) if the server allows .zip' in err  # a default server doesn't (#568)


def test_help_says_zipping_needs_a_server_that_allows_it(monkeypatch, capsys):
    monkeypatch.setattr('sys.argv', ['buzz', '--help'])
    with pytest.raises(SystemExit):
        buzz.main()

    help_text = ' '.join(capsys.readouterr().out.split())  # argparse wraps to the terminal's width

    assert 'Only works when the server allows the .zip extension' in help_text
    assert 'blocked extensions' not in help_text
