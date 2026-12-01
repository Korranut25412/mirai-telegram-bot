"""เทสต์ตัวเฝ้าเว็บ: python test_watchdog.py"""
import watchdog
from common import setup_console

setup_console()

T = 1_000_000.0


def run(results, gap=300, state=None):
    state, msgs = state or {}, []
    for i, ok in enumerate(results):
        state, msg = watchdog.step(state, ok, "HTTP 503", T + i * gap)
        msgs.append(msg)
    return state, msgs


# ปกติ = เงียบ
assert run([True, True])[1] == [None, None]
# พลาดครั้งเดียว (เครื่องเพิ่งตื่น) = ไม่กวน
assert run([True, False, True])[1] == [None, None, None]
# พลาด 2 ครั้งติด = เตือนครั้งเดียว ไม่เตือนซ้ำ
s, m = run([False, False, False, False])
assert m[0] is None and "ล่ม" in m[1] and "HTTP 503" in m[1] and m[2:] == [None, None]
# กลับมา = แจ้งครั้งเดียว พร้อมระยะเวลา แล้วเริ่มนับใหม่
s, m = run([True, True], state=s)
assert "กลับมา" in m[0] and m[1] is None and not s.get("alerted")
# พลาดค้างจากเมื่อวาน (คอมปิดไป) ไม่เอามารวมกับครั้งใหม่
s, _ = run([False])
s, msg = watchdog.step(s, False, "HTTP 503", T + 86400)
assert msg is None and s["fails"] == 1
# เตือนไปแล้วแล้วคอมปิด เปิดมายังล่ม = ไม่เตือนซ้ำ · หายแล้วต้องแจ้ง
s, _ = run([False, False])
s, msg = watchdog.step(s, False, "HTTP 503", T + 86400)
assert msg is None
assert "กลับมา" in watchdog.step(s, True, "", T + 86700)[1]
# step ห้ามแก้ state เดิม (ส่งข้อความพังต้องลองใหม่รอบหน้าได้)
s, _ = run([False])
before = dict(s)
watchdog.step(s, False, "x", T + 300)
assert s == before
print("ผ่านหมด")
