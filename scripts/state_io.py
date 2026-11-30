import json,gzip,hashlib,re
from pathlib import Path
def encode(value):return json.dumps(value,ensure_ascii=False,separators=(',',':')).encode()
def plain_save(path,value):
 raw=encode(value)
 if path.suffix=='.gz':raw=gzip.compress(raw,compresslevel=6,mtime=0)
 if path.exists() and path.read_bytes()==raw:return
 path.parent.mkdir(parents=True,exist_ok=True);temp=path.with_suffix(path.suffix+'.tmp');temp.write_bytes(raw);temp.replace(path)
def load(path,default):
 if path.name in ('raw.json.gz','products.json.gz'):
  index=path.with_name(path.name.replace('.json.gz','_index.json'))
  if index.exists():
   info=json.loads(index.read_text(encoding='utf-8'));out=[]
   for part in info['parts']:out.extend(load(path.parent/part['path'],[]))
   return out
 if not path.exists():return default
 return json.loads(gzip.decompress(path.read_bytes()).decode() if path.suffix=='.gz' else path.read_text(encoding='utf-8'))
def save(path,value):
 if path.name not in ('raw.json.gz','products.json.gz'):return plain_save(path,value)
 kind=path.name.split('.')[0];index=path.with_name(kind+'_index.json');previous=load(index,{'parts':[]});old={p['path']:p['sha256'] for p in previous['parts']};groups={}
 for row in value:
  date=str(row.get('launchDate') or row.get('launch_date') or row.get('created_at') or '')[:10]
  if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',date):date='unknown'
  groups.setdefault(date,[]).append(row)
 parts=[]
 for date,rows in sorted(groups.items()):
  rows.sort(key=lambda r:str(r.get('sourceProductId') or r.get('source_product_id') or r.get('id')))
  name=kind+'_parts/'+date+'.json.gz';digest=hashlib.sha256(encode(rows)).hexdigest()
  if old.get(name)!=digest or not (path.parent/name).exists():plain_save(path.parent/name,rows)
  parts.append({'path':name,'sha256':digest,'count':len(rows)})
 plain_save(index,{'parts':parts,'total':len(value)})
 # Only remove the obsolete monolithic copy after all parts and index are durable.
 if path.exists():path.unlink()
