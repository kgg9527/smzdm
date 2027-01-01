#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
什么值得买（smzdm）每日自动签到 - APP 端接口版

基于社区成熟实现（2026-11 更新）：
  1. 模拟 Android 客户端签到（网页端签到接口已废弃，且网页按钮会弹极验）
  2. 签名算法：参数按 key 字母序拼接 + 固定 secret，MD5 后转大写
  3. 幂等：已签到识别为 ALREADY，不算失败
  4. 异常分级：Cookie 失效 / 网络异常 / 风控，分别用不同退出码
  5. 微信推送失败不影响签到结果判定（方糖/PushPlus 配哪个用哪个，都配则都发）

环境变量：
  SMZDM_COOKIE      必填，登录后的 Cookie 字符串（含 sess / smzdm_id / device_id）
  SCT_SENDKEY       选填，方糖 SendKey，填写后推送结果到微信（推荐，永久免费 5 条/天）
  PUSHPLUS_TOKEN    选填，PushPlus token；与方糖可同时配置
  FORCE_PUSH        选填，填 1 强制推送（手动触发测试用），跳过“当天已推送”去重

推送策略：
  签到成功/已签到：同一天只推送一条确认，避免多次调度重复打扰（状态记在 out/daily_state.json）
  异常（Cookie 失效等）：每次都推送告警，不去重
"""

import hashlib
import json
import os
import random
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

import requests

import notify

VERSION = "10.4.1"
FORM = "android"
SECRET = "apr1$AwP!wRRT$gJ/q.X24poeBInlUJC"
ANDROID_UA = "smzdm_android_V10.4.1 rv:841 (22021211RC;Android12;zh)smzdmapp"
WEB_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

EXIT_OK = 0
EXIT_ALREADY = 0
EXIT_COOKIE_INVALID = 2
EXIT_NETWORK = 3
EXIT_UNKNOWN = 4

CST = timezone(timedelta(hours=8))
STATE_FILE = os.path.join("out", "daily_state.json")


def now_cst() -> str:
    return datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S")


def mask_name(name: str) -> str:
    if not name:
        return "***"
    if len(name) <= 3:
        return name[0] + "*" * (len(name) - 1) if len(name) > 1 else "***"
    keep = 2 if len(name) <= 6 else 3
    if len(name) - keep * 2 <= 0:
        keep = 1
    return name[:keep] + "*" * (len(name) - keep * 2) + name[-keep:]


def log(msg: str) -> None:
    print(f"[{now_cst()}] {msg}", flush=True)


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


def make_sign(params: dict) -> str:
    items = sorted(params.items())
    raw = "&".join(f"{k}={v}" for k, v in items)
    raw = f"{raw}&key={SECRET}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest().upper()


def build_params(extra: dict | None = None) -> dict:
    ts = str(int(round(time.time() * 1000)))
    params = {"f": FORM, "v": VERSION, "weixin": "1", "time": ts}
    if extra:
        params.update(extra)
    params["sign"] = make_sign({k: v for k, v in params.items() if k != "sign"})
    return params


def android_headers(cookie: str, referer: str = "https://m.smzdm.com/") -> dict:
    return {
        "Host": "user-api.smzdm.com",
        "Content-Type": "application/x-www-form-urlencoded",
        "Cookie": cookie,
        "User-Agent": ANDROID_UA,
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh-Hans;q=0.9",
        "Referer": referer,
    }


class Result:
    def __init__(self, status: str, message: str, detail: dict | None = None):
        self.status = status
        self.message = message
        self.detail = detail or {}

    @property
    def ok(self) -> bool:
        return self.status in ("SUCCESS", "ALREADY")


def nickname_from_cookie(cookie: str) -> str:
    for part in cookie.split(";"):
        part = part.strip()
        if not part.startswith("user="):
            continue
        val = part[5:]
        try:
            val = urllib.parse.unquote(val)
        except Exception:
            pass
        if "|" in val:
            return val.split("|", 1)[0].strip()
        return val.strip()
    return ""


def get_token(cookie: str) -> tuple[str | None, dict]:
    url = "https://user-api.smzdm.com/robot/token"
    params = build_params()
    try:
        resp = requests.post(url, headers=android_headers(cookie), data=params, timeout=20)
    except Exception as exc:
        return None, {"error": f"{type(exc).__name__}: {exc}"}
    try:
        payload = resp.json()
    except Exception:
        return None, {"error": f"非 JSON 响应: {resp.text[:200]}"}
    if str(payload.get("error_code")) != "0":
        return None, payload
    data = payload.get("data") or {}
    token = data.get("token") or data.get("checkin_token")
    if not token:
        return None, {"error": "响应中无 token 字段", "raw": payload}
    return token, payload


def fetch_user_info(cookie: str) -> dict:
    """以 user-api token 接口为权威依据校验登录态"""
    token, info = get_token(cookie)
    code = str((info or {}).get("error_code", ""))
    if code == "0" and token:
        return {"valid": True, "nickname": nickname_from_cookie(cookie) or ""}
    if code == "11111" or "登录" in ((info or {}).get("error_msg") or ""):
        return {"valid": False, "error": "token 接口返回未登录，Cookie 已失效"}
    return {"valid": None, "error": f"token 接口异常：{info}"}


def do_checkin(cookie: str, token: str) -> Result:
    url = "https://user-api.smzdm.com/checkin"
    params = build_params(extra={"token": token})
    try:
        resp = requests.post(
            url, headers=android_headers(cookie, "https://m.smzdm.com/"), data=params, timeout=20
        )
    except Exception as exc:
        return Result("NETWORK", f"请求异常：{type(exc).__name__}: {exc}")
    try:
        payload = resp.json()
    except Exception:
        return Result("UNKNOWN", f"非 JSON 响应（HTTP {resp.status_code}）：{resp.text[:200]}")
    code = str(payload.get("error_code", ""))
    msg = payload.get("error_msg", "") or ""
    data = payload.get("data") or {}
    if code == "0":
        parts = []
        for key, label in (
            ("daily_num", "签到天数"),
            ("checkin_num", "连续签到"),
            ("point", "积分"),
            ("gold", "金币"),
            ("exp", "经验"),
        ):
            if key in data and data[key] not in (None, "", 0):
                parts.append(f"{label} {data[key]}")
        detail = ", ".join(parts) if parts else "签到成功"
        return Result("SUCCESS", detail, payload)
    if "已签到" in msg or "已经签到" in msg or code in ("10001",):
        return Result("ALREADY", msg or "今日已签到", payload)
    if code == "11111" or "登录" in msg:
        return Result("COOKIE_INVALID", msg or "Cookie 已失效", payload)
    if "频繁" in msg or "稍后" in msg or code in ("10002", "10003"):
        return Result("RISK", msg or "请求过于频繁", payload)
    return Result("UNKNOWN", f"[{code}] {msg or '未知错误'}", payload)


def load_cookie() -> str:
    raw = (os.getenv("SMZDM_COOKIE") or "").strip()
    if not raw:
        p = os.path.join("out", "cookie.txt")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                raw = f.read().strip()
    return raw.strip().strip('"').strip("'").replace("\n", "").replace("\r", "")


def main() -> int:
    log("==== 什么值得买每日签到（APP 接口版）开始 ====")
    cookie = load_cookie()
    if not cookie:
        log("错误：未配置 SMZDM_COOKIE，也未找到 out/cookie.txt")
        return EXIT_COOKIE_INVALID
    can_push = notify.has_channel()
    log(f"Cookie 长度 {len(cookie)} 字符")

    log("步骤 1/3：校验登录态 ...")
    info = fetch_user_info(cookie)
    if info.get("valid") is False:
        msg = info.get("error", "Cookie 已失效")
        log(f" X {msg}")
        if can_push:
            notify.notify(
                "【什么值得买】签到失败：Cookie 已失效",
                f"签到未能执行。\n\n原因：{msg}\n\n请重新获取 Cookie 并更新 `SMZDM_COOKIE`。\n\n时间：{now_cst()}",
            )
        return EXIT_COOKIE_INVALID
    nickname = nickname_from_cookie(cookie) or info.get("nickname", "")
    log(f" OK 登录态有效 {mask_name(nickname)}")
    time.sleep(random.uniform(1.0, 2.5))

    log("步骤 2/3：获取签到 token ...")
    token, token_payload = get_token(cookie)
    if not token:
        err = token_payload.get("error_msg") or token_payload.get("error") or token_payload
        log(f" X 获取 token 失败：{err}")
        return EXIT_COOKIE_INVALID if str(token_payload.get("error_code")) == "11111" else EXIT_NETWORK
    log(" OK token 获取成功")
    time.sleep(random.uniform(0.8, 2.0))

    log("步骤 3/3：执行签到 ...")
    result = do_checkin(cookie, token)
    log(f" 结果：{result.status} — {result.message}")

    normal = result.status in ("SUCCESS", "ALREADY")
    force = (os.getenv("FORCE_PUSH") or "").strip() in ("1", "true", "yes")
    today = now_cst()[:10]
    state = _load_state(STATE_FILE)
    pushed_today = state.get("checkin_push_date") == today

    if can_push and normal and pushed_today and not force:
        log(f"今日（{today}）已推送过签到确认，本次静默（FORCE_PUSH=1 可强制推送）")
    elif can_push:
        title = f"【什么值得买】{result.status}"
        body = (
            f"**账号**：{nickname}\n\n"
            f"**结果**：{result.message}\n\n"
            f"**状态**：{result.status}\n\n"
            f"**时间**：{now_cst()}"
        )
        if result.status == "COOKIE_INVALID":
            body += "\n\n请更新 `SMZDM_COOKIE`"
        ok = notify.notify(title, body)
        if ok and normal and not force:
            state["checkin_push_date"] = today
            _save_state(STATE_FILE, state)
    log("==== 结束 ====")
    if result.status in ("SUCCESS", "ALREADY"):
        return EXIT_OK
    if result.status == "COOKIE_INVALID":
        return EXIT_COOKIE_INVALID
    if result.status == "NETWORK":
        return EXIT_NETWORK
    return EXIT_UNKNOWN


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as exc:
        log(f"未捕获异常：{type(exc).__name__}: {exc}")
        import traceback
        traceback.print_exc()
        sys.exit(EXIT_UNKNOWN)
