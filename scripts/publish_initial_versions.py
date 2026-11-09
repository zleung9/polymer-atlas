"""Publish one initial snapshot per seed dataset after successful file verification.

Skips datasets that already have a version, so rerunning does not create duplicate
snapshots. Uses the same authenticated API as MCP clients.
"""
import argparse
import json
import os
from pathlib import Path
import httpx

p=argparse.ArgumentParser()
p.add_argument('--catalog',default='seed/catalog.json')
p.add_argument('--url',default=os.getenv('ATLAS_URL','http://10.26.15.53:18802'))
p.add_argument('--message',default='首次归档导入：原始文件复制和清单核对完成；小文件已验证 SHA-256。')
a=p.parse_args()
token=os.getenv('ATLAS_TOKEN')
if not token:
    raise SystemExit('Set ATLAS_TOKEN before publishing')
with httpx.Client(base_url=a.url.rstrip('/'),headers={'Authorization':'Bearer '+token},timeout=120) as client:
    for item in json.loads(Path(a.catalog).read_text()):
        r=client.get('/api/datasets/'+item['slug']);r.raise_for_status();d=r.json()
        if d['version']!='0':
            print(json.dumps({'slug':d['slug'],'skipped_existing_version':d['version']}));continue
        r=client.post('/api/datasets/'+d['id']+'/versions',json={'message':a.message});r.raise_for_status()
        print(json.dumps({'slug':d['slug'],**r.json()},ensure_ascii=False),flush=True)
