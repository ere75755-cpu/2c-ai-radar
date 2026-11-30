"""Unlimited qualified pool, time-bounded research scope, explicit exclusion audit."""
import json,re,os
from pathlib import Path
from datetime import datetime,timezone,timedelta
BASE=Path(__file__).resolve().parents[1];DATA=BASE/'data'
def build_candidates(pool,taxonomy,as_of=None):
 today=as_of or datetime.now(timezone.utc).date();start=today-timedelta(days=30)
 reasons={};eligible=[];seen=set()
 for p in sorted(pool,key=lambda p:(str(p.get('launchDate','')),int(p.get('phVotes') or 0)),reverse=True):
  reason=None
  if p.get('isAI') is False:reason='explicit_non_ai'
  elif p.get('researchStatus')!='llm':reason='awaiting_classification'
  elif p.get('isAI') is not True:reason='ai_not_established'
  elif p.get('productType') not in ('consumer','prosumer') or float(p.get('consumerRelevance') or 0)<3:reason='outside_consumer_scope'
  elif p.get('verificationStatus')=='needs_verification' or p.get('trendEvidenceEligible') is False:reason='needs_verification'
  elif float(p.get('researchPriority') or 0)<3:reason='priority_below_3'
  name=re.sub(r'[^\w\u4e00-\u9fff]+','',str(p.get('name','')).casefold())
  key=name or str(p.get('sourceProductId',p.get('id')))
  if reason:reasons[reason]=reasons.get(reason,0)+1;continue
  if key in seen:reasons['repeated_name']=reasons.get('repeated_name',0)+1;continue
  seen.add(key);eligible.append(p)
 recent=[]
 for p in eligible:
  try:d=datetime.fromisoformat(str(p.get('launchDate',''))[:10]).date()
  except ValueError:continue
  if start<=d<=today:recent.append(p)
 recent.sort(key=lambda p:(str(p.get('sceneId')),str(p.get('sourceProductId'))))
 result={'asOf':today.isoformat(),'windowStart':start.isoformat(),'poolCount':len(pool),'eligibleCount':len(eligible),'recentCount':len(recent),'excluded':reasons,'eligibleIds':[str(p['sourceProductId']) for p in eligible],'recentIds':[str(p['sourceProductId']) for p in recent],'policy':'已分析AI；consumer/prosumer；消费相关性>=3；研究优先级>=3；排除待核实；按规范化名称合并重复发布；候选不限额；趋势分析最近30天。','independenceNote':'名称去重不能证明团队独立；别名与重复发布仍可能漏合并。'}
 temp=DATA/f'candidate_pool.{os.getpid()}.tmp';temp.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(DATA/'candidate_pool.json')
 return result,recent
if __name__=='__main__':
 p=json.loads((DATA/'products_auto.json').read_text(encoding='utf-8'));print({k:v for k,v in build_candidates(p,[])[0].items() if not k.endswith('Ids')})
