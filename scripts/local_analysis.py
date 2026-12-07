"""Option A local analysis runner.

GitHub-hosted runners cannot reach the company model gateway, so this script runs on the
user's Windows PC (Task Scheduler, daily). It:
  1. waits until the cloud workflow is idle, then syncs cloud_state from GitHub;
  2. classifies pending AI products (gpt-6-luna), refreshes trends (gpt-6.2-sol) and writes
     deep research for current trends without one (gpt-6.2-sol), under the shared daily RMB cap
     recorded in cloud_state/budget.json;
  3. commits cloud_state (overlaying results onto any newer cloud fetch) and pushes;
  4. triggers the GitHub workflow, which fetches PH, rebuilds the dashboard and publishes Pages.
No secrets are written to the repository or logs.
"""
import os,sys,json,time,shutil,subprocess,msvcrt,urllib.request
from pathlib import Path
from datetime import datetime,timezone,timedelta
BASE=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(BASE/'.runtime/python'),str(BASE/'scripts')]
CST=timezone(timedelta(hours=8));LOGS=BASE/'local_logs';LOGS.mkdir(exist_ok=True)
if '--console' not in sys.argv:
 sys.stdout=sys.stderr=open(LOGS/(datetime.now(CST).strftime('%Y-%m-%d')+'.log'),'a',encoding='utf-8',buffering=1)
def log(*a):print(datetime.now(CST).strftime('%H:%M:%S'),*a,flush=True)
REPO='ere75755-cpu/2c-ai-radar';WORKFLOW='radar_daily.yml'
GIT=shutil.which('git') or r'C:\Program Files\Git\cmd\git.exe'
LLM_FIELDS=['isAI','consumerRelevance','productType','sceneId','intro','pattern','inspiration','researchStatus','researchModel','classificationState','classificationDate','researchPriority']
STATE_FILES=['budget.json','radar.json','deep.json','proposals.json.gz','trend_seen.json','trend_registry.json','history.json','local_analysis_status.json']
def git(*args,check=True):
 for attempt in range(3):
  p=subprocess.run([GIT,*args],cwd=BASE,stdin=subprocess.DEVNULL,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=900,creationflags=subprocess.CREATE_NO_WINDOW,env={**os.environ,'GIT_TERMINAL_PROMPT':'0','GCM_INTERACTIVE':'never'})
  if not p.returncode or args[0] not in ('rev-parse','fetch','status'):break
  time.sleep(2*(attempt+1))
 if check and p.returncode:raise RuntimeError('git '+args[0]+' failed (exit '+str(p.returncode)+'): '+p.stderr[-300:])
 return p
def token():
 p=subprocess.run([GIT,'credential','fill'],input='protocol=https\nhost=github.com\n\n',capture_output=True,text=True,cwd=BASE,timeout=60,env={**os.environ,'GCM_INTERACTIVE':'never'})
 for line in p.stdout.splitlines():
  if line.startswith('password='):return line[9:]
 raise RuntimeError('No GitHub credential available on this PC')
def gh(method,path,body=None):
 req=urllib.request.Request('https://api.github.com/repos/'+REPO+path,method=method,data=None if body is None else json.dumps(body).encode(),headers={'Authorization':'Bearer '+token(),'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28'})
 with urllib.request.urlopen(req,timeout=30) as r:
  t=r.read();return json.loads(t) if t else {}
def wait_cloud_idle(max_minutes=150):
 for i in range(max_minutes):
  runs=gh('GET','/actions/workflows/'+WORKFLOW+'/runs?per_page=10')['workflow_runs']
  busy=[r['id'] for r in runs if r['status'] not in ('completed',)]
  if not busy:return
  if i%10==0:log('Cloud workflow busy, waiting:',busy)
  time.sleep(60)
 raise RuntimeError('Cloud workflow still busy; skipped to avoid conflicting writes')
def configure_env():
 url=(os.environ.get('RADAR_GATEWAY_BASE') or os.environ.get('LITELLM_BASE_URL','')).strip().rstrip('/')
 for suffix in ('/models','/chat/completions'):
  if url.endswith(suffix):url=url[:-len(suffix)]
 if not url or not os.environ.get('LITELLM_API_KEY'):raise RuntimeError('LITELLM_BASE_URL / LITELLM_API_KEY not configured in user environment')
 os.environ['LITELLM_BASE_URL']=url;os.environ['RADAR_ENABLE_MODELS']='true'
 os.environ.setdefault('RADAR_DAILY_RMB','100');os.environ.setdefault('RADAR_CLASSIFY_MAX','20000')
 os.environ['LITELLM_DEEP_MODEL']='gpt-6.2-sol'
def deep_research(cr,pool,raw):
 import generate_deep_research as d
 from openai import OpenAI
 client=OpenAI(api_key=os.environ['LITELLM_API_KEY'],base_url=os.environ['LITELLM_BASE_URL'],timeout=300,max_retries=0)
 def create(**kw):
  kw['max_completion_tokens']=8000;ip,op=13.52,67.6
  reserve=((len(json.dumps(kw['messages'],ensure_ascii=False).encode())+4096)*ip+8000*op)/1e6
  date=cr.today();month=date[:7];ledger=cr.load(cr.STATE/'budget.json',{'days':{},'months':{},'requests':0})
  ledger.setdefault('days',{});ledger.setdefault('months',{})
  if ledger['days'].get(date,0)+reserve>float(os.environ['RADAR_DAILY_RMB']):raise cr.BudgetStop('daily budget reached')
  ledger['days'][date]=ledger['days'].get(date,0)+reserve;ledger['months'][month]=ledger['months'].get(month,0)+reserve;ledger['requests']=ledger.get('requests',0)+1;cr.save(cr.STATE/'budget.json',ledger)
  r=client.chat.completions.create(**kw)
  if r.usage:
   actual=((r.usage.prompt_tokens or 0)*ip+(r.usage.completion_tokens or 0)*op)/1e6
   ledger['days'][date]+=actual-reserve;ledger['months'][month]+=actual-reserve;cr.save(cr.STATE/'budget.json',ledger)
  return r
 import types
 bounded=types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create)))
 radar=cr.load(cr.STATE/'radar.json',{});research=cr.load(cr.STATE/'deep.json',{'trends':[]})
 by_trend={x.get('trendId'):x for x in research['trends'] if x.get('trendId')};by_name={x.get('sourceTrendName'):x for x in research['trends'] if x.get('sourceTrendName')}
 lookup=d.product_lookup(pool);rawby={str(r['source_product_id']):r for r in raw}
 cards=[('global',c) for c in radar.get('trends',[])]+[(k,c) for k,v in (radar.get('focusTrends') or {}).items() for c in v]
 limit=int(os.environ.get('RADAR_DEEP_MAX','8'));made=0
 for cat,card in cards:
  found=by_trend.get(card.get('id')) or by_name.get(card.get('name'))
  if found:card['deepResearchId']=found['id'];continue
  if made>=limit:continue
  evidence=d.sources_for(card,lookup)
  if len(evidence)<2:log('Deep skipped (fewer than 2 products):',card.get('name'));continue
  for x in evidence:
   src=rawby.get(x['sourceProductId'],{});x['rawDescription']=str(src.get('description',''))[:4500];x['rawTagline']=src.get('tagline','')
  log('Deep research:',card['name'])
  try:result,tokens=d.request_research(bounded,d.build_prompt(cat,card,evidence)+'\n当前研究日期是'+cr.today()+'；优先依据rawDescription/rawTagline而不是旧模型判断，不要复述相对时间口径。')
  except Exception as e:log('Deep research stopped:',type(e).__name__,str(e)[:200]);break
  try:item=d.normalize(result,cat,card,evidence)
  except Exception as e:log('Deep result rejected:',type(e).__name__);continue
  item['id']='deep-'+str(card['id']);item['trendId']=card['id'];item['sourceTrendName']=card['name']
  item['researchDate']=cr.today();item['researchModel']='gpt-6.2-sol';item['sourceRadarGeneratedAt']=radar.get('generatedAt')
  research['trends'].append(item);research['researchDate']=cr.today();cr.save(cr.STATE/'deep.json',research)
  card['deepResearchId']=item['id'];made+=1
 cr.save(cr.STATE/'radar.json',radar);return made
def publish(cr,base,pool,summary):
 snap={n:(cr.STATE/n).read_bytes() for n in STATE_FILES if (cr.STATE/n).exists()}
 local={str(p['sourceProductId']):{k:p.get(k) for k in LLM_FIELDS} for p in pool if p.get('researchStatus')=='llm'}
 for attempt in range(4):
  git('fetch','origin','main')
  remote=git('rev-parse','origin/main').stdout.strip()
  if remote!=base:
   log('Cloud state changed during analysis; overlaying results onto',remote[:7])
   git('reset','--hard','origin/main');base=remote
   newer=cr.load(cr.STATE/'products.json.gz',[])
   for p in newer:
    x=local.get(str(p['sourceProductId']))
    if x and p.get('researchStatus')!='llm':p.update(x)
   cr.save(cr.STATE/'products.json.gz',newer)
   for n,b in snap.items():(cr.STATE/n).write_bytes(b)
  git('add','cloud_state')
  if git('diff','--cached','--quiet',check=False).returncode:
   git('commit','-m','Local gateway analysis: '+summary+' [skip ci]')
  if git('push','origin','HEAD:main',check=False).returncode==0:return True
  time.sleep(20)
 raise RuntimeError('Push failed after retries')
def main():
 lock=open(LOGS/'runner.lock','a+b');lock.seek(0)
 try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
 except OSError:log('Another local analysis run is active; exit');return
 log('=== Local analysis start ===')
 configure_env();wait_cloud_idle()
 dirty=git('status','--porcelain').stdout.splitlines()
 if dirty:
  if any(not line[3:].startswith('cloud_state/') for line in dirty):
   raise RuntimeError('Non-state local edits preserved; manual review required')
  import cloud_radar as recovery
  backup=LOGS/('recovery-'+datetime.now(CST).strftime('%Y%m%d-%H%M%S'))
  shutil.copytree(recovery.STATE,backup)
  saved=recovery.load(recovery.STATE/'products.json.gz',[])
  if recovery.load(backup/'products.json.gz',[])!=saved:raise RuntimeError('Recovery backup verification failed')
  publish(recovery,git('rev-parse','HEAD').stdout.strip(),saved,'recover saved progress before restart')
  log('Saved local progress backed up and synchronized')
 git('fetch','origin','main');git('reset','--hard','origin/main');base=git('rev-parse','HEAD').stdout.strip()
 log('Git startup verified:',base[:12])
 import cloud_radar as cr
 raw=cr.load(cr.STATE/'raw.json.gz',[]);pool=cr.load(cr.STATE/'products.json.gz',[]);scenes=cr.load(cr.STATE/'scenes.json',{'scenes':[]})['scenes']
 before=sum(p.get('researchStatus')=='llm' for p in pool);stages={}
 log('Refreshing trends from saved classifications before backlog processing')
 try:
  cr.trends(raw,pool,scenes);stages['trends']='ok'
  deep_research(cr,pool,raw)
  publish(cr,base,pool,'refresh trends from saved classifications')
  base=git('rev-parse','HEAD').stdout.strip()
  gh('POST','/actions/workflows/'+WORKFLOW+'/dispatches',{'ref':'main','inputs':{'fetch_seconds':'60'}})
 except (cr.BudgetStop,cr.ModelFailure) as e:
  log('Initial trend refresh deferred:',str(e))
 retry_round=0
 while any(p.get('isAI') and p.get('researchStatus')!='llm' and not p.get('classificationReviewStatus') for p in pool):
  prior=sum(p.get('researchStatus')=='llm' for p in pool)
  try:
   cr.classify(raw,pool,scenes);stages['classify']='ok'
  except cr.BudgetStop as e:
   stages['classify']=str(e);log('Daily/monthly budget reached; resume at next scheduled run');break
  except cr.ModelFailure as e:
   stages['classify']=str(e)
  cr.save(cr.STATE/'products.json.gz',pool)
  remaining=sum(bool(p.get('isAI')) and p.get('researchStatus')!='llm' and not p.get('classificationReviewStatus') for p in pool)
  completed=sum(p.get('researchStatus')=='llm' for p in pool)
  cr.save(cr.STATE/'local_analysis_status.json',{'updatedAt':datetime.now(timezone.utc).isoformat(),'stages':dict(stages),'classifiedThisRun':completed-before,'pending':remaining,'running':bool(remaining)})
  log('Classification checkpoint:',completed,'classified;',remaining,'remaining')
  if not remaining:break
  retry_round=0 if completed>prior else retry_round+1
  if retry_round:
   os.environ['RADAR_CLASSIFY_BATCH_SIZE']='1'
   log('Retrying individually to isolate rejected product inputs')
  delay=min(1800,120*2**min(retry_round,4))
  log('Retrying pending classification in',delay,'seconds')
  time.sleep(delay)
 stages.setdefault('classify','ok')
 cr.save(cr.STATE/'products.json.gz',pool)
 classified=sum(p.get('researchStatus')=='llm' for p in pool)-before;log('Classified',classified)
 try:cr.trends(raw,pool,scenes);stages['trends']='ok'
 except (cr.BudgetStop,cr.ModelFailure) as e:stages['trends']=str(e)
 log('Trends stage:',stages['trends'])
 made=deep_research(cr,pool,raw);stages['deep']='new %d'%made
 ledger=cr.load(cr.STATE/'budget.json',{'days':{}});spent=round(ledger.get('days',{}).get(cr.today(),0),2)
 status={'finishedAt':datetime.now(timezone.utc).isoformat(),'stages':stages,'classifiedThisRun':classified,'deepThisRun':made,'reservedRmbToday':spent,'pending':sum(p.get('isAI') and p.get('researchStatus')!='llm' for p in pool)}
 cr.save(cr.STATE/'local_analysis_status.json',status);log('Status',json.dumps(status,ensure_ascii=False))
 publish(cr,base,pool,'classified %d, deep %d'%(classified,made))
 gh('POST','/actions/workflows/'+WORKFLOW+'/dispatches',{'ref':'main','inputs':{'fetch_seconds':'900'}})
 log('Pushed and triggered cloud rebuild/publish. Done.')
if __name__=='__main__':
 try:main()
 except Exception as e:log('FAILED:',type(e).__name__,str(e)[:500]);raise SystemExit(1)
