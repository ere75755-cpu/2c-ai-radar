function aiTrendGroups(){
 const f=aiTrendPayload?.focusTrends||{};
 return [['Global · 综合趋势',aiTrendPayload?.trends||[]],['Travel · 旅行',f.travel||[]],['Health · 医疗健康',f.health||[]],['Finance · 金融',f.finance||[]],['Law · 法律',f.law||[]]];
}
function aiResearchForTrend(t){
 // Shared products alone do not establish that a research report covers this trend.
 return (aiResearchPayload?.trends||[]).find(r=>r.id===t.deepResearchId||r.sourceTrendName===t.name)||null;
}
const radarDisclosureState=new Map();
const radarEvidenceByName=new Map();
function openTrendEvidence(name){
 document.getElementById('radarEvidenceModal')?.remove();
 const modal=document.createElement('div');modal.id='radarEvidenceModal';modal.className='modal show';
 modal.innerHTML=`<div class="modal-box wide"><button class="secondary" onclick="document.getElementById('radarEvidenceModal').remove()">关闭</button><h3>${aiHtml(name)}</h3>${radarEvidenceByName.get(name)||'暂无依据'}</div>`;
 modal.onclick=e=>{if(e.target===modal)modal.remove();};document.body.appendChild(modal);
}
function radarRemember(el){radarDisclosureState.set(el.dataset.radarKey,el.open);}
function radarDetail(key,title,body,initial=false){
 const open=radarDisclosureState.has(key)?radarDisclosureState.get(key):initial;
 return `<details data-radar-key="${aiHtml(key)}" ${open?'open':''} ontoggle="radarRemember(this)" style="margin:12px 0;border:1px solid #d4dfed;border-radius:12px;padding:14px"><summary style="cursor:pointer;font-weight:700">${title}</summary>${body}</details>`;
}
function radarProductEvidence(p){
 return `<li>${aiTrendProductChip(p.name)} · 发布 ${aiHtml(p.launchDate||'日期缺失')} · PH ${Number(p.phVotes)||0} 票 / ${Number(p.phComments)||0} 评论<p>${aiHtml(p.intro||'简介待补')}</p></li>`;
}
function renderAutoTrendRadar(){
 const el=document.getElementById('aiAutoTrendRadar');if(!el)return;
 if(!aiTrendPayload){el.innerHTML='尚未读取趋势文件。';return;}
 const groups=aiTrendGroups(),all=groups.flatMap(x=>x[1]).filter(t=>!t.hidden);
 const byName=new Map(products.map(p=>[aiNameKey(p.name),p]));
 const evidenceNames=new Set(all.flatMap(t=>t.products||t.anchorProducts||[]).map(aiNameKey));
 const candidates=products.filter(p=>p.researchStatus==='llm'&&p.isAI&&['consumer','prosumer'].includes(p.productType)&&Number(p.consumerRelevance)>=3&&Number(p.researchPriority)>=3&&p.verificationStatus!=='needs_verification'&&p.trendEvidenceEligible!==false);
 const covered=candidates.filter(p=>evidenceNames.has(aiNameKey(p.name)));
 const missing=candidates.filter(p=>!evidenceNames.has(aiNameKey(p.name))).sort((a,b)=>(Number(b.phVotes)||0)-(Number(a.phVotes)||0)||(Number(b.phComments)||0)-(Number(a.phComments)||0));
 const done=all.filter(aiResearchForTrend).length;
 const cloudStatus=snapshotData['scan_status.json']||{};
 const history=aiTrendPayload.selectionAudit||typeof radarHistoryMetadata==='undefined'?null:radarHistoryMetadata;
 const audit=aiTrendPayload.selectionAudit;
 const poolAudit=typeof researchCandidateAudit==='undefined'?null:researchCandidateAudit;
 const historyCount=all.filter(t=>t.historicalCarryForward).length;
 const provenance=history?`历史批次（${aiHtml(history.generatedAt.slice(0,10))}）：从 ${history.candidateProductCount} 个去重候选分析，当前沿用 ${historyCount} 条；增量批次：${Number(aiTrendPayload.candidateProductCount)||'未记录'} 个候选，当前保留 ${all.filter(t=>!t.historicalCarryForward&&!t.analysisBatch).length} 条。两批候选可能重叠，不能直接相加。当前趋势共引用 ${evidenceNames.size} 个不同产品名称。`:'';
 let html=`<div style="padding:14px;background:#fff4cc;border-radius:12px"><b>当前为候选产品信号，不是已验证的市场趋势</b><p>${all.length} 条趋势，${done} 条已有对应深研，${all.length-done} 条待补。未完成深研不会自动等待新产品，也不会自动生成；此前按批次优先处理部分趋势。</p><p>雷达批次：${aiHtml(aiTrendPayload.generatedAt||'未记录')}；${provenance}产品池增长不等于趋势已重新聚合。</p><p>当前已分析的消费级 AI 候选 ${candidates.length} 个，其中 ${covered.length} 个名称出现在当前趋势证据中，${missing.length} 个未关联。仅按名称匹配，别名和重复发布可能影响计数；这不是全市场覆盖率。</p></div>`;
 if(audit)html=`<div style="padding:14px;background:#eef5ff;border-radius:12px"><b>近期业务重点 · 最多8条AI趋势</b><p>本批 ${audit.eligibleCount} 个合格候选，最近30天 ${aiTrendPayload.candidateProductCount} 个全部分批参与分析；不限制候选总量。${poolAudit?`当前候选池随分类增至 ${poolAudit.eligibleCount} 个，其中近30天 ${poolAudit.recentCount} 个；新增候选尚需下批趋势分析。`:''}</p><p>模型 ${aiHtml(aiTrendPayload.model)} · ${aiHtml(aiTrendPayload.generatedAt)} · 本批 ${all.length} 条重点趋势。通常至少3个AI产品呈现共同机制；2个产品需至少一个PH票数≥100并作为较弱证据。票数不是榜单排名。</p><p>PH完整抓取水位：${aiHtml(snapshotData['scan_status.json']?.completeThrough||'未记录')}；未分类产品、缺少原文证据的产品及PH站外产品未覆盖。深研与趋势批次分开，历史深研保留在归档中。</p></div>`;
 html+=radarDetail('method','如何判断趋势是否合理？',`<ol><li>共同机制：是否解决相同用户任务，且输入、处理过程、结果有可比性？同属“AI”或同一行业不够。</li><li>独立证据：是否来自多个独立产品，而不是同一产品改名、重复发布或同一团队的多个页面？当前独立性仍需核验。</li><li>时间证据：按发布日期对比不同时间窗口。PH投票衡量站内关注，不等于付费、留存或市场增长。</li><li>反例：哪些产品只具备部分能力？结论是否把“可记录”扩大为“能自动执行”？</li><li>需求验证：还需用户使用、留存、付费和其他来源。深研是分析展开，不自动增加可信度。</li></ol><p>遗漏风险包括：旧雷达抽样、尚未分类产品、规则误判非AI、分类与产品别名、PH站外产品。以下热门候选是重新聚合的复核入口，不会自动被认定为趋势。</p>`);
 groups.forEach(([label,ts],gi)=>{
  const visible=ts.filter(t=>!t.hidden);
  let body=visible.map(t=>{
   const report=aiResearchForTrend(t),names=[...new Set(t.products||t.anchorProducts||[])];
   const evidence=names.map(n=>{const p=byName.get(aiNameKey(n));return p?radarProductEvidence(p):`<li>${aiHtml(n)} · 当前产品池未匹配到记录</li>`;}).join('');
   const reasons=t.transferMechanism||t.userNeed||t.desc||'尚未提供具体归类依据';
   const detail=`<p>证据批次：${aiHtml(t.sourceRadarAt||aiTrendPayload.generatedAt||'未记录')}。${t.analysisBatch?"阶段与分数按本类本批候选计算；非全市场结论。":"以下阶段与分数未按今日全量产品重新计算。"} 分析模型：${aiHtml(t.researchModel||aiTrendPayload.model||"未记录")}。</p><p>${aiHtml(t.businessTakeaway||t.desc||'')}</p><p><b>归为一组的依据：</b>${aiHtml(reasons)}</p><p>${aiHtml(t.desc||'')}</p><p><b>信号依据：</b>${aiHtml(t.signalBasis||'未记录')}</p><p><b>阶段依据：</b>${aiHtml(t.statusBasis||'未记录')}</p><p><b>待验证：</b>${aiHtml((t.validationNeeded||[]).join('；')||'产品独立性、能力边界及真实需求仍待核实。')}</p><h4>证据产品（${names.length} 个名称，未经独立性复核）</h4><ul>${evidence}</ul><p>${report?`<button onclick="openAutoDeepResearch('${aiHtml(report.id)}')">查看对应深研</button>`:'待补深研：尚未排入已完成批次，不表示证据不够或正在自动等待。'}</p>`;
   const quoted=(t.aiEvidence||[]).map(e=>`<li><b>${aiHtml(e.aiMechanism||'')}</b><blockquote>${aiHtml(e.quote||'')}</blockquote><small>PH产品ID ${aiHtml(e.id)}</small></li>`).join('');
   radarEvidenceByName.set(t.name,detail+(quoted?'<h4>具体AI功能的PH原文依据</h4><ul>'+quoted+'</ul>':''));
   return `<div class="ai-trend-card ${report?'has-research':''}"><div class="ai-trend-meta"><span class="ai-trend-tag">${aiHtml(t.status||'观察中')}</span><span>Signal ${aiHtml(t.signalStrength||'?')}/5</span>${(t.products||[]).length===2?'<span class="ai-trend-tag">证据较少</span>':''}${report?'<span class="ai-trend-tag">Deep Research V2</span>':''}</div><div style="font-size:12px;color:#667085">${t.historicalCarryForward?'历史沿用 · 尚未重算':'样本分析'} · ${aiHtml((t.sourceRadarAt||aiTrendPayload.generatedAt||'').slice(0,10))}</div><div class="ai-trend-title">${aiHtml(t.name)}</div><div class="ai-trend-desc">${aiHtml(t.businessTakeaway||t.desc||t.userNeed||'')}</div><div class="ai-trend-products">${(t.anchorProducts?.length?t.anchorProducts:names).slice(0,5).map(aiTrendProductChip).join('')}</div><div class="ai-trend-actions">${report?`<button class="ai-research-link" onclick="openAutoDeepResearch('${aiHtml(report.id)}')">查看深度研究 ↗</button>`:'<span class="ai-trend-muted">尚未完成深度研究</span>'}<button class="secondary" onclick="openTrendEvidence(${aiHtml(JSON.stringify(t.name))})">查看证据与依据</button></div></div>`;
  }).join('');
  body=body?'<div class="ai-trend-grid">'+body+'</div>':'';
  const area=['global','travel','health','finance','law'][gi];
  const batch=aiTrendPayload.sectionAnalysis?.[area];
  if(batch)body=`<p class="ai-trend-muted">本类分析：${aiHtml(batch.model)} · ${batch.candidateProductCount} 个候选 · ${aiHtml(batch.generatedAt.slice(0,10))}。${aiHtml(batch.selection||'')}</p>`+body;
  html+=radarDetail('group:'+gi,`${aiHtml(label)} · ${visible.length} 条趋势`,body||'<p>本轮未选入重点趋势；不表示该领域没有AI产品。候选和原文留存供复核，不为填满类目强行归纳。</p>',true);
 });
 html+=radarDetail('uncovered','未关联当前趋势的热门候选 · 按PH票数排序（前20）',`<p>这是审查遗漏的候选列表，不能据此证明新趋势；尚未分类的产品未包含在此列表。</p><ul>${missing.slice(0,20).map(radarProductEvidence).join('')}</ul>`);
 const watch=aiTrendPayload.watchlist||[];
 html+=radarDetail('watch','Watchlist · 持续观察 '+watch.length+' 条',watch.map(t=>`<p><b>${aiHtml(t.name)}</b> ${aiHtml(t.reason||'')}</p><div>${(t.products||[]).map(aiTrendProductChip).join(' ')}</div>`).join(''));
 if(audit){
  const hot=aiTrendPayload.productSignals||[];
  html+=radarDetail('priority-products','近期重点产品 · PH热度前10（不是榜单名次）','<p>单个产品值得关注不等于形成趋势；这里按本批合格候选的PH票数排序。</p><ul>'+hot.map(p=>`<li>${aiTrendProductChip(p.name)} · ${Number(p.votes)||0} 票 · ${aiHtml(p.date||'')}</li>`).join('')+'</ul>',true);
  if(typeof historicalTrendSnapshot!=='undefined'){
   const old=(historicalTrendSnapshot.trends||[]).concat(Object.values(historicalTrendSnapshot.focusTrends||{}).flat()).filter(t=>!['从描述问题到联系律师','把账单或拒赔材料转成对外请求草稿'].includes(t.name));
   html+=radarDetail('archive','历史趋势与深研归档 · 不计入本期重点',old.map(t=>{const r=aiResearchForTrend(t);return `<p>${aiHtml(t.name)} ${r?`<button onclick="openAutoDeepResearch('${aiHtml(r.id)}')">历史深研</button>`:'未做深研'}</p>`;}).join(''));
  }
 }
 html='<p>每日任务更新时间：'+aiHtml(cloudStatus.updatedAt||'未记录')+' · 已分类 '+Number(cloudStatus.analyzed||0)+' · 待分类 '+Number(cloudStatus.pending||0)+'</p>'+html;
 el.innerHTML=html;
 const status=document.getElementById('aiTrendStatus');if(status)status.textContent=`${all.length} 条候选趋势 · ${done} 篇对应深研 · 法律趋势已纳入 · ${audit?"已按本批合格近期候选重算":"雷达尚未按全量数据重算"}`;
 renderProductScan();
}
