"""Best-effort synchronous FC delivery. Fixed host, no redirects, retries or response logging."""

import json
import re
from dataclasses import dataclass
from http.client import HTTPSConnection
from zoneinfo import ZoneInfo

_KEYS = ("VIDEO_FEISHU_APP_ID", "VIDEO_FEISHU_APP_SECRET", "VIDEO_FEISHU_CHAT_ID")
_SENSITIVE = re.compile(
    r"""bearer\s+|(?:token|secret|authorization|cookie|signature|api[_-]?key)\s*["']?\s*[:=]|"""
    r"https?://|eyJ[\w-]+\.[\w-]+\.|[tua]-[a-z0-9_-]{24,}", re.I)


def _post(path, payload, token=None):
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = "Bearer " + token
    connection = HTTPSConnection("open.feishu.cn", timeout=1)
    try:
        connection.request("POST", "/open-apis/" + path, json.dumps(payload).encode(), headers)
        with connection.getresponse() as response:
            if response.status != 200:
                raise RuntimeError("Watch notification rejected")
            result = json.loads(response.read(65536))
            if type(result.get("code")) is not int or result["code"] != 0:
                raise RuntimeError("Watch notification rejected")
            return result
    finally:
        connection.close()


def _clean(value, credentials):
    text = " ".join(str(value or "").split())
    if _SENSITIVE.search(text) or any(key in text for key in credentials):
        return "[已隐藏]"
    return "".join(c for c in text if c.isprintable())[:512].translate(str.maketrans("<>@", "＜＞＠")) or "未知"


def _plain(text):
    return {"tag": "plain_text", "content": text}


@dataclass(frozen=True, repr=False)
class FeishuWatch:
    app_id: str
    secret: str
    chat: str
    source: str

    def __call__(self, title, count, event):
        auth = _post("auth/v3/tenant_access_token/internal", {"app_id": self.app_id, "app_secret": self.secret})
        token = auth.get("tenant_access_token")
        if not isinstance(token, str) or not token.strip() or not token.isprintable():
            return
        keys = (self.app_id, self.secret, self.chat, token)
        area = event.ip_info or {}
        location = " ".join(str(area.get(key) or "") for key in ("province", "city", "district"))
        when = event.created_at.astimezone(ZoneInfo("Asia/Shanghai"))
        body = (f"标题：{_clean(title, keys)}\n观看次数：{count}\n北京时间：{when:%Y-%m-%d %H:%M:%S}"
                f"\nIP：{_clean(event.visit.ip, keys)}\n地区：{_clean(location, keys)}"
                f"\n用户代理：{_clean(event.visit.user_agent, keys)}\n来源：{self.source}")
        if any(key in body for key in keys):
            return
        card = {"header": {"template": "blue", "title": _plain("视频观看记录")},
                "elements": [{"tag": "div", "text": _plain(body)}]}
        _post("im/v1/messages?receive_id_type=chat_id",
              {"receive_id": self.chat, "msg_type": "interactive", "content": json.dumps(card, ensure_ascii=False)},
              token)


def configured_notifier(env, source):
    values = [env.get(key, "").strip() for key in _KEYS]
    return FeishuWatch(*values, source) if all(values) else None
