#!/usr/bin/env python3
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests


API_URL = "https://api.producthunt.com/v2/api/graphql"

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"

PRODUCTS = DATA / "products_raw.json"
METRICS = DATA / "product_metrics.json"
STATUS = DATA / "scan_status.json"


# 每次抓 Product Hunt 时间窗口内的全部新品。
# 不在这里限制 AI / AI Agents / 某个 Topic。
# AI 与 2C 价值判断交给后面的 classify_products.py。
PAGE_SIZE = 20

# 每天跑一次后，把安全上限提高到 50 页。
# 理论最大 20 * 50 = 1000 个产品/次。
MAX_PAGES = 50

# 第一次运行时向前覆盖 30 小时。
FIRST_RUN_LOOKBACK_HOURS = 30

# 每次与上次扫描重叠 4 小时，降低边界漏抓风险。
OVERLAP_HOURS = 4

# 如果某一天任务失败，最多自动向前补 72 小时。
MAX_WINDOW_HOURS = 72

SLEEP = 0.8


QUERY = """
query FetchPosts(
  $after: String,
  $postedAfter: DateTime!,
  $postedBefore: DateTime!,
  $first: Int!
){
  posts(
    first: $first,
    after: $after,
    postedAfter: $postedAfter,
    postedBefore: $postedBefore,
    order: NEWEST
  ){
    edges{
      node{
        id
        name
        tagline
        description
        url
        website
        createdAt
        featuredAt
        votesCount
        commentsCount
        reviewsRating
        thumbnail{
          url
        }
        topics(first: 10){
          edges{
            node{
              id
              name
              slug
            }
          }
        }
      }
    }
    pageInfo{
      hasNextPage
      endCursor
    }
  }
}
"""


def load(path, default):
    if not path.exists():
        return default

    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)

    path.write_text(
        json.dumps(
            obj,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def parse_dt(value):
    if not value:
        return None

    try:
        return datetime.fromisoformat(
            value.replace("Z", "+00:00")
        )
    except Exception:
        return None


def scan_window(now):
    status = load(STATUS, {})

    last_scan = parse_dt(
        status.get("last_scan_at")
    )

    if last_scan:
        start = (
            last_scan
            - timedelta(
                hours=OVERLAP_HOURS
            )
        )
    else:
        start = (
            now
            - timedelta(
                hours=FIRST_RUN_LOOKBACK_HOURS
            )
        )

    floor = (
        now
        - timedelta(
            hours=MAX_WINDOW_HOURS
        )
    )

    if start < floor:
        start = floor

    # 给服务器时间差留一点余量。
    end = now + timedelta(minutes=5)

    return start, end


def gql(variables, token):
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": "2c-ai-radar/1.0",
    }

    for attempt in range(3):

        response = requests.post(
            API_URL,
            headers=headers,
            json={
                "query": QUERY,
                "variables": variables,
            },
            timeout=30,
        )

        try:
            payload = response.json()
        except Exception:
            payload = {}

        errors = payload.get(
            "errors",
            [],
        )

        rate_limited = (
            response.status_code == 429
            or any(
                "rate_limit"
                in str(error).lower()
                or "rate limit"
                in str(error).lower()
                for error in errors
            )
        )

        if rate_limited:

            reset = 60

            try:
                if (
                    errors
                    and isinstance(
                        errors[0],
                        dict,
                    )
                ):
                    reset = int(
                        (
                            errors[0].get(
                                "details"
                            )
                            or {}
                        ).get(
                            "reset_in",
                            60,
                        )
                    )
            except Exception:
                pass

            if attempt == 2:
                raise RuntimeError(
                    "Product Hunt rate limit "
                    f"reached. Retry after "
                    f"about {reset} seconds."
                )

            wait = min(
                reset + 5,
                180,
            )

            print(
                "Rate limited; "
                f"waiting {wait}s "
                "before retry..."
            )

            time.sleep(wait)

            continue

        if response.status_code >= 400:

            raise RuntimeError(
                "Product Hunt HTTP "
                f"{response.status_code}: "
                f"{response.text[:1000]}"
            )

        if errors:

            raise RuntimeError(
                "Product Hunt GraphQL error: "
                + json.dumps(
                    errors,
                    ensure_ascii=False,
                )
            )

        return payload["data"]

    raise RuntimeError(
        "Product Hunt request "
        "failed after retries"
    )


def normalize_product(
    node,
    timestamp,
):

    topics = []

    for edge in (
        (
            node.get("topics")
            or {}
        ).get("edges")
        or []
    ):

        topic = (
            edge.get("node")
            or {}
        )

        topics.append(
            {
                "id": topic.get("id"),
                "name": topic.get("name"),
                "slug": topic.get("slug"),
            }
        )

    return {
        "source": "Product Hunt",

        "source_product_id":
            str(
                node.get("id")
                or ""
            ),

        "name":
            node.get("name")
            or "",

        "tagline":
            node.get("tagline")
            or "",

        "description":
            node.get("description")
            or "",

        "source_url":
            node.get("url")
            or "",

        "website_url":
            node.get("website")
            or "",

        "thumbnail_url":
            (
                node.get("thumbnail")
                or {}
            ).get("url")
            or "",

        "launch_date":
            node.get("featuredAt")
            or node.get("createdAt"),

        "created_at":
            node.get("createdAt"),

        "featured_at":
            node.get("featuredAt"),

        "votes_count":
            node.get("votesCount"),

        "comments_count":
            node.get("commentsCount"),

        "reviews_rating":
            node.get("reviewsRating"),

        "topics":
            topics,

        "last_updated_at":
            timestamp,
    }


def main():

    token = (
        os.environ.get(
            "PRODUCTHUNT_TOKEN",
            "",
        ).strip()
    )

    if not token:
        raise SystemExit(
            "Missing PRODUCTHUNT_TOKEN "
            "environment variable"
        )

    now = datetime.now(
        timezone.utc
    )

    start, end = scan_window(
        now
    )

    timestamp = now.isoformat()

    print(
        "Scanning Product Hunt "
        "ALL posts in window:"
    )

    print(
        start.isoformat(),
        "->",
        end.isoformat(),
    )


    existing = load(
        PRODUCTS,
        [],
    )

    by_id = {
        str(
            item.get(
                "source_product_id"
            )
        ): item
        for item in existing
        if item.get(
            "source_product_id"
        )
    }


    metrics = load(
        METRICS,
        [],
    )

    metric_map = {
        (
            str(
                item.get(
                    "source_product_id"
                )
            ),
            item.get("date"),
        ): item
        for item in metrics
    }


    cursor = None
    fetched = 0
    page = 0
    truncated = False


    while page < MAX_PAGES:

        page += 1

        data = gql(
            {
                "after":
                    cursor,

                "postedAfter":
                    start.isoformat(),

                "postedBefore":
                    end.isoformat(),

                "first":
                    PAGE_SIZE,
            },
            token,
        )

        connection = data[
            "posts"
        ]

        edges = (
            connection.get(
                "edges"
            )
            or []
        )

        print(
            f"Fetched page "
            f"{page}: "
            f"{len(edges)} posts"
        )


        for edge in edges:

            node = (
                edge.get("node")
                or {}
            )

            product_id = str(
                node.get("id")
                or ""
            )

            if not product_id:
                continue


            fresh = normalize_product(
                node,
                timestamp,
            )

            old = by_id.get(
                product_id,
                {},
            )


            merged = dict(old)

            merged.update(
                fresh
            )


            merged[
                "captured_at"
            ] = (
                old.get(
                    "captured_at"
                )
                or old.get(
                    "first_captured_at"
                )
                or timestamp
            )


            by_id[
                product_id
            ] = merged


            metric_map[
                (
                    product_id,
                    now.date().isoformat(),
                )
            ] = {

                "source":
                    "Product Hunt",

                "source_product_id":
                    product_id,

                "date":
                    now.date().isoformat(),

                "votes_count":
                    node.get(
                        "votesCount"
                    ),

                "comments_count":
                    node.get(
                        "commentsCount"
                    ),

                "reviews_rating":
                    node.get(
                        "reviewsRating"
                    ),
            }


            fetched += 1


        page_info = (
            connection.get(
                "pageInfo"
            )
            or {}
        )


        if not page_info.get(
            "hasNextPage"
        ):
            break


        cursor = page_info.get(
            "endCursor"
        )


        if not cursor:
            break


        time.sleep(
            SLEEP
        )


    else:

        truncated = True

        print(
            "WARNING: stopped at "
            f"safety cap of "
            f"{MAX_PAGES} pages "
            f"({PAGE_SIZE * MAX_PAGES} "
            "posts maximum)."
        )


    products_out = sorted(
        by_id.values(),
        key=lambda item: (
            item.get(
                "launch_date"
            )
            or "",
            item.get(
                "name"
            )
            or "",
        ),
        reverse=True,
    )


    metrics_out = sorted(
        metric_map.values(),
        key=lambda item: (
            item.get(
                "date"
            )
            or "",
            item.get(
                "source_product_id"
            )
            or "",
        ),
    )


    save(
        PRODUCTS,
        products_out,
    )

    save(
        METRICS,
        metrics_out,
    )


    save(
        STATUS,
        {
            "source":
                "Product Hunt",

            "last_scan_at":
                timestamp,

            "window_start":
                start.isoformat(),

            "window_end":
                end.isoformat(),

            "scan_scope":
                "all_posts_in_time_window",

            "page_size":
                PAGE_SIZE,

            "pages_fetched":
                page,

            "max_pages":
                MAX_PAGES,

            "max_posts_per_run":
                PAGE_SIZE
                * MAX_PAGES,

            "fetched_this_run":
                fetched,

            "total_products_raw":
                len(products_out),

            "truncated_by_safety_cap":
                truncated,

            "status":
                "success",
        },
    )


    print(
        f"Done. "
        f"pages={page}, "
        f"fetched={fetched}, "
        f"total={len(products_out)}, "
        f"truncated={truncated}"
    )


    if truncated:

        print(
            "WARNING: safety cap "
            "was reached. "
            "Increase MAX_PAGES "
            "or run more frequently."
        )


if __name__ == "__main__":
    main()