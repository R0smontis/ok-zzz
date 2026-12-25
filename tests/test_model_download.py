"""Offline regression cases for model recovery, source selection and interrupted installs."""
import io
import os
import urllib.request
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from onedragon.base.config.basic_model_config import BasicModelConfig
from onedragon.base.web.common_downloader import CommonDownloaderParam
from onedragon.base.web.zip_downloader import ZipDownloader
from onedragon.utils import file_utils, http_utils, os_utils, yolo_config_utils
from zzz_od.yolo.flash_classifier import FlashClassifier


def archive(**files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as package:
        for name, content in files.items():
            package.writestr(name, content)
    return stream.getvalue()


def response(content, size=None):
    stream = io.BytesIO(content)
    stream.headers = {'Content-Length': str(len(content) if size is None else size)}
    return stream


def downloader(folder, sources=('primary', 'backup')):
    return ZipDownloader(CommonDownloaderParam(
        save_file_path=str(folder), save_file_name='flash.zip',
        download_urls={name: f'https://{name}.example/flash.zip' for name in sources},
        check_existed_list=[str(folder / name) for name in ('model.onnx', 'labels.csv')],
    ))


GOOD = archive(**{'model.onnx': b'weights', 'labels.csv': b'labels'})


def test_only_declared_model_files_are_installed(tmp_path, monkeypatch):
    data = archive(**{'model.onnx': b'weights', 'labels.csv': b'labels',
                      'notes.txt': b'new', 'docs/readme.txt': b'optional'})
    (tmp_path / 'notes.txt').write_bytes(b'old')
    monkeypatch.setattr(urllib.request, 'urlopen', Mock(return_value=response(data)))
    assert downloader(tmp_path).download()
    assert (tmp_path / 'notes.txt').read_bytes() == b'old'
    assert not (tmp_path / 'docs').exists()


@pytest.mark.parametrize('limit,value', [
    ('MAX_MODEL_ENTRIES', 1), ('MAX_MODEL_UNPACKED_BYTES', 12), ('MAX_MODEL_ARCHIVE_BYTES', len(GOOD) - 1),
])
def test_model_limits_apply_to_cache_and_download(tmp_path, monkeypatch, limit, value):
    monkeypatch.setattr(file_utils, limit, value)
    (tmp_path / 'flash.zip').write_bytes(GOOD)
    (tmp_path / 'labels.csv').write_bytes(b'old')
    network = Mock(return_value=response(GOOD))
    monkeypatch.setattr(urllib.request, 'urlopen', network)
    assert not downloader(tmp_path, ('primary',)).download()
    network.assert_called_once()
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == {'flash.zip': GOOD, 'labels.csv': b'old'}


def test_ambiguous_model_archive_falls_back_before_publishing(tmp_path, monkeypatch):
    data = archive(**{'model.onnx': b'first', 'MODEL.ONNX': b'second', 'labels.csv': b'labels'})
    monkeypatch.setattr(urllib.request, 'urlopen', Mock(side_effect=[response(data), response(GOOD)]))
    errors = []
    assert downloader(tmp_path).download(on_source_failure=errors.append)
    assert errors == ['primary']
    assert (tmp_path / 'model.onnx').read_bytes() == b'weights'


@pytest.mark.parametrize('length', [None, '99', '2', '-1'])
def test_download_limit_preserves_old_file_with_or_without_length(tmp_path, monkeypatch, length):
    target = tmp_path / 'resource'
    target.write_bytes(b'old')
    stream = response(b'12345')
    stream.headers = {} if length is None else {'Content-Length': length}
    monkeypatch.setattr(urllib.request, 'urlopen', Mock(return_value=stream))
    assert not http_utils.download_file('https://models.example/resource', str(target), max_bytes=4)
    assert list(tmp_path.iterdir()) == [target] and target.read_bytes() == b'old'


def test_download_callbacks_and_logs_do_not_echo_private_urls(tmp_path, monkeypatch):
    url = 'https://models.example/flash.zip?signature=privatevalue'
    monkeypatch.setattr(urllib.request, 'urlopen', Mock(side_effect=OSError(url)))
    log = Mock()
    monkeypatch.setattr(http_utils, 'log', log)
    messages = []
    assert not http_utils.download_file(url, str(tmp_path / 'flash.zip'),
                                        progress_callback=lambda _, msg: messages.append(msg))
    assert 'privatevalue' not in str(messages) + str(log.mock_calls)
    assert 'OSError' in messages[-1]


def test_local_model_archive_repairs_a_zero_byte_model_without_network(tmp_path, monkeypatch):
    target = tmp_path / 'flash'
    target.mkdir()
    (target / 'flash.zip').write_bytes(GOOD)
    (target / 'model.onnx').write_bytes(b'')
    (target / 'labels.csv').write_bytes(b'old')
    network = Mock(side_effect=AssertionError('unexpected network request'))
    monkeypatch.setattr(urllib.request, 'urlopen', network)
    monkeypatch.setattr(FlashClassifier, 'load_model', lambda self: None)
    model = FlashClassifier(model_name='flash', model_download_url='', model_parent_dir_path=str(tmp_path))
    assert model.model_name == 'flash'
    assert (target / 'model.onnx').read_bytes() == b'weights'
    assert (target / 'labels.csv').read_bytes() == b'labels'
    assert (target / 'flash.zip').read_bytes() == GOOD
    network.assert_not_called()


@pytest.mark.parametrize('invalid', [b'not a zip', archive(**{'model.onnx': b'incomplete'}),
                                    archive(**{'model.onnx': b'bad', 'labels.csv': b''})])
def test_only_complete_archive_counts_as_source_success(tmp_path, monkeypatch, invalid):
    (tmp_path / 'labels.csv').write_bytes(b'old')
    network = Mock(side_effect=[response(invalid), response(GOOD)])
    monkeypatch.setattr(urllib.request, 'urlopen', network)
    failed, succeeded = [], []

    def failure(name):
        assert not (tmp_path / 'model.onnx').exists()
        assert (tmp_path / 'labels.csv').read_bytes() == b'old'
        failed.append(name)

    assert downloader(tmp_path).download(on_source_failure=failure, on_source_success=succeeded.append)
    assert failed == ['primary'] and succeeded == ['backup']
    assert (tmp_path / 'model.onnx').read_bytes() == b'weights'
    assert (tmp_path / 'labels.csv').read_bytes() == b'labels'
    assert {p.name for p in tmp_path.iterdir()} == {'model.onnx', 'labels.csv'}


def test_forced_refresh_uses_new_archive_even_when_model_and_cache_exist(tmp_path, monkeypatch):
    for name in ('model.onnx', 'labels.csv'):
        (tmp_path / name).write_bytes(b'old')
    (tmp_path / 'flash.zip').write_bytes(archive(**{'model.onnx': b'cached', 'labels.csv': b'cached'}))
    network = Mock(return_value=response(GOOD))
    monkeypatch.setattr(urllib.request, 'urlopen', network)
    assert downloader(tmp_path).download(skip_if_existed=False)
    assert (tmp_path / 'model.onnx').read_bytes() == b'weights'
    assert (tmp_path / 'labels.csv').read_bytes() == b'labels'
    network.assert_called_once()


def test_ocr_archive_missing_dictionary_is_not_installed(tmp_path, monkeypatch):
    from onedragon.base.matcher.ocr.onnx_ocr_matcher import OnnxOcrMatcher, OnnxOcrParam
    monkeypatch.setattr(os_utils, '_work_dir', tmp_path)
    params = OnnxOcrParam(dict_name='custom_dict.txt')
    root = Path(params.models_dir)
    files = {name: b'data' for name in ('det.onnx', 'rec.onnx', 'cls.onnx', 'simfang.ttf')}
    connect = Mock(side_effect=[response(archive(**files)), response(archive(**files, **{'custom_dict.txt': b'abc'}))])
    monkeypatch.setattr(urllib.request, 'urlopen', connect)
    matcher = OnnxOcrMatcher(params)
    assert not matcher.download(source_order=['github'])
    assert not list(root.iterdir())
    assert matcher.download(source_order=['github'])
    assert (root / 'custom_dict.txt').read_bytes() == b'abc'


def test_failed_refresh_restores_the_whole_previous_model(tmp_path, monkeypatch):
    for name in ('model.onnx', 'labels.csv'):
        (tmp_path / name).write_bytes(b'old')
    monkeypatch.setattr(urllib.request, 'urlopen', Mock(return_value=response(GOOD)))
    original = Path.replace
    published = []

    def block_second_file(path, destination):
        if path.parent.name == 'new' and destination.parent == tmp_path:
            published.append(path.name)
            if len(published) == 2:
                raise PermissionError('目标文件被占用')
        return original(path, destination)

    monkeypatch.setattr(Path, 'replace', block_second_file)
    assert not downloader(tmp_path, ('primary',)).download(skip_if_existed=False)
    assert sorted(published) == ['labels.csv', 'model.onnx']
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == {'model.onnx': b'old', 'labels.csv': b'old'}


@pytest.mark.parametrize('when', ['before', 'extracting'])
def test_cancel_does_not_install_or_try_another_source(tmp_path, monkeypatch, when):
    signal = {'signal': 'cancel' if when == 'before' else None}
    network = Mock(return_value=response(GOOD))
    monkeypatch.setattr(urllib.request, 'urlopen', network)
    phases = []

    def notify(status):
        phases.append(status.phase)
        if status.phase == when:
            signal['signal'] = 'cancel'

    failed, succeeded = [], []
    assert not downloader(tmp_path).download(progress_signal=signal, status_callback=notify,
                                             on_source_failure=failed.append, on_source_success=succeeded.append)
    assert phases[-1] == 'cancelled'
    assert network.call_count == (0 if when == 'before' else 1)
    assert not failed and not succeeded and not list(tmp_path.iterdir())


@pytest.mark.parametrize('content,size', [(b'', 0), (b'cut', 10)])
def test_interrupted_http_download_preserves_previous_file(tmp_path, monkeypatch, content, size):
    target = tmp_path / 'resource'
    target.write_bytes(b'old')
    monkeypatch.setattr(urllib.request, 'urlopen', Mock(return_value=response(content, size)))
    assert not http_utils.download_file('https://models.example/resource', str(target))
    assert target.read_bytes() == b'old'
    assert list(tmp_path.iterdir()) == [target]


def test_personal_proxy_is_scoped_to_one_model_request(tmp_path, monkeypatch):
    monkeypatch.setenv('http_proxy', 'http://old.example')
    monkeypatch.delenv('https_proxy', raising=False)
    opener = Mock()
    opener.open.return_value = response(GOOD)
    build = Mock(return_value=opener)
    monkeypatch.setattr(urllib.request, 'build_opener', build)
    monkeypatch.setattr(FlashClassifier, 'load_model', lambda self: None)
    proxy = 'http://personal.example:8888'
    model = FlashClassifier(model_name='flash', model_download_url='https://models.example',
                            model_parent_dir_path=str(tmp_path), personal_proxy=proxy)
    assert model.check_model_exists()
    assert build.call_args.args[0].proxies == {'http': proxy, 'https': proxy}
    assert opener.open.call_args.args[0].full_url == 'https://models.example/flash.zip'
    assert os.environ['http_proxy'] == 'http://old.example' and 'https_proxy' not in os.environ


def test_model_list_and_update_check_reject_empty_files_and_directories(tmp_path, monkeypatch):
    monkeypatch.setattr(os_utils, '_work_dir', tmp_path)
    resource = SimpleNamespace(config_key='flash_classifier', required_files=('model.onnx', 'labels.csv'))
    root = Path(yolo_config_utils.get_model_category_dir(resource.config_key))
    for name in ('empty', 'directory', 'ready'):
        directory = root / name
        directory.mkdir()
        (directory / 'model.onnx').write_bytes(b'weights')
        labels = directory / 'labels.csv'
        if name == 'directory':
            labels.mkdir()
        else:
            labels.write_bytes(b'labels' if name == 'ready' else b'')
        assert BasicModelConfig._are_model_files_complete(resource, name) == (name == 'ready')
    assert yolo_config_utils.get_available_models(resource.config_key) == ['ready']
