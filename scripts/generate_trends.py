#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import os
from gateway_safety import validate_base_url, extract_content as safe_content, GatewayUnavailable as SafeGatewayError
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from openai import OpenAI


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"

PRODUCTS_PATH = DATA_DIR / "products_auto.json"
TRENDS_PATH = DATA_DIR / "trend_radar.json"

MODEL = os.environ.get("LITELLM_TREND_MODEL", "gpt-6.2-sol")
API_KEY = os.environ.get("LITELLM_API_KEY", "").strip()
BASE_URL = os.environ.get("LITELLM_BASE_URL", "").strip()

# GPT-6 Sol requires max_completion_tokens instead of max_tokens.
# Only add this parameter for Sol so other models keep their existing API behavior.
SOL_MAX_COMPLETION_TOKENS = int(
    os.environ.get("TREND_SOL_MAX_COMPLETION_TOKENS", "16384")
)

TREND_VERSION = "v3.3-transferable-global-clean-evidence-20261009"

# Normal mode: use bounded pools so the 2,248+ historical database does not
# linearly increase prompt size. Debug mode: set TREND_MAX_PRODUCTS, e.g. 10.
DEBUG_LIMIT_RAW = os.environ.get("TREND_MAX_PRODUCTS", "").strip()
POSTPROCESS_ONLY = os.environ.get("TREND_POSTPROCESS_ONLY", "").strip().lower() in {"1", "true", "yes"}
AUDIT_ONLY = os.environ.get("TREND_AUDIT_ONLY", "").strip().lower() in {"1", "true", "yes"}

GLOBAL_HIGH_VALUE_LIMIT = 45
GLOBAL_EARLY_SIGNAL_LIMIT = 45
FOCUS_LIMIT = 30
MERGE_INPUT_LIMIT_PER_BATCH = 12

RECENT_DAYS = 120
VERY_RECENT_DAYS = 45

FOCUS_AREAS = ("travel", "finance", "health")

FOCUS_KEYWORDS = {
    "travel": [
        "travel", "trip", "flight", "hotel", "itinerary", "vacation",
        "journey", "booking", "destination", "tour", "airport",
        "旅行", "旅游", "行程", "航班", "酒店", "机票", "出行",
    ],
    "finance": [
        "finance", "financial", "money", "budget", "spend", "saving",
        "investment", "investing", "portfolio", "stock", "wealth",
        "bank", "bill", "subscription", "expense", "tax", "credit",
        "理财", "金融", "投资", "股票", "预算", "账单", "订阅", "省钱",
    ],
    "health": [
        "health", "medical", "wellness", "fitness", "symptom", "doctor",
        "lab", "medication", "medicine", "nutrition", "diet", "sleep",
        "period", "pregnancy", "parenting", "baby", "pet health",
        "健康", "医疗", "体检", "检验", "药物", "营养", "睡眠",
        "经期", "孕期", "儿童", "宠物",
    ],
}

EARLY_SIGNAL_KEYWORDS = [
    "personal ai", "personal agent", "assistant", "companion",
    "second brain", "memory", "remember", "proactive", "autonomous",
    "monitor", "watch", "follow up", "follow-up", "open loop",
    "recurring", "background", "always on", "always-on",
    "whatsapp", "sms", "email agent", "browser agent", "computer use",
    "voice agent", "wearable", "life admin", "family agent",
    "个人助理", "个人智能体", "陪伴", "记忆", "主动", "持续",
    "监控", "跟进", "第二大脑", "家庭助理",
]


# Concrete personal-admin / memory / prevent-loss signals. These are discovery
# keywords, not a fixed list of products or an automatic market validation.
LIFE_ADMIN_BUCKETS = {
    "family_admin": ["family", "household", "school messages", "shared family", "parenting", "chore", "家庭", "家务", "家人"],
    "expiry_renewal": ["expiry", "expire", "expiration", "renewal", "renew", "deadline", "到期", "续办", "过期"],
    "receipts_warranty": ["receipt", "warranty", "guarantee", "purchase history", "保修", "票据", "小票"],
    "tasks_calendar": ["task", "calendar", "to-do", "todo", "open loop", "follow-up", "reminder", "待办", "日历", "提醒"],
    "personal_memory": ["personal ai", "long-term memory", "second brain", "personal context", "ai memory", "memory across", "记忆", "个人助理"],
}
LIFE_ADMIN_RESERVED = 24
GENERAL_LOW_SCORE_RESERVED = 8
AUDIT_PROBES = [
    "Saam", "Plancove", "Duratum", "ReceiptVault: Warranty Tracker",
    "Work Life Panda", "Guidy", "Sensefold", "Unibase Memory",
]


def load_json(path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(obj, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def num(value, default=0):
    try:
        return float(value)
    except Exception:
        return default


def product_date(product):
    return (
        product.get("launchDate")
        or product.get("launch_date")
        or product.get("featured_at")
        or product.get("created_at")
        or product.get("captureDate")
        or product.get("captured_at")
        or ""
    )


def parse_date(value):
    if not value:
        return None
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except Exception:
        pass
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d").date()
    except Exception:
        return None


def age_days(product):
    d = parse_date(product_date(product))
    if not d:
        return 99999
    return max(0, (datetime.now(timezone.utc).date() - d).days)


def product_identity(product):
    source_id = (
        product.get("sourceProductId")
        or product.get("source_product_id")
        or ""
    )
    if source_id:
        return "id:" + str(source_id).strip()

    url = (
        product.get("source_url")
        or product.get("sourceUrl")
        or product.get("website")
        or product.get("website_url")
        or ""
    )
    if url:
        return "url:" + str(url).strip().lower().rstrip("/")

    return "name:" + str(product.get("name") or "").strip().lower()


def dedupe_products(products):
    seen = set()
    out = []
    for product in products:
        key = product_identity(product)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(product)
    return out


def product_text(product):
    fields = [
        product.get("name"),
        product.get("productCore"),
        product.get("intro"),
        product.get("pattern"),
        product.get("whyInteresting"),
        product.get("feedback"),
        product.get("inspiration"),
        product.get("priorityReason"),
        product.get("researchWhy"),
        product.get("signal"),
    ]

    topics = product.get("topics") or []
    if isinstance(topics, list):
        for topic in topics:
            if isinstance(topic, dict):
                fields.append(topic.get("name"))
            else:
                fields.append(topic)

    return " ".join(
        str(x) for x in fields if x not in (None, "")
    ).lower()


def compact_product(product):
    return {
        "name": product.get("name", ""),
        "launchDate": str(product_date(product))[:10],
        "sceneId": product.get("sceneId"),
        "productType": product.get("productType", ""),
        "consumerRelevance": product.get("consumerRelevance"),
        "researchPriority": product.get("researchPriority"),
        "autoResearchPriority": product.get("autoResearchPriority"),
        "productCore": (
            product.get("productCore")
            or product.get("intro")
            or ""
        ),
        "pattern": product.get("pattern") or "",
        "whyInteresting": (
            product.get("whyInteresting")
            or product.get("feedback")
            or ""
        ),
        "inspiration": product.get("inspiration") or "",
        "priorityReason": (
            product.get("priorityReason")
            or product.get("researchWhy")
            or ""
        ),
        "businessModel": (
            product.get("businessModel")
            or product.get("biz")
            or ""
        ),
        "signal": product.get("signal") or "",
        "topics": product.get("topics") or [],
        "source": (
            product.get("source")
            or product.get("captureSource")
            or "Product Hunt"
        ),
        "website": (
            product.get("website")
            or product.get("website_url")
            or ""
        ),
        "sourceUrl": (
            product.get("source_url")
            or product.get("sourceUrl")
            or ""
        ),
    }


def priority_value(product):
    return max(
        num(product.get("researchPriority")),
        num(product.get("autoResearchPriority")),
    )


def base_score(product):
    if product.get("isAI") is False:
        return -999

    consumer = num(product.get("consumerRelevance"))
    priority = priority_value(product)

    score = consumer * 3 + priority * 2

    if product.get("researchStatus") == "llm":
        score += 2
    if product.get("pattern"):
        score += 1
    if product.get("inspiration"):
        score += 1

    days = age_days(product)
    if days <= VERY_RECENT_DAYS:
        score += 5
    elif days <= RECENT_DAYS:
        score += 3
    elif days <= 365:
        score += 1

    return score


def keyword_hits(product, keywords):
    """Match whole English words/phrases; never match trip inside strip.

    Do not search generic monetization fields (e.g. 'subscription business model'),
    since they caused irrelevant finance candidates.
    """
    text = product_text(product)
    hits = 0
    for keyword in keywords:
        term = keyword.lower()
        if re.search(r"[a-z]", term):
            if re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text):
                hits += 1
        elif term in text:
            hits += 1
    return hits


def early_signal_score(product):
    score = base_score(product)

    hits = keyword_hits(product, EARLY_SIGNAL_KEYWORDS)
    score += min(hits, 4) * 2.5

    # Recent lower-score products are intentionally allowed into this pool.
    days = age_days(product)
    if days <= VERY_RECENT_DAYS:
        score += 4
    elif days <= RECENT_DAYS:
        score += 2

    if product.get("newSceneCandidate") is True:
        score += 3

    return score


def focus_keyword_hits(product, area):
    # Match only what the product actually does, not analyst analogies,
    # monetization, generic booking, or subscription mentions.
    core = {"name": product.get("name"),
            "intro": product.get("intro"),
            "productCore": product.get("productCore")}
    words = [k for k in FOCUS_KEYWORDS[area]
             if k not in {"booking", "subscription", "订阅"}]
    return keyword_hits(core, words)


def focus_score(product, area):
    hits = focus_keyword_hits(product, area)
    if hits <= 0:
        return -999

    # Business focus lowers the research threshold, but does NOT automatically
    # increase the model's final trend signalStrength.
    return base_score(product) + min(hits, 5) * 2


def is_general_candidate(product):
    if product.get("isAI") is False:
        return False

    consumer = num(product.get("consumerRelevance"))
    priority = priority_value(product)
    researched = product.get("researchStatus") == "llm"

    return researched or consumer >= 3 or priority >= 3


def is_early_candidate(product):
    if product.get("isAI") is False:
        return False

    if is_general_candidate(product):
        return True

    if age_days(product) <= RECENT_DAYS:
        return True

    if keyword_hits(product, EARLY_SIGNAL_KEYWORDS) > 0:
        return True

    if product.get("newSceneCandidate") is True:
        return True

    return False


def top_unique(products, score_fn, limit):
    ranked = sorted(
        dedupe_products(products),
        key=lambda p: (score_fn(p), product_date(p)),
        reverse=True,
    )
    return ranked[:limit]



def life_admin_buckets(product):
    # Use factual title and description, not the analyst's free-form analogy.
    core = {"name": product.get("name"), "intro": product.get("intro"),
            "productCore": product.get("productCore")}
    return [name for name, words in LIFE_ADMIN_BUCKETS.items()
            if keyword_hits(core, words)]


def reserve_life_admin(products, limit):
    candidates = [p for p in products if p.get("isAI") is not False
                  and age_days(p) <= RECENT_DAYS
                  and priority_value(p) <= 3 and life_admin_buckets(p)]
    ranked = sorted(candidates, key=lambda p: (
        len(life_admin_buckets(p)), early_signal_score(p),
        str(product_date(p))), reverse=True)
    selected, seen = [], set()
    # First cover distinct use cases before taking multiple near-identical items.
    for bucket in LIFE_ADMIN_BUCKETS:
        for product in ranked:
            identity = product_identity(product)
            if bucket in life_admin_buckets(product) and identity not in seen:
                selected.append(product)
                seen.add(identity)
                break
    for product in ranked:
        if len(selected) >= limit:
            break
        identity = product_identity(product)
        if identity not in seen:
            selected.append(product)
            seen.add(identity)
    return selected[:limit]


def candidate_audit(products, pools):
    selected = {product_identity(p) for pool in pools.values() for p in pool}
    all_products = dedupe_products(products)
    matched = [p for p in all_products if life_admin_buckets(p)
               and p.get("isAI") is not False and age_days(p) <= RECENT_DAYS]
    probes = []
    for name in AUDIT_PROBES:
        product = next((p for p in all_products
                        if normalize_name(p.get("name")) == normalize_name(name)), None)
        probes.append({"name": name, "existsInPool": bool(product),
                       "selected": bool(product and product_identity(product) in selected),
                       "buckets": life_admin_buckets(product) if product else []})
    return {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "trendVersion": TREND_VERSION,
        "totalProducts": len(all_products),
        "uniqueCandidates": len(selected),
        "poolCounts": {k: len(v) for k, v in pools.items()},
        "lifeAdminRecentMatches": len(matched),
        "lifeAdminSelected": sum(product_identity(p) in selected for p in matched),
        "lifeAdminMissed": [
            {"name": p.get("name"), "buckets": life_admin_buckets(p),
             "priority": priority_value(p), "launchDate": str(product_date(p))[:10]}
            for p in matched if product_identity(p) not in selected
        ][:100],
        "knownProbeProducts": probes,
        "selectedEarlySignal": [{"name": p.get("name"),
                                  "buckets": life_admin_buckets(p),
                                  "priority": priority_value(p)}
                                 for p in pools["early_signal"]],
    }

def build_pools(products):
    products = dedupe_products(products)

    general = [p for p in products if is_general_candidate(p)]
    early = [p for p in products if is_early_candidate(p)]

    high_value = top_unique(
        general,
        base_score,
        GLOBAL_HIGH_VALUE_LIMIT,
    )

    # Explicitly reserve slots for distinct Life Admin mechanisms; also keep
    # general weak-signal candidates and strong scored early-signal products.
    reserved_admin = reserve_life_admin(early, LIFE_ADMIN_RESERVED)
    reserved_ids = {product_identity(p) for p in reserved_admin}
    low_score_fresh = [p for p in early
                       if age_days(p) <= RECENT_DAYS
                       and priority_value(p) <= 3
                       and product_identity(p) not in reserved_ids]
    reserved_general = top_unique(low_score_fresh, early_signal_score,
                                  GENERAL_LOW_SCORE_RESERVED)
    reserved_ids.update(product_identity(p) for p in reserved_general)
    remainder = top_unique(
        [p for p in early if product_identity(p) not in reserved_ids],
        early_signal_score,
        GLOBAL_EARLY_SIGNAL_LIMIT - len(reserved_admin) - len(reserved_general),
    )
    early_signal = reserved_admin + reserved_general + remainder

    focus = {}
    for area in FOCUS_AREAS:
        candidates = [
            p for p in products
            if p.get("isAI") is not False
            and focus_keyword_hits(p, area) > 0
        ]
        focus[area] = top_unique(
            candidates,
            lambda p, a=area: focus_score(p, a),
            FOCUS_LIMIT,
        )

    return {
        "high_value": high_value,
        "early_signal": early_signal,
        "travel": focus["travel"],
        "finance": focus["finance"],
        "health": focus["health"],
    }


SYSTEM_PROMPT = """
你是一名服务于 2C 通用 AI chatbot / Personal Agent 团队的资深产品研究员。

你的目标不是总结“最热门产品”，而是尽可能提前发现正在形成的消费级 AI 产品趋势、
重复出现的用户需求、产品机制，以及值得继续验证的窄 Product Idea。

核心原则：

1. HIGH RECALL FIRST
不要只看高优先级产品。多个单独看只有中等优先级的产品，如果独立地开始解决相似任务，
可能共同构成重要的早期趋势。

2. Product Hunt 是供给侧信号，不是需求已经被验证的证明。
可以说“多个创业者开始尝试类似方向”，不能因此直接断言市场巨大、用户非常喜欢或需求已验证。

3. 区分 Capability 和 User Need。
Memory、Voice、Computer Use、Browser Agent、Proactive Agent、Long-running Agent 本身不是最终机会。
继续回答：这个能力正在替用户解决什么重复任务？

4. 特别关注 Personal AI，但不要停留在“Personal AI 正在兴起”。
必须继续拆成更窄、更高频、更可验证的任务，例如：
家庭 recurring admin、账单/订阅/价格管理、旅行执行、关系维护、健康状态管理、
open loops、个人财务 admin、学习 coaching 等。
这些只是启发，不要强行套分类。

5. 特别关注产品从：
回答 → 执行
一次性 → 持续状态
被动 → 主动
通用 → 高频垂直任务
发生迁移的信号。

6. 正式 trend 原则上至少需要 2 个独立产品支持。
只有 1 个产品时，只能作为 frontier_signal / watchlist，除非它非常明确代表新的产品范式。

7. Travel、Finance、Health 是业务重点观察方向。
它们可以降低进入研究池的门槛，但绝不能仅因为是重点业务方向就提高 signalStrength。

8. 不要被 B2B / Developer Agent 数量带偏。
只有当其中机制明显可以迁移到消费者任务时，才能作为辅助证据。

9. 只能使用输入中的产品作为证据，不能杜撰产品。
没有外部需求验证时，把需要验证的内容写入 validationNeeded。

10. 输出必须是合法 JSON object，不要 Markdown。
"""


BATCH_SCHEMA = {
    "summary": "本批次最值得关注的变化，2-4句",
    "trends": [
        {
            "name": "趋势名称",
            "status": "emerging",
            "signalStrength": 3,
            "type": "user_need",
            "businessTakeaway": "用业务团队一眼能懂的话直接说：最近出现了什么产品趋势，不要用抽象研究术语",
            "desc": "发生了什么",
            "userNeed": "真实用户任务",
            "whyNow": "为什么现在出现",
            "earlySignal": "哪些重复模式构成信号",
            "products": ["准确产品名A", "准确产品名B"],
            "anchorProducts": ["准确产品名A"],
            "personalAIRelevance": "对2C AI chatbot / Personal AI的意义",
            "scope": "transferable_mechanism",
            "transferMechanism": "可跨场景复用的具体用户任务/机制；没有就留空",
            "ideas": [
                {
                    "idea": "具体、可理解的产品idea",
                    "ideaType": "observed",
                    "sourceProducts": ["准确产品名A"],
                    "ideaBasis": "这个idea如何从来源产品事实推导出来",
                    "userNeed": "解决什么用户任务",
                    "whyForUs": "为什么值得2C AI chatbot团队参考",
                    "validationNeeded": "落地前最关键的待验证假设"
                }
            ],
            "validationNeeded": ["趋势层面下一步需要验证的需求假设"],
        }
    ],
    "watchlist": [
        {
            "name": "弱信号名称",
            "reason": "为什么值得继续观察",
            "products": ["准确产品名"],
        }
    ],
}


def previous_trends_for_prompt(previous):
    if not isinstance(previous, dict):
        return []

    out = []
    for trend in previous.get("trends", []):
        out.append({
            "name": trend.get("name"),
            "status": trend.get("status"),
            "products": trend.get("products", []),
            "desc": trend.get("desc", ""),
        })
    return out[:12]


def build_batch_prompt(pool_name, candidates, previous):
    pool_instructions = {
        "high_value": (
            "这是 High-value Pool。寻找多个较高消费者相关度/研究优先级产品之间的重复模式，"
            "但不要把高分产品机械地总结成趋势。"
        ),
        "early_signal": (
            "这是 Early-signal Pool。HIGH RECALL 优先。特别寻找近期出现、评分尚不高，"
            "但机制/用户任务开始重复的产品。宁可把证据不足的方向放入 watchlist，"
            "也不要因为单产品不热门而完全忽略。"
        ),
        "travel": (
            "这是 Travel 业务重点观察池。寻找具体窄任务，例如规划、预订/价格、"
            "行中实时协助、行程变更、旅行 admin 等；不要只输出笼统的“AI Travel”。"
        ),
        "finance": (
            "这是 Finance 业务重点观察池。寻找个人财务 admin、消费/省钱、账单/订阅、"
            "投资信息/决策辅助等具体任务；不要因为属于金融就提高信号评分。"
        ),
        "health": (
            "这是 Health 业务重点观察池。寻找健康档案、报告解读、轻问诊、长期状态、"
            "运动/饮食、女性/儿童/家庭/宠物健康等具体任务；不要因为属于健康就提高信号评分。"
        ),
    }

    payload = {
        "task": "从一个候选池中提取 Early Signal 趋势候选",
        "trendVersion": TREND_VERSION,
        "pool": pool_name,
        "poolInstruction": pool_instructions[pool_name],
        "previousTrendRadar": previous_trends_for_prompt(previous),
        "products": [compact_product(p) for p in candidates],
    }

    return f"""
请分析下面的 {pool_name} 产品池。

要求：
1. 输出 2-6 个趋势候选即可，不要为了凑数量强行总结。
2. 正式趋势原则上至少 2 个独立产品；单产品新范式请标为 frontier_signal 或放 watchlist。
3. 产品名必须与输入完全一致。
4. status 只能是 emerging / accelerating / continuing / cooling / frontier_signal。
5. type 优先使用 user_need / product_pattern / capability_shift / distribution_shift。
6. signalStrength 不由你打分，程序会根据证据产品数量和时间分布计算；不要输出 confidence。
7. businessTakeaway 必须直接、具体，让业务团队不看研究背景也知道“最近什么产品方向在出现”。避免“上下文层、纵向状态、情境纠偏”等抽象研究术语。
8. 每个正式趋势输出 1-4 个 ideas。Idea 不能自由脑暴，只允许 observed / combined / adjacent 三类。
9. observed 至少1个来源产品已明确提供该能力；combined 至少2个来源产品能力可自然组合；adjacent 只允许迁移到高度相邻的2C场景。
10. 每个 idea 必须给出 sourceProducts、ideaBasis、userNeed、whyForUs、validationNeeded。sourceProducts 可以包含仅支持 Idea 的跨领域类比产品，但这些产品绝不能进入趋势 products/anchorProducts，也不能计入 Signal。
11. 证据不足就少输出 Idea，不要凑数。
12. 只返回 JSON object。

目标结构：
{json.dumps(BATCH_SCHEMA, ensure_ascii=False)}

INPUT:
{json.dumps(payload, ensure_ascii=False)}
"""


MERGE_SCHEMA = {
    "summary": "2-4句总结本期最值得关注的变化",
    "trends": [BATCH_SCHEMA["trends"][0]],
    "focusTrends": {
        "travel": [BATCH_SCHEMA["trends"][0]],
        "finance": [BATCH_SCHEMA["trends"][0]],
        "health": [BATCH_SCHEMA["trends"][0]],
    },
    "watchlist": BATCH_SCHEMA["watchlist"],
}


def build_merge_prompt(batch_results, previous):
    compact_batches = []
    for item in batch_results:
        result = item["result"]
        compact_batches.append({
            "pool": item["pool"],
            "summary": result.get("summary", ""),
            "trends": result.get("trends", [])[:MERGE_INPUT_LIMIT_PER_BATCH],
            "watchlist": result.get("watchlist", [])[:8],
        })

    payload = {
        "task": "合并多个候选池结果，生成最终 2C AI Early Signal Trend Radar",
        "trendVersion": TREND_VERSION,
        "previousTrendRadar": previous_trends_for_prompt(previous),
        "batchResults": compact_batches,
    }

    return f"""
你现在要把多个候选池的结果合并成最终 Trend Radar。

合并规则：
1. global trends 输出 8-12 个以内；如果证据不足，可以少于 8 个，不要凑数。
2. 合并不同池中本质相同的趋势，避免重复命名。
3. 不要因为 Travel / Finance / Health 是业务重点，就人为提高 signalStrength。
4. Global 可包含跨场景共性趋势，或具有明确可迁移机制/任务的单领域趋势；不机械要求两个一级领域。纯旅行、金融、健康垂直趋势只放 Focus。Global 与 Focus 不得重复同一结论。
5. Travel / Finance / Health 每个方向输出 0-5 个真正有证据的趋势。
6. Watchlist 保留 3-8 个弱信号，目的是防止 miss；允许单产品，但不得与正式趋势重复相同产品机制/结论。
7. Personal AI 必须尽量拆成窄、高频、可验证的用户任务，而不是输出笼统“Personal AI”。
8. 正式趋势原则上至少 2 个独立产品；单产品只能是 frontier_signal。
9. 产品名必须来自 batchResults，不得杜撰。
10. status 只能是 emerging / accelerating / continuing / cooling / frontier_signal。
11. type 优先使用 user_need / product_pattern / capability_shift / distribution_shift。
12. 不要输出 confidence。signalStrength 最终由程序按证据计算。
13. 每个趋势的 businessTakeaway 要像业务机会描述，不要像研究论文标题；每个正式趋势输出 1-4 个证据驱动 ideas。
14. ideas 只允许 observed / combined / adjacent，必须列 sourceProducts 和 ideaBasis；不得脱离 batchResults 自由脑暴。严格区分趋势产品证据 products 与跨领域类比来源 idea.sourceProducts。
15. 对 Global 可输出 scope=cross_domain 或 transferable_mechanism 或 single_domain_other，并在 transferMechanism 写明具体可迁移任务；垂直趋势 scope=vertical。
16. 只返回 JSON object。

目标结构：
{json.dumps(MERGE_SCHEMA, ensure_ascii=False)}

INPUT:
{json.dumps(payload, ensure_ascii=False)}
"""


def extract_content(response):
    return safe_content(response)


def parse_model_json(text):
    text = text.strip()

    if text.startswith("```"):
        lines = text.splitlines()[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
        if text.lower().startswith("json"):
            text = text[4:].strip()

    try:
        return json.loads(text)
    except Exception as exc:
        raise RuntimeError(
            "Model returned content, but it was not valid JSON.\n"
            "Response body omitted"
        ) from exc


def usage_dict(response):
    usage = getattr(response, "usage", None)
    if not usage:
        return {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0}

    return {
        "inputTokens": getattr(usage, "prompt_tokens", 0) or 0,
        "outputTokens": getattr(usage, "completion_tokens", 0) or 0,
        "totalTokens": getattr(usage, "total_tokens", 0) or 0,
    }


def add_usage(total, item):
    for key in ("inputTokens", "outputTokens", "totalTokens"):
        total[key] = total.get(key, 0) + (item.get(key, 0) or 0)


def make_client():
    if not API_KEY:
        raise SystemExit("Missing LITELLM_API_KEY")
    if not BASE_URL:
        raise SystemExit("Missing LITELLM_BASE_URL")

    return OpenAI(
        api_key=API_KEY,
        base_url=validate_base_url(BASE_URL),
        timeout=120.0,
        max_retries=0,
    )


def call_json(client, prompt, label):
    # The internal LiteLLM chain has intermittently returned a synthetic
    # code=999 response with choices=null / usage=null while parsing an empty
    # timestamp. That response is retryable and is not a valid model result.
    # Retry at the application layer because the OpenAI SDK may see it as a
    # completed HTTP response and therefore will not retry it automatically.
    retry_delays = [0, 5, 15, 30, 60]
    last_error = None

    for attempt, delay in enumerate(retry_delays, start=1):
        if delay:
            print(
                f"  Retry {attempt}/{len(retry_delays)} after {delay}s "
                f"for {label} ..."
            )
            time.sleep(delay)

        print(
            f"Calling {MODEL}: {label} "
            f"(attempt {attempt}/{len(retry_delays)}) ..."
        )

        try:
            request_kwargs = {
                "model": MODEL,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ],
                "response_format": {"type": "json_object"},
            }
            if MODEL in {"gpt-6-sol", "gpt-6.2-sol"}:
                request_kwargs["max_completion_tokens"] = SOL_MAX_COMPLETION_TOKENS
            response = client.chat.completions.create(**request_kwargs)

            result = parse_model_json(extract_content(response))
            return result, usage_dict(response)

        except Exception as exc:
            last_error = exc
            msg = str(exc)
            retryable = (
                "code\": 999" in msg
                or "code': 999" in msg
                or "code=999" in msg
                or "no choices" in msg.lower()
                or "parsing time" in msg.lower()
                or "timed out" in msg.lower()
                or "timeout" in msg.lower()
                or "connection" in msg.lower()
                or "502" in msg
                or "503" in msg
                or "504" in msg
            )

            if not retryable or attempt == len(retry_delays):
                raise SafeGatewayError("Gateway request failed: " + type(exc).__name__) from None

            print(
                "  Temporary LiteLLM/upstream failure detected; "
                "this attempt returned no usable model result."
            )

    raise last_error


def normalize_name(value):
    return re.sub(r"\s+", " ", str(value or "").strip()).casefold()


def valid_name_map(products):
    return {
        normalize_name(p.get("name")): p.get("name")
        for p in products
        if p.get("name")
    }


def clean_product_names(names, allowed):
    out = []
    seen = set()
    for name in names or []:
        key = normalize_name(name)
        canonical = allowed.get(key)
        if canonical and canonical not in seen:
            seen.add(canonical)
            out.append(canonical)
    return out


def evidence_metrics(product_names, product_lookup):
    ages = []
    for name in product_names:
        p = product_lookup.get(normalize_name(name))
        if p:
            ages.append(age_days(p))
    recent = sum(1 for x in ages if x <= 45)
    prior = sum(1 for x in ages if 46 <= x <= 90)
    older = sum(1 for x in ages if x > 90 and x < 99999)
    unknown = sum(1 for x in ages if x >= 99999)
    return {"recent": recent, "prior": prior, "older": older, "unknown": unknown, "total": len(product_names)}


def programmatic_status(metrics):
    total = metrics["total"]
    recent, prior, older = metrics["recent"], metrics["prior"], metrics["older"]
    if total <= 1:
        return "frontier_signal"
    if recent >= 2 and prior >= 1 and recent > prior:
        return "accelerating"
    if recent >= 1 and (prior + older) >= 1:
        return "continuing"
    if recent == 0 and (prior + older) >= 2:
        return "cooling"
    return "emerging"


def programmatic_signal(metrics):
    """PH-only supply-side strength. External validation is not yet included, so max=4."""
    total = metrics["total"]
    recent, prior, older = metrics["recent"], metrics["prior"], metrics["older"]
    if total <= 1:
        return 1
    if total == 2:
        return 2 if recent < 2 else 3
    if total <= 4:
        if recent >= 2 or (recent >= 1 and prior >= 1):
            return 3
        return 2
    # 5+ independent products is a strong PH supply-side signal.
    # Keep 5/5 reserved for future cross-source demand validation.
    return 4 if recent >= 2 or (recent + prior) >= 4 else 3


def sanitize_ideas(ideas, trend_products, allowed):
    out = []
    for idea in ideas or []:
        if not isinstance(idea, dict):
            continue
        idea_type = str(idea.get("ideaType") or "").strip().lower()
        if idea_type not in {"observed", "combined", "adjacent"}:
            continue
        sources = clean_product_names(idea.get("sourceProducts", []), allowed)
        if not sources:
            continue
        if idea_type == "combined" and len(sources) < 2:
            continue
        title = str(idea.get("idea") or "").strip()
        basis = str(idea.get("ideaBasis") or "").strip()
        if not title or not basis:
            continue
        out.append({
            "idea": title,
            "ideaType": idea_type,
            "sourceProducts": sources,
            "ideaBasis": basis,
            "userNeed": str(idea.get("userNeed") or "").strip(),
            "whyForUs": str(idea.get("whyForUs") or "").strip(),
            "validationNeeded": str(idea.get("validationNeeded") or "").strip(),
        })
    return out[:4]


def sanitize_trend(trend, allowed, product_lookup):
    if not isinstance(trend, dict):
        return None

    products = clean_product_names(trend.get("products", []), allowed)
    anchors = clean_product_names(trend.get("anchorProducts", []), allowed)

    if not products:
        return None

    metrics = evidence_metrics(products, product_lookup)
    status = programmatic_status(metrics)
    if len(products) < 2 and status != "frontier_signal":
        return None

    trend["products"] = products
    trend["anchorProducts"] = [x for x in anchors if x in products] or products[:4]
    trend["status"] = status
    trend["signalStrength"] = programmatic_signal(metrics)
    trend.pop("confidence", None)
    trend.pop("opportunityDirections", None)
    trend["ideas"] = sanitize_ideas(trend.get("ideas", []), products, allowed)
    evidence_set = {normalize_name(x) for x in products}
    trend["ideaSourceProducts"] = clean_product_names(
        [source for idea in trend["ideas"] for source in idea["sourceProducts"]
         if normalize_name(source) not in evidence_set], allowed)
    trend["evidenceMetrics"] = metrics
    trend["signalBasis"] = (
        f"PH供给侧证据：相关独立产品={metrics['total']}；"
        f"近45天={metrics['recent']}，46-90天={metrics['prior']}，"
        f"90天以上={metrics['older']}。当前未纳入外部需求验证，因此Signal最高为4/5。"
    )
    trend["statusBasis"] = (
        f"证据产品时间分布：近45天={metrics['recent']}，46-90天={metrics['prior']}，"
        f"90天以上={metrics['older']}；status={status}。"
        "该状态仅反映当前Product Hunt证据时间分布，不代表需求增长率。"
    )
    trend["hidden"] = False
    trend["manualProductOrder"] = False
    return trend


def sanitize_watchlist(items, allowed):
    out = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        products = clean_product_names(item.get("products", []), allowed)
        if not products:
            continue
        item["products"] = products
        out.append(item)
    return out[:8]


# --------------------------------------------------------------
# Deterministic cross-layer checks (no extra model/API calls)
# --------------------------------------------------------------
DOMAIN_KEYWORDS = {
    "travel": FOCUS_KEYWORDS["travel"],
    "finance": [k for k in FOCUS_KEYWORDS["finance"] if k not in {"subscription", "订阅"}],
    "health": FOCUS_KEYWORDS["health"],
    "life_admin": [
        "reminder", "renewal", "expiration", "expiry", "warranty", "receipt",
        "family planner", "family calendar", "household", "chore", "task",
        "to-do", "todo", "open loop", "follow up", "follow-up", "document",
        "续办", "到期", "保修", "票据", "家庭日程", "待办", "提醒", "清单",
    ],
    "learning_coaching": [
        "learning", "interview", "coach", "practice", "speaking", "tutor",
        "面试", "学习", "陪练", "辅导", "练习",
    ],
    "creator_work": [
        "creator", "content creation", "video editing", "marketing", "design",
        "创作", "剪辑", "设计", "营销",
    ],
}


def product_domain(product):
    """Coarse user-task domain, used ONLY for placement, never signal scoring."""
    hits = {area: (focus_keyword_hits(product, area) if area in FOCUS_AREAS
                   else keyword_hits(product, words))
            for area, words in DOMAIN_KEYWORDS.items()}
    top = max(hits.values(), default=0)
    if top == 0:
        return "other"
    # Prefer a clear task vertical rather than interpreting broad capabilities.
    for area in ("travel", "finance", "health", "life_admin", "learning_coaching", "creator_work"):
        if hits[area] == top:
            return area
    return "other"


def trend_domains(trend, lookup):
    return {
        product_domain(lookup[normalize_name(name)])
        for name in trend.get("products", [])
        if normalize_name(name) in lookup
    }


def name_tokens(value):
    text = str(value or "").casefold()
    words = re.findall(r"[a-z0-9]{3,}", text)
    # Chinese char bigrams are more useful than splitting at whitespace.
    chinese = re.findall(r"[\u4e00-\u9fff]+", text)
    for phrase in chinese:
        words.extend(phrase[i:i+2] for i in range(len(phrase)-1))
    stop = {"开始", "转向", "个人", "产品", "用户", "助手", "管理", "from", "with", "agent", "ai"}
    return {w for w in words if w not in stop}


def same_trend(a, b):
    a_products = {normalize_name(x) for x in a.get("products", [])}
    b_products = {normalize_name(x) for x in b.get("products", [])}
    if not a_products or not b_products:
        return False
    intersection = len(a_products & b_products)
    union = len(a_products | b_products)
    overlap = intersection / min(len(a_products), len(b_products))
    jaccard = intersection / union
    tokens_a, tokens_b = name_tokens(a.get("name")), name_tokens(b.get("name"))
    name_sim = len(tokens_a & tokens_b) / max(1, len(tokens_a | tokens_b))
    # identical or nearly identical product evidence: merge regardless of name.
    if intersection >= 2 and (overlap >= 0.75 or jaccard >= 0.60):
        return True
    # single-product overlap alone is insufficient (one product can span tasks).
    if intersection >= 1 and overlap >= 0.65 and name_sim >= 0.45:
        return True
    return normalize_name(a.get("name")) == normalize_name(b.get("name"))


def merge_trend_evidence(primary, secondary, allowed, lookup):
    """Merge evidence; ideas may cite additional non-evidence source products."""
    primary["products"] = clean_product_names(
        primary.get("products", []) + secondary.get("products", []), allowed)
    primary["anchorProducts"] = clean_product_names(
        primary.get("anchorProducts", []) + secondary.get("anchorProducts", []), allowed)[:5]
    ideas = list(primary.get("ideas", []))
    seen = {normalize_name(x.get("idea")) for x in ideas}
    for idea in secondary.get("ideas", []):
        title = normalize_name(idea.get("idea"))
        if title and title not in seen:
            ideas.append(idea)
            seen.add(title)
    primary["ideas"] = sanitize_ideas(ideas, primary["products"], allowed)
    return sanitize_trend(primary, allowed, lookup)


def vertical_title_area(trend):
    title = str(trend.get("name") or "").casefold()
    hints = {
        "travel": ("旅行", "旅游", "机票", "航班", "酒店", "travel", "行程", "预订"),
        "finance": ("财务", "理财", "投资", "预算", "金融", "股票", "账单", "支出"),
        "health": ("健康", "饮食", "健身", "孕产", "照护", "医疗", "用药", "处方", "营养"),
    }
    matched = [area for area, terms in hints.items() if any(t in title for t in terms)]
    return matched[0] if len(matched) == 1 else None


def transferable_global(trend, lookup):
    """Permit meaningful reusable mechanisms, not arbitrary vertical expansion."""
    if vertical_title_area(trend):
        return False
    domains = trend_domains(trend, lookup)
    if len(domains) >= 2 and len(trend.get("products", [])) >= 2:
        return True
    return (trend.get("scope") in {"cross_domain", "transferable_mechanism"}
            and bool(str(trend.get("transferMechanism") or "").strip())
            and len(trend.get("products", [])) >= 2)


def restrict_focus_evidence(trend, area, allowed, lookup):
    """Count only products whose own factual description fits this vertical.

    Keep cross-domain analogies in ideas, never in evidenceMetrics or Signal.
    """
    original = clean_product_names(trend.get("products", []), allowed)
    kept = [name for name in original if
            (normalize_name(name) in lookup and
             focus_keyword_hits(lookup[normalize_name(name)], area) > 0)]
    removed = [name for name in original if name not in kept]
    if not removed:
        return trend, []
    trend["products"] = kept
    trend["anchorProducts"] = [x for x in trend.get("anchorProducts", []) if x in kept]
    # Preserve idea sources, even if they were incorrectly put into evidence.
    return sanitize_trend(trend, allowed, lookup) if kept else None, removed


def dedupe_layers(global_trends, focus, watchlist, allowed, lookup):
    """V3.3 deterministic placement + clean vertical evidence, no API calls."""
    report = {"movedToFocus": 0, "promotedToGlobal": 0,
              "mergedCrossLayer": 0, "mergedWithinLayer": 0,
              "removedOverlappingWatchlist": 0,
              "removedNonVerticalEvidence": {}, "downgradedSingleEvidence": 0}
    kept_global = []
    for trend in global_trends:
        area = vertical_title_area(trend)
        if area:
            focus[area].append(trend)
            report["movedToFocus"] += 1
        else:
            trend["scope"] = ("transferable_mechanism" if transferable_global(trend, lookup)
                              else "single_domain_other")
            kept_global.append(trend)

    # Promote broad user-task mechanisms from Focus when evidence crosses domains.
    for area in FOCUS_AREAS:
        remaining = []
        for trend in focus[area]:
            if transferable_global(trend, lookup):
                trend["scope"] = "transferable_mechanism"
                kept_global.append(trend)
                report["promotedToGlobal"] += 1
            else:
                remaining.append(trend)
        focus[area] = remaining

    def collapse(items):
        output = []
        for trend in items:
            duplicate = next((t for t in output if same_trend(t, trend)), None)
            if duplicate:
                merge_trend_evidence(duplicate, trend, allowed, lookup)
                report["mergedWithinLayer"] += 1
            else:
                output.append(trend)
        return output

    kept_global = collapse(kept_global)
    for area in FOCUS_AREAS:
        focus[area] = collapse(focus[area])

    # Focus wins only for genuinely vertical conclusions. Do not merge distinct
    # tasks merely because they share one source product.
    for area in FOCUS_AREAS:
        for focused in list(focus[area]):
            for global_trend in list(kept_global):
                if same_trend(global_trend, focused):
                    merge_trend_evidence(focused, global_trend, allowed, lookup)
                    kept_global.remove(global_trend)
                    report["mergedCrossLayer"] += 1

    # Re-check after merging: unrelated cross-domain idea references can no
    # longer artificially raise a vertical trend's market signal.
    for area in FOCUS_AREAS:
        cleaned = []
        for trend in focus[area]:
            cleaned_trend, removed = restrict_focus_evidence(trend, area, allowed, lookup)
            if removed:
                report["removedNonVerticalEvidence"][trend.get("name", "")] = removed
            if cleaned_trend:
                if len(cleaned_trend["products"]) < 2:
                    report["downgradedSingleEvidence"] += 1
                    watchlist.append({"name": cleaned_trend.get("name"),
                                      "reason": "仅剩1个本垂直领域的独立证据产品，暂作为弱信号。",
                                      "products": cleaned_trend["products"]})
                else:
                    cleaned.append(cleaned_trend)
        focus[area] = cleaned

    formal = kept_global + [t for area in FOCUS_AREAS for t in focus[area]]
    clean_watch = []
    for item in watchlist:
        pseudo = {"name": item.get("name", ""), "products": item.get("products", [])}
        watch_products = {normalize_name(x) for x in item.get("products", [])}
        if any(same_trend(pseudo, t) or
               (watch_products and watch_products.issubset(
                   {normalize_name(x) for x in t.get("products", [])}))
               for t in formal):
            report["removedOverlappingWatchlist"] += 1
            continue
        if any(same_trend(pseudo, t) for t in clean_watch):
            report["removedOverlappingWatchlist"] += 1
            continue
        clean_watch.append(item)
    return kept_global[:12], {a: focus[a][:5] for a in FOCUS_AREAS}, clean_watch[:8], report


def historical_comparison(current, previous):
    """Match previously detected themes, not market age or user adoption."""
    def flatten(radar):
        if not isinstance(radar, dict):
            return []
        return list(radar.get("trends", [])) + [
            t for area in FOCUS_AREAS
            for t in (radar.get("focusTrends") or {}).get(area, [])]
    old = flatten(previous)
    fresh = flatten(current)
    if not old:
        for trend in fresh:
            trend["changeFromPrevious"] = "no_baseline"
        return {
            "previousRadarAt": None,
            "newlyDetected": [], "continued": [], "notRedetected": [],
            "note": "未提供上一期雷达，不能判断新增或延续；本次作为对比基线。",
        }
    matched_old = set()
    for trend in fresh:
        matches = [(i, t) for i, t in enumerate(old) if same_trend(trend, t)]
        if matches:
            index, prior = max(matches, key=lambda item: len(
                {normalize_name(x) for x in trend.get("products", [])} &
                {normalize_name(x) for x in item[1].get("products", [])}))
            matched_old.add(index)
            trend["changeFromPrevious"] = "continued_in_radar"
            trend["previousTrendName"] = prior.get("name", "")
        else:
            trend["changeFromPrevious"] = "newly_detected_in_radar"
    return {
        "previousRadarAt": previous.get("generatedAt") if isinstance(previous, dict) else None,
        "newlyDetected": [t.get("name") for t in fresh
                          if t.get("changeFromPrevious") == "newly_detected_in_radar"],
        "continued": [t.get("name") for t in fresh
                      if t.get("changeFromPrevious") == "continued_in_radar"],
        "notRedetected": [t.get("name") for i, t in enumerate(old) if i not in matched_old],
        "note": "仅比较相邻两次雷达是否再次识别，不代表真实市场趋势首次出现、增长或消失。",
    }


def sanitize_final(result, all_used_products, pool_counts, usage, previous=None):
    allowed = valid_name_map(all_used_products)
    product_lookup = {normalize_name(p.get("name")): p for p in all_used_products if p.get("name")}

    trends = []
    seen_names = set()
    for trend in result.get("trends", []):
        clean = sanitize_trend(trend, allowed, product_lookup)
        if not clean:
            continue
        key = normalize_name(clean.get("name"))
        if key and key in seen_names:
            continue
        if key:
            seen_names.add(key)
        trends.append(clean)
    result["trends"] = trends[:12]

    focus_out = {}
    raw_focus = result.get("focusTrends", {})
    if not isinstance(raw_focus, dict):
        raw_focus = {}

    for area in FOCUS_AREAS:
        area_trends = []
        area_seen = set()
        for trend in raw_focus.get(area, []):
            clean = sanitize_trend(trend, allowed, product_lookup)
            if not clean:
                continue
            key = normalize_name(clean.get("name"))
            if key and key in area_seen:
                continue
            if key:
                area_seen.add(key)
            area_trends.append(clean)
        focus_out[area] = area_trends[:5]

    watchlist = sanitize_watchlist(result.get("watchlist", []), allowed)
    result["trends"], result["focusTrends"], result["watchlist"], dedup_report = dedupe_layers(
        result["trends"], focus_out, watchlist, allowed, product_lookup
    )
    result["dedupReport"] = dedup_report
    result["radarChanges"] = historical_comparison(result, previous or {})

    result["generatedAt"] = datetime.now(timezone.utc).isoformat()
    result["model"] = MODEL
    result["trendVersion"] = TREND_VERSION
    result["sourceScope"] = (
        "Product Hunt / accumulated products_auto pool; "
        "multi-pool selection with recency weighting; "
        "external demand validation not included; Signal is PH supply-side evidence only"
    )
    result["autoPoolProductCount"] = pool_counts["autoPool"]
    result["uniqueAutoPoolProductCount"] = pool_counts["uniqueAutoPool"]
    result["poolCounts"] = {
        key: value
        for key, value in pool_counts.items()
        if key not in {"autoPool", "uniqueAutoPool"}
    }
    result["candidateProductCount"] = len(
        dedupe_products(all_used_products)
    )
    result["methodology"] = {
        "status": {
            "label": "趋势阶段",
            "definition": "只根据证据产品的发布时间分布计算，反映Product Hunt供给侧时间状态，不等同于用户需求增长。",
            "rules": {
                "frontier_signal": "仅1个证据产品：新范式/弱信号，先观察",
                "emerging": "近期开始出现多个相关产品，但历史窗口证据不足",
                "accelerating": "近45天>=2、46-90天>=1，且近45天数量高于前一窗口",
                "continuing": "近期与更早窗口都持续有相关产品出现",
                "cooling": "近45天无新增，但此前已有>=2个相关产品",
            },
        },
        "signal": {
            "label": "市场信号",
            "definition": "衡量Product Hunt上相关独立产品出现的数量与近期集中度。当前只含供给侧证据，不代表市场规模或需求已验证。",
            "rules": {
                "1": "单个产品 / Frontier Signal",
                "2": "至少2个产品，但数量少或时间较分散",
                "3": "2-4个产品且近期集中出现，或已有较清晰重复模式",
                "4": "5个及以上独立产品，并在近期形成明显供给侧聚集",
                "5": "预留给未来加入PH之外的独立需求侧验证；当前PH-only版本不会给5分",
            },
        },
        "ideas": {
            "label": "可借鉴的产品Idea",
            "definition": "不是模型自由脑暴。Idea来源产品可以跨领域，但不计入趋势证据数量或Signal。",
            "types": {
                "observed": "已有产品验证：至少1个来源产品已经明确提供该能力",
                "combined": "跨产品组合：至少2个来源产品的已观察能力可自然组合成一个具体用户任务",
                "adjacent": "相邻场景迁移：已有产品验证核心需求/机制，只迁移到高度相邻的2C场景",
            },
        },
    }
    result["methodology"]["history"] = {
        "definition": "新增/延续仅表示相对上一期雷达的识别变化，不代表市场真实出现/消失。"}
    result["_usage"] = usage

    return result


def run_debug_mode(client, pools, previous, debug_limit):
    # Debug mode intentionally performs only one call, mirroring the old
    # TREND_MAX_PRODUCTS=10 workflow for cheap API verification.
    combined = dedupe_products(
        pools["high_value"]
        + pools["early_signal"]
        + pools["travel"]
        + pools["finance"]
        + pools["health"]
    )[:debug_limit]

    prompt = build_batch_prompt("early_signal", combined, previous)
    result, usage = call_json(
        client,
        prompt,
        f"DEBUG with {len(combined)} products",
    )

    return [{
        "pool": "debug",
        "products": combined,
        "result": result,
        "usage": usage,
    }]


def main():
    products = load_json(PRODUCTS_PATH, [])

    if not isinstance(products, list):
        raise SystemExit(
            "data/products_auto.json must be a JSON array"
        )

    unique_products = dedupe_products(products)
    pools = build_pools(unique_products)
    previous = load_json(TRENDS_PATH, {})

    print()
    print("========== TREND RADAR V3 ==========")
    print(f"Trend version: {TREND_VERSION}")
    print(f"Model: {MODEL}")
    print(f"Products in auto pool: {len(products)}")
    print(f"Unique products in auto pool: {len(unique_products)}")
    print()
    print("Candidate pools:")
    print(f"  High-value:   {len(pools['high_value'])}")
    print(f"  Early-signal: {len(pools['early_signal'])}")
    print(f"  Travel:       {len(pools['travel'])}")
    print(f"  Finance:      {len(pools['finance'])}")
    print(f"  Health:       {len(pools['health'])}")

    audit = candidate_audit(unique_products, pools)
    audit_path = DATA_DIR / "trend_candidate_audit.json"
    save_json(audit_path, audit)
    print(f"Candidate audit: {audit_path}")
    print(f"Life Admin candidates selected: {audit['lifeAdminSelected']}/{audit['lifeAdminRecentMatches']}")
    print("Known probes:", ", ".join(
        f"{p['name']}={'IN' if p['selected'] else 'OUT'}"
        for p in audit["knownProbeProducts"]))
    if AUDIT_ONLY:
        print("AUDIT ONLY: no model calls and no trend JSON overwrite.")
        return

    # Cheap post-processing test: NO API calls, does not overwrite the
    # existing JSON. Saves data/trend_radar_postprocessed.json instead.
    if POSTPROCESS_ONLY:
        previous_raw = load_json(TRENDS_PATH, {})
        if not isinstance(previous_raw, dict) or not previous_raw.get("trends"):
            raise SystemExit("No existing data/trend_radar.json to postprocess")
        used_names = set()
        for t in previous_raw.get("trends", []):
            used_names.update(normalize_name(x) for x in t.get("products", []))
        for area in FOCUS_AREAS:
            for t in previous_raw.get("focusTrends", {}).get(area, []):
                used_names.update(normalize_name(x) for x in t.get("products", []))
        for t in previous_raw.get("watchlist", []):
            used_names.update(normalize_name(x) for x in t.get("products", []))
        used = [p for p in unique_products if normalize_name(p.get("name")) in used_names]
        old_usage = previous_raw.get("_usage", {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0})
        pool_counts = {"autoPool": len(products), "uniqueAutoPool": len(unique_products),
                       "highValue": len(pools["high_value"]), "earlySignal": len(pools["early_signal"]),
                       "travel": len(pools["travel"]), "finance": len(pools["finance"]),
                       "health": len(pools["health"])}
        processed = sanitize_final(previous_raw, used, pool_counts, old_usage, previous={})
        processed["model"] = previous_raw.get("model", "unknown")
        processed["generatedAt"] = previous_raw.get("generatedAt", "")
        processed["postprocessedAt"] = datetime.now(timezone.utc).isoformat()
        processed["postprocessOnly"] = True
        out = DATA_DIR / "trend_radar_postprocessed.json"
        save_json(out, processed)
        print(f"POSTPROCESS ONLY (no API calls): {out}")
        print("Dedup report:", json.dumps(processed["dedupReport"], ensure_ascii=False))
        print("Global:", len(processed["trends"]), "Focus:",
              {a: len(processed["focusTrends"][a]) for a in FOCUS_AREAS})
        return

    client = make_client()
    total_usage = {
        "inputTokens": 0,
        "outputTokens": 0,
        "totalTokens": 0,
    }

    debug_limit = None
    if DEBUG_LIMIT_RAW:
        try:
            debug_limit = max(1, int(DEBUG_LIMIT_RAW))
        except Exception:
            raise SystemExit(
                "TREND_MAX_PRODUCTS must be an integer, e.g. 10"
            )

    batch_results = []

    if debug_limit:
        print()
        print(
            f"DEBUG MODE: TREND_MAX_PRODUCTS={debug_limit}. "
            "Only one cheap test call will run."
        )
        batch_results = run_debug_mode(
            client, pools, previous, debug_limit
        )
        add_usage(total_usage, batch_results[0]["usage"])

        # In debug mode save a structurally compatible result without a merge
        # call, so users can verify the API cheaply.
        raw = batch_results[0]["result"]
        raw["focusTrends"] = {
            "travel": [],
            "finance": [],
            "health": [],
        }

        used = batch_results[0]["products"]
        pool_counts = {
            "autoPool": len(products),
            "uniqueAutoPool": len(unique_products),
            "highValue": len(pools["high_value"]),
            "earlySignal": len(pools["early_signal"]),
            "travel": len(pools["travel"]),
            "finance": len(pools["finance"]),
            "health": len(pools["health"]),
        }

        result = sanitize_final(
            raw,
            used,
            pool_counts,
            total_usage,
            previous=previous,
        )
        result["debugMode"] = True
        result["debugLimit"] = debug_limit

    else:
        print()
        print("NORMAL MODE: running 5 discovery pools + 1 merge call.")

        for pool_name in (
            "high_value",
            "early_signal",
            "travel",
            "finance",
            "health",
        ):
            candidates = pools[pool_name]
            if not candidates:
                continue

            print()
            print(
                f"--- {pool_name}: "
                f"{len(candidates)} products ---"
            )

            prompt = build_batch_prompt(
                pool_name,
                candidates,
                previous,
            )

            batch_result, usage = call_json(
                client,
                prompt,
                f"{pool_name} / {len(candidates)} products",
            )

            add_usage(total_usage, usage)

            batch_results.append({
                "pool": pool_name,
                "products": candidates,
                "result": batch_result,
                "usage": usage,
            })

        if not batch_results:
            raise SystemExit("No candidate pools available.")

        print()
        print("--- final merge ---")

        merge_prompt = build_merge_prompt(
            batch_results,
            previous,
        )

        merged, merge_usage = call_json(
            client,
            merge_prompt,
            "final merge",
        )

        add_usage(total_usage, merge_usage)

        used = dedupe_products([
            product
            for batch in batch_results
            for product in batch["products"]
        ])

        pool_counts = {
            "autoPool": len(products),
            "uniqueAutoPool": len(unique_products),
            "highValue": len(pools["high_value"]),
            "earlySignal": len(pools["early_signal"]),
            "travel": len(pools["travel"]),
            "finance": len(pools["finance"]),
            "health": len(pools["health"]),
        }

        result = sanitize_final(
            merged,
            used,
            pool_counts,
            total_usage,
            previous=previous,
        )
        result["debugMode"] = False

    # Debug runs must not overwrite the real radar.
    output_path = DATA_DIR / "trend_radar_debug.json" if debug_limit else TRENDS_PATH
    model_lower = MODEL.casefold()
    if model_lower.endswith("gpt-6-sol"):
        input_rate, output_rate = 13.52, 67.60
    elif model_lower.endswith("gpt-5.6-luna"):
        input_rate, output_rate = 1.35, 8.11
    else:
        input_rate, output_rate = None, None
    if input_rate is not None:
        estimated_cost = round(
            (total_usage["inputTokens"] * input_rate +
             total_usage["outputTokens"] * output_rate) / 1_000_000, 4
        )
        result["_estimatedCostCNY"] = estimated_cost
        result["_estimatedCostNote"] = "按已提供公开单价估算，实际以网关账单为准"
    save_json(output_path, result)

    print()
    print("========== SUCCESS ==========")
    print(f"Saved: {output_path}")
    print(f"Global trends: {len(result.get('trends', []))}")
    print(
        "Focus trends: "
        f"travel={len(result.get('focusTrends', {}).get('travel', []))}, "
        f"finance={len(result.get('focusTrends', {}).get('finance', []))}, "
        f"health={len(result.get('focusTrends', {}).get('health', []))}"
    )
    print(f"Watchlist: {len(result.get('watchlist', []))}")
    print("Dedup report:", json.dumps(result.get("dedupReport", {}), ensure_ascii=False))
    print(
        "Unique products actually sent across pools: "
        f"{result.get('candidateProductCount')}"
    )
    print(f"Input tokens: {total_usage.get('inputTokens')}")
    print(f"Output tokens: {total_usage.get('outputTokens')}")
    print(f"Total tokens: {total_usage.get('totalTokens')}")
    if "_estimatedCostCNY" in result:
        print(f"Estimated model cost: CNY {result['_estimatedCostCNY']:.4f}")
    print("=============================")


if __name__ == "__main__":
    main()
