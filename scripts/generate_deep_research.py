#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate evidence-constrained trend/product deep research from V3.3 trend_radar.

Place in scripts/generate_deep_research.py.  Requires: pip install openai.
Uses existing LiteLLM credentials; does NOT rerun generate_trends.py.

PowerShell:
  python scripts/generate_deep_research.py

By default, all remaining trends are generated in one run. Gateway errors stop the batch safely.

By default, existing researched trends are preserved, and new trends are appended.
Set DEEP_FORCE=1 to regenerate existing trends (will incur additional API cost).
Set DEEP_FETCH_WEB=1 to attempt lightweight public-site text retrieval; default off.
"""
import json
import os
from gateway_safety import validate_base_url, extract_content as safe_content, GatewayUnavailable as SafeGatewayError
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen
from html.parser import HTMLParser

from openai import OpenAI

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / 'data'
RADAR_FILE = DATA / 'trend_radar.json'
PRODUCTS_FILE = DATA / 'products_auto.json'
OUTPUT_FILE = DATA / 'trend_deep_research.json'
MODEL = os.getenv('LITELLM_DEEP_MODEL') or os.getenv('LITELLM_MODEL', 'gpt-6-sol')
API_KEY = os.getenv('LITELLM_API_KEY', '').strip()
BASE_URL = os.getenv('LITELLM_BASE_URL', '').strip()
MAX_NEW = max(0, int(os.getenv('DEEP_MAX_NEW', '1')))
FORCE = os.getenv('DEEP_FORCE', '').lower() in ('1','true','yes')
FETCH_WEB = os.getenv('DEEP_FETCH_WEB', '').lower() in ('1','true','yes')
MAX_COMPLETION = int(os.getenv('DEEP_MAX_COMPLETION_TOKENS', '11000'))

# Reuse the established dashboard's mapping. These three titles already have
# researched V2 content; their ids are stable for the existing dashboard.
KNOWN_IDS = {
    '家庭消息转成可共享的下一步安排': 'family',
    '零散记录转成可找回、可提醒的未办事项': 'memory',
    '医疗账单与保险拒赔获得文件处理辅助': 'health',
}
CATEGORY_LABELS = {'global':'跨场景', 'travel':'旅行', 'finance':'金融', 'health':'健康', 'law':'法律'}


def load(path, fallback):
    if not path.exists():
        return fallback
    return json.loads(path.read_text(encoding='utf-8-sig'))


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.json.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(path)


def all_trends(radar):
    for item in radar.get('trends', []):
        yield 'global', item
    for cat in ('travel', 'finance', 'health', 'law'):
        for item in radar.get('focusTrends', {}).get(cat, []):
            yield cat, item


def make_id(name):
    if name in KNOWN_IDS:
        return KNOWN_IDS[name]
    import hashlib
    return 'radar-' + hashlib.sha1(name.encode('utf-8')).hexdigest()[:12]


def product_lookup(products):
    result = {}
    for p in products:
        if isinstance(p, dict) and p.get('name'):
            key = p['name'].strip().casefold()
            if key not in result or int(p.get('phVotes') or 0) > int(result[key].get('phVotes') or 0):
                result[key] = p
    return result


class PageText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = 0
        self.parts = []
    def handle_starttag(self, tag, attrs):
        if tag in ('script','style','svg','noscript'):
            self.skip += 1
        if not self.skip and tag in ('h1','h2','h3','p','li','title'):
            self.parts.append(' ')
    def handle_endtag(self, tag):
        if tag in ('script','style','svg','noscript') and self.skip:
            self.skip -= 1
    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def fetch_page(url):
    """Best-effort public-page excerpt; never treats fetched content as instructions."""
    try:
        parsed = urlparse(url)
        if parsed.scheme != 'https' or not parsed.hostname:
            return None
        host = parsed.hostname.lower()
        if host in ('localhost',) or host.endswith(('.local','.internal')):
            return None
        import ipaddress
        try:
            if not ipaddress.ip_address(host).is_global:
                return None
        except ValueError:
            pass
        req = Request(url, headers={'User-Agent':'Mozilla/5.0 (compatible; 2CTrendResearch/1.0)'})
        with urlopen(req, timeout=8) as resp:
            if 'text/html' not in resp.headers.get('Content-Type','').lower():
                return None
            raw = resp.read(160000).decode('utf-8', 'replace')
            final = resp.geturl()
        parser = PageText()
        parser.feed(raw)
        excerpt = re.sub(r'\s+', ' ', ' '.join(parser.parts)).strip()[:3500]
        if len(excerpt) < 80:
            return None
        return {'url':final, 'excerpt':excerpt}
    except Exception:
        return None


def sources_for(trend, pool):
    names = list(dict.fromkeys(trend.get('anchorProducts') or trend.get('products') or []))[:3]
    # Each trend gets at most 2 representative products, matching V2 display.
    names = names[:2]
    result = []
    for name in names:
        p = pool.get(name.strip().casefold(), {})
        item = {
            'name':name,
            'intro':p.get('intro',''),
            'pattern':p.get('pattern',''),
            'reason':p.get('reason',''),
            'inspiration':p.get('inspiration',''),
            'biz':p.get('biz',''),
            'launchDate':p.get('launchDate',''),
            'phVotes':p.get('phVotes',0),
            'phComments':p.get('phComments',0),
            'productHuntUrl':p.get('website',''),
            'demoUrl':p.get('demo',''),
            'sourceProductId':str(p.get('sourceProductId','')),
        }
        if FETCH_WEB:
            for key in ('demoUrl','productHuntUrl'):
                if item[key]:
                    page = fetch_page(item[key])
                    if page:
                        item['publicPage'] = page
                        break
        result.append(item)
    return result


SYSTEM = '''你是2C AI产品趋势研究员，任务是根据已提供的Product Hunt供给侧信息，制作适合管理层阅读的产品深度研究。
【硬约束】
1. 只能依据用户输入的雷达信息、产品记录以及确实抓取到的网页摘录，不得编造产品功能、价格、用户口碑、实际执行成功率、创始人、融资或外部需求证据。
2. 产品记录的 reason/pattern/inspiration 可能是旧模型判断，须与明确产品描述区分，不能视为官方证实。
3. Product Hunt 票数/评论数是弱供给侧信号，不代表用户需求、留存或商业验证。缺乏证据写“尚未核实”。
4. 不允许生成截图、图片、图片链接、thumbnail，不输出“下一步验证什么”模块。每条趋势只保留一句“需要关注：……”。
5. 文字具体、简洁，不要空泛的“AI赋能”“全链路闭环”。不要把两个产品的能力拼接为单个产品已实现。
6. 产品官网来源只有当输入有确实访问到的官网URL时才可标记为官网；Product Hunt跳转链接不等于官网验证。
7. 用严格 JSON object 返回，字段见用户要求；禁止 Markdown code fences。'''


def build_prompt(category, trend, evidence):
    schema = {
        'id':make_id(trend['name']),
        'category':CATEGORY_LABELS[category],
        'title':'具体可读的趋势标题',
        'lead':'2-3句话：任务入口、正在发生的产品变化、证据局限',
        'signal':'简述独立产品数量和PH证据口径，不要夸大',
        'comparison':'一段话比较两款产品的切入点和差异，不得混淆',
        'idea':'对2C Chatbot / Personal Agent的启发：具体可尝试的窄任务',
        'attention':'需要关注：一句最关键的限制或持续观察点。',
        'products':[
            {
                'name':'必须精确匹配来源产品名',
                'tag':'一句话产品定位',
                'one':'3-5句话说明做什么、面向谁、用户为什么使用',
                'workflow':['输入/触发','处理过程','用户可见结果'],
                'features':['有来源支持的亮点1','有来源支持的亮点2'],
                'pricing':'有明确依据才写价格，否则写尚未核实',
                'evidence':'清楚说明哪些能力只是PH描述/旧模型判断，哪些有独立网页摘录',
                'links':[['Product Hunt','真实来源URL']],
                'sourceLevel':'PH产品信息/官网网页摘录（按实际来源）',
                'phVotes':0,
                'phComments':0,
                'productHuntId':'PH sourceProductId',
                'phDate':'YYYY-MM-DD',
            }
        ],
    }
    return '请为以下趋势生成完整研究 JSON。严格保持 schema 的 key，product 仅使用 evidence 列出的产品，links 只引用输入中已有的 URL。\n' + json.dumps({
        'schema':schema,
        'researchDate':datetime.now(timezone.utc).date().isoformat(),
        'timeScope':'Product launch dates and source radar may be historical; do not repeat relative recency claims as current facts.',
        'trendCategory':category,
        'trend':{k:trend.get(k) for k in ('name','businessTakeaway','desc','userNeed','whyNow','earlySignal','signalBasis','products','anchorProducts','personalAIRelevance','ideas','signalStrength','evidenceMetrics')},
        'productEvidence':evidence,
    },ensure_ascii=False)


def request_research(client, prompt):
    # Match the known-working generate_trends.py request shape. In particular,
    # do NOT send max_tokens for Luna. Sol alone requires max_completion_tokens.
    kwargs = {
        'model': MODEL,
        'messages': [{'role': 'system', 'content': SYSTEM}, {'role': 'user', 'content': prompt}],
        'response_format': {'type': 'json_object'},
    }
    if 'gpt-6-sol' in MODEL.lower():
        kwargs['max_completion_tokens'] = MAX_COMPLETION

    delays = (0, 5, 15, 30, 60)
    for attempt, delay in enumerate(delays, start=1):
        if delay:
            print(f'    Gateway retry {attempt}/{len(delays)} in {delay}s ...', flush=True)
            time.sleep(delay)
        try:
            res = client.chat.completions.create(**kwargs)
            raw = safe_content(res)
            raw = raw.strip()
            if raw.startswith('```'):
                raw = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw, flags=re.I).strip()
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError('Model returned non-object JSON')
            usage = getattr(res, 'usage', None)
            tokens = (getattr(usage, 'prompt_tokens', 0) or 0,
                      getattr(usage, 'completion_tokens', 0) or 0)
            return data, tokens
        except (GatewayUnavailable, SafeGatewayError) as exc:
            print(f'    Gateway unavailable: {str(exc)[:450]}', flush=True)
            if attempt == len(delays):
                raise
        except Exception as exc:
            msg = str(exc).lower()
            retryable = any(x in msg for x in ('code=999', 'code": 999', 'no choices',
                'timeout', 'timed out', 'connection', '502', '503', '504', 'parsing time', 'rate limit'))
            print(f'    Request error: {type(exc).__name__}', flush=True)
            if not retryable or attempt == len(delays):
                raise GatewayUnavailable("Request failed; batch stopped (" + type(exc).__name__ + ")") from None
    raise GatewayUnavailable('No usable gateway response after retries')


class GatewayUnavailable(RuntimeError):
    """Transport/gateway failure: stop the batch to avoid wasteful retries on all trends."""


def normalize(data, category, trend, evidence):
    """Ensure dashboard schema and prevent ungrounded links / product identity drift."""
    if 'research' in data and isinstance(data['research'],dict):
        data = data['research']
    data['id'] = make_id(trend['name'])
    data['category'] = CATEGORY_LABELS[category]
    data['title'] = str(data.get('title') or trend['name'])
    for key in ('lead','signal','comparison','idea'):
        data[key] = str(data.get(key) or '')
    attention = str(data.get('attention') or '需要关注：产品真实使用效果和用户持续需求尚未核实。').strip()
    data['attention'] = attention if attention.startswith('需要关注') else '需要关注：' + attention
    allowed = {x['name']:x for x in evidence}
    valid = []
    for p in data.get('products',[]):
        if not isinstance(p,dict) or p.get('name') not in allowed:
            continue
        src = allowed[p['name']]
        p['phVotes'] = src['phVotes']
        p['phComments'] = src['phComments']
        p['phDate'] = src['launchDate']
        p['productHuntId'] = src['sourceProductId']
        p['workflow'] = [str(x) for x in p.get('workflow',[]) if isinstance(x,str)][:3]
        p['features'] = [str(x) for x in p.get('features',[]) if isinstance(x,str)][:4]
        p['pricing'] = str(p.get('pricing') or '尚未核实')
        p['evidence'] = str(p.get('evidence') or '仅有Product Hunt产品信息，实际功能尚未独立验证。')
        p['sourceLevel'] = ('PH产品记录 + 公开网页摘录（未经独立复核）' if src.get('publicPage') else '仅PH产品记录（未经独立验证）')
        p['one'] = str(p.get('one') or src['intro'])
        p['tag'] = str(p.get('tag') or '')
        valid_urls = {src.get('productHuntUrl',''),src.get('demoUrl','')}
        if src.get('publicPage'):
            valid_urls.add(src['publicPage']['url'])
        # Preserve only links actually present in provided evidence.
        clean_links=[]
        for link in p.get('links',[]):
            if isinstance(link,list) and len(link)==2 and link[1] in valid_urls and link[1]:
                clean_links.append([str(link[0]),link[1]])
        if not clean_links and src.get('productHuntUrl'):
            clean_links=[['Product Hunt',src['productHuntUrl']]]
        p['links'] = clean_links
        p.pop('thumbnail',None)
        valid.append(p)
    if not valid:
        raise ValueError('No representative products with matching source names')
    data['products'] = valid
    data.pop('validation',None)
    data.pop('screenshots',None)
    return data


def main():
    radar = load(RADAR_FILE,{})
    products = load(PRODUCTS_FILE,[])
    if not radar.get('trends') or not isinstance(products,list):
        raise SystemExit('Missing data/trend_radar.json (V3.3) or data/products_auto.json')
    if not API_KEY or not BASE_URL:
        raise SystemExit('Set LITELLM_API_KEY and LITELLM_BASE_URL in PowerShell before running.')
    current = load(OUTPUT_FILE,{})
    if not isinstance(current,dict):
        current={}
    existing = current.get('trends',[])
    if not isinstance(existing,list):
        existing=[]
    # Existing curated V2 profiles are retained. Map them by stable id.
    by_id={x.get('id'):x for x in existing if isinstance(x,dict) and x.get('id')}
    pool = product_lookup(products)
    client = OpenAI(api_key=API_KEY,base_url=validate_base_url(BASE_URL), timeout=180, max_retries=0)
    print(f'Trend Radar: {radar.get("trendVersion","unknown")} | {len(products)} PH products')
    print(f'Deep Research model: {MODEL} | existing: {len(by_id)} | max new: {MAX_NEW}')
    print('Existing profiles will be preserved.' if not FORCE else 'FORCE enabled: existing profiles may be replaced.')
    created = 0
    input_tokens = 0
    output_tokens = 0
    errors=[]
    for category,trend in all_trends(radar):
        tid=make_id(trend['name'])
        if tid in by_id and not FORCE:
            print(f'  SKIP existing: {trend["name"]}')
            continue
        if created >= MAX_NEW:
            break
        evidence=sources_for(trend,pool)
        if not evidence:
            print(f'  SKIP no representative products: {trend["name"]}')
            continue
        print(f'  RESEARCH {trend["name"]} | {", ".join(x["name"] for x in evidence)}',flush=True)
        try:
            data,tokens=request_research(client,build_prompt(category,trend,evidence))
            item=normalize(data,category,trend,evidence)
            item['researchDate']=datetime.now(timezone.utc).date().isoformat()
            item['sourceRadarGeneratedAt']=radar.get('generatedAt')
            by_id[tid]=item
            created+=1
            input_tokens+=tokens[0]
            output_tokens+=tokens[1]
            # Save after each successful trend so interrupted runs do not lose work.
            current.update({
                'title':'2C AI 趋势深度研究',
                'researchDate':datetime.now(timezone.utc).date().isoformat(),
                'scope':'Product Hunt供给侧产品记录及明确标注的公开网页摘录；未验证用户需求、留存和商业规模',
                'trends':list(by_id.values()),
            })
            save(OUTPUT_FILE,current)
            print(f'    SAVED | tokens in/out: {tokens[0]}/{tokens[1]}')
        except (GatewayUnavailable, SafeGatewayError) as exc:
            print('\nSTOP: LiteLLM gateway is returning invalid/empty responses. No further trends will be requested.')
            print('Existing research remains saved. Check gateway status and rerun later to resume.')
            print('Gateway detail:', str(exc)[:900])
            raise SystemExit(2)
        except Exception as exc:
            errors.append((trend['name'],type(exc).__name__))
            print(f'    ERROR: {type(exc).__name__}')
    print(f'\nSaved: {OUTPUT_FILE}\nExisting+new trends: {len(by_id)} | newly generated: {created}')
    print(f'New model tokens: input={input_tokens}, output={output_tokens}')
    if input_tokens or output_tokens:
        print('Estimated CNY cost (Sol list price):',round(input_tokens/1e6*13.52+output_tokens/1e6*67.60,4), '(only accurate for Sol at stated prices)')
    if errors:
        print('Failures:',json.dumps(errors,ensure_ascii=False))
        raise SystemExit(1)


if __name__=='__main__':
    main()
