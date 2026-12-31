#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
什么值得买（smzdm）关注用户爆料达标提醒

数据源：用户爆料列表 AJAX（免登录、免 Cookie、免签名）
  GET https://zhiyou.smzdm.com/web/member/ajax_get_ta_baoliao_list
      ?smzdm_id=<用户ID>&visitor_user_id=0&page=<页>&limit=20
  评论数：data.rows[].article_interaction.article_comment（支持 5.5k / 1.2w 缩写）

规则：
  从 WATCH_USERS 配置的每个用户最近若干页爆料中，筛出真实评论数落在
  [WATCH_MIN_COMMENTS, WATCH_MAX_COMMENTS] 区间的条目（排除异常高评论）
  → 用状态文件去重（只提醒一次，不重复轰炸）→ 汇总成单独一条微信推送

环境变量：
  WATCH_USERS        必填，用户 ID 或主页链接，英文逗号分隔
                     例：5658348441,https://zhiyou.smzdm.com/member/6190159000/
  WATCH_MIN_COMMENTS 选填，全局评论数下限，默认 15
  WATCH_MAX_COMMENTS 选填，评论数上限（排除 >500 的爆料），默认 500；回退 MAX_COMMENTS；填 0 关闭上限
  WATCH_PAGES        选填，每个用户抓取页数（每页 20 条），默认 2
  WATCH_TOP          选填，单次推送最多条数，默认 20
  WATCH_PER_USER     选填，单个用户单次最多条数，默认 5
  SCT_SENDKEY / PUSHPLUS_TOKEN  微信推送（配哪个用哪个，都配则都发）

参数：
  --no-push         不推送，仅本地打印
  --reset-state     清空已提醒记录后重新筛选
  --state FILE      指定状态文件路径（默认 out/watch_state.json）
  --max-comments N  覆盖评论数上限
"""

import argparse
import json
import os
import random
import re
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

import notify

API = "https://zhiyou.smzdm.com/web/member/ajax_get_ta_baoliao_list"
PROFILE = "https://zhiyou.smzdm.com/member/{uid}/"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
CST = timezone(timedelta(hours=8))
OUT_DIR = "out"
DEFAULT_STATE = os.path.join(OUT_DIR, "watch_state.json")
MAX_SEEN = 5000
DEFAULT_MAX_COMMENTS = 500


def now_cst() -> str:
    return datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S")


def log(msg: str) -> None:
    print(f"[{now_cst()}] {msg}", flush=True)


def parse_num(val) -> int:
    """解析计数，支持 5.5k / 1.2w 缩写"""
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


def parse_uid(raw: str) -> str:
    """从用户 ID 或主页链接中提取 smzdm_id"""
    s = (raw or "").strip()
    m = re.search(r"/member/(\d+)", s)
    if m:
        return m.group(1)
    m = re.search(r"\b(\d{5,})\b", s)
    return m.group(1) if m else ""


def parse_users(raw: str) -> list[str]:
    out, seen = [], set()
    for part in (raw or "").split(","):
        uid = parse_uid(part)
        if uid and uid not in seen:
            seen.add(uid)
            out.append(uid)
    return out


def fetch_nickname(uid: str) -> str:
    try:
        resp = requests.get(PROFILE.format(uid=uid), headers={"User-Agent": UA}, timeout=15)
        m = re.search(r"<title>(.*?)</title>", resp.text)
        if m:
            title = m.group(1).strip()
            title = re.sub(r"的文章\s*\|\s*什么值得买.*$", "", title)
            title = re.sub(r"\s*\|\s*什么值得买.*$", "", title)
            return title.strip() or uid
    except Exception:
        pass
    return uid


def fetch_user_baoliao(uid: str, pages: int) -> list[dict]:
    rows = []
    headers = {"User-Agent": UA, "Referer": PROFILE.format(uid=uid)}
    for page in range(1, max(1, pages) + 1):
        try:
            resp = requests.get(
                API,
                params={"smzdm_id": uid, "visitor_user_id": "0", "page": page, "limit": 20},
                headers=headers,
                timeout=20,
            )
            payload = resp.json()
            if str(payload.get("error_code")) != "0":
                log(f"[{uid}] 第 {page} 页接口错误：{payload.get('error_msg', '未知')}")
                break
            batch = (payload.get("data") or {}).get("rows", [])
        except Exception as exc:
            log(f"[{uid}] 第 {page} 页请求失败：{type(exc).__name__}: {exc}")
            break
        if not batch:
            break
        for row in batch:
            inter = row.get("article_interaction") or {}
            mall = row.get("article_mall")
            mall_name = ""
            if isinstance(mall, list) and mall:
                mall_name = str((mall[0] or {}).get("article_title") or "")
            elif isinstance(mall, str):
                mall_name = mall
            rows.append({
                "article_id": str(row.get("article_id") or ""),
                "title": (row.get("article_title") or "").strip(),
                "price": row.get("article_price") or "",
                "mall": mall_name,
                "url": row.get("article_url") or "",
                "date": row.get("article_format_date") or "",
                "comments": parse_num(inter.get("article_comment")),
                "worthy": parse_num(inter.get("article_worthy")),
                "uid": uid,
            })
        if page < pages:
            time.sleep(random.uniform(0.5, 1.2))
    log(f"[{uid}] 抓取 {len(rows)} 条爆料")
    return rows


def load_state(path: str) -> set[str]:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return set(str(x) for x in (data.get("seen_ids") or []))
    except Exception:
        return set()


def save_state(path: str, seen: set[str]) -> None:
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"updated": now_cst(), "seen_ids": sorted(seen)[-MAX_SEEN:]}, f, ensure_ascii=False)
    except Exception as exc:
        log(f"保存状态文件失败：{type(exc).__name__}: {exc}")


def _range_text(min_comments: int, max_comments: int) -> str:
    return (f"真实评论 {min_comments}~{max_comments} 条" if max_comments > 0
            else f"真实评论 ≥{min_comments} 条")


def _hit_comment(it: dict, min_comments: int, max_comments: int) -> bool:
    c = it["comments"]
    return c >= min_comments and (max_comments <= 0 or c <= max_comments)


def build_message(hits: list[dict], nicknames: dict[str, str],
                  min_comments: int, max_comments: int = DEFAULT_MAX_COMMENTS) -> str:
    date = datetime.now(CST).strftime("%m-%d")
    lines = [f"**关注用户爆料达标 · {date}**（{_range_text(min_comments, max_comments)}，共 {len(hits)} 条）\n"]
    by_user: dict[str, list[dict]] = {}
    for it in hits:
        by_user.setdefault(it["uid"], []).append(it)
    for uid, items in by_user.items():
        lines.append(f"**{nicknames.get(uid, uid)}**（ID {uid}）")
        for idx, it in enumerate(items, 1):
            title = it["title"]
            link = it["url"]
            name = f"[{title}]({link})" if link else title
            price = f" ｜ {it['price']}" if it.get("price") else ""
            mall = f" · {it['mall']}" if it.get("mall") else ""
            lines.append(
                f"{idx}. {name}{price}{mall} ｜ 真实评论 {it['comments']} 条"
                f" ｜ 值 {it['worthy']} ｜ {it['date']}"
            )
        lines.append("")
    return "\n".join(lines).rstrip()


def _env_int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-push", action="store_true", help="不推送，仅本地打印")
    ap.add_argument("--reset-state", action="store_true", help="清空已提醒记录")
    ap.add_argument("--state", default=os.getenv("WATCH_STATE_FILE", "").strip() or DEFAULT_STATE)
    ap.add_argument("--max-comments", type=int, default=None, help="覆盖评论数上限")
    args = ap.parse_args()

    users = parse_users(os.getenv("WATCH_USERS", ""))
    if not users:
        log("未配置 WATCH_USERS（用户 ID 或主页链接，逗号分隔），跳过用户监控")
        return 0

    min_comments = _env_int("WATCH_MIN_COMMENTS", 15)
    if args.max_comments is not None:
        max_comments = args.max_comments
    elif (os.getenv("WATCH_MAX_COMMENTS") or "").strip():
        max_comments = _env_int("WATCH_MAX_COMMENTS", DEFAULT_MAX_COMMENTS)
    elif (os.getenv("MAX_COMMENTS") or "").strip():
        max_comments = _env_int("MAX_COMMENTS", DEFAULT_MAX_COMMENTS)
    else:
        max_comments = DEFAULT_MAX_COMMENTS
    pages = _env_int("WATCH_PAGES", 2)
    top_n = _env_int("WATCH_TOP", 20)
    per_user = _env_int("WATCH_PER_USER", 5)

    log(f"==== 关注用户爆料监控开始：{len(users)} 位用户，{_range_text(min_comments, max_comments)} ====")
    seen = set() if args.reset_state else load_state(args.state)
    if args.reset_state:
        log("已重置去重状态")

    nicknames = {}
    all_rows = []
    for uid in users:
        nick = fetch_nickname(uid)
        nicknames[uid] = nick
        all_rows.extend(fetch_user_baoliao(uid, pages))

    # 按用户分组、评论数降序、每用户限 per_user 条，再全局取 top_n
    hits = [it for it in all_rows
            if _hit_comment(it, min_comments, max_comments) and it["article_id"] not in seen]
    by_user: dict[str, list[dict]] = {}
    for it in hits:
        by_user.setdefault(it["uid"], []).append(it)
    selected = []
    for items in by_user.values():
        items.sort(key=lambda x: (x["comments"], x["worthy"]), reverse=True)
        selected.extend(items[:per_user])
    selected.sort(key=lambda x: (x["comments"], x["worthy"]), reverse=True)
    selected = selected[:top_n]

    log(f"抓取 {len(all_rows)} 条 → 新达标 {len(selected)} 条（{_range_text(min_comments, max_comments)}）")
    for idx, it in enumerate(selected, 1):
        log(f"  {idx}. [{nicknames.get(it['uid'], it['uid'])}] {it['title'][:32]} ｜ 评论 {it['comments']} ｜ {it['date']}")

    if hits:
        # 全部达标项都记为已提醒，避免历史条目分多天重复推送；
        # 未达标条目不记录，待后续评论数涨过阈值时仍会提醒
        save_state(args.state, seen | {it["article_id"] for it in hits})
    if selected:
        message = build_message(selected, nicknames, min_comments, max_comments)
        if not args.no_push and notify.has_channel():
            notify.notify("【什么值得买】关注用户爆料达标", message)
        else:
            log("未推送：--no-push 或未配置推送渠道")
            print("\n--- 推送文案预览 ---\n" + message)
    else:
        log("无新增达标爆料，不推送")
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
