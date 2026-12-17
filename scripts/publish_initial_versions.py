"""Legacy 1.0 only. Publish initial snapshots on an explicitly selected legacy instance.

Skips datasets that already have a version, so rerunning does not create duplicate
snapshots. Uses the same authenticated API as MCP clients.
"""
import argparse
import json
import os
from pathlib import Path
import httpx

p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--catalog',default='seed/catalog.json')
p.add_argument('--legacy-url', required=True, help='Root URL of the legacy 1.0 instance')
p.add_argument('--message',default='首次归档导入：原始文件复制和清单核对完成；小文件已验证 SHA-256。')
a=p.parse_args()
if httpx.URL(a.legacy_url).port == 18803:
    p.error('Refusing to publish legacy snapshots on the production port')
token=os.getenv('ATLAS_TOKEN')
if not token:
    raise SystemExit('Set ATLAS_TOKEN before publishing')
with httpx.Client(base_url=a.legacy_url.rstrip('/'),headers={'Authorization':'Bearer '+token},timeout=120) as client:
    info = client.get('/api/v1')
    info.raise_for_status()
    if 'batches' in info.json()['links']:
        raise SystemExit('Legacy publication is disabled on batch-based Atlas instances')
    for item in json.loads(Path(a.catalog).read_text()):
        r=client.get('/api/datasets/'+item['slug']);r.raise_for_status();d=r.json()
        if d['version']!='0':
            print(json.dumps({'slug':d['slug'],'skipped_existing_version':d['version']}));continue
        r=client.post('/api/datasets/'+d['id']+'/versions',json={'message':a.message});r.raise_for_status()
        version = r.json()
        if version['version'] != '1' or any(version[k] != d[k] for k in ('file_count', 'total_bytes')):
            raise SystemExit(f"Unexpected initial snapshot for {d['slug']}")
        print(json.dumps({'slug':d['slug'],**version},ensure_ascii=False),flush=True)
