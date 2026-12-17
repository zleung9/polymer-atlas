"""Legacy 1.0 only. Create a disposable dataset on an isolated test instance.

Reads token from ATLAS_TOKEN or ignored local env file. Writes artifact IDs for a
separate, precisely scoped operator cleanup; never deletes existing lab data.
"""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import uuid
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


async def tool(s, name, args):
    r = await s.call_tool(name, args)
    if r.isError:
        raise RuntimeError(str(r.content))
    return r.structuredContent or json.loads(next(x.text for x in r.content if x.type == 'text'))


async def main(a):
    token=os.getenv('ATLAS_TOKEN')
    if not token and a.env_file:
        values=dict(line.split('=',1) for line in Path(a.env_file).read_text().splitlines() if '=' in line and not line.startswith('#'))
        token=values['API_TOKEN']
    if not token:
        raise SystemExit('Missing token')
    base=a.legacy_url.rstrip('/')
    headers={'Authorization':'Bearer '+token}
    record={'slug':'deployment-smoke-'+uuid.uuid4().hex,'checks':[]}
    output=Path(a.record)
    def save():
        output.write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n')
    async with httpx.AsyncClient(base_url=base,timeout=120) as c:
        info = await c.get('/api/v1')
        info.raise_for_status()
        if 'batches' in info.json()['links']:
            raise SystemExit('Legacy smoke test is disabled on batch-based Atlas instances')
        assert (await c.get('/api/health')).json()['database']=='ok'
        assert (await c.post('/api/datasets',json={'slug':'blocked','name':'blocked'})).status_code==401
        assert (await c.post('/mcp/',json={})).status_code==401
        record['checks'].append('healthy; unauthenticated writes/MCP rejected')
        async with streamablehttp_client(base+'/mcp/',headers=headers) as (r,w,_):
            async with ClientSession(r,w) as s:
                await s.initialize()
                names={x.name for x in (await s.list_tools()).tools}
                assert {'create_dataset','begin_upload','complete_upload','get_download_url','commit_version'} <= names
                d=await tool(s,'create_dataset',{'dataset':{'slug':record['slug'],'name':'部署验证临时数据集','description':'Disposable integration verification; removed after persistence test.','category':'验证','owner':'deployment-smoke'}})
                record['dataset_id']=d['id'];save()
                content=('polymer;temperature;density\nPE;300;0.95\nPP;310;0.90\n'*5000).encode()
                digest=hashlib.sha256(content).hexdigest()
                u=await tool(s,'begin_upload',{'upload':{'dataset_id':d['id'],'path':'verification/sample.csv','size':len(content),'sha256':digest}})
                record['upload_id']=u['id'];save()
                x=await c.patch('/api/uploads/'+u['id'],headers={**headers,'Upload-Offset':'0'},content=content[:17]);x.raise_for_status()
                state=await tool(s,'get_upload_status',{'identifier':u['id']});assert state['offset']==17
                wrong=await c.patch('/api/uploads/'+u['id'],headers={**headers,'Upload-Offset':'0'},content=b'x');assert wrong.status_code==409
                record['checks'].append('partial upload offset persisted; conflicting offset rejected')
                x=await c.patch('/api/uploads/'+u['id'],headers={**headers,'Upload-Offset':'17'},content=content[17:]);x.raise_for_status()
                f=await tool(s,'complete_upload',{'identifier':u['id']});assert f['sha256']==digest
                record.update({'file_id':f['id'],'sha256':digest,'size':len(content)});save()
                download=await tool(s,'get_download_url',{'identifier':f['id']})
                assert download['url']==base+'/api/files/'+f['id']+'/download'
                x=await c.get(download['url'],headers=headers);x.raise_for_status();assert x.content==content
                preview=await c.get('/api/files/'+f['id']+'/preview');preview.raise_for_status();assert preview.json()['columns']==['polymer','temperature','density']
                partial=await c.get(download['url'],headers={**headers,'Range':'bytes=0-16'});assert partial.status_code==206 and partial.content==content[:17]
                version=await tool(s,'commit_version',{'identifier':d['id'],'message':'MCP integration smoke test'})
                record['version']=version['version'];assert version['version']=='1' and version['file_count']==1
                v=await c.get('/api/datasets/'+d['id']+'/versions/'+version['version']+'/files');v.raise_for_status();assert v.json()['items'][0]['id']==f['id']
                record['checks'].extend(['official MCP create/upload/complete/version/download roundtrip','SHA-256 verified','semicolon CSV preview bounded','range download206','historical version file membership'])
                save()
    print(json.dumps(record,ensure_ascii=False,indent=2))


if __name__=='__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--legacy-url', required=True, help='Root URL of an isolated legacy 1.0 test instance')
    p.add_argument('--env-file')
    p.add_argument('--record', required=True)
    args = p.parse_args()
    if not __debug__:
        p.error('Run without Python optimization so the smoke checks are active')
    if httpx.URL(args.legacy_url).port == 18803:
        p.error('Refusing to run a write test on the production port')
    asyncio.run(main(args))
