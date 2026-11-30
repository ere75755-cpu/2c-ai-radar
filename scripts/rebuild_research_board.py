from pathlib import Path
import json
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'site';OUT.mkdir(exist_ok=True);DATA=ROOT/'data'
load=lambda p:json.loads(p.read_text(encoding='utf-8-sig'))
pool=load(DATA/'products_auto.json');taxonomy=load(DATA/'scenes.json')['scenes'] if (DATA/'scenes.json').exists() else load(ROOT/'config/scenes.json')['scenes']
from research_candidate_pool import build_candidates
candidate_audit,_=build_candidates(pool,taxonomy)
for p in pool:
 if p.get('researchStatus')=='rules':
  p['sceneId']=None;p['sceneConfidence']=0;p['classificationState']='pending' if p.get('isAI') else 'non_ai'
 else:p['classificationState']='classified'
# Rendering must not overwrite a classification worker's newer product pool.
html=(ROOT/'templates/index.html').read_text(encoding='utf-8-sig')
# Separate localStorage namespace: preserve the user's original manual workspace.
import re
html=re.sub(r'(["\'])(aiRadar[^"\']+)\1',lambda m:m[1]+'researchBoard20261126_'+m[2]+m[1],html)
# Persist annotations only; the full PH snapshot exceeds browser storage limits.
product_init='let products=JSON.parse(localStorage.getItem("researchBoard20261126_aiRadarProductsV23")||"null")||defaultProducts;'
html=html.replace(product_init,'''const storedProducts=JSON.parse(localStorage.getItem("researchBoard20261126_aiRadarProductsV23")||"null")||[];
let products=snapshotData['products_auto.json'].map(p=>({...p}));
const currentById=new Map(products.map(p=>[String(p.sourceProductId||p.id),p]));
for(const old of storedProducts){const p=currentById.get(String(old.sourceProductId||old.id));if(p){for(const k of ['starred','teamNote','researchPriorityManual','researchWhyManual'])if(old[k]!==undefined)p[k]=old[k];if(old.researchPriorityManual)p.researchPriority=old.researchPriority;if(old.researchWhyManual)p.researchWhy=old.researchWhy;}else if(!old.sourceProductId)products.push(old);}
function researchStoredAnnotations(){return products.filter(p=>!p.sourceProductId||p.starred||p.teamNote||p.researchPriorityManual||p.researchWhyManual).map(p=>!p.sourceProductId?p:({id:p.id,sourceProductId:p.sourceProductId,starred:p.starred,teamNote:p.teamNote,researchPriorityManual:p.researchPriorityManual,researchWhyManual:p.researchWhyManual,researchPriority:p.researchPriority,researchWhy:p.researchWhy}));}
''')
html=re.sub(r'(localStorage\.setItem\("researchBoard20261126_aiRadarProducts[^"\n]*",)JSON\.stringify\(products\)',r'\1JSON.stringify(researchStoredAnnotations())',html)
scene_defaults=[dict(id=s['sceneId'],domain=s['domain'],scene=s['scene'],need=s['need'],task=s['tasks'],ai=s.get('aiAdvantage'),freq=s.get('frequency'),heat=None,biz='待研究',opp=s.get('configurationSource','恢复项目已有场景配置；市场规模待补证据')) for s in taxonomy]
html=html.replace('const defaultScenes=[];', 'const defaultScenes='+json.dumps(scene_defaults,ensure_ascii=False).replace('<','\\u003c')+';')
scene_init='let scenes=JSON.parse(localStorage.getItem("researchBoard20261126_aiRadarScenesV8")||"null")||defaultScenes;'
html=html.replace(scene_init,scene_init+'\nfor(const s of defaultScenes){if(!scenes.some(x=>String(x.id)===String(s.id)))scenes.push({...s});}')
html=html.replace('populationM:100,incidence:20,aiPenetration:20,model:"用户付费",monetization:300,tamYi:1.2,notes:"新增场景默认值",detail:{paidRate:20,arppu:1500}', 'populationM:null,incidence:null,aiPenetration:null,model:"用户付费",monetization:null,tamYi:null,notes:"待补市场规模依据；未纳入优先级",detail:{paidRate:0,arppu:0}')
start=html.index('function priorityScore(s){');end=html.index('function priorityRanking()',start)
html=html[:start]+'''function priorityScore(s){
  if(s.ai==null||s.freq==null)return 0;
  const w=priorityWeights;let total=0,sum=0;
  const add=(v,weight)=>{if(v!=null&&Number.isFinite(Number(v))){sum+=Number(v)*weight;total+=weight;}};
  add(s.ai,w.ai);add(s.freq,w.freq);add(taskCoverageScore(s),w.task);
  if(getMarketRow(s.id)?.populationM!=null)add(normalizedTam(getTam(s.id)),w.tam);
  if(s.heat!=null)add(effectiveHeat(s),w.heat);
  return total?sum/total*20:0;
}
'''+html[end:]
html=html.replace('const raw=filteredScenes();','const raw=filteredScenes().filter(s=>s.ai!=null&&s.freq!=null);')
html=html.replace('x.tier=pct<=tierThresholds.s?', 'x.tier=(x.s.ai==null||x.s.freq==null)?"待评估":pct<=tierThresholds.s?')
html=html.replace('${x.score.toFixed(1)}','${x.s.ai==null||x.s.freq==null?"待评估":x.score.toFixed(1)}')
html=html.replace('${getTam(s.id).toFixed(1)}亿','${getMarketRow(s.id)?.populationM==null?"待补依据":getTam(s.id).toFixed(1)+"亿"}')
html=html.replace('value="${s.ai}"','value="${s.ai??""}"').replace('value="${s.freq}"','value="${s.freq??""}"')
html=html.replace('${s.ai}/5','${s.ai==null?"待评估":s.ai+"/5"}').replace('${s.freq}/5','${s.freq==null?"待评估":s.freq+"/5"}')
html=html.replace('const kids=rs.map(({s,r})=>`<tr data-market-scene=', '''const kids=rs.map(({s,r})=>r.populationM==null?`<tr data-domain-group="${groupId}" style="display:none"><td>${s.domain}</td><td>${s.scene}</td><td colspan="9">市场规模待补证据，暂不参与优先级；未使用预设人口或付费假设。</td></tr>`:`<tr data-market-scene=''')
html=html.replace('function renderAll(){ensureMarketRows();renderFilters();renderKPIs();renderMap();renderHeat();renderTable();renderMarket();renderPriority();renderProductScan()}', 'function renderAll(){ensureMarketRows();renderFilters();renderKPIs();renderMap();renderHeat();renderTable();renderMarket();renderPriority();renderProductScan();if(marketSizing.every(r=>r.populationM==null)){marketTotalTam.textContent="待补证据";marketTopTam.textContent="待补证据";marketTopScene.textContent="暂无可比测算";marketSceneCount.textContent="0";}}')
helpers='''
let researchPage=1, researchFilterKey='';
const researchPageSize=50;
function researchStage(p){return p.researchStatus==='llm'?'classified':p.isAI===false?'non_ai':'pending'}
function researchScene(p){
 if(p.verificationStatus==='needs_verification')return {domain:'待核实',scene:'AI硬件 · 身份与能力待核实'};
 if(researchStage(p)!=='classified')return {domain:'待分类',scene:'待分类'};
 if(p.isAI===false)return {domain:'非AI产品',scene:'不适用'};
 if(p.sceneId==null&&['enterprise','developer'].includes(p.productType))return {domain:'企业与开发者工具',scene:'不适用消费场景'};
 return researchTaxonomy.find(s=>String(s.sceneId)===String(p.sceneId))||{domain:'待确认新场景',scene:'需人工确认'};
}
function changeResearchPage(delta){researchPage+=delta;renderProductScan();document.getElementById('researchPager')?.scrollIntoView({block:'center'});}
'''
html=html.replace('function renderProductScan(){',helpers+'\nfunction renderProductScan(){',1)
html=html.replace('const rs=aiResearchPayload?.trends||[];', 'const rs=aiResearchPayload?.trends||[];const exact=rs.find(r=>r.id===t.deepResearchId||r.sourceTrendName===t.name);if(exact)return exact;')
a=html.index('function renderProductScan(){');b=html.index('function toggleSection(',a);chunk=html[a:b]
chunk=chunk.replace('const ds=[...new Set(scenes.map(s=>s.domain))].sort();',"const ds=[...new Set(researchTaxonomy.map(s=>s.domain).concat(['待分类','非AI产品','企业与开发者工具','待确认新场景']))].sort();")
chunk=chunk.replace('const ss=scenes.filter(s=>!domainVal||s.domain===domainVal).map(s=>s.scene).sort();',"const ss=researchTaxonomy.filter(s=>!domainVal||s.domain===domainVal).map(s=>s.scene).concat(!domainVal||domainVal==='待分类'?['待分类']:[]).sort();")
chunk=chunk.replace('const s=scenes.find(x=>String(x.id)===String(p.sceneId))||{domain:"待映射场景",scene:"待映射场景"};','const s=researchScene(p);')
chunk=chunk.replace('  const rows=products.filter(p=>{',"  const stage=document.getElementById('researchStageFilter')?.value||'';\n  const filterKey=JSON.stringify([df,scf,sf,csf,pf,star,q,stage]);if(filterKey!==researchFilterKey){researchPage=1;researchFilterKey=filterKey;}\n  const rows=products.filter(p=>{\n    if(stage==='consumer'){if(researchStage(p)!=='classified'||!p.isAI||Number(p.consumerRelevance||0)<3)return false;}else if(stage && researchStage(p)!==stage)return false;")
chunk=chunk.replace('  const mentionIndex=aiBuildTrendMentionIndex();', '''  const totalPages=Math.max(1,Math.ceil(rows.length/researchPageSize));researchPage=Math.max(1,Math.min(researchPage,totalPages));
  const pager=document.getElementById('researchPager');
  if(pager)pager.innerHTML=`<button onclick="changeResearchPage(-1)" ${researchPage===1?'disabled':''}>上一页</button> <span>第 ${researchPage} / ${totalPages} 页 · 匹配 ${rows.length} 条 · 每页 ${researchPageSize} 条</span> <button onclick="changeResearchPage(1)" ${researchPage===totalPages?'disabled':''}>下一页</button>`;
  const mentionIndex=aiBuildTrendMentionIndex();''')
chunk=chunk.replace('productScanTable.innerHTML=rows.map(p=>{','productScanTable.innerHTML=rows.slice((researchPage-1)*researchPageSize,researchPage*researchPageSize).map(p=>{')
chunk=chunk.replace('当前显示 ${rows.length} 个产品 / 总计 ${products.length} 个','筛选匹配 ${rows.length} 个产品 / 加载 ${products.length} 个')
chunk=chunk.replace('      <td><select onchange="updateProductPriority', '''      <td>${researchStage(p)==='classified'?'模型已分析':researchStage(p)==='pending'?'待模型分类':'规则判定非AI'}</td>
      <td><select onchange="updateProductPriority''')
chunk=chunk.replace('<td>${p.foundedDate||"待核实"}</td>','')
chunk=chunk.replace('${p.pattern||"待归纳"}','${p.pattern||"待模型提炼"}')
chunk=chunk.replace("if(stage==='consumer'){if(","if(stage==='verification'){if(p.verificationStatus!=='needs_verification')return false;}else if(stage==='consumer'){if(p.verificationStatus==='needs_verification'||")
chunk=chunk.replace('<td><span class="tag">${p.pattern||"待模型提炼"}</span></td>', '<td>${p.pattern||"待模型提炼"}<div>${(p.auxiliaryTags||[]).map(t=>`<span class="tag">${aiHtml(t)}</span>`).join(" ")}</div>${p.reviewNote?`<small>${aiHtml(p.reviewNote)}</small>`:""}</td>')
html=html[:a]+chunk+html[b:]
html=html.replace('<th>产品</th><th>研究优先级</th>','<th>产品</th><th>处理状态</th><th>研究优先级</th>')
html=html.replace('<th>成立时间</th>','')
html=html.replace('<input id="scanSearch"', '<select id="researchStageFilter" onchange="renderProductScan()"><option value="consumer">优先看：已分析的2C AI</option><option value="classified">全部模型已分析</option><option value="pending">AI候选 · 待分类</option><option value="">全部已加载产品</option><option value="non_ai">规则判定非AI</option></select><input id="scanSearch"')
html=html.replace('<tbody id="productScanTable">','<tbody id="productScanTable">')
html=html.replace('<option value="classified">全部模型已分析</option>', '<option value="classified">全部模型已分析</option><option value="verification">待核实产品</option>')
html=html.replace('<div id="filteredProductCount"', '<div id="researchPager" style="margin:12px 0;display:flex;gap:10px;align-items:center;flex-wrap:wrap"></div><div id="filteredProductCount"')
a=html.index('function jumpToProduct(productId){');b=html.index('function openMigrationModal(',a);chunk=html[a:b]
chunk=chunk.replace("'productStarFilter','scanSearch'","'productStarFilter','scanSearch','researchStageFilter'")
chunk=chunk.replace('    renderProductScan();',"    const target=products.find(p=>String(p.id)===String(productId));\n    const search=document.getElementById('scanSearch');if(search&&target)search.value=target.name;\n    researchPage=1;renderProductScan();")
html=html[:a]+chunk+html[b:]
html=html.replace('if(rp.isAI===false){skipped++;continue}', '// Load all records so the status filter can inspect non-AI decisions too.')
# Refresh automatic classifications without changing manual annotations.
html=html.replace('const refresh=["sourceProductId"','const refresh=["auxiliaryTags","reviewNote","verificationStatus","trendEvidenceEligible","classificationReviewStatus","classificationReviewSource","classificationReviewDate","sceneId","researchStatus","researchModel","classificationState","pattern","inspiration","consumerRelevance","sourceProductId"')
# Independent preview starts directly on research product view.
html=html.replace('</body>',"<script>window.addEventListener('load',()=>showTab('products'));</script></body>")
payload={n:load(DATA/n) for n in ['products_auto.json','scan_status.json','trend_radar.json','trend_deep_research.json']}
packed=json.dumps(payload,ensure_ascii=False).replace('<','\\u003c');tax=json.dumps(taxonomy,ensure_ascii=False).replace('<','\\u003c')
bootstrap='<script>const researchTaxonomy='+tax+';const snapshotData='+packed+';const networkFetch=window.fetch.bind(window);window.fetch=async function(url,options){const key=String(url).split("/").pop().split("?")[0];if(Object.prototype.hasOwnProperty.call(snapshotData,key))return new Response(JSON.stringify(snapshotData[key]),{status:200,headers:{"Content-Type":"application/json"}});return networkFetch(url,options)};</script>'
html=html.replace('<head>','<head>'+bootstrap,1)
html=html.replace('<head>','<head><script>const researchCandidateAudit='+json.dumps(candidate_audit,ensure_ascii=False).replace('<','\\u003c')+';</script>',1)
archive_path=ROOT/'cloud_state/history.json'
if archive_path.exists():
 html=html.replace('<head>','<head><script>const historicalTrendSnapshot='+json.dumps(load(archive_path),ensure_ascii=False).replace('<','\\u003c')+';</script>',1)
history=load(ROOT/'data/trend_radar.json')
html=html.replace('<head>', '<head><script>const radarHistoryMetadata='+json.dumps({k:history.get(k) for k in ['generatedAt','candidateProductCount']})+';</script>',1)
counts={s:sum(p['classificationState']==s for p in pool) for s in ['classified','pending','non_ai']}
banner=f'<div style="padding:16px;background:#fff4cc;color:#553b00">研究看板 · 已恢复72个原有场景，补充{len(taxonomy)-72}个场景 · 模型已分析 {counts["classified"]} · AI候选待分类 {counts["pending"]} · 规则非AI {counts["non_ai"]}。总览地图仅显示已有AI优势和频次评分的场景；场景优先级为已有维度的初筛，缺少的市场规模与热度不计分，新场景评分待评估。数据截至日期与分析状态见趋势雷达；预算不足或请求失败时保留上次分析。Pattern是模型根据PH资料归纳，价格和用户效果未独立核实。</div>'
html=html.replace('<main>','<main>'+banner,1)
html=html.replace('未进行账号实测；PH 数据是供给侧信号', '未进行账号实测；PH 数据是供给侧信号')
html=html.replace('研究日期：${aiHtml(t.researchDate', '研究模型：${aiHtml(t.researchModel||"历史整理，未记录模型")}。研究日期：${aiHtml(t.researchDate')

method_note='<details style="margin:12px 0;padding:12px;border:1px solid #ccd8e8;border-radius:10px"><summary>如何理解 Signal、趋势阶段与新旧趋势</summary><p>Signal 仅衡量 Product Hunt 供给侧证据，不是需求、留存或商业成功评分。近期=雷达生成时距产品发布日期0–45天；前期=46–90天。</p><p>1分：至多1个证据产品。2分：2个产品但并非都在近期，或3–4个产品缺少近期连续证据。3分：近期多个产品或跨期连续出现；5个以上但近期较弱也为3分。4分：至少5个产品，且近期至少2个，或近90天至少4个。5分暂不使用，留待外部需求验证。</p><p>Emerging：多个产品，但不满足持续、加速或降温条件。Continuing：近期和更早窗口都有产品。Accelerating：近期≥2、前期≥1且近期数量更多。Cooling：近期没有产品，前期及更早至少2个。单个产品标为 Frontier signal。</p><p>状态仅描述所选证据产品的发布时间分布，不能推断真实市场增长或衰退；补抓不完整时可能低估近期证据。历史沿用卡片未重新计算，不能当作当前趋势结论。新增识别只表示相对上期首次被雷达识别，并非产品模式首次诞生。</p></details>'
html=html.replace('<div id="aiAutoTrendRadar">',method_note+'<div id="aiAutoTrendRadar">',1)
html=html.replace('<div class="ai-trend-title">${aiHtml(t.name)}</div>', '<div style="font-size:12px;color:#667085">${t.historicalCarryForward?"历史沿用 · 尚未重算":t.changeFromPrevious==="newly_detected_in_radar"?"本轮新增识别":t.changeFromPrevious==="continued_in_radar"?"本轮再次识别":"样本分析"} · 数据批次 ${aiHtml((t.sourceRadarAt||aiTrendPayload.generatedAt||"").slice(0,10))}</div><div class="ai-trend-title">${aiHtml(t.name)}</div>')
html=html.replace('<div id="researchPager"', '<div style="font-size:12px;color:#667085">排序：研究优先级从高到低，同级按抓取日期从新到旧；抓取日期不等于发布日期。</div><div id="researchPager"')

radar_start=html.index('function aiTrendGroups(){');radar_end=html.index('function aiList(',radar_start)
html=html[:radar_start]+(ROOT/'scripts/trend_dashboard.js').read_text(encoding='utf-8')+'\n'+html[radar_end:]
if load(DATA/'scan_status.json').get('backfillComplete'):
 html=html.replace('数据截至日期与分析状态见趋势雷达；预算不足或请求失败时保留上次分析。','历史补抓已完成至11月25日；分类持续推进，趋势仍依据旧批次和部分样本。')
import os
temp=OUT/f'index.{os.getpid()}.tmp.html';temp.write_text(html,encoding='utf-8');temp.replace(OUT/'index.html');print('Corrected scene fallback, embedded taxonomy, added status filter and 50-row pagination.',counts)
