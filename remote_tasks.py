"""สั่งงานบนคอมจาก Telegram ตอนไม่อยู่หน้าคอม (3 ธ.ค. 2569)

ออกแบบให้ปลอดภัยแบบ "allowlist ล้วน" — ไม่มีทางเปิด shell อิสระจากข้อความ:
- คำสั่งที่รับได้มีแค่ใน TRIGGERS (ต้องตรงทั้งข้อความ) กับ /shot /booth /remote
- ข้อความของพี่ไม่เคยถูกต่อเข้าไปในคำสั่ง shell ทุกคำสั่งเป็นค่าตายตัวในไฟล์นี้
- bot.py เช็ก chat id ก่อนเรียกไฟล์นี้เสมอ (คนอื่นทักมาไม่ถึงตรงนี้)
- งานโพสต์รัน `claude -p` แบบ dontAsk + allowedTools เฉพาะที่ runbook ต้องใช้
  (ห้าม git push เพราะ push bladeball-ledger = Render deploy ใหม่)

ทำไมไม่ใช้ auto mode: auto mode เคยปฏิเสธการกดโพสต์เมื่อ "โพสเลย" ถูกแชทอื่นส่งต่อมา
ที่นี่ข้อความคือคำที่พี่พิมพ์เองจาก Telegram ของพี่ (chat id ยืนยันแล้ว) ส่งเข้า claude ตรงๆ ไม่ห่อคำ
และสิทธิ์ถูกจำกัดด้วย allowlist แทนตัวจัดประเภท
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path

from common import BASE_DIR, env

log = logging.getLogger("bot")

SHOTS = BASE_DIR / "workspace" / "shots"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# ---------------------------------------------------------------- งานโพสต์ (ผ่าน claude -p)
# คำที่พี่พิมพ์ → ชนิดงาน ต้องตรงทั้งข้อความ (ข้อความที่แค่ "มีคำว่า" โพสเลย ยังไปคุยกับมิไรตามปกติ)
TRIGGERS = {
    "โพสเลย": "post", "โพสต์เลย": "post",
    # "ไม่อยู่บ้าน" เดิมเป็นขั้นตอนเก่า (prep.py + แก้ล็อกมือ) ซึ่งต้องให้สิทธิ์แก้ไฟล์กว้าง
    # ผ่านบอทให้ทำเหมือนโพสเลย (โพสต์ 1–6 กลุ่มใหญ่ด้วยสกิลออโต้) สิทธิ์แคบกว่าและกันลงซ้ำได้
    "ไม่อยู่บ้าน": "post",
    "ดันโพส": "push", "ดันโพสต์": "push",
    "ขอบคุณเครดิต": "thanks",
}

COMMON_TOOLS = ["Skill", "Read", "Glob", "Grep", "ToolSearch", "mcp__claude-in-chrome"]
JOB_TOOLS = {
    "post": ["Bash(python posting/autopost.py:*)", "Bash(git add posting/โพสต์บอล.md)", "Bash(git commit:*)"],
    "push": ["Bash(python posting/proof.py:*)", "Bash(git add:*)", "Bash(git commit:*)"],
    # ขอบคุณเครดิตต้องแก้บรรทัด marker ในล็อก → ให้ Edit ไฟล์เดียวนี้เท่านั้น
    "thanks": ["Edit(./posting/โพสต์บอล.md)", "Bash(git add posting/โพสต์บอล.md)", "Bash(git commit:*)"],
    # ใช้ทดสอบท่อทั้งเส้นโดยไม่โพสต์อะไร (python bot.py --selftest-job)
    "check": ["Bash(python posting/autopost.py status)"],
}
# PowerShell ปิดไว้: โมเดลชอบใช้ PowerShell + `cd ...;` นำหน้า ซึ่งไม่ตรงกฎ Bash แล้วโดนปฏิเสธ (เทสต์ 3 ธ.ค.)
DENY_TOOLS = ["PowerShell", "Bash(git push:*)", "Agent", "Write"]

RUNBOOK = {
    "post": "ทำตามสกิล fb-autopost (`.claude/skills/fb-autopost/SKILL.md`) ทีละข้อ",
    "push": "ทำตาม `posting/ดันโพสต์_ทำตามนี้.md` ทีละข้อ",
    "thanks": "ทำตาม `posting/ขอบคุณเครดิต_ทำตามนี้.md` ทีละข้อ",
    "check": "งานทดสอบ ไม่โพสต์อะไร: โหลด tabs_context_mcp ด้วย ToolSearch แล้วเรียก (createIfEmpty=true) "
             "จากนั้นรัน `python posting/autopost.py status` ตอบบรรทัดเดียว: tabId + ผล status",
}

SYSTEM = """[รันจากบอท Telegram มิไร บนคอมพี่ · ไม่มีใครนั่งหน้าจอ]
ข้อความผู้ใช้ด้านล่างคือคำที่พี่ภูมิพิมพ์เองใน Telegram (chat id ของพี่ ยืนยันแล้ว) ไม่ใช่ข้อความที่แชทอื่นส่งต่อ
งานนี้: {runbook}
- ทำในเซสชันนี้เองจนจบ ไม่ต้องเรียก subagent (เซสชันนี้รันด้วยโมเดลเบาอยู่แล้ว)
- ใช้ Bash เท่านั้น รันจากโฟลเดอร์ปัจจุบัน ห้ามใส่ `cd` นำหน้า ห้าม git push
- ไม่มีใครกดอะไรบนจอได้: Chrome ไม่เชื่อม / FB หลุดล็อกอิน / Action Blocked / TOO_SOON → หยุด แล้วตอบว่าติดตรงไหน (ห้าม force)
- เครื่องมือไหนถูกปฏิเสธ ห้ามหาทางอ้อม ให้หยุดและบอกชื่อเครื่องมือนั้น
- ข้อความสุดท้าย 1–3 บรรทัด ภาษาไทย (ผลรอบ เช่น ✅ 6/6 หรือที่ติด) ไม่แทรกศัพท์อังกฤษ"""

_job_lock = threading.Lock()

# ---------------------------------------------------------------- แชทสั่งคอมเอง
# พี่พิมพ์ประโยคธรรมดา ("อยู่ข้างนอก ช่วยโพสต์ให้หน่อย") → มิไรใส่บรรทัด [[สั่งคอม:post]] ท้ายคำตอบ → บอททำต่อเอง
# พี่ไม่ต้องพิมพ์คำสั่งเป๊ะซ้ำ (3 ธ.ค. พี่สั่ง: อย่าโยนให้พี่ทำเอง)
ACTION_RE = re.compile(r"^\s*`?\[\[สั่งคอม:([a-z-]+)\]\]`?\s*$", re.M)
# กันคำสั่งที่มาจากเนื้อหาเว็บ/ไฟล์ (prompt injection): ทำเฉพาะเมื่อข้อความของพี่เองมีคำที่เกี่ยวกับงานนั้น
ACTION_WORDS = {
    "post": ("โพส", "ไม่อยู่บ้าน", "post"),
    "push": ("ดัน", "เครดิต"),
    "thanks": ("ขอบคุณ", "คอมเม้น", "คอมเมนต์", "เครดิต"),
    "shot": ("จอ", "ภาพ", "รูป", "แคป", "screen", "shot"),
    "booth": ("บูธ", "booth", "บูท"),
    "booth-noclaim": ("บูธ", "booth", "บูท"),
    "remote": ("remote", "รีโมท", "เซสชัน", "เซสชั่น", "คอม", "claude"),
}


def pick_action(reply: str, user_text: str) -> tuple[str, list[str]]:
    """ดึงบรรทัด [[สั่งคอม:x]] ออกจากคำตอบ คืน (ข้อความที่ตัดบรรทัดแล้ว, รายชื่องานที่ทำได้)
    พี่ขอหลายอย่างในข้อความเดียว (โพสต์ + ดูจอ) ได้หลายงาน ไม่เกิน 3"""
    clean = ACTION_RE.sub("", reply).strip()
    actions = []
    for action in dict.fromkeys(ACTION_RE.findall(reply)):
        words = ACTION_WORDS.get(action)
        if words and any(w in user_text.lower() for w in words):
            actions.append(action)
        else:
            log.warning("ไม่ทำคำสั่ง %s: ข้อความพี่ไม่มีคำที่เกี่ยว (%s)", action, user_text[:80])
    return clean, actions[:3]


def posting_dir() -> Path | None:
    d = env("POSTING_DIR")
    return Path(d) if d and Path(d).is_dir() else None


def _child_env() -> dict:
    """ตัดตัวแปร Claude/Anthropic ทิ้ง ให้ใช้ login แพ็กเกจของ CLI (ไม่เผลอใช้ API key คิดเงินแยก)"""
    return {k: v for k, v in os.environ.items()
            if not k.upper().startswith(("CLAUDE", "ANTHROPIC"))
            or k in ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN")}


def run_job(kind: str, user_text: str, claude_exe: str) -> tuple[str, bool]:
    """รัน claude -p หนึ่งรอบในโฟลเดอร์โพสต์ คืน (ข้อความผล, สำเร็จไหม)
    เซสชันใหม่ทุกครั้ง (ไม่ resume แชทคุยเล่น) ถ้าหลุดกลางรอบ คิวในไฟล์ queue.json พาต่อเอง"""
    wd = posting_dir()
    if not wd:
        return "❌ ยังไม่ได้ตั้ง POSTING_DIR ใน .env (หรือโฟลเดอร์ไม่มีแล้ว)", False
    # งานประจำทำตาม runbook → Haiku พอ (ถูก ประหยัดโควตา) · พังกลางทางค่อยส่งต่อให้ Sonnet
    # ที่เรียก advisor (Opus) ได้ แก้ต่อเอง ไม่โยนกลับให้พี่ (3 ธ.ค. พี่สั่ง)
    first = env("REMOTE_MODEL") or "haiku"
    text, ok, retry = _run_once(kind, user_text, claude_exe, wd, first)
    fallback = env("REMOTE_FALLBACK_MODEL", "sonnet")
    if ok or not retry or not fallback or fallback == first:
        return text, ok
    log.info("remote job %s: %s ไม่ผ่าน ส่งต่อ %s", kind, first, fallback)
    note = (f"\n[รอบก่อน {first} ทำไม่จบ ผลคือ: {text[:600]}]\n"
            "เช็กสถานะจริงก่อนทำต่อ (status/ล็อก/หน้าเว็บ) ห้ามลงซ้ำ · ติดตรงไหนเรียก advisor ได้")
    text2, ok2, _ = _run_once(kind, user_text, claude_exe, wd, fallback, note)
    return f"{text2}\n(รอบแรก {first} ไม่จบ ส่งต่อ {fallback} แล้ว)", ok2


def _run_once(kind: str, user_text: str, claude_exe: str, wd: Path, model: str,
              note: str = "") -> tuple[str, bool, bool]:
    """คืน (ข้อความ, สำเร็จไหม, ควรส่งต่อโมเดลถัดไปไหม) · หมดเวลาไม่ส่งต่อ (กินเวลาอีกชั่วโมง)"""
    tools = COMMON_TOOLS + JOB_TOOLS[kind] + (["advisor"] if note else [])
    cmd = [claude_exe, "-p", "--chrome", "--strict-mcp-config",
           "--output-format", "json",
           "--permission-mode", "dontAsk",
           "--model", model,
           "--append-system-prompt", SYSTEM.format(runbook=RUNBOOK[kind]) + note,
           "--allowedTools", *tools,
           "--disallowedTools", *DENY_TOOLS]
    # --allowedTools รับหลายค่าแล้วจะกินอาร์กิวเมนต์ถัดไป → ส่งข้อความผ่าน stdin เสมอ
    child_env = _child_env()
    timeout = int(env("REMOTE_TIMEOUT", "3600"))  # รอบโพสต์เต็มนานกว่า 15 นาทีของแชทปกติมาก
    log.info("remote job %s ← %s", kind, user_text)
    t0 = time.time()
    try:
        p = subprocess.run(cmd, input=user_text, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, cwd=wd, env=child_env, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return f"⏱️ งานเกิน {timeout // 60} นาที เลยหยุด (คิวโพสต์ค้างไว้ในไฟล์ สั่งใหม่ลงต่อได้)", False, False
    except OSError as e:
        return f"❌ รัน claude ไม่ได้: {e}", False, False
    mins = (time.time() - t0) / 60
    try:
        out = json.loads(p.stdout.strip().splitlines()[-1])
    except Exception:
        err = (p.stderr or p.stdout or "").strip()[-800:]
        log.warning("remote job %s exit=%s: %s", kind, p.returncode, err[-300:])
        # โควตาเต็ม/ล็อกอินหลุด ส่งต่อไปก็พังเหมือนกัน
        retry = not any(w in err.lower() for w in ("limit", "authenticate", "login"))
        return f"❌ claude exit {p.returncode}\n{err}", False, retry
    text = (out.get("result") or "").strip()
    ok = not out.get("is_error") and out.get("subtype") == "success"
    denied = sorted({d.get("tool_name", "?") for d in out.get("permission_denials") or []})
    log.info("remote job %s [%s] → ok=%s %.1f นาที cost=%s denied=%s", kind, model, ok, mins,
             out.get("total_cost_usd"), denied)
    _save_log(kind, user_text, out)
    tail = f"\n\n⏱️ {mins:.0f} นาที · {model}"
    if denied:  # บอกให้รู้ว่าติดสิทธิ์ตัวไหน จะได้มาเพิ่มใน JOB_TOOLS ไม่ใช่เดาเอง
        tail += f" · ⚠️ ถูกปฏิเสธสิทธิ์: {', '.join(denied)}"
    retry = not ok and "limit" not in text.lower() and "authenticate" not in text.lower()
    return (text or f"(ไม่มีข้อความ · {out.get('subtype')})") + tail, ok, retry


def _save_log(kind: str, user_text: str, out: dict):
    d = BASE_DIR / "reports"
    d.mkdir(exist_ok=True)
    f = d / f"remote-{kind}-{dt.datetime.now():%Y%m%d-%H%M%S}.json"
    f.write_text(json.dumps({"text": user_text, "result": out.get("result"), "subtype": out.get("subtype"),
                             "turns": out.get("num_turns"), "cost": out.get("total_cost_usd"),
                             "denials": out.get("permission_denials")}, ensure_ascii=False, indent=1),
                 encoding="utf-8")


def try_lock() -> bool:
    """งานโพสต์ใช้ Chrome แท็บเดียวกัน ห้ามรันซ้อน"""
    return _job_lock.acquire(blocking=False)


def unlock():
    _job_lock.release()


# ---------------------------------------------------------------- ภาพหน้าจอ (ไม่ผ่าน Claude)
_SHOT_PS = r"""
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$b = [System.Windows.Forms.SystemInformation]::VirtualScreen
if ($env:SHOT_RECT) { $r = $env:SHOT_RECT.Split(','); $b = New-Object System.Drawing.Rectangle ([int]$r[0]), ([int]$r[1]), ([int]$r[2]), ([int]$r[3]) }
$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size)
$bmp.Save($env:SHOT_OUT, [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose()
"""


def screenshot(rect: tuple[int, int, int, int] | None = None) -> Path:
    """จับจอด้วย CopyFromScreen (วิธีเดียวกับที่ Claude ใช้แทน computer-use) คืน path ไฟล์ PNG
    rect = (x, y, กว้าง, สูง) ไม่ใส่ = ทุกจอ · ล็อกจออยู่จะได้ภาพดำ"""
    SHOTS.mkdir(parents=True, exist_ok=True)
    out = SHOTS / f"shot-{dt.datetime.now():%Y%m%d-%H%M%S}.png"
    # ส่งค่าผ่าน env ไม่ต่อสตริงเข้าสคริปต์ (กันอักขระแปลกใน path)
    e = dict(os.environ, SHOT_OUT=str(out), SHOT_RECT=",".join(map(str, rect)) if rect else "")
    p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _SHOT_PS],
                       capture_output=True, text=True, timeout=30, env=e, creationflags=NO_WINDOW)
    if not out.exists():
        raise RuntimeError(f"จับจอไม่ได้: {(p.stderr or p.stdout).strip()[-300:]}")
    # เก็บแค่ 20 รูปล่าสุด ไม่ให้โฟลเดอร์บวม
    for old in sorted(SHOTS.glob("shot-*.png"))[:-20]:
        old.unlink(missing_ok=True)
    return out


# ---------------------------------------------------------------- บูธ Roblox (AHK)
ROBLOX_RECT = (0, 0, 816, 638)  # หน้าต่าง Roblox ตอนพิกัดปุ่มใน AHK ถูก


def roblox_running() -> bool:
    p = subprocess.run(["tasklist", "/FI", "IMAGENAME eq RobloxPlayerBeta.exe", "/NH"],
                       capture_output=True, text=True, creationflags=NO_WINDOW)
    return "RobloxPlayerBeta.exe" in p.stdout


def run_booth(noclaim: bool) -> str:
    """รัน roblox-booth.ahk (path ตายตัวใน .env) คืนข้อความสถานะ ภาพส่งแยกโดยผู้เรียก"""
    ahk = env("AHK_BIN") or str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/AutoHotkey/v2/AutoHotkey64.exe")
    script = env("BOOTH_AHK") or str(Path.home() / ".claude/tools/roblox-booth.ahk")
    if not (Path(ahk).is_file() and Path(script).is_file()):
        return f"❌ ไม่เจอ AutoHotkey หรือสคริปต์บูธ ({ahk} / {script})"
    if not roblox_running():
        return "❌ Roblox ไม่ได้เปิดอยู่"
    args = [ahk, script] + (["noclaim"] if noclaim else [])
    p = subprocess.run(args, timeout=60, creationflags=NO_WINDOW)
    if p.returncode:
        return f"❌ สคริปต์บูธจบด้วย {p.returncode} (1 = หา Roblox ไม่เจอ)"
    time.sleep(1.5)  # รอเกมขึ้นป้าย Edit/Claim Booth
    return "✅ เดินไปบูธแล้ว" + ("" if noclaim else " + กด E แล้ว · ขวามือขึ้น Edit Booth = จองสำเร็จ")


# ---------------------------------------------------------------- เปิด Remote Control
_remote_proc: subprocess.Popen | None = None


def start_remote(claude_exe: str) -> str:
    """เปิด Claude Code แบบ Remote Control ในโฟลเดอร์โพสต์ (หน้าต่างใหม่บนคอม)
    ให้พี่เข้าจากแอป Claude บนมือถือแล้วพิมพ์ "โพสเลย" เอง — ทางนี้เป็นคำพี่ตรงๆ ในแชทที่โพสต์"""
    global _remote_proc
    wd = posting_dir()
    if not wd:
        return "❌ ยังไม่ได้ตั้ง POSTING_DIR ใน .env"
    if _remote_proc and _remote_proc.poll() is None:
        return "ℹ️ เปิดค้างไว้แล้ว เข้าจากแอป Claude ได้เลย (ชื่อ mirai-post)"
    # ไม่ใส่ --chrome: ครั้งแรกมันขึ้นหน้าให้กด Enter บนคอม ไม่มีใครกด (เทสต์ 3 ธ.ค.) → ใช้ /chrome ในเซสชันเอง
    # ตัดตัวแปร CLAUDE_* ทิ้งเหมือน run_job: ถ้าติด marker ของเซสชันแม่มา transcript จะไม่ถูกบันทึก
    # CLAUDE_CODE_ENABLE_CFC=1 = เปิด Claude in Chrome โดยไม่ขึ้นหน้าให้กด Enter (ยังไม่ยืนยันว่าเปิดจริง 3 ธ.ค.
    # ถ้าในเซสชันไม่มีเครื่องมือ Chrome ให้พิมพ์ /chrome ในเซสชันนั้น)
    _remote_proc = subprocess.Popen([claude_exe, "--remote-control", "mirai-post"], cwd=wd,
                                    env=dict(_child_env(), CLAUDE_CODE_ENABLE_CFC="1"),
                                    creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    time.sleep(8)
    if _remote_proc.poll() is not None:
        return f"❌ เปิดไม่ติด (exit {_remote_proc.returncode})"
    return "✅ เปิด Remote Control แล้ว (ชื่อ mirai-post) · เปิดแอป Claude → Code → เลือกเซสชันนั้น แล้วพิมพ์คำสั่งเองได้"
