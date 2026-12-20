"""Map build transport retries keep the original source and TLS settings."""
import importlib.util
import io
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import URLError

import pytest


def builder():
    spec=importlib.util.spec_from_file_location('address_download_test',Path('backend/scripts/build_address_index.py'))
    module=importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules,{'osmium':SimpleNamespace()}):spec.loader.exec_module(module)
    return module


def test_unroutable_network_retries_original_https_url_over_ipv4(monkeypatch,tmp_path):
    module=builder();original=socket.getaddrinfo;requests=[]
    def open_url(request,timeout):
        requests.append(request.full_url)
        if len(requests)==1:raise URLError(OSError(101,'Network is unreachable'))
        assert socket.getaddrinfo is not original
        return io.BytesIO(b'public country extract')
    monkeypatch.setattr(module.urllib.request,'urlopen',open_url)
    monkeypatch.setattr(module.time,'sleep',lambda _:None)
    target=tmp_path/'map.pbf'
    assert module.download('https://download.geofabrik.de/asia/bangladesh-latest.osm.pbf',target)==target
    assert target.read_bytes()==b'public country extract'
    assert requests==[requests[0],requests[0]]
    assert socket.getaddrinfo is original


def test_network_settings_restored_after_failed_retries(monkeypatch,tmp_path):
    module=builder();original=socket.getaddrinfo
    def fail(*args,**kwargs):raise URLError(OSError(101,'Network is unreachable'))
    monkeypatch.setattr(module.urllib.request,'urlopen',fail)
    monkeypatch.setattr(module.time,'sleep',lambda _:None)
    with pytest.raises(URLError):module.download('https://example.com/public-map',tmp_path/'data')
    assert socket.getaddrinfo is original
