"""ดึงเมล Gmail ช่วง N ชม.ล่าสุดผ่าน IMAP (อ่านอย่างเดียว ไม่ทำเครื่องหมายว่าอ่านแล้ว) เพื่อแนบท้ายข่าวเช้า

ต้องตั้งใน .env: GMAIL_ADDRESS, GMAIL_APP_PASSWORD (App Password 16 ตัว ไม่ใช่รหัส Gmail จริง)
ทดสอบ: python mail_digest.py
"""
from __future__ import annotations

import email
import json
import email.header
import email.utils
import imaplib
import re
from email.message import Message

from common import BASE_DIR, env

MAX_MAILS = 40
SNIPPET = 300


def _decode(value: str | None) -> str:
    if not value:
        return ""
    parts = []
    for text, enc in email.header.decode_header(value):
        if isinstance(text, bytes):
            text = text.decode(enc or "utf-8", errors="replace")
        parts.append(text)
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def _strip_html(html: str) -> str:
    html = re.sub(r"(?is)<(style|script|head)\b.*?</\1>|<!--.*?-->", " ", html)
    return re.sub(r"&nbsp;|&#160;", " ", re.sub(r"<[^>]+>", " ", html))


def _body_parts(msg: Message) -> tuple[str, str]:
    plain, html = "", ""
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.get_content_maintype() != "text" or part.get_filename():
            continue
        payload = part.get_payload(decode=True) or b""
        text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        if part.get_content_subtype() == "plain" and not plain:
            plain = text
        elif part.get_content_subtype() == "html" and not html:
            html = text
    return plain, html


def _body_text(msg: Message) -> str:
    plain, html = _body_parts(msg)
    if plain and plain.count("{") < 3:  # บางเมล text/plain เป็น CSS ขยะ → ใช้ html แทน
        return plain
    return _strip_html(html) or _strip_html(plain)


def _domains(text: str) -> list[str]:
    found = re.findall(r"https?://([^/\s\"'<>)&;?#]+)", text)
    return sorted({d.lower().split(":")[0] for d in found})[:6]


SEEN_FILE = BASE_DIR / "mail_seen.json"
_pending: list[str] = []


def _load_seen() -> list[str]:
    try:
        return json.loads(SEEN_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def commit_seen():
    """เรียกหลังส่งข่าวเช้าสำเร็จ → เมลที่สรุปไปแล้วจะไม่โผล่ซ้ำ"""
    global _pending
    if _pending:
        seen = _load_seen() + [m for m in _pending if m not in _load_seen()]
        SEEN_FILE.write_text(json.dumps(seen[-1000:]), encoding="utf-8")
    _pending = []


def _all_mail(M) -> str:
    typ, boxes = M.list()
    for b in boxes or []:
        line = b.decode("utf-8", "replace") if isinstance(b, bytes) else str(b)
        if r"\All" in line:
            return line.rsplit(' "/" ', 1)[-1].strip()
    return "INBOX"


def fetch(hours: int | None = None) -> str:
    """คืนเมลใหม่ที่ยังไม่เคยสรุป และไม่ใช่เธรดที่พี่ตอบไปแล้ว · "" = ยังไม่ตั้งค่า"""
    global _pending
    user, pw = env("GMAIL_ADDRESS"), env("GMAIL_APP_PASSWORD").replace(" ", "")
    if not user or not pw:
        return ""
    hours = hours or int(env("MAIL_HOURS", "24") or 24)
    days = max(1, -(-hours // 24))
    query = f"newer_than:{days}d -category:promotions -category:social -in:spam -in:trash"
    seen = set(_load_seen())
    try:
        with imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=30) as M:
            M.login(user, pw)
            M.select(_all_mail(M), readonly=True)
            typ, data = M.search(None, "X-GM-RAW", f'"{query}"')
            ids = (data[0] or b"").split()[-MAX_MAILS:] if typ == "OK" else []
            mails = []
            if ids:  # ดึงทีเดียว แค่ 150KB แรกของแต่ละเมล (ข้ามไฟล์แนบใหญ่)
                typ, data = M.fetch(b",".join(ids), "(X-GM-THRID BODY.PEEK[]<0.150000>)")
                for d in data if typ == "OK" else []:
                    if not isinstance(d, tuple):
                        continue
                    thr = re.search(rb"X-GM-THRID (\d+)", d[0])
                    msg = email.message_from_bytes(d[1])
                    try:
                        when = email.utils.parsedate_to_datetime(msg.get("Date", "")).astimezone()
                    except (TypeError, ValueError):
                        continue
                    mails.append((thr.group(1) if thr else b"", when, msg))
    except (imaplib.IMAP4.error, OSError) as e:
        return f"(ดึงเมลไม่สำเร็จ: {type(e).__name__} {str(e)[:120]})"

    me = user.lower()
    from_me = lambda m: email.utils.parseaddr(_decode(m.get("From")))[1].lower() == me
    latest = {}
    for thr, when, msg in mails:
        if thr not in latest or when > latest[thr][0]:
            latest[thr] = (when, msg)
    replied = {t for t, (_, m) in latest.items() if from_me(m)}  # เธรดที่พี่ตอบล่าสุดแล้ว = คุยแล้ว

    items, _pending = [], []
    for thr, when, msg in sorted(mails, key=lambda x: x[1], reverse=True):
        mid = (msg.get("Message-ID") or "").strip()
        if thr in replied or from_me(msg) or (mid and mid in seen):
            continue
        _pending.append(mid)
        plain, html = _body_parts(msg)
        snippet = re.sub(r"\s+", " ", _body_text(msg))[:SNIPPET]
        name, addr = email.utils.parseaddr(_decode(msg.get("From")))
        items.append(
            f"- [{when:%d/%m %H:%M}] จาก: {name} <{addr}> | เรื่อง: {_decode(msg.get('Subject'))}\n"
            f"  ตัวอย่าง: {snippet}\n"
            f"  โดเมนลิงก์: {', '.join(_domains(plain + html)) or '-'}"
        )
    return "\n".join(items) if items else "(ไม่มีเมลใหม่ที่ยังไม่ได้สรุป)"


if __name__ == "__main__":
    from common import load_env, setup_console
    setup_console()
    load_env()
    out = fetch()
    print(out or "ยังไม่ได้ตั้ง GMAIL_ADDRESS / GMAIL_APP_PASSWORD ใน .env")
