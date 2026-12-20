import sqlite3

import pytest
from backend.scripts.pack_address_snapshot import pack
from backend.scripts.install_address_snapshot import install


def sample(path):
    with sqlite3.connect(path) as db:
        db.executescript('CREATE TABLE place(id INTEGER PRIMARY KEY); CREATE VIRTUAL TABLE names USING fts5(terms); CREATE TABLE locality(id INTEGER); CREATE TABLE nearby(id INTEGER);')
        db.executemany('INSERT INTO place VALUES(?)',[(i,) for i in range(1000)])


def test_offline_snapshot_round_trip(tmp_path):
    source=tmp_path/'source.sqlite';sample(source)
    bundle=tmp_path/'release';pack(source,bundle)
    destination=tmp_path/'map'
    assert install(bundle,destination)==1000
    assert (destination/'places.sqlite').read_bytes()==source.read_bytes()


def test_corrupted_snapshot_cannot_replace_existing_map(tmp_path):
    source=tmp_path/'source.sqlite';sample(source)
    bundle=tmp_path/'release';pack(source,bundle)
    part=next(bundle.glob('*.part'));part.write_bytes(b'corrupted data')
    destination=tmp_path/'map';destination.mkdir()
    current=destination/'places.sqlite';current.write_bytes(b'prior valid map')
    with pytest.raises(ValueError,match='verification failed'):install(bundle,destination)
    assert current.read_bytes()==b'prior valid map'
