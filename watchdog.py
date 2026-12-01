"""เฝ้าเว็บ health ของบอทจดขาย แล้วทักเข้ามิไรบอทตอนล่ม/กลับมา

ทำงานเฉพาะตอนคอมเปิด · การเปิดเว็บเองยังช่วยปลุกเครื่องเช่าที่หลับด้วย
ตั้ง WATCH_URL ใน .env (ว่าง = ปิดฟีเจอร์)
ลองเช็กทีเดียว: python watchdog.py
"""
from __future__ import annotations

import time
import urllib.error
import urllib.request

INTERVAL = 300      # เช็กทุก 5 นาที
RETRY = 60          # พลาดครั้งแรก เช็กซ้ำเร็วๆ ก่อนตัดสินว่าล่มจริง
STALE = 900         # ผลพลาดที่เก่ากว่านี้ (คอมปิด/หลับ) ไม่นับต่อ
FAILS_TO_ALERT = 2


def check(url: str, timeout: float = 90) -> tuple[bool, str]:
    """timeout ยาวเพราะเครื่องฟรีที่หลับอยู่ใช้เวลาตื่นราว 30 วิ"""
    req = urllib.request.Request(url, headers={"User-Agent": "healthcheck"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200, f"HTTP {r.status}"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}"
    except Exception as e:  # ต่อไม่ติด / หมดเวลา
        return False, type(e).__name__


def step(state: dict, ok: bool, reason: str, now: float) -> tuple[dict, str | None]:
    """คืน (สถานะใหม่, ข้อความที่ต้องส่งหรือ None) ไม่แก้ state เดิม"""
    s = dict(state)
    if not s.get("alerted") and now - s.get("last", now) > STALE:
        s = {}
    if ok:
        msg = None
        if s.get("alerted"):
            mins = int((now - s["since"]) // 60)
            msg = (f"✅ บอทจดขายกลับมาแล้วค่ะ (หนูเห็นล่มตั้งแต่ {_hm(s['since'])} · ราว {mins} นาที)\n"
                   "ข้อความที่ค้างจะเข้าเอง ลองเช็กรายการล่าสุดนะคะ")
        return {"last": now}, msg
    s["fails"] = s.get("fails", 0) + 1
    s.setdefault("since", now)
    s["last"] = now
    if s["fails"] >= FAILS_TO_ALERT and not s.get("alerted"):
        s["alerted"] = True
        return s, (f"⚠️ พี่คะ บอทจดขายล่มตั้งแต่ {_hm(s['since'])} ({reason})\n"
                   "หนูจะเปิดเว็บปลุกทุก 5 นาที กลับมาแล้วจะบอกค่ะ")
    return s, None


def _hm(t: float) -> str:
    return time.strftime("%d/%m %H:%M", time.localtime(t))


if __name__ == "__main__":
    from common import env, load_env, setup_console

    setup_console()
    load_env()
    url = env("WATCH_URL")
    print(check(url) if url else "ยังไม่ได้ตั้ง WATCH_URL ใน .env")
