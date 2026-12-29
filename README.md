# Gold Signal Monitor v1

ระบบเฝ้าสัญญาณทองคำเพื่อประกอบการตัดสินใจ ไม่ส่งคำสั่งซื้อขายและยังไม่ส่งข้อความเข้า Discord

## ไฟล์

- `config.json` แผนเวลา พารามิเตอร์ และข้อมูลห้องปลายทาง (ปิดการส่งจริงไว้)
- `data_sources.py` ดึงแท่งราคา Yahoo Finance, USD/THB และฟีดหน้า InterGOLD ด้วยไลบรารีมาตรฐาน
- `strategy.py` ตรวจ confluence BUY/SELL, ATR, แท่งกลับตัว, RSI divergence และ SL/TP
- `check_signal.py` CLI, กันแจ้งซ้ำด้วย `state.json` และ replay ย้อนหลัง

## เริ่มใช้

ใช้ Python 3.10 ขึ้นไป ไม่ต้องลงแพ็กเกจเพิ่ม:

```powershell
cd C:\Users\KaP\OpenBot\Shared\gold-signal-bot
python check_signal.py
python check_signal.py --force
python check_signal.py --demo-alert
python check_signal.py --backtest
python check_signal.py --test-heartbeat
```

`--force` สแกนนอกช่วงเวลาได้ ส่วน `--demo-alert` สร้างข้อความตัวอย่างติดป้ายชัดเจน และ `--backtest` ใช้ข้อมูล intraday ฟรีล่าสุด (โดยทั่วไป 5 วัน) เพื่อ replay กติกาโดยไม่จำลองค่า slippage/ค่าธรรมเนียม

ตั้ง `heartbeat.enabled` และ `interval_minutes` ใน `config.json` เพื่อเปิดสถานะสั้นไม่เกินหนึ่งครั้งต่อชั่วโมง เฉพาะช่วงเฝ้าตลาด หากชั่วโมงนั้นมีสัญญาณ จะบันทึกชั่วโมงไว้และไม่ส่ง heartbeat ซ้ำ ข้อมูลตลาดหลักไม่ครบจะได้สถานะ error แทนการอ้างว่าสแกนปกติ `--test-heartbeat` ตรวจข้อความและการกันซ้ำด้วยข้อมูลจำลอง โดยไม่แก้ `state.json` จริงและไม่ส่ง Discord

## เปลี่ยนแผน

แก้ `active_plan` ใน `config.json` เป็น `plan_a_research`, `plan_b`, `plan_c` หรือ `forex_mode` ได้ แผนนิวยอร์กอ้าง `America/New_York` จึงปรับ DST เองตาม time zone database ของ Python

Yahoo Finance เป็นแหล่งฟรีที่อาจจำกัดหรือเปลี่ยน API; ระบบลอง `GC=F` ก่อนแล้ว fallback `XAUUSD=X` และลอง TwelveData หากตั้ง `TWELVEDATA_API_KEY` ไว้ ฟีด GOLD2go อ่านจากข้อมูลที่หน้า InterGOLD ฝังไว้ หากอ่านไม่ได้ราคาที่คำนวณจาก Spot × USD/THB จะติดป้ายประมาณการและไม่มี spread ให้ถือเป็นราคาซื้อขายจริง

Volume Profile ใน Yahoo ใช้ volume ของแท่ง COMEX futures เป็น proxy ไม่ใช่ order book GOLD2go และ XAUUSD/GC กับราคาเงินบาทมี basis ต่างกัน สัญญาณจึงเป็นเครื่องมือแจ้งเตือน ไม่ใช่คำแนะนำหรือหลักฐานว่ากลยุทธ์ทำกำไรได้

## ย้ายไปรันบน GitHub Actions

1. สร้าง GitHub repository แล้ว push โฟลเดอร์โปรเจกต์ขึ้น repo (แนะนำ Private หากไม่ต้องการเปิดเผยโค้ด)
2. ใน **Settings → Secrets and variables → Actions → New repository secret** เพิ่มชื่อ `DISCORD_WEBHOOK_URL` และใส่ URL ของ webhook ที่สร้างในห้อง Discord ปลายทาง ห้ามใส่ URL นี้ในไฟล์หรือ commit
3. เปิดแท็บ **Actions** แล้วเลือก **Gold Signal Monitor → Run workflow** เลือก `normal`, `demo_alert` หรือ `test_heartbeat` แล้วกดรัน
4. งานตามตารางใช้ UTC และสคริปต์เช็กเวลา active ซ้ำอีกชั้น; state จะถูก commit กลับ branch เพื่อกันแจ้งซ้ำข้ามรอบ

Workflow ใช้ `ubuntu-latest` และ Python 3.12 ไม่ติดตั้ง dependencies เพิ่ม การรันแบบ schedule ใช้ GitHub Actions minutes; โควต้าโดยทั่วไปที่ระบุคือ Private repo 2,000 นาที/เดือน และ Public repo ฟรีไม่จำกัดตาม GitHub Free ทั้งนี้ตรวจหน้า Billing/Actions ของบัญชีอีกครั้งเพราะโควตาและเงื่อนไขอาจเปลี่ยนได้
