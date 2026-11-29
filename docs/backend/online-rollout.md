# Multiplayer Online ใน Draft PR #24

## สิทธิ์เข้าห้อง

ฐานข้อมูลนับการเข้าด้วยรหัสห้องอย่างเดียวได้สามคนตลอดอายุห้องทั้งใน RPC เดิม
และ overload ใหม่ บัญชีใหม่และการออกจากห้องไม่คืนโควตา ผู้เล่นที่เกินสามคน
ใช้รหัสเชิญจากเจ้าของได้โดยไม่ขึ้นกับ IP คำเชิญผูกกับห้อง ใช้ครั้งเดียว
หมดอายุใน 15 นาที และเก็บเฉพาะ digest ในฐานข้อมูล เจ้าของออกคำเชิญได้ในห้องรอ
ทุกการเข้ายังผ่านโควตาต่อบัญชีและเพดาน 50 สมาชิก รวมเจ้าของ

ห้องหนึ่งยังเปิดให้คนที่ทราบรหัสใช้สามสิทธิ์แรกได้ตามกติกา คำเชิญช่วยให้
เจ้าของรับผู้เล่นที่เหลือต่อได้ การป้องกันเดารหัสจำนวนมากข้ามห้องยังพึ่ง
การจำกัดการสมัครและการเรียก API ของ Auth/ingress ตามการตั้งค่าของระบบจริง

## เส้นทางการแข่งขัน

ฐานข้อมูลจับคู่สิทธิ์เข้าห้องและล็อกการเริ่มหนึ่งครั้ง สุ่มชุดการ์ดเดียวกัน
จากคลังฝั่งเซิร์ฟเวอร์ตามระดับและจำนวนที่ตั้งไว้ ผู้เล่นเห็นเฉพาะข้อปัจจุบัน
กับคำใบ้ที่ขอแล้ว เซิร์ฟเวอร์ Node ตรวจ Supabase JWT แล้วเรียกตัวคำนวณ BigInt
ตัวเดียวกับเกมคนเดียว ตรวจการ์ด 4 ใบและเครื่องหมายตามโหมด
ฐานข้อมูลคำนวณคะแนน ค่าคำใบ้ เวลา deadline และใช้ revision ปฏิเสธคำขอซ้ำ
ผู้เล่นที่ทำครบยังติดตามการแข่งขันได้ รอบจบเมื่อผู้เล่นที่เหลือทำครบ
หมดเวลา หรือเจ้าของยืนยันจบการแข่งขัน

คะแนนเดิมคือ ง่าย 10 กลาง 20 ยาก 30 คะแนน เพิ่ม 10 คะแนนเมื่อไม่เกิน
30 วินาที หรือ 5 คะแนนเมื่อไม่เกิน 60 วินาที หักคำใบ้เมื่อทำถูก
ง่ายขอได้สองครั้ง ครั้งละ 5 กลางขอได้หนึ่งครั้ง 10 คะแนน ยากไม่มีคำใบ้
คะแนนต่อข้อไม่ติดลบ ข้ามข้อไม่หักคะแนนสะสม
ฝั่งเซิร์ฟเวอร์เสริมโจทย์สำหรับหมวดเดิมที่มีโจทย์เฉพาะไม่ถึง 20 ชุด
และตรวจคำตอบของทุกชุดด้วยตัวคำนวณเดิมก่อน seed

UI อ่านอันดับจาก RPC ตาม session จริง โหมด Live ให้สมาชิกติดตามคะแนนได้
โหมด Final แสดงคะแนนของตนเองในหน้าเล่นและรอผลรวมเมื่อจบรอบ ผู้ดูเห็นอันดับสด
ทั้งสองโหมดและไม่มีคะแนนของตนเอง ตารางโจทย์และผลคะแนนอยู่ใน schema ส่วนตัว
Public/authenticated ไม่มี EXECUTE สำหรับ RPC ที่รับคำตัดสินจากตัวตรวจสูตร

## ทดสอบซ้ำบน Local Supabase

Restore และ verify [baseline](phase1/baseline.md) จากชุดที่ผ่าน review แล้ว
ใช้ [migration ห้องและอันดับ](local-supabase-results.md#migration-สำหรับ-review)
ก่อนลง migration ใหม่ทั้งสองตามลำดับ ใน Local ใช้ helper ที่ตรวจชื่อ container
และทำแต่ละไฟล์ใน transaction เดียว

```sh
PYTHONPATH=scripts/security python3 -B - <<'PY'
from pathlib import Path
from local_db import LocalDB
db = LocalDB()
for migration in ('local-join-admission.sql', 'local-authoritative-match.sql'):
    db.execute(Path('docs/backend/migrations', migration).read_text())
PY
npm ci --prefix sandbox/supabase
MATH24_LOCAL_SERVE_SITE=1 node sandbox/supabase/competition.cjs
```

ตั้ง `MATH24_LOCAL_SUPABASE_PUBLISHABLE_KEY` และ
`MATH24_LOCAL_SUPABASE_SERVER_KEY` ให้เป็นค่าของ instance ทดสอบใน shell
ก่อนเริ่ม Node ซึ่งจะตรวจและ seed คลังโจทย์ ใส่ `"admission_invites": true`
ใต้ `expected` ใน contract ที่ผ่าน review จากนั้นรัน

```sh
python3 -B scripts/security/run_security.py --contract /tmp/math24-security-export/contract.json
python3 -B scripts/security/test_local_ranking.py
CHROMIUM_PATH=/usr/bin/chromium python3 -B -m sandbox.supabase.match_smoke \
  --mapping /tmp/math24-security-export/ui-mapping.json --hosted-loopback
CHROMIUM_PATH=/usr/bin/chromium python3 -B -m unittest discover -s tests -v
python3 -B -m unittest discover -s tests/security -v
npm --prefix sandbox/supabase test
```

UI mapping ต้องมี `"hostRole": "host_role"` ใน `rooms`
ชุด capacity ยังเติม 49 สมาชิกผ่าน RPC จริงและให้สองตัวตนแย่งที่ว่างสุดท้าย
ในกรณีนี้ใช้คำเชิญถูกต้องทั้งคู่เพื่อให้ผลวัดเพดานความจุโดยตรง
ชุด abuse เรียก signature เดิมก่อนและตรวจอีกครั้งว่าการเดาคำเชิญ
การใช้ซ้ำ การให้คนอื่นออกคำเชิญ และการออกแล้วใช้โควตาเดิมทำไม่ได้

## แผนเปิดบริการและ rollback

1. เก็บ snapshot และนิยาม DDL/ACL เดิมจาก environment ที่ได้รับอนุญาต
   ให้ reviewer ตรวจ migration สี่ไฟล์ตามลำดับบน staging ที่อนุญาตก่อน
   เปลี่ยน guard ของ Local harness เป็น migration precondition ที่ตรวจ
   schema และ revision ของปลายทางจริง ขณะ rollout ให้รอให้รอบเดิมจบ
   และปิดการเปิดรอบใหม่ก่อน apply
2. ใช้ Node 22 ขึ้นไปหลัง HTTPS reverse proxy ที่จำกัด request/schema
   และ preserve `Host` ตั้ง `MATH24_ONLINE_ORIGIN` ให้ตรง URL สาธารณะ
   และ `MATH24_ONLINE_SUPABASE_URL` ให้ตรง origin ของ Supabase ที่อนุญาต
   ตั้ง `MATH24_ONLINE_SUPABASE_PUBLISHABLE_KEY` กับ
   `MATH24_ONLINE_SUPABASE_SERVER_KEY` ผ่าน runtime secret store
   Gateway ให้บริการเว็บและ API จาก origin เดียว ตัว gateway bind loopback
   และส่ง public key ให้หน้าเว็บผ่าน config เท่านั้น
3. ทดสอบ Auth signup ด้วยนักเรียนจำนวนจริงหลัง NAT และเครือข่ายต่างกัน
   โควตา join ในฐานข้อมูลไม่ใช้ IP แต่ `anonymous_users` ใน Local Auth
   ตั้งต้นที่ 30 ต่อชั่วโมงต่อ IP ต้องเลือก Auth/CAPTCHA และ ingress policy
   ที่เหมาะกับห้องเรียนพร้อมทดสอบบน staging ก่อนเปิดจริง ตรวจ TLS,
   backend response, deadline และ Live/Final ด้วยหลายเครื่อง
4. หากต้อง rollback ให้หยุดรับรอบและปิด ingress ของ Match gateway ก่อน
   แล้วเก็บ snapshot ของผลการแข่งขัน คืน `math24_start_room` ไปยัง
   นิยามก่อน match migration และถอน EXECUTE ของ match/seed/finish RPCs
   ใน transaction เดียว ตรวจ ACL ด้วย Phase 1 คงกติกาคำเชิญและ
   `math24_read_ranking` เพื่อให้ข้อมูลผลยังอ่านได้ตามสิทธิ์
   หากต้องย้อน migration คำเชิญด้วย ให้ปิดทั้งสอง signature ของ join
   ก่อนคืน lobby รุ่นก่อนเพื่อป้องกันทางตรงที่เลี่ยงโควตา
   ตารางและข้อมูลที่เพิ่มเก็บไว้เพื่อ audit จนกว่าจะอนุมัติแผนลบแยก
5. ซ้อม rollback แบบ transaction บน Local แล้ว ตรวจว่าคืน start definition
   และถอนสิทธิ์ match ได้โดยคง join admission จากนั้น undo การซ้อม
   ก่อนเปิดจริงให้ทดสอบ rollback บน staging ด้วย snapshot
   ตรวจว่ารอบเดิมและ RLS ยังถูกต้อง และไม่มี endpoint บันทึกคะแนนเปิดจาก browser

ผล Local ไม่ครอบคลุม HTTPS staging, Realtime, เครือข่ายโรงเรียนจริง
หรือ Auth signup พร้อมกันครบ 50 บัญชี การเปิด dev/production และการ merge
อยู่ภายใต้การอนุมัติแยก
