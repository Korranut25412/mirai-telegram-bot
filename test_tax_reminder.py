"""เทสต์ตรรกะเตือนภาษี (ไม่ต่อเน็ต ไม่ต่อฐานข้อมูล ไม่ส่ง Telegram)

    python test_tax_reminder.py      # ต้องขึ้น "ผ่านหมด"
"""
import datetime as dt

import tax_reminder as T

D = dt.date
fails = []


def check(name, got, want):
    if got != want:
        fails.append(f"{name}: ได้ {got!r} ต้องได้ {want!r}")


def keys(today, sent=(), done=()):
    return [rk for _, rk in T.due(today, set(sent), set(done))]


# ---------- ช่วงเวลาของแต่ละแบบ
f90 = T.filing_for("pnd90", 2026)
check("90 ช่วงเงินได้", (f90.start, f90.end), (D(2026, 1, 1), D(2026, 12, 31)))
check("90 เส้นตายปีถัดไป", f90.deadline, D(2027, 3, 31))
check("90 คีย์ พ.ศ.", f90.key, "pnd90-2569")
f94 = T.filing_for("pnd94", 2026)
check("94 ช่วงเงินได้", (f94.start, f94.end), (D(2026, 1, 1), D(2026, 6, 30)))
check("94 เส้นตายปีเดียวกัน", f94.deadline, D(2026, 9, 30))

# ---------- วันไหนต้องเตือน
check("1 ม.ค. ยังไม่เตือน", keys(D(2027, 1, 1)), [])
check("2 ม.ค. เตือน 90 ปีก่อน", keys(D(2027, 1, 2)), ["pnd90-2569@0102"])
check("ส่งแล้วไม่ซ้ำวันเดิม", keys(D(2027, 1, 2), sent=["pnd90-2569@0102"]), [])
check("คอมปิดวันเตือน เปิดวันหลังยังได้", keys(D(2027, 1, 9)), ["pnd90-2569@0102"])
check("ระหว่างรอบไม่ทักซ้ำ", keys(D(2027, 2, 20), sent=["pnd90-2569@0102"]), [])
check("15 มี.ค. เตือนซ้ำ", keys(D(2027, 3, 15), sent=["pnd90-2569@0102"]), ["pnd90-2569@0315"])
check("ข้ามหลายรอบ ส่งแค่รอบล่าสุด", keys(D(2027, 3, 26)), ["pnd90-2569@0325"])
check("วันเส้นตายยังเตือนได้", keys(D(2027, 3, 31), sent=["pnd90-2569@0315"]), ["pnd90-2569@0325"])
check("เลยเส้นตายเงียบ", keys(D(2027, 4, 1)), [])
check("ยื่นแล้วไม่เตือน", keys(D(2027, 3, 25), done=["pnd90-2569"]), [])
check("30 มิ.ย. ยังไม่เตือน 94", keys(D(2027, 6, 30)), [])
check("1 ก.ค. เตือน 94 ปีเดียวกัน", keys(D(2027, 7, 1)), ["pnd94-2570@0701"])
check("25 ก.ย. เตือน 94 ซ้ำ", keys(D(2027, 9, 25), sent=["pnd94-2570@0915"]), ["pnd94-2570@0925"])
check("1 ต.ค. เลย 94 แล้ว", keys(D(2027, 10, 1)), [])
check("พ.ย. ไม่มีอะไรต้องเตือน", keys(D(2026, 11, 28)), [])
check("ปีอธิกสุรทิน 2028", keys(D(2028, 1, 2)), ["pnd90-2570@0102"])

# ---------- /tax โชว์รอบไหน
check("/tax พ.ย. = 90 ปีนี้", T.current_filing(D(2026, 11, 28)).key, "pnd90-2569")
check("/tax ก.พ. = 90 ปีก่อน", T.current_filing(D(2027, 2, 1)).key, "pnd90-2569")
check("/tax ส.ค. = 94 ปีนี้", T.current_filing(D(2027, 8, 1)).key, "pnd94-2570")

# ---------- คิดภาษี: 85,000 - เหมา 51,000 - ลดหย่อน 30,000 = 4,000
r = T.assess(T.FORMS["pnd94"], 85_000)
check("94 เงินได้สุทธิ", r["net"], 4_000)
check("94 สุทธิไม่ถึง 150,000 ภาษี 0", r["tax"], 0)
check("เกณฑ์ 60,000 พอดี ไม่ต้องยื่น", T.assess(T.FORMS["pnd94"], 60_000)["must_file"], False)
check("เกิน 60,000 1 บาท ต้องยื่น", T.assess(T.FORMS["pnd94"], 60_001)["must_file"], True)
check("90 รายรับ 525,000 ภาษียัง 0", T.assess(T.FORMS["pnd90"], 525_000)["tax"], 0)
check("90 รายรับ 535,000 เริ่มเสีย 200", T.assess(T.FORMS["pnd90"], 535_000)["tax"], 200)
# 2 ล้าน: สุทธิ 740,000 → 7,500 + 20,000 + 36,000 = 63,500 มากกว่าขั้นต่ำ 10,000 → ใช้วิธีปกติ
r = T.assess(T.FORMS["pnd90"], 2_000_000)
check("รายรับ 2 ล้าน ขั้นบันได", (r["net"], r["tax"], r["used_min_tax"]), (740_000, 63_500, False))
# 1.1 ล้าน: สุทธิ 380,000 → 7,500 + 8,000 = 15,500 · ขั้นต่ำ 5,500 น้อยกว่า → ไม่ใช้
r = T.assess(T.FORMS["pnd90"], 1_100_000)
check("รายรับ 1.1 ล้าน", (r["tax"], r["used_min_tax"]), (15_500, False))


# ---------- รวมยอด: ช่วงที่บอทไม่ได้จด ต้องไม่เดา
def fake_sales(first, last, per_day=1000):
    return {"first": first, "last": last,
            "sum": lambda a, b: (per_day * ((min(b, last) - a).days + 1), 1)}


inc = T.collect_income(f94, D(2026, 11, 28), {}, fake_sales(D(2026, 9, 15), D(2026, 11, 28)))
check("94 ปี 2569 บอทไม่ครอบคลุม → missing", inc["missing"], [(D(2026, 1, 1), D(2026, 6, 30))])
text, keep = T.build_message(f94, D(2026, 9, 15), inc)
check("ไม่รู้ยอด → บอกให้รัน tax_report", "tax_report.py" in text and "ห้ามใช้กรอก" in text, True)
check("ไม่รู้ยอด → ยังต้องเตือนต่อ", keep, True)

known = {"income": [{"from": "2026-01-01", "to": "2026-06-30", "baht": 85000, "source": "x"}]}
inc = T.collect_income(f94, D(2026, 9, 15), known, fake_sales(D(2026, 9, 15), D(2026, 9, 15)))
check("มียอดยืนยันตรงช่วง → ใช้ได้", (inc["missing"], inc["total"]), ([], 85000.0))
known_bad = {"income": [{"from": "2026-01-01", "to": "2026-06-29", "baht": 85000}]}
inc = T.collect_income(f94, D(2026, 9, 15), known_bad, fake_sales(D(2026, 9, 15), D(2026, 9, 15)))
check("ยอดยืนยันช่วงไม่ตรงเป๊ะ → ไม่ใช้", inc["total"], 0)

f94_27 = T.filing_for("pnd94", 2027)
inc = T.collect_income(f94_27, D(2027, 7, 1), {}, fake_sales(D(2026, 9, 15), D(2027, 6, 30), per_day=100))
check("ปีที่บอทจดครบ ไม่มี missing", inc["missing"], [])
check("ปีที่บอทจดครบ ยอด 181 วัน", inc["total"], 18_100)
text, keep = T.build_message(f94_27, D(2027, 7, 1), inc)
check("ไม่ถึง 60,000 → บอกไม่ต้องยื่น", "ไม่ต้องยื่น" in text, True)
check("ไม่ถึง 60,000 → หยุดเตือน", keep, False)

inc = T.collect_income(f94_27, D(2027, 7, 1), {}, fake_sales(D(2026, 9, 15), D(2027, 6, 30), per_day=500))
text, keep = T.build_message(f94_27, D(2027, 7, 1), inc)
for must in ("ภ.ง.ด.94", "2570", "30 ก.ย. 2570", "90,500", "โสด", "(27) การขายของ", "หัก ณ ที่จ่าย: 0",
             "เหมา 60%", "30,000", "efiling.rd.go.th", "ภาษีที่คาดว่าต้องจ่าย"):
    check(f"ข้อความ 94 มี {must}", must in text, True)
check("เกิน 60,000 → เตือนต่อ", keep, True)

inc = T.collect_income(f94_27, D(2027, 9, 15), {}, fake_sales(D(2026, 9, 15), D(2027, 8, 1)))
check("ข้อมูลบอทครอบคลุมช่วงแล้ว ไม่เตือนจดค้าง", inc["warn"], [])
inc = T.collect_income(T.filing_for("pnd90", 2027), D(2028, 1, 2), {}, fake_sales(D(2026, 9, 15), D(2027, 11, 1)))
check("บอทหยุดจดก่อนสิ้นปี → เตือน", any("จดล่าสุด" in w for w in inc["warn"]), True)
inc = T.collect_income(f94_27, D(2027, 7, 1), {}, None)
check("ต่อ DB ไม่ได้ → missing ทั้งช่วง + เตือน", (bool(inc["missing"]), bool(inc["warn"])), (True, True))

if fails:
    print("\n".join(fails))
    raise SystemExit(f"พัง {len(fails)}")
print("ผ่านหมด")
