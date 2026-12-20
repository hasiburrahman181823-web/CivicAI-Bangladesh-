"""Verify and install the committed public map snapshot without network access."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import tarfile
import tempfile


def digest(path):
    with path.open('rb') as source:return hashlib.file_digest(source,'sha256').hexdigest()


def install(source,destination):
    manifest=json.loads((source/'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('country')!='Bangladesh' or not manifest.get('parts'):raise ValueError('Invalid map manifest')
    destination.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination) as temp:
        archive=Path(temp)/'map.tar.gz'
        with archive.open('wb') as out:
            for part in manifest['parts']:
                if not re.fullmatch(r'part-[0-9]{3}\.part',part['name']):raise ValueError('Invalid map part path')
                path=source/part['name']
                if path.stat().st_size!=part['bytes'] or digest(path)!=part['sha256']:raise ValueError('Map part verification failed')
                with path.open('rb') as data:shutil.copyfileobj(data,out)
        if digest(archive)!=manifest['archive_sha256']:raise ValueError('Map archive verification failed')
        staged=Path(temp)/'places.sqlite'
        with tarfile.open(archive,'r:gz') as tar:
            entries=tar.getmembers()
            if len(entries)!=1 or entries[0].name!='places.sqlite' or not entries[0].isfile():raise ValueError('Unexpected map archive contents')
            with tar.extractfile(entries[0]) as data,staged.open('wb') as out:shutil.copyfileobj(data,out)
        if digest(staged)!=manifest['sqlite_sha256']:raise ValueError('Map database verification failed')
        with sqlite3.connect(staged.resolve().as_uri()+'?mode=ro',uri=True) as db:
            tables={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {'place','names','locality','nearby'}.issubset(tables):raise ValueError('Incomplete address index')
            count=db.execute('SELECT count(*) FROM place').fetchone()[0]
            if count<1000 or db.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('Invalid address index')
        staged.replace(destination/'places.sqlite')
    print(f'Installed verified offline Bangladesh map: {count} places',flush=True)
    return count


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path);parser.add_argument('destination',type=Path)
    args=parser.parse_args();install(args.source,args.destination)
