# ผลทดสอบ Multiplayer บน Local Supabase

เริ่มจาก `main` ที่ `3b5537d` หลังรวม PR #23 ใช้ schema-only bundle
ที่ผู้ดูแลอนุมัติสำหรับ Local Supabase เก็บ ZIP, SQL, metadata และ mapping
ที่เติมจาก bundle ไว้นอก Git ไม่มีการเปลี่ยน dev หรือ Auth Settings บน dev

## Restore และ pg_dump compatibility

- SHA-256 ของ `public.schema.sql` และ `dependencies.json` ตรงกับ
  `review.json` ทั้งคู่ ผ่านการตรวจหมวด metadata ของ Phase 1 และการสแกน
  รูปแบบข้อมูลอ่อนไหว ไฟล์ต้นฉบับคงแฮชเดิมหลัง restore
- Dump มาจาก PostgreSQL 17.11 ด้วย pg_dump 18.7 ทดสอบกับ PostgreSQL/psql 17.12
  ของ Supabase image `ghcr.io/supabase/postgres:17.12.0.002`
  psql อ่าน dump และคำสั่ง restrict ของไฟล์นี้ได้
- การรัน dump ตรง ๆ พบ SQLSTATE 42P06 จาก `public` ที่มีในฐานที่เพิ่ง bootstrap
  ตัว restore ปรับเฉพาะคำสั่งสร้าง schema ในหน่วยความจำและคง owner เดิม
  จากนั้นล้าง default grants ของ bootstrap เฉพาะ role/schema ที่เกี่ยวข้อง
  เพื่อ replay ACL ที่ตรวจไว้ ฟังก์ชันใน bundle ใช้ bytes เดิม
- Local Supabase ให้ `postgres` เป็น non-superuser ส่วน pg_dump มี
  `ensure_rls` ที่ผูกกับฟังก์ชันของ `postgres` Restore ใช้ local
  `supabase_admin` ผ่าน Unix socket และปรับสถานะ role ใน transaction
  เฉพาะช่วงสร้าง event trigger พร้อมคืนสถานะก่อน commit หากพบ trigger
  หรือฟังก์ชันชื่อเดียวกันอยู่แล้ว จะหยุดและให้ใช้ Local instance ใหม่
  โดยเก็บ object เดิมไว้
- หลัง restore เปรียบเทียบครบทุกหมวด รวม body hashes, constraints, ACL,
  RLS policies, indexes, extensions, publication และ event trigger ตรงกันทั้งหมด
  `supabase` CLI ใช้ image mirror ทางการบน GHCR เมื่อ ECR เข้าถึงไม่ได้
  health probe ภายในของ Auth ยังถูกรบกวนจากพร็อกซี แต่ loopback Auth health
  ตอบ 200 และ Chromium ใช้ Auth/PostgREST จริงจนจบ flow

## Migration สำหรับ review

[local-lobby-hardening.sql](migrations/local-lobby-hardening.sql) เพิ่ม budget
สร้างห้องไม่เกิน 3 ครั้งต่อบัญชีต่อ 10 นาที สุ่มรหัสหกหลักด้วย pgcrypto,
รักษา budget join 5 ครั้งต่อบัญชีต่อ 10 นาที และคืน error เดียวกันเมื่อห้อง
ไม่พร้อมหรือเต็ม เก็บ signature สร้างห้องเดิมไว้และเพิ่ม overload สำหรับ
`p_host_role` ให้เจ้าของที่เป็นผู้เล่นกดพร้อมเหมือนสมาชิกทั่วไป ส่วนผู้ดู
เริ่มได้เมื่อผู้แข่งขันอย่างน้อยสองคนพร้อมแล้ว RPC พร้อม/เริ่ม/ออกใช้
room lock ร่วมกับ join และจำกัดสิทธิ์ตาม user ที่ Auth ยืนยัน
ถอน EXECUTE ของ `rls_auto_enable()` จาก PUBLIC, anon และ authenticated
และยืนยันด้วย scratch table ว่า event trigger ยังเปิด RLS ให้ตารางใหม่

[local-ranking-projection.sql](migrations/local-ranking-projection.sql)
เพิ่มที่เก็บผลใน schema ส่วนตัวและ RPC อ่านผลที่ตรวจ membership, phase,
โหมด Ranking และบทบาทฝั่ง PostgreSQL ผู้ดูเห็นคะแนนสดได้โดยไม่รวมตนเอง
เจ้าของที่เป็นผู้เล่นและผู้เล่นคนอื่นในโหมด Final ได้ผลหลังปิดรอบหรือถึง
deadline ตามเวลาฐานข้อมูลเท่านั้น ผู้เล่นไม่มีสิทธิ์เขียนตารางผล
ชุด SQL ทดสอบนโยบายด้วยคะแนน fixture ภายใน PostgreSQL จริง UI ยังไม่เรียก RPC คะแนน
และยังไม่มี endpoint ตรวจคำตอบหรือคำนวณคะแนนจริง

ทั้งสองไฟล์อยู่ใต้เอกสารเพื่อ review และกำหนดให้มี marker ของ Local restore
ก่อนใช้ หากต้อง rollback ระหว่างทดสอบให้เริ่ม Local instance ใหม่และ restore
bundle ที่ตรวจแล้ว สำหรับ rollout จริงต้องเตรียม migration และ rollback
ที่พิจารณาข้อมูลห้องและผลที่มีอยู่ก่อน

## ทำซ้ำในสภาพแวดล้อมทดสอบ

หลังทำ [ขั้นตอน restore และ verify](phase1/baseline.md) และรัน security suite
ด้วย baseline แล้ว ให้ใช้ shell จากรากโปรเจกต์

```sh
PYTHONPATH=scripts/security python3 -B - <<'PY'
from pathlib import Path
from local_db import LocalDB
db = LocalDB()
for name in ("local-lobby-hardening.sql", "local-ranking-projection.sql"):
    db.execute(Path("docs/backend/migrations", name).read_text())
PY
python3 -B scripts/security/run_security.py --contract /tmp/math24-security-export/contract.json
python3 -B scripts/security/test_local_ranking.py
```

เพิ่ม `"hostRole": "host_role"` ใน `rooms` ของ UI mapping หลัง apply
แล้วรัน smoke test ด้วย publishable key **ของ Local** ที่ตั้งไว้ใน shell

```sh
npm ci --prefix sandbox/supabase
CHROMIUM_PATH=/usr/bin/chromium python3 -B -m sandbox.supabase.smoke --mapping /tmp/math24-security-export/ui-mapping.json
```

ทดสอบผ่าน SDK และ Auth/PostgREST ของ Local Supabase จริงบน Chromium
สอง session สำหรับเจ้าของผู้เล่นและสมาชิก พร้อม session บุคคลที่สาม
ตรวจว่าอ่านห้องก่อนเข้าไม่ได้ อีกกรณีใช้ผู้ดูและผู้เล่นสองคน
ตรวจ create/join/ready/start/close, รายชื่อผ่าน polling รอบละประมาณ
5 วินาที และตัวตนเดิมหลังออฟไลน์หรือรีเฟรช

## สิ่งที่ยังขวางการเปิดออนไลน์

- RPC/RLS ก่อน migration **16 ผ่าน / 2 ไม่ผ่าน** หลัง migration
  **17 ผ่าน / 1 ไม่ผ่าน** กรณีที่เหลือคือ join ด้วยบัญชีใหม่หลายตัวตน
  ผู้ส่งคำขอ 4 บัญชียังเข้าห้องได้ทั้ง 4 ขณะที่เกณฑ์ทดสอบกำหนดไม่เกิน 3
  ต้องทดสอบ Auth/CAPTCHA และเพิ่ม budget ข้ามตัวตนในจุดที่เรียก RPC ตรงแล้ว
  เลี่ยงไม่ได้ แล้วรันทดสอบ abuse และ NAT ห้องเรียนอีกครั้ง
- ใช้ polling เนื่องจากไม่มีตารางของเกมใน Realtime publication
  ยังไม่มีผล Realtime, revoke ผ่าน subscription หรือทดสอบจากอุปกรณ์จริงคนละเครื่อง
- ขั้นถัดไปของคะแนนคือใช้ตัวคำนวณแม่นยำจากเกมคนเดียวร่วมกับ server
  ให้เซิร์ฟเวอร์ออกชุดโจทย์ ตรวจใช้การ์ดสี่ใบและ √, !, ยกกำลัง, log,
  คุมเวลา คำใบ้ ข้ามข้อ และตัดรายการซ้ำใน transaction ก่อนเขียนผล
  แล้วเชื่อม projection เข้าหน้าแสดงอันดับ
