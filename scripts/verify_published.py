"""Check the original 26 version-1 snapshots on an explicit legacy 1.0 instance."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import httpx

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--legacy-url', required=True, help='Root URL of the original legacy 1.0 archive')
p.add_argument('--report', required=True)
p.add_argument('--output', required=True)
a = p.parse_args()
if not __debug__:
    p.error('Run without Python optimization so the archive checks are active')
if httpx.URL(a.legacy_url).port == 18803:
    p.error('The initial archive checks require a legacy instance')
token = os.getenv('ATLAS_TOKEN')
if not token:
    raise SystemExit('Set ATLAS_TOKEN for authenticated sample downloads')
report=json.loads(Path(a.report).read_text())
results=[]
with httpx.Client(base_url=a.legacy_url,headers={'Authorization':'Bearer '+token},timeout=120) as c:
    stats=c.get('/api/stats');stats.raise_for_status();stats=stats.json()
    assert stats['datasets']==26
    assert stats['total_files']==report['indexed_files']
    assert stats['total_bytes']==report['indexed_bytes']
    datasets=c.get('/api/datasets?page_size=100');datasets.raise_for_status()
    items = datasets.json()['items']
    assert len(items) == stats['datasets']
    for d in items:
        expected=report['datasets'].get(d['slug'],{'files':0,'bytes':0})
        assert (d['file_count'],d['total_bytes'])==(expected['files'],expected['bytes'])
        assert d['version']=='1'
        v=c.get('/api/datasets/'+d['id']+'/versions');v.raise_for_status()
        versions = v.json()['items']
        assert len(versions) == 1 and all(versions[0][k] == d[k] for k in ('version', 'file_count', 'total_bytes'))
        files=c.get('/api/datasets/'+d['id']+'/versions/1/files?page_size=100');files.raise_for_status();files=files.json()
        assert files['total']==d['file_count'] and len(files['items']) == min(d['file_count'], 100)
        item={'slug':d['slug'],'files':d['file_count'],'version':'1','download_check':'empty dataset'}
        if files['items']:
            small=next((f for f in files['items'] if f['sha256'] and f['size']<=1024*1024),None)
            f=small or files['items'][0]
            r=c.get('/api/files/'+f['id']+'/download',headers={} if small else {'Range':'bytes=0-1023'});r.raise_for_status()
            if small:
                assert len(r.content)==f['size'] and hashlib.sha256(r.content).hexdigest()==f['sha256']
                item['download_check']='SHA-256 matched'
            else:
                assert r.status_code==206 and len(r.content)==min(f['size'],1024)
                item['download_check']='range206'
            item['sample_path']=f['path']
        results.append(item)
    out={'stats':stats,'datasets':results,'checks':'26 dataset totals; initial versions; one real download per nonempty dataset'}
    Path(a.output).write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'datasets_verified':len(results),'files':stats['total_files'],'bytes':stats['total_bytes'],'sample_downloads':sum(x['files']>0 for x in results)},ensure_ascii=False))
