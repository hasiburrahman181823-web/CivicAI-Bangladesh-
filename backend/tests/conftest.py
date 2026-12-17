"""Small deterministic offline map for tests; never use external geocoding."""
import sqlite3

import pytest


@pytest.fixture(scope='session')
def map_fixture_file(tmp_path_factory):
    path = tmp_path_factory.mktemp('map') / 'places.sqlite'
    db = sqlite3.connect(path)
    db.executescript('''
        CREATE TABLE place(id INTEGER PRIMARY KEY,kind TEXT,name TEXT,bn TEXT,en TEXT,context TEXT,lat REAL,lon REAL);
        CREATE VIRTUAL TABLE names USING fts5(terms);
        CREATE VIRTUAL TABLE locality USING rtree(id,south,north,west,east);
        CREATE VIRTUAL TABLE nearby USING rtree(id,south,north,west,east,+place_id);
    ''')
    # Coordinates are deterministic fixtures, not administrative area boundaries.
    rows = [
        (1,'locality','Mirpur','মিরপুর','Mirpur','Dhaka, Dhaka Division',23.80,90.36),
        (2,'locality','Dhanmondi','ধানমন্ডি','Dhanmondi','Dhaka, Dhaka Division',23.75,90.37),
        (3,'locality','Gulshan','গুলশান','Gulshan','Dhaka, Dhaka Division',23.79,90.42),
        (4,'locality','Dhaka','ঢাকা','Dhaka','Dhaka, Dhaka Division',23.75,90.40),
        (5,'locality','Chattogram','চট্টগ্রাম','Chattogram','Chattogram, Chattogram Division',22.30,91.80),
        (6,'landmark','Mirpur 10','মিরপুর ১০','Mirpur 10','Dhaka',23.81,90.36),
        (7,'landmark','Mirpur 1','মিরপুর ১','Mirpur 1','Dhaka',23.80,90.35),
        (8,'street','Mirpur Road','মিরপুর রোড','Mirpur Road','Dhaka',23.75,90.37),
        (9,'landmark','Northern University Bangladesh','নর্দার্ন ইউনিভার্সিটি','Northern University Bangladesh','Dhaka',23.84,90.41),
        (10,'locality','Malibag','মালিবাগ','Malibag','Dhaka, Dhaka Division',23.75,90.42),
        (11,'locality','Ashkona','আশকোনা','Ashkona','Dhaka, Dhaka Division',23.84,90.41),
    ]
    for row in rows:
        db.execute('INSERT INTO place VALUES(?,?,?,?,?,?,?,?)',row)
        db.execute('INSERT INTO names(rowid,terms) VALUES(?,?)',(row[0],', '.join(row[2:6])))
        table='locality' if row[1]=='locality' else 'nearby'
        values=(row[0],row[6],row[6],row[7],row[7])
        db.execute('INSERT INTO '+table+' VALUES('+','.join('?' for _ in (values if table=='locality' else (*values,row[0])))+')',values if table=='locality' else (*values,row[0]))
    db.commit();db.close()
    return path


@pytest.fixture(autouse=True)
def offline_map(monkeypatch, map_fixture_file):
    from backend.app.routers import location
    monkeypatch.setattr(location,'index_path',map_fixture_file)
