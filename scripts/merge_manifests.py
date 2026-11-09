"""Combine verified, disjoint import parts without rereading file payloads."""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path

p=argparse.ArgumentParser()
p.add_argument('--manifest',action='append',required=True)
p.add_argument('--report',action='append',required=True)
p.add_argument('--output',required=True)
p.add_argument('--output-report',required=True)
a=p.parse_args()
if len(a.manifest)!=len(a.report):
    raise SystemExit('Provide one report per manifest')
reports=[json.loads(Path(x).read_text()) for x in a.report]
if any(x['errors'] for x in reports):
    raise SystemExit('A verification part contains errors')
if len({(x['source'],x['archive'],x['hash_max']) for x in reports})!=1:
    raise SystemExit('Incompatible verification roots or checksum policy')
seen=set();storage=set();summary=defaultdict(lambda:{'files':0,'bytes':0,'sha256_files':0})
output=Path(a.output).resolve()
if output in [Path(x).resolve() for x in a.manifest]:
    raise SystemExit('Output must not replace an input')
with output.open('w') as out:
    for manifest,report in zip(a.manifest,reports):
        n=size=0
        with Path(manifest).open() as source:
            for line in source:
                row=json.loads(line);key=(row['dataset_slug'],row['path'])
                if key in seen or row['storage_path'] in storage:
                    raise SystemExit('Overlapping input manifests')
                seen.add(key);storage.add(row['storage_path'])
                n+=1;size+=row['size'];out.write(line)
                s=summary[row['dataset_slug']];s['files']+=1;s['bytes']+=row['size'];s['sha256_files']+=int(row['sha256'] is not None)
        if (n,size)!=(report['indexed_files'],report['indexed_bytes']):
            raise SystemExit('Manifest and verification report differ')
combined={k:reports[0][k] for k in ('source','archive','hash_max','verification')}
combined.update({'indexed_files':len(seen),'indexed_bytes':sum(x['bytes'] for x in summary.values()),'datasets':dict(summary),'errors':[],'excluded':[e for r in reports for e in r['excluded']],'completed_at':datetime.now(timezone.utc).isoformat(),'verification_parts':a.report})
Path(a.output_report).write_text(json.dumps(combined,ensure_ascii=False,indent=2)+'\n')
print(json.dumps({k:combined[k] for k in ('indexed_files','indexed_bytes','completed_at')}))
