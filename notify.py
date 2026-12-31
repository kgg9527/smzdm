#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
统一微信推送模块：方糖（Server酱 Turbo）与 PushPlus 都支持，配置了哪个就用哪个，都配则都发。

方糖（Server酱 Turbo，sct.ftqq.com）：
  - 永久免费版每天 5 条，无需实名认证，不自动扣费；新用户赠 7 天全功能试用
  - 接口：POST https://sctapi.ftqq.com/<SENDKEY>.send
  - 表单字段：title（必填，<=32 字，不能含换行）、desp（正文，GFM Markdown）
  - 返回 {"code": 0, ...} 表示成功

环境变量：
  SCT_SENDKEY      方糖 SendKey
  PUSHPLUS_TOKEN   PushPlus token
  （两者任一或同时配置均可）

两者都未设置时不推送，返回 False，不影响主流程。
"""

import requests

SCT_ENDPOINT = "https://sctapi.ftqq.com/{sendkey}.send"
PUSHPLUS_ENDPOINT = "https://www.pushplus.plus/send"


def _log(msg: str) -> None:
    from datetime import datetime, timedelta, timezone
    cst = timezone(timedelta(hours=8))
    print(f"[{datetime.now(cst).strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


def _clean_sct_key(raw: str) -> str:
    """容错：用户可能粘贴了完整 URL 或带 .send 后缀"""
    key = (raw or "").strip()
    if ".send" in key:
        key = key.split(".send", 1)[0].rstrip("/")
    if "/" in key:
        key = key.rstrip("/").split("/")[-1]
    return key


def send_sct(sendkey: str, title: str, markdown: str) -> bool:
    key = _clean_sct_key(sendkey)
    if not key:
        return False
    # title 不能含换行，且超 32 字会被截断
    safe_title = (title or "").replace("\n", " ").replace("\r", " ").strip()[:32]
    try:
        resp = requests.post(
            SCT_ENDPOINT.format(sendkey=key),
            data={"title": safe_title, "desp": markdown},
            timeout=20,
        )
        payload = resp.json()
        ok = str(payload.get("code")) == "0"
        _log(f"方糖推送{'成功' if ok else '失败'}：{payload.get('message', payload.get('msg', ''))}")
        return ok
    except Exception as exc:
        _log(f"方糖推送异常：{type(exc).__name__}: {exc}")
        return False


def send_pushplus(token: str, title: str, markdown: str) -> bool:
    if not token:
        return False
    try:
        resp = requests.post(
            PUSHPLUS_ENDPOINT,
            json={"token": token, "title": title, "content": markdown, "template": "markdown"},
            timeout=20,
        )
        payload = resp.json()
        ok = str(payload.get("code")) == "200"
        _log(f"PushPlus 推送{'成功' if ok else '失败'}：{payload.get('msg', '')}")
        return ok
    except Exception as exc:
        _log(f"PushPlus 推送异常：{type(exc).__name__}: {exc}")
        return False


def notify(title: str, markdown: str) -> bool:
    """方糖和 PushPlus 哪个配置了就用哪个，都配则都发；都没配跳过。
    只要有一个渠道发送成功即返回 True。"""
    import os

    ok = False
    sct = (os.getenv("SCT_SENDKEY") or "").strip()
    pp = (os.getenv("PUSHPLUS_TOKEN") or "").strip()
    if sct:
        ok = send_sct(sct, title, markdown) or ok
    if pp:
        ok = send_pushplus(pp, title, markdown) or ok
    return ok


def has_channel() -> bool:
    import os
    return bool((os.getenv("SCT_SENDKEY") or "").strip() or (os.getenv("PUSHPLUS_TOKEN") or "").strip())
