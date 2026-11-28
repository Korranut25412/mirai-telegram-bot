"""เตือนยื่นภาษีเงินได้บุคคลธรรมดา (ภ.ง.ด.90 / ภ.ง.ด.94) พร้อมตัวเลขที่กรอกได้ทันที

ทำไมต้องมี: ยื่นช้าแม้ภาษี 0 ก็โดนค่าปรับ บอทจึงทักเองทุกครั้งที่ถึงรอบ ไม่ต้องรอให้พี่จำได้

แยกเป็น 2 ชั้น
- ตรรกะล้วน (วันไหนต้องเตือน · คิดภาษี · ประกอบข้อความ) ไม่มี I/O → เทสต์ได้ใน test_tax_reminder.py
- I/O (อ่านยอดขายจากฐานข้อมูลร้าน, อ่าน tax_known.json) แยกไว้ท้ายไฟล์

รายได้มาจากไหน
1. บอทจดขาย bladeball-ledger (ตาราง v_sale บน Supabase) — แม่นสุด แต่เริ่มจด 15 ก.ย. 2026
2. tax_known.json (ไม่ขึ้น git เพราะ repo นี้เป็น public) — ยอดที่ยืนยันแล้วจาก statement
   หรือยอดที่ยื่นไปแล้ว ใช้ปิดช่วงที่บอทยังไม่ได้จด
ถ้าช่วงไหนไม่มีทั้งสองอย่าง ข้อความจะบอกให้เอา statement กรุงไทยมารัน tax_report.py
ห้ามเดาเติมเอง เพราะยอดที่เดาแล้วดูสมเหตุสมผลอันตรายกว่าบอกว่าไม่รู้

ใช้มือ:
  python tax_reminder.py                      # ดูข้อความรอบที่ใกล้สุด (ไม่ส่ง)
  python tax_reminder.py pnd94 --year 2026    # เลือกแบบ/ปีภาษี (ค.ศ.)
  python tax_reminder.py --send               # ส่งเข้า Telegram (ใช้ sendMessage ไม่ชน 409)
"""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
KNOWN_FILE = BASE_DIR / "tax_known.json"
EFILING = "https://efiling.rd.go.th"

# ---------------------------------------------------------------- กติกาภาษี
# ตัวเลขชุดเดียวกับ bladeball-ledger/src/tax.py (ที่มาเขียนไว้ในไฟล์นั้น เช็ก 28 พ.ย. 2026)
# ก๊อปมาแทน import เพราะ tax.py อยู่ใน worktree ที่ยังไม่ merge ถ้าวันหนึ่งโฟลเดอร์นั้นหาย บอทต้องไม่พัง
FILING_THRESHOLD = 60_000      # คนโสด เงินได้นอกจากเงินเดือนเกินนี้ต้องยื่น (ทั้ง 90 และ 94 ใช้ 60,000)
FLAT_EXPENSE_RATE = 0.60       # 40(8) ข้อ (27) ขายของที่ผู้ขายไม่ได้ผลิต หักเหมา 60%
MIN_TAX_RATE = 0.005           # ภาษีขั้นต่ำ 0.5% ของเงินได้ (ม.48(2))
MIN_TAX_FLOOR = 5_000          # คิดได้ไม่เกินนี้ ไม่ต้องใช้วิธีขั้นต่ำ
BRACKETS = [                   # (เพดานบนของขั้น, อัตรา) ขั้นแรก 150,000 ยกเว้น
    (150_000, 0.00), (300_000, 0.05), (500_000, 0.10), (750_000, 0.15),
    (1_000_000, 0.20), (2_000_000, 0.25), (5_000_000, 0.30), (float("inf"), 0.35),
]
INCOME_ITEM = "(27) การขายของนอกจากที่ระบุไว้ในข้ออื่น ซึ่งผู้ขายมิได้เป็นผู้ผลิต"

TH_MONTH = ["", "ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.",
            "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]


@dataclass(frozen=True)
class Form:
    code: str                 # ใช้เป็นคีย์ใน state / tax_known.json
    name: str
    remind: tuple             # (เดือน, วัน) ที่จะทัก ปีละหลายครั้ง ครั้งหลังๆ คือเตือนซ้ำใกล้เส้นตาย
    deadline: tuple           # (เดือน, วัน) เส้นตายตามกฎหมาย
    allowance: int            # ลดหย่อนส่วนตัว
    min_tax_gross: int        # เงินได้ถึงเท่านี้ถึงต้องเทียบวิธีขั้นต่ำ 0.5%
    period_months: int        # ยื่นสำหรับเงินได้กี่เดือนแรกของปีภาษี
    tax_year_offset: int      # ปีภาษี = ปีที่เตือน + offset


FORMS = {
    # ภ.ง.ด.90 ยื่นต้นปีถัดไป สำหรับเงินได้ทั้งปีก่อนหน้า
    "pnd90": Form("pnd90", "ภ.ง.ด.90", ((1, 2), (3, 15), (3, 25)), (3, 31),
                  60_000, 120_000, 12, -1),
    # ภ.ง.ด.94 ยื่นครึ่งปีหลัง สำหรับเงินได้ ม.ค.–มิ.ย. ปีเดียวกัน
    # ลดหย่อนครึ่งเดียว (30,000) · เกณฑ์ภาษีขั้นต่ำครึ่งเดียว (60,000) ตามที่จำได้จากคู่มือ 94
    # ยังไม่ได้เปิดเอกสารยืนยัน แต่มีผลจริงต่อเมื่อครึ่งปีเกิน 1 ล้านเท่านั้น (0.5% ถึงจะเกิน 5,000)
    "pnd94": Form("pnd94", "ภ.ง.ด.94", ((7, 1), (9, 15), (9, 25)), (9, 30),
                  30_000, 60_000, 6, 0),
}


# ---------------------------------------------------------------- วันที่
@dataclass(frozen=True)
class Filing:
    form: Form
    tax_year: int             # ค.ศ.
    start: dt.date            # ช่วงเงินได้ที่ต้องยื่น
    end: dt.date
    deadline: dt.date

    @property
    def key(self) -> str:
        return f"{self.form.code}-{self.tax_year + 543}"   # เช่น pnd94-2569 ให้ตรงกับที่พี่เรียก


def filing_for(code: str, tax_year: int) -> Filing:
    f = FORMS[code]
    end_month = f.period_months
    end = dt.date(tax_year, end_month + 1, 1) - dt.timedelta(days=1) if end_month < 12 else dt.date(tax_year, 12, 31)
    file_year = tax_year - f.tax_year_offset
    return Filing(f, tax_year, dt.date(tax_year, 1, 1), end, dt.date(file_year, *f.deadline))


def due(today: dt.date, sent: set, done: set) -> list[tuple[Filing, str]]:
    """รอบเตือนที่ถึงแล้วแต่ยังไม่ได้ส่ง → [(filing, คีย์รอบ)]

    - ส่งได้ตั้งแต่วันเตือนจนถึงเส้นตาย: ถ้าคอมปิดวันที่ 2 ม.ค. เปิดวันที่ 5 ก็ยังได้ข้อความ
    - คอมปิดนานจนข้ามหลายรอบ ส่งแค่รอบล่าสุดรอบเดียว ไม่ยิงซ้ำสามข้อความติดกัน
    - ยื่นแล้ว (done) หรือเลยเส้นตายแล้ว ไม่เตือน
    """
    out = []
    for f in FORMS.values():
        fl = filing_for(f.code, today.year + f.tax_year_offset)
        if fl.key in done or today > fl.deadline:
            continue
        passed = [dt.date(today.year, m, d) for m, d in f.remind if dt.date(today.year, m, d) <= today]
        if not passed:
            continue
        rkey = f"{fl.key}@{max(passed):%m%d}"
        if rkey not in sent:
            out.append((fl, rkey))
    return out


def current_filing(today: dt.date) -> Filing:
    """รอบที่ /tax ควรโชว์: ช่วงยื่น 94 → 94 · ครึ่งปีแรก → 90 ปีที่แล้ว · ที่เหลือ → 90 ปีนี้ (ยอดถึงวันนี้)"""
    if dt.date(today.year, 7, 1) <= today <= filing_for("pnd94", today.year).deadline:
        return filing_for("pnd94", today.year)
    if today <= filing_for("pnd90", today.year - 1).deadline + dt.timedelta(days=30):
        return filing_for("pnd90", today.year - 1)
    return filing_for("pnd90", today.year)


# ---------------------------------------------------------------- คิดภาษี
def progressive_tax(net: float) -> float:
    tax, lower = 0.0, 0.0
    for upper, rate in BRACKETS:
        if net <= lower:
            break
        tax += (min(net, upper) - lower) * rate
        lower = upper
    return round(tax, 2)


def assess(form: Form, gross: float) -> dict:
    """หักเหมา 60% → ลดหย่อน → ขั้นบันได แล้วเทียบวิธีขั้นต่ำ 0.5%"""
    gross = max(0.0, float(gross))
    expense = round(gross * FLAT_EXPENSE_RATE, 2)
    net = round(max(0.0, gross - expense - form.allowance), 2)
    normal = progressive_tax(net)
    alt = round(gross * MIN_TAX_RATE, 2) if gross >= form.min_tax_gross else 0.0
    use_alt = alt > MIN_TAX_FLOOR and alt > normal
    return {"gross": round(gross, 2), "expense": expense, "net": net,
            "tax": alt if use_alt else normal, "used_min_tax": use_alt,
            "must_file": gross > FILING_THRESHOLD}


# ---------------------------------------------------------------- รวมยอดรายได้
def collect_income(fl: Filing, today: dt.date, known: dict, sales: dict | None) -> dict:
    """รวมยอดของช่วงที่ต้องยื่น จากบอท + ยอดที่ยืนยันแล้ว

    sales = {"first": วันแรกที่บอทจด, "last": วันล่าสุดที่จด, "sum": fn(start, end) -> (บาท, ออเดอร์)}
            None = ต่อฐานข้อมูลไม่ได้
    คืน parts (ที่มาแต่ละท่อน), missing (ช่วงที่ไม่รู้ยอด), partial (ช่วงยังไม่จบ)
    """
    end = min(fl.end, today)
    parts, missing, warn = [], [], []
    first = sales["first"] if sales else None

    # ช่วงก่อนบอทเริ่มจด (หรือทั้งช่วงถ้าต่อฐานข้อมูลไม่ได้) ต้องมียอดยืนยันที่ตรงช่วงเป๊ะ
    gap_end = end if not first else min(end, first - dt.timedelta(days=1))
    if fl.start <= gap_end:
        hit = next((k for k in known.get("income", [])
                    if k["from"] == fl.start.isoformat() and k["to"] == gap_end.isoformat()), None)
        if hit:
            parts.append((fl.start, gap_end, float(hit["baht"]), hit.get("source", "ยอดที่ยืนยันแล้ว")))
        else:
            missing.append((fl.start, gap_end))

    if sales and first <= end:
        s = max(fl.start, first)
        baht, n = sales["sum"](s, end)
        parts.append((s, end, float(baht), f"บอทจดขาย {n:,} ออเดอร์"))
        last = sales["last"]
        if last and (end - last).days > 7:
            warn.append(f"บอทจดล่าสุด {th_date(last)} — ถ้าหลังจากนั้นมีขายแต่ไม่ได้จด ยอดจะต่ำไป "
                        f"ให้เทียบกับ statement ก่อนกรอก")
    if sales is None:
        warn.append("ต่อฐานข้อมูลร้านไม่ได้ตอนนี้ (เน็ต/Supabase) พิมพ์ /tax ใหม่อีกทีได้")

    return {"parts": parts, "missing": missing, "partial": end < fl.end,
            "total": sum(p[2] for p in parts), "warn": warn}


# ---------------------------------------------------------------- ข้อความ
def baht(x: float) -> str:
    return f"{x:,.0f}"


def th_date(d: dt.date, year: bool = False) -> str:
    return f"{d.day} {TH_MONTH[d.month]}" + (f" {d.year + 543}" if year else "")


def build_message(fl: Filing, today: dt.date, inc: dict, h1: dict | None = None,
                  filed_note: str | None = None) -> tuple[str, bool]:
    """คืน (ข้อความ, ต้องเตือนต่อไหม)

    ต้องเตือนต่อ = False เฉพาะตอนรู้ยอดครบแล้วว่าไม่ถึงเกณฑ์ 60,000 (ไม่ต้องยื่น ไม่ต้องทักซ้ำ)
    h1 = ยอดครึ่งปีแรกของปีเดียวกัน (ใช้กับ ภ.ง.ด.90 ช่องภาษีที่จ่ายตาม 94)
    """
    f = fl.form
    left = (fl.deadline - today).days
    L = [f"🧾 **เตือนยื่น {f.name} ปีภาษี {fl.tax_year + 543}**",
         f"เงินได้ช่วง {th_date(fl.start)}–{th_date(fl.end, True)}"]
    if filed_note:
        L.append(f"✅ บันทึกไว้ว่ายื่นแล้ว: {filed_note}")
    if left >= 0:
        L.append(f"⏰ เส้นตาย **{th_date(fl.deadline, True)}** (เหลือ {left} วัน) · ยื่นออนไลน์มักขยายให้อีกราว 8 วัน "
                 f"แต่ไม่ใช่ทุกปี ยื่นก่อนเส้นตายดีสุด เพราะช้าแล้วโดนค่าปรับ")
    else:
        L.append(f"⚠️ เลยเส้นตาย {th_date(fl.deadline, True)} มาแล้ว {-left} วัน → ยื่นย้อนหลังได้ แต่มีค่าปรับ")

    total = inc["total"]
    if inc["missing"]:
        gaps = ", ".join(f"{th_date(a)}–{th_date(b, True)}" for a, b in inc["missing"])
        L += ["", f"❓ **ยังไม่รู้ยอดช่วง {gaps}** บอทยังไม่ได้จดช่วงนั้น และไม่มียอดที่ยืนยันไว้",
              "→ ขอ statement กรุงไทยช่วงนั้นในแอป Krungthai NEXT (Ctrl+P → Save as PDF ให้ปลดรหัส) แล้วรัน",
              "`python tools/tax_report.py --stmt <ไฟล์.pdf> --personal <บัญชีส่วนตัว>...` ในโฟลเดอร์ bladeball-ledger",
              "(คำสั่งเต็มพร้อมเลขบัญชีส่วนตัวอยู่ท้าย ภาษี_2569.md) แล้วให้มิไรใส่ยอดลง tax_known.json",
              f"ยอดที่รู้แล้ว (ยังไม่ครบ ห้ามใช้กรอก): {baht(total)} บาท"]
    else:
        r = assess(f, total)
        if inc["partial"]:
            L += ["", f"📊 ยอด **ถึงวันนี้** ({th_date(today)}) ช่วงยังไม่จบ ตัวเลขจริงบอทจะคิดใหม่ตอนถึงรอบยื่น"]
        if not r["must_file"] and not inc["partial"]:
            L += ["", f"✅ เงินได้ {baht(total)} บาท ไม่เกิน {baht(FILING_THRESHOLD)} → **ไม่ต้องยื่น {f.name}** รอบนี้"]
            L += _sources(inc)
            return "\n".join(L), False
        L += ["", f"📝 **กรอกตามนี้ที่ {EFILING}**",
              "- สถานะ: โสด",
              f"- เงินได้ 40(8) → {INCOME_ITEM}",
              f"- เงินได้พึงประเมิน: **{baht(r['gross'])}** บาท",
              "- ภาษีหัก ณ ที่จ่าย: 0",
              f"- หักค่าใช้จ่ายแบบเหมา 60%: {baht(r['expense'])}",
              f"- ลดหย่อนส่วนตัว: {baht(f.allowance)}",
              f"- เงินได้สุทธิ: {baht(r['net'])}"]
        if f.code == "pnd90":
            if h1 and not h1["missing"] and h1["total"] > FILING_THRESHOLD:
                t94 = assess(FORMS["pnd94"], h1["total"])["tax"]
                L.append(f"- ภาษีที่ชำระไว้แล้วตาม ภ.ง.ด.94: {baht(t94)} (ค่าปรับยื่นช้าไม่นับ)")
            elif h1 and not h1["missing"]:
                L.append("- ภาษีที่ชำระไว้แล้วตาม ภ.ง.ด.94: 0 (ครึ่งปีแรกไม่ถึงเกณฑ์ ไม่ได้ยื่น 94)")
            else:
                L.append("- ภาษีที่ชำระไว้แล้วตาม ภ.ง.ด.94: ดูจากใบเสร็จ 94")
            if h1 and not h1["missing"]:
                L.append(f"  (ยอดครึ่งปีแรกที่ใช้กับ 94 = {baht(h1['total'])} ต้องเป็นฐานเดียวกับยอดทั้งปีนี้)")
        L.append(f"→ ภาษีที่คาดว่าต้องจ่าย: **{baht(r['tax'])} บาท**"
                 + (" (ใช้วิธีขั้นต่ำ 0.5%)" if r["used_min_tax"] else ""))
        if not r["must_file"]:
            L.append(f"(ตอนนี้ยังไม่เกิน {baht(FILING_THRESHOLD)} ถ้าจบช่วงแล้วยังไม่เกิน ไม่ต้องยื่น)")
    L += _sources(inc)
    if inc["warn"]:
        L += [""] + [f"⚠️ {w}" for w in inc["warn"]]
    if not filed_note:
        L += ["", "ยื่นเสร็จแล้วพิมพ์ `/tax ยื่นแล้ว` บอทจะหยุดเตือนรอบนี้"]
    return "\n".join(L), True


def _sources(inc: dict) -> list[str]:
    if not inc["parts"]:
        return []
    out = ["", "ที่มาของยอด"]
    for a, b, v, src in inc["parts"]:
        out.append(f"- {th_date(a)}–{th_date(b, True)}: {baht(v)} ({src})")
    return out


# ---------------------------------------------------------------- I/O
def done_keys(state_done) -> set:
    """รอบที่ไม่ต้องเตือนแล้ว = ที่พี่พิมพ์ /tax ยื่นแล้ว (state) + ที่จดไว้ใน tax_known.json"""
    return set(state_done or []) | set((load_known().get("filed") or {}).keys())


def load_known() -> dict:
    """ยอดที่ยืนยันแล้ว + รายการที่ยื่นแล้ว · ไฟล์ไม่มี/พัง = ไม่มีข้อมูลเสริม (ไม่ล้ม)"""
    try:
        return json.loads(KNOWN_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _ledger_url() -> str | None:
    """DATABASE_URL ของร้าน อ่านจาก .env ของ bladeball-ledger (ไม่ก๊อปรหัสมาไว้ที่บอทนี้)"""
    import os
    path = Path(os.environ.get("LEDGER_ENV") or BASE_DIR.parent / "bladeball-ledger" / ".env")
    try:
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if line.strip().startswith("DATABASE_URL="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return None


def fetch_sales() -> dict | None:
    """อ่านยอดขายจาก v_sale (อ่านอย่างเดียว) · ต่อไม่ได้คืน None ให้ข้อความบอกเอง"""
    url = _ledger_url()
    if not url:
        return None
    try:
        import psycopg
        conn = psycopg.connect(url, connect_timeout=15)
    except Exception:
        return None
    with conn:
        first, last = conn.execute("SELECT min(sold_on), max(sold_on) FROM v_sale").fetchone()
        sums = {}
        for row in conn.execute("SELECT sold_on, sum(price_baht), count(*) FROM v_sale GROUP BY sold_on"):
            sums[row[0]] = (float(row[1] or 0), row[2])
    if not first:
        return None

    def total(a: dt.date, b: dt.date):
        sel = [v for d, v in sums.items() if a <= d <= b]
        return sum(v[0] for v in sel), sum(v[1] for v in sel)
    return {"first": first, "last": last, "sum": total}


def render(fl: Filing, today: dt.date, done: set | None = None) -> tuple[str, bool]:
    """ประกอบข้อความจริง (อ่านฐานข้อมูล + tax_known.json)"""
    known = load_known()
    sales = fetch_sales()
    inc = collect_income(fl, today, known, sales)
    h1 = None
    if fl.form.code == "pnd90":
        h1 = collect_income(filing_for("pnd94", fl.tax_year), today, known, sales)
    filed = (known.get("filed") or {}).get(fl.key)
    if not filed and done and fl.key in done:
        filed = "พิมพ์ /tax ยื่นแล้ว ไว้"
    return build_message(fl, today, inc, h1, filed)


if __name__ == "__main__":
    import argparse
    import sys

    from common import Telegram, allowed_chat_ids, env, load_env, setup_console
    setup_console()
    load_env()
    ap = argparse.ArgumentParser()
    ap.add_argument("form", nargs="?", choices=list(FORMS))
    ap.add_argument("--year", type=int, help="ปีภาษี ค.ศ.")
    ap.add_argument("--today", help="แกล้งทำเป็นวันนี้ YYYY-MM-DD (ไว้ลองข้อความ)")
    ap.add_argument("--send", action="store_true", help="ส่งเข้า Telegram ด้วย")
    a = ap.parse_args()
    today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
    if a.form:
        fl = filing_for(a.form, a.year or today.year + FORMS[a.form].tax_year_offset)
    else:
        fl = current_filing(today)
    text, _ = render(fl, today)
    sys.stdout.reconfigure(encoding="utf-8")
    print(text)
    if a.send:
        Telegram(env("TELEGRAM_BOT_TOKEN")).send_long(allowed_chat_ids()[0], text, file_name="tax")
        print("\nส่งแล้ว")
