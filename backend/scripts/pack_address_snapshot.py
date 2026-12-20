"""Package the previously verified public address index for offline builds."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import tarfile
import tempfile


def digest(path):
    with path.open('rb') as source:return hashlib.file_digest(source,'sha256').hexdigest()


def pack(source,destination):
    destination.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        archive=Path(temp)/'map.tar.gz'
        with archive.open('wb') as raw,gzip.GzipFile(filename='',fileobj=raw,mode='wb',mtime=0) as compressed:
            with tarfile.open(fileobj=compressed,mode='w') as tar:
                info=tar.gettarinfo(str(source),arcname='places.sqlite')
                info.mtime=0;info.uid=info.gid=0;info.uname=info.gname=''
                with source.open('rb') as data:tar.addfile(info,data)
        parts=[]
        with archive.open('rb') as data:
            while block:=data.read(45*1024*1024):
                name=f'part-{len(parts):03d}.part'
                target=destination/name;target.write_bytes(block)
                parts.append({'name':name,'bytes':len(block),'sha256':digest(target)})
        manifest={'country':'Bangladesh','source_workflow_run':50129902855,'snapshot_date_utc':'2026-12-17',
                  'sources':['https://download.geonames.org/export/dump/BD.zip','https://download.geofabrik.de/asia/bangladesh-latest.osm.pbf'],
                  'archive_sha256':digest(archive),'sqlite_sha256':digest(source),'parts':parts}
    (destination/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    (destination/'README.md').write_text('Public GeoNames/OpenStreetMap address snapshot, built by workflow 50129902855 on 2026-12-17.\nCredit GeoNames (https://www.geonames.org/) and OpenStreetMap contributors (https://www.openstreetmap.org/copyright), extract provided by Geofabrik. Retain the original attribution/license terms.\nChunk hashes, source URLs and the database hash are recorded in manifest.json. No portal citizen data is included.\n',encoding='utf-8')
    print(json.dumps({'parts':len(parts),'compressed_bytes':sum(p['bytes'] for p in parts)}),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path);parser.add_argument('destination',type=Path)
    args=parser.parse_args();pack(args.source,args.destination)
