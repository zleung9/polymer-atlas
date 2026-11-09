"""One-time, resumable import copy. No ongoing collection or source mutation."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess

p=argparse.ArgumentParser()
p.add_argument('--source',required=True)
p.add_argument('--destination',required=True)
p.add_argument('--log-directory',required=True)
p.add_argument('--workers',type=int,default=4)
a=p.parse_args()
src=Path(a.source).resolve(strict=True)
dst=Path(a.destination).resolve(strict=True)
logs=Path(a.log_directory).resolve()
if src==dst or src in dst.parents or dst in src.parents:
    raise SystemExit('Source and destination must be independent directories')
logs.mkdir(parents=True,exist_ok=True)
# Disjoint top-level subtrees; rsync preserves partial files and source timestamps.
# Do not delete destination content or alter the source.
def copy(entry):
    target=dst/entry.name
    if entry.is_dir() and not entry.is_symlink():
        target.mkdir(exist_ok=True)
        args=['rsync','-a','--no-owner','--no-group','--partial','--stats',str(entry)+'/',str(target)+'/']
    else:
        args=['rsync','-a','--no-owner','--no-group','--partial','--stats',str(entry),str(dst)+'/']
    log=logs/(entry.name.replace('/','_')+'.log')
    with log.open('a') as f:
        code=subprocess.call(args,stdout=f,stderr=subprocess.STDOUT)
    result={'directory':entry.name,'exit_code':code,'completed_at':datetime.now(timezone.utc).isoformat()}
    print(json.dumps(result),flush=True)
    return result
priority={'Standardized_data':0,'10_PolyOmics':1,'19_OPoly26':2,'Repaired_data':3,'Processed_data':4,'07_polyOne':5}
entries=sorted(src.iterdir(),key=lambda x:(priority.get(x.name,10),x.name))
results=[]
with ThreadPoolExecutor(max_workers=a.workers) as pool:
    for future in as_completed([pool.submit(copy,e) for e in entries]):
        results.append(future.result())
        (logs/'copy-status.json').write_text(json.dumps(results,indent=2))
if any(r['exit_code'] for r in results):
    raise SystemExit('One or more directory copies failed; see copy-status.json')
print('COPY COMPLETE',len(results),'top-level entries',flush=True)
