#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
什么值得买（smzdm）排行榜「有真实评论商品」筛选 - APP 榜单接口版

数据源：APP 端好价榜单接口 https://haojia-api.smzdm.com/ranking_list/articles
  - 无需登录 Cookie、无需海纳 API Key，仅用公开的 App 签名参数（与 app_checkin.py 同一套）
  - 返回字段 article_comment 即社区真实评论数；另有 article_worthy 值票数、
    article_worthy_per_cent 值率、article_favorite 收藏数等社区信号

筛选口径：
  从指定榜单取上榜商品 → 按 article_id 去重 → 保留 MIN_COMMENTS <= 真实评论数 <= MAX_COMMENTS 的商品
  → 按评论数（可选叠加值率）排序，输出 TOP_N → 方糖推送榜单日报

环境变量：
  SCT_SENDKEY      选填，方糖 SendKey，填写后把榜单清单推送到微信（推荐）
  PUSHPLUS_TOKEN   选填，PushPlus token；与方糖可同时配置
  RANK_NAMES       选填，榜单中文名（可带时段后缀），英文逗号分隔；留空用 DEFAULT_RANKS
                   默认 4 组：综合榜-全部·12小时 / 综合榜-全部·3小时 / 热搜榜·12小时 / 热搜榜·3小时
  MIN_COMMENTS     选填，评论数下限，默认 5
  MAX_COMMENTS     选填，评论数上限（排除异常高评论），默认 500；填 0 表示不设上限
  TOP_N            选填，输出条数，默认 10
  FORCE_PUSH       选填，填 1 强制推送（手动触发测试用），跳过“当天已推送”去重

推送策略：
  同一天只推送一份榜单日报，避免多次调度（如主槽延迟触发后与备槽重合）重复推送；
  推送成功后把日期记在 out/rank_state.json；推送失败不记录，当天后续运行可重试。

参数：
  --mock            用样例数据本地验证全流程（不触网）
  --no-push         不推送，仅本地打印
  --ranks           覆盖榜单列表（逗号分隔）
  --min-comments    覆盖评论数下限
  --max-comments    覆盖评论数上限
  --top             覆盖输出条数
"""

import argparse
import hashlib
import json
import os
import random
import re
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

import notify

# ---------- 签名参数（复用 app_checkin.py 已验证可用的一套） ----------
FORM = "android"
VERSION = "10.4.1"
SECRET = "apr1$AwP!wRRT$gJ/q.X24poeBInlUJC"
ANDROID_UA = "smzdm_android_V10.4.1 rv:841 (22021211RC;Android12;zh)smzdmapp"
HAOJIA_API = "https://haojia-api.smzdm.com"
ENDPOINT = "/ranking_list/articles"
AD_CELL_TYPES = {"21017"}

CST = timezone(timedelta(hours=8))
OUT_DIR = os.path.join("out")
RANK_STATE_FILE = os.path.join(OUT_DIR, "rank_state.json")

# ---------- 可调业务参数 ----------
# 默认抓两个榜单 × 两个时段（12小时 / 3小时），共 4 组
DEFAULT_RANKS = [
    "综合榜-全部·12小时",
    "综合榜-全部·3小时",
    "热搜榜·12小时",
    "热搜榜·3小时",
]
MIN_COMMENTS = 5      # 真实评论数下限（实测综合榜 20 条约 8 款达标）
MAX_COMMENTS = 500    # 真实评论数上限，排除热搜榜动辄上万的异常高评论；0 表示不设上限
TOP_N = 10            # 最终输出 Top N
FETCH_TOP = 30        # 每个榜单取前多少条参与筛选
FETCH_INTERVAL = (1.0, 2.0)  # 榜单之间的随机间隔秒数

# ---------- 榜单注册表（来源 lambda765/smzdm_bot + 接口 channel_info.time_group 实测） ----------
# 字段：tab_id / category_ids / tag_ids / sub_tab / order / slot
# slot 即时间段：综合榜 1h=2 / 3h=4 / 12h=12 / 24h=24；热评榜、热搜榜 3h=3 / 12h=12 / 24h=24
RANKINGS = {
    "综合榜-全部·12小时": dict(tab_id="67", sub_tab=0, order=4, slot=12),
    "综合榜-全部·3小时": dict(tab_id="67", sub_tab=0, order=4, slot=4),
    "热搜榜·12小时": dict(sub_tab=3, order=3, slot=12),
    "热搜榜·3小时": dict(sub_tab=3, order=3, slot=3),
    "热评榜·12小时": dict(sub_tab=2, order=3, slot=12),
    "热评榜·3小时": dict(sub_tab=2, order=3, slot=3),
    "综合榜-全部": dict(tab_id="67", order=4, slot=4),
    "综合榜-电脑数码": dict(tab_id="5", category_ids="163", order=4, slot=4),
    "综合榜-白菜": dict(tab_id="9", tag_ids="322337", order=4, slot=4),
    "综合榜-食品生鲜": dict(tab_id="6", category_ids="95", order=4, slot=4),
    "综合榜-运动户外": dict(tab_id="4", category_ids="191", order=4, slot=4),
    "综合榜-家用电器": dict(tab_id="7", category_ids="27", order=4, slot=4),
    "综合榜-服饰鞋包": dict(tab_id="72", category_ids="57", order=4, slot=4),
    "综合榜-日用百货": dict(tab_id="73", category_ids="1515", order=4, slot=4),
    "综合榜-母婴用品": dict(tab_id="76", category_ids="75", order=4, slot=4),
    "综合榜-家居家装": dict(tab_id="77", category_ids="37", order=4, slot=4),
    "综合榜-办公设备": dict(tab_id="78", category_ids="177", order=4, slot=4),
    "综合榜-个护化妆": dict(tab_id="79", category_ids="113", order=4, slot=4),
    "综合榜-本地生活": dict(tab_id="80", category_ids="5847"),
    "综合榜-医疗健康": dict(tab_id="81", category_ids="5686"),
    "综合榜-图书文娱": dict(tab_id="83", category_ids="7,5375", order=24, slot=24),
    "综合榜-玩模乐器": dict(tab_id="84", category_ids="93"),
    "热卖榜": dict(sub_tab=1, order=3, slot=3),
    "热评榜": dict(sub_tab=2, order=3, slot=3),
    "热搜榜": dict(sub_tab=3, order=3, slot=3),
}


def now_cst() -> str:
    return datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S")


def log(msg: str) -> None:
    print(f"[{now_cst()}] {msg}", flush=True)


def parse_num(val) -> int:
    """解析计数（支持 18k / 1.2w 缩写）"""
    if isinstance(val, (int, float)):
        return int(val)
    if not isinstance(val, str) or not val:
        return 0
    v = val.strip().lower().replace(",", "")
    try:
        if v.endswith("w"):
            return int(float(v[:-1]) * 10000)
        if v.endswith("k"):
            return int(float(v[:-1]) * 1000)
        return int(float(v))
    except (ValueError, TypeError):
        return 0


def sign_params(params: dict) -> dict:
    """参数按 key 字母序拼接 + &key=SECRET，MD5 大写（同 app_checkin.py）"""
    p = dict(params)
    p["time"] = int(round(time.time() * 1000))
    parts = [f"{k}={v}" for k, v in sorted(p.items()) if k != "sign" and str(v) != ""]
    p["sign"] = hashlib.md5(("&".join(parts) + f"&key={SECRET}").encode()).hexdigest().upper()
    return p


def fetch_ranking(name: str, top_n: int = FETCH_TOP) -> list[dict]:
    cfg = RANKINGS.get(name)
    if cfg is None:
        log(f"跳过未知榜单：{name}")
        return []
    params = {
        "basic_v": 0,
        "f": FORM,
        "mall_ids": "",
        "offset": 0,
        "page": 1,
        "sub_tab": cfg.get("sub_tab", 0),
        "tab": 1,
        "tab_id": cfg.get("tab_id", ""),
        "category_ids": cfg.get("category_ids", ""),
        "tag_ids": cfg.get("tag_ids", ""),
        "v": VERSION,
        "weixin": "1",
        "zhuanzai_ab": "b",
    }
    if "order" in cfg:
        params["order"] = cfg["order"]
    if "slot" in cfg:
        params["slot"] = cfg["slot"]

    try:
        resp = requests.get(
            HAOJIA_API + ENDPOINT,
            params=sign_params(params),
            headers={"User-Agent": ANDROID_UA, "accept-encoding": "gzip"},
            timeout=25,
        )
        resp.raise_for_status()
        data = resp.json()
        if int(data.get("error_code", 0)) != 0:
            log(f"[{name}] 接口错误：{data.get('error_msg', '未知')}")
            return []
        rows = data.get("data", {}).get("rows", [])
    except Exception as exc:
        log(f"[{name}] 请求失败：{type(exc).__name__}: {exc}")
        return []

    items = []
    for row in rows:
        if row.get("cell_type") in AD_CELL_TYPES or not row.get("article_price"):
            continue
        items.append({
            "article_id": str(row.get("article_id", "")),
            "title": row.get("article_title", "").strip(),
            "price": row.get("article_price", ""),
            "url": row.get("article_url", ""),
            "mall": row.get("article_mall", ""),
            "comments": parse_num(row.get("article_comment", 0)),
            "worthy": parse_num(row.get("article_worthy", 0)),
            "unworthy": parse_num(row.get("article_unworthy", 0)),
            "worthy_rate": row.get("article_worthy_per_cent", ""),
            "favorites": parse_num(row.get("article_favorite", 0)),
            "rank_name": name,
        })
        if len(items) >= top_n:
            break
    log(f"[{name}] 获取到 {len(items)} 条商品")
    return items


def hit_comment(it: dict, min_comments: int, max_comments: int = MAX_COMMENTS) -> bool:
    """评论数是否在达标区间内；max_comments <= 0 表示不设上限"""
    c = it["comments"]
    return c >= min_comments and (max_comments <= 0 or c <= max_comments)


def select_products(items: list[dict], min_comments: int = MIN_COMMENTS, top_n: int = TOP_N,
                    max_comments: int = MAX_COMMENTS) -> list[dict]:
    """按 (article_id, 榜单时段) 去重 + 评论数区间筛选 + 排序（跨榜单保留，便于逐组查看）"""
    dedup = {}
    for it in items:
        key = (it["article_id"] or re.sub(r"\W+", "", it["title"]).lower(), it["rank_name"])
        if key[0] and key not in dedup:
            dedup[key] = it
    hits = [it for it in dedup.values() if hit_comment(it, min_comments, max_comments)]
    # 评论数优先，其次值率（数值）、值票数
    def rate(x):
        try:
            return float(x["worthy_rate"])
        except (ValueError, TypeError):
            return 0.0
    hits.sort(key=lambda x: (x["comments"], rate(x), x["worthy"]), reverse=True)
    return hits[:top_n]


def _range_text(min_comments: int, max_comments: int) -> str:
    return f"真实评论 {min_comments}~{max_comments} 条" if max_comments > 0 else f"真实评论 ≥{min_comments} 条"


def build_report(items: list[dict], min_comments: int = MIN_COMMENTS,
                 group_stats: dict[str, int] | None = None,
                 max_comments: int = MAX_COMMENTS) -> str:
    date = datetime.now(CST).strftime("%m-%d")
    head = f"**榜单热评日报 · {date}**（{_range_text(min_comments, max_comments)}"
    if group_stats:
        head += "；" + " / ".join(f"{k} {v}款" for k, v in group_stats.items())
    head += "）\n"
    if not items:
        return head + f"\n今日榜单中未筛出 {_range_text(min_comments, max_comments)} 的商品。"
    lines = [head]
    for idx, it in enumerate(items, 1):
        title = it["title"]
        link = it.get("url") or ""
        name = f"[{title}]({link})" if link else title
        price = f" ｜ {it['price']}" if it.get("price") else ""
        mall = f" · {it['mall']}" if it.get("mall") else ""
        lines.append(
            f"{idx}. {name}{price}{mall} ｜ 真实评论 {it['comments']} 条"
            f" ｜ 值 {it['worthy']} / 不值 {it['unworthy']} ｜ 来自 {it['rank_name']}"
        )
    return "\n".join(lines)


def run_mock(min_comments: int, top_n: int, max_comments: int = MAX_COMMENTS) -> int:
    log("==== MOCK 模式（样例数据，不触网）====")
    sample = [
        {"article_id": "1", "title": "金龙鱼 五常大米 5kg", "price": "26.8元", "url": "https://www.smzdm.com/p/1",
         "mall": "京东", "comments": 14, "worthy": 4, "unworthy": 4, "worthy_rate": "0.4", "rank_name": "综合榜-全部"},
        {"article_id": "2", "title": "戴森 V12 吸尘器", "price": "3990元", "url": "https://www.smzdm.com/p/2",
         "mall": "天猫", "comments": 9, "worthy": 12, "unworthy": 1, "worthy_rate": "0.92", "rank_name": "综合榜-家用电器"},
        {"article_id": "3", "title": "索尼 WH-1000XM5", "price": "2299元", "url": "https://www.smzdm.com/p/3",
         "mall": "京东", "comments": 3, "worthy": 6, "unworthy": 0, "worthy_rate": "1.0", "rank_name": "综合榜-电脑数码"},
        {"article_id": "4", "title": "爆款高评论测试品", "price": "99元", "url": "https://www.smzdm.com/p/4",
         "mall": "京东", "comments": 28500, "worthy": 312, "unworthy": 1, "worthy_rate": "0.99", "rank_name": "热搜榜·3小时"},
    ]
    items = select_products(sample, min_comments, top_n, max_comments)
    log(f"样例筛出 {len(items)} 款（{_range_text(min_comments, max_comments)}）")
    print("\n--- 推送文案预览 ---\n" + build_report(items, min_comments, max_comments=max_comments))
    return 0


def _env_int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _load_state(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_state(path: str, data: dict) -> None:
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except Exception as exc:
        log(f"保存状态失败：{type(exc).__name__}: {exc}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock", action="store_true", help="样例数据本地验证")
    ap.add_argument("--no-push", action="store_true", help="不推送")
    ap.add_argument("--ranks", default=(os.getenv("RANK_NAMES") or "").strip(), help="榜单名，逗号分隔")
    ap.add_argument("--min-comments", type=int, default=_env_int("MIN_COMMENTS", MIN_COMMENTS))
    ap.add_argument("--max-comments", type=int, default=_env_int("MAX_COMMENTS", MAX_COMMENTS))
    ap.add_argument("--top", type=int, default=_env_int("TOP_N", TOP_N))
    args = ap.parse_args()

    if args.mock:
        return run_mock(args.min_comments, args.top, args.max_comments)

    log("==== 榜单热评筛选（APP 榜单接口）开始 ====")
    ranks = [r.strip() for r in args.ranks.split(",") if r.strip()] or DEFAULT_RANKS
    all_items = []
    for i, name in enumerate(ranks):
        all_items.extend(fetch_ranking(name))
        if i < len(ranks) - 1:
            time.sleep(random.uniform(*FETCH_INTERVAL))

    # 各组达标统计（按榜单+时段）
    seen_keys = set()
    group_stats = {name: 0 for name in ranks}
    for it in all_items:
        key = (it["article_id"] or re.sub(r"\W+", "", it["title"]).lower(), it["rank_name"])
        if key[0] and key not in seen_keys:
            seen_keys.add(key)
            if hit_comment(it, args.min_comments, args.max_comments):
                group_stats[it["rank_name"]] = group_stats.get(it["rank_name"], 0) + 1
    log("各组达标：" + " / ".join(f"{k} {v}款" for k, v in group_stats.items()))

    items = select_products(all_items, args.min_comments, args.top, args.max_comments)
    log(f"抓取 {len(all_items)} 条 → 去重后筛出 {_range_text(args.min_comments, args.max_comments)} 的 Top {len(items)} 款")
    for idx, it in enumerate(items, 1):
        log(f"  {idx}. {it['title'][:36]} ｜ 评论 {it['comments']} ｜ 值 {it['worthy']} ｜ {it['rank_name']}")

    os.makedirs(OUT_DIR, exist_ok=True)
    try:
        with open(os.path.join(OUT_DIR, "rank_report.json"), "w", encoding="utf-8") as f:
            json.dump({"time": now_cst(), "ranks": ranks, "min_comments": args.min_comments,
                       "max_comments": args.max_comments, "items": items}, f, ensure_ascii=False, indent=2)
    except Exception as exc:
        log(f"保存报告失败：{type(exc).__name__}: {exc}")

    report = build_report(items, args.min_comments, group_stats, args.max_comments)
    force = (os.getenv("FORCE_PUSH") or "").strip() in ("1", "true", "yes")
    today = datetime.now(CST).strftime("%Y-%m-%d")
    if not args.no_push and notify.has_channel():
        state = _load_state(RANK_STATE_FILE)
        if state.get("rank_push_date") == today and not force:
            log(f"今日（{today}）已推送过榜单日报，本次不重复推送（FORCE_PUSH=1 可强制）")
        else:
            ok = notify.notify("【什么值得买】榜单热评日报", report)
            if ok and not force:
                state["rank_push_date"] = today
                _save_state(RANK_STATE_FILE, state)
    else:
        log("未推送：--no-push 或未配置 SCT_SENDKEY / PUSHPLUS_TOKEN")
    log("==== 结束 ====")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as exc:
        log(f"未捕获异常：{type(exc).__name__}: {exc}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
