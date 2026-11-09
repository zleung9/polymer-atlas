"""Operator-only cleanup of the exact temporary dataset recorded by live_smoke.py.

Run inside the app container with its database and storage settings. Validates the
recorded dataset ID, random slug, owner and exclusively verification/ file paths
before deleting only these temporary database rows and associated object files.
"""
import json
import os
from pathlib import Path
import sys
from sqlalchemy import delete, select
from backend.db import Dataset, File, Upload, Version, VersionFile, database
from backend.storage import safe_path

record=json.load(sys.stdin)
if not record['slug'].startswith('deployment-smoke-') or len(record['slug']) != len('deployment-smoke-')+32:
    raise SystemExit('Invalid smoke slug')
root=Path(os.environ['DATA_ROOT']).resolve(strict=True)
engine,sessions=database(os.environ['DATABASE_URL'])
targets=[]
with sessions.begin() as s:
    d=s.get(Dataset,record['dataset_id'])
    if not d or d.slug!=record['slug'] or d.owner!='deployment-smoke':
        raise SystemExit('Dataset identity mismatch; refusing cleanup')
    files=list(s.scalars(select(File).where(File.dataset_id==d.id)))
    uploads=list(s.scalars(select(Upload).where(Upload.dataset_id==d.id)))
    if any(not f.path.startswith('verification/') or not f.storage_path.startswith('objects/') for f in files):
        raise SystemExit('Non-test file found; refusing cleanup')
    for f in files:
        path=safe_path(root,f.storage_path)
        if not path.resolve().is_relative_to((root/'objects').resolve()):
            raise SystemExit('Invalid object path')
        targets.append(path)
    for u in uploads:
        if not u.path.startswith('verification/'):
            raise SystemExit('Non-test upload found; refusing cleanup')
        targets.extend([safe_path(root,'uploads/'+u.id+'.lock'),safe_path(root,'uploads/'+u.id+'.part')])
    versions=select(Version.id).where(Version.dataset_id==d.id)
    s.execute(delete(VersionFile).where(VersionFile.version_id.in_(versions)))
    s.execute(delete(Version).where(Version.dataset_id==d.id))
    s.execute(delete(Upload).where(Upload.dataset_id==d.id))
    s.execute(delete(File).where(File.dataset_id==d.id))
    s.delete(d)
for path in targets:
    if path.exists():
        path.unlink()
print(json.dumps({'removed_test_dataset':record['slug'],'checked_object_paths':len(targets)}))
engine.dispose()
