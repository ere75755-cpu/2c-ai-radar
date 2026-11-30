"""Split the offline snapshot into cacheable script shards; no credentials in site."""
import json,re
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];SITE=ROOT/'site';DATA=ROOT/'data'
def pack():
 p=SITE/'index.html';html=p.read_text(encoding='utf-8')
 # PH content is untrusted: escape legacy direct HTML insertions and constrain links.
 fields='name|intro|feedback|pattern|inspiration|biz|source|launchDate|captureDate|foundedDate'
 html=re.sub(r'\$\{(p\.(?:'+fields+r')(?:\|\|"[^"]*")?)\}',r'${aiHtml(\1)}',html)
 html=html.replace('${p.website}', '${aiSafeLink(p.website)}').replace('${p.demo}', '${aiSafeLink(p.demo)}').replace("${p.website||p.demo||'#'}", "${aiSafeLink(p.website||p.demo)}")
 html=re.sub(r"'\$\{p\.name\.replace\([^}]*\)\}'",'${aiHtml(JSON.stringify(p.name))}',html)
 html=html.replace('<head>', '''<head><script>function aiSafeLink(value){try{const u=new URL(value);return ['https:','http:'].includes(u.protocol)?aiHtml(u.href):'#';}catch(e){return '#';}}</script>''',1)
 marker='const snapshotData=';start=html.index(marker)+len(marker);end=html.index(';const networkFetch=',start)
 payload=json.loads(html[start:end]);html=html[:start]+'{}'+html[end:]
 folder=SITE/'data';folder.mkdir(exist_ok=True);scripts=[]
 def emit(name,source):
  (folder/name).write_text(source,encoding='utf-8');scripts.append('<script src="data/'+name+'"></script>')
 def js(x):return json.dumps(x,ensure_ascii=False,separators=(',',':')).replace('<','\\u003c')
 products=payload.pop('products_auto.json');emit('products_init.js',"snapshotData['products_auto.json']=[];")
 for i in range(0,len(products),2000):emit(f'products_{i//2000:03d}.js',"snapshotData['products_auto.json'].push(..."+js(products[i:i+2000])+');')
 for name,value in payload.items():emit(name.replace('.json','.js'),'snapshotData['+js(name)+']='+js(value)+';')
 insertion=html.index('</script>',html.index('const networkFetch='))+len('</script>')
 html=html[:insertion]+''.join(scripts)+html[insertion:]
 (SITE/'.nojekyll').write_text('',encoding='utf-8');p.write_text(html,encoding='utf-8')
 if any(x.stat().st_size>=90_000_000 for x in SITE.rglob('*') if x.is_file()):raise RuntimeError('Oversize deployment file')
 print('Site packed:',len(products),'products;',len(scripts),'data scripts')
if __name__=='__main__':pack()