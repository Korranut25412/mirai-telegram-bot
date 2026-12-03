"""เทสต์ส่วนสั่งคอม (ไม่รัน claude จริง ไม่โพสต์อะไร) — python test_remote_tasks.py"""
import subprocess
import sys

import remote_tasks as rt

fails = 0


def check(name, cond):
    global fails
    print(("ผ่าน " if cond else "พัง ") + name)
    fails += not cond


# 1) ต้องตรงทั้งข้อความเท่านั้น
check("โพสเลย = post", rt.TRIGGERS.get("โพสเลย") == "post")
check("ประโยคที่มีคำว่าโพสเลย ไม่ใช่คำสั่ง", "โพสเลยดีไหม" not in rt.TRIGGERS)
check("ไม่อยู่บ้าน ใช้สกิลออโต้ (สิทธิ์แคบ)", rt.TRIGGERS["ไม่อยู่บ้าน"] == "post")

# 2) ทุกงานห้าม push และห้าม PowerShell / Write
for k in rt.JOB_TOOLS:
    tools = rt.COMMON_TOOLS + rt.JOB_TOOLS[k]
    check(f"{k}: ไม่มี git push ใน allow", not any("push" in t for t in tools))
    check(f"{k}: ไม่มี Bash(*) แบบเปิดกว้าง", not any(t in ("Bash", "Bash(*)", "PowerShell") for t in tools))
check("deny มี git push", "Bash(git push:*)" in rt.DENY_TOOLS)

# 3) ข้อความพี่ไปทาง stdin เท่านั้น ไม่อยู่ในอาร์กิวเมนต์
seen = {}
real_run = subprocess.run
subprocess.run = lambda cmd, **kw: (seen.update(cmd=cmd, input=kw.get("input"), cwd=kw.get("cwd")),
                                    subprocess.CompletedProcess(cmd, 0, '{"result":"✅ 1/1","subtype":"success"}', ""))[1]
rt.env = lambda k, d="": {"POSTING_DIR": "."}.get(k, d)
rt._save_log = lambda *a: None
res, ok = rt.run_job("post", "โพสเลย", "claude")
subprocess.run = real_run
check("ผลส่งกลับ", ok and res.startswith("✅ 1/1"))
check("ข้อความไปทาง stdin", seen["input"] == "โพสเลย")
check("ข้อความไม่อยู่ในอาร์กิวเมนต์", "โพสเลย" not in seen["cmd"])
check("โหมด dontAsk", seen["cmd"][seen["cmd"].index("--permission-mode") + 1] == "dontAsk")

# 4) ล็อกกันรันซ้อน
check("ล็อกครั้งแรกได้", rt.try_lock())
check("ล็อกซ้อนไม่ได้", not rt.try_lock())
rt.unlock()

# 5) แชทสั่งคอมเอง: ตัดบรรทัดคำสั่งออก + ทำเฉพาะเมื่อพี่พูดถึงงานนั้นเอง
t, a = rt.pick_action("เริ่มโพสต์ให้แล้วค่ะ\n[[สั่งคอม:post]]", "อยู่ข้างนอก ช่วยโพสต์ให้หน่อย")
check("ประโยคธรรมดา → post", a == ["post"] and "[[" not in t)
t, a = rt.pick_action("ดูให้แล้วค่ะ\n[[สั่งคอม:post]]", "สรุปข่าว NVDA")
check("คำสั่งที่พี่ไม่ได้ขอ (เช่นมาจากเว็บ) ไม่ทำ", a == [] and "[[" not in t)
t, a = rt.pick_action("ได้ค่ะ\n`[[สั่งคอม:booth]]`", "พาไปบูธหน่อย")
check("มี backtick ก็อ่านได้", a == ["booth"])
t, a = rt.pick_action("ตอบปกติ", "พาไปบูธหน่อย")
check("ไม่มีบรรทัดคำสั่ง = ไม่ทำ", a == [] and t == "ตอบปกติ")
t, a = rt.pick_action("x\n[[สั่งคอม:rm-rf]]", "rm-rf คอม")
check("ชื่องานนอก allowlist ไม่ทำ", a == [])
t, a = rt.pick_action("ได้ค่ะ\n[[สั่งคอม:post]]\n[[สั่งคอม:shot]]", "ช่วยโพสต์ แล้วขอดูจอด้วย")
check("ขอสองงานในข้อความเดียว", a == ["post", "shot"] and t == "ได้ค่ะ")

print("ผ่านหมด" if not fails else f"พัง {fails}")
sys.exit(1 if fails else 0)
