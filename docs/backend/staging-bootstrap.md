# Bootstrap สำหรับ Supabase staging ใหม่

เป้าหมายที่ผู้ดูแลระบุคือ `math24-advanced-staging`
(project ref `satoscafyxvlosqkhcoe`, region `ap-northeast-2`, PostgreSQL 17.12)
ให้ reviewer ตรวจทั้งชุดและยืนยันชื่อกับ project ref ใน Dashboard ก่อน
รัน SQL โครงสร้างที่ตรวจใน preflight ใช้ยืนยันความเข้ากันได้ของฐานข้อมูล
การยืนยันว่าเลือกโปรเจกต์ถูกต้องจึงเป็นขั้นตอนของผู้รัน SQL

## ลำดับรันใน SQL Editor

ใช้ role `postgres` ใน **staging ที่ได้รับอนุมัติแล้ว** ตรวจใน Dashboard
ว่า Data API เปิดสำหรับ `public`, automatic API grants ปิด และ
pgcrypto อยู่ใน schema `extensions` เก็บ SQL และ metadata ของ platform
ที่ต้องใช้สำหรับ audit ไว้นอก Git

1. [00-preflight.sql](migrations/staging/00-preflight.sql) ตรวจแบบอ่านอย่างเดียว
   ว่าเป็น PostgreSQL 17 มี Auth, pgcrypto, API roles, `public.rls_auto_enable()`
   และ `ensure_rls` ที่ครอบคลุม CREATE TABLE พร้อมตรวจว่าไม่มี object เกมเดิม
   หากพบข้อผิดพลาดให้หยุดและแก้ prerequisite ในโปรเจกต์ที่ได้รับอนุมัติ
2. [10-install.sql](migrations/staging/10-install.sql) รัน **ทั้งไฟล์ในครั้งเดียว**
   ภายในมี preflight ซ้ำ, bootstrap ตารางและ RLS ของแอปจาก contract ที่ review,
   migration ของ lobby → ranking → join admission → authoritative match →
   classroom release และตรวจสิทธิ์ก่อน commit ทุกส่วนอยู่ใน transaction เดียว
   ถ้าไฟล์รันล้มเหลวให้ยกเลิก transaction ที่ค้างก่อนตรวจสาเหตุ หลีกเลี่ยงการรัน
   ส่วนที่เลือกแยกจากไฟล์นี้และอย่ารันไฟล์ `local-*.sql` กับ managed staging
3. [20-verify.sql](migrations/staging/20-verify.sql) ตรวจ RLS และ effective ACL
   ซ้ำหลัง transaction สำเร็จ ถ้าไม่มี error จึงค่อยตรวจ Data API ผ่าน publishable key
   ด้วย browser session ที่ได้รับอนุญาต การทดสอบผ่าน SQL Editor เพียงอย่างเดียว
   ยังไม่ยืนยัน Auth หรือ HTTP ของ staging

ชุด SQL สร้างเฉพาะ object ของเกม ใช้ baseline เป็นข้อมูลอ้างอิงสำหรับ
คอลัมน์และข้อจำกัด ไม่มี SQL dump ต้นฉบับหรือข้อมูลผู้เล่นในชุดนี้
ไฟล์ install คง `public`, `auth.users`, `rls_auto_enable()`,
`ensure_rls`, extensions และ default grants ของ Supabase ตามที่มีอยู่
RPC `math24_is_member` ทำงานกับ RLS ของห้องและสมาชิก
ตารางภายในเกมเปิด RLS และอยู่ใน schema ภายใน

| ผู้เรียก | สิทธิ์ |
|---|---|
| `anon` และ PUBLIC | สิทธิ์ของแอปเป็นศูนย์ |
| `authenticated` | SELECT เฉพาะห้อง/สมาชิกภายใต้ RLS และ EXECUTE ของ RPC สำหรับผู้เล่นและเจ้าของ |
| `service_role` | EXECUTE เฉพาะ RPC สำหรับ seed โจทย์ อ่านสถานะสำหรับตัวตรวจสูตร และบันทึกผลตัดสิน ไม่มี table grants ของเกม |
| `postgres` | เจ้าของ object ของแอปและ role สำหรับ migration |

หลัง verify ให้ใช้คีย์ของ staging ใน runtime secret store ของ Node เท่านั้น
ขั้นตอนเปิด Anonymous Sign-ins, Turnstile, quota ห้องเรียน และ HTTPS
อยู่ใน [คู่มือ staging จากมือถือ](classroom-staging.md) เมื่อได้รับอนุมัติ
Node จะ seed คลังโจทย์ผ่าน RPC ฝั่งเซิร์ฟเวอร์ก่อนเริ่มรับการแข่งขัน

## Rollback

- **มีผู้เล่นหรือมีข้อมูล** ให้หยุด ingress และแอป Node ก่อน แล้วรัน
  [90-disable-access.sql](migrations/staging/90-disable-access.sql)
  เพื่อถอนสิทธิ์ API ของเกมโดยเก็บตารางและข้อมูลไว้ ตรวจ HTTP ว่าเข้าห้อง
  หรือส่งคำตอบไม่ได้ เมื่อแก้ปัญหาเสร็จและได้รับอนุมัติ ใช้
  [91-restore-access.sql](migrations/staging/91-restore-access.sql)
  เพื่อคืนสิทธิ์ตามรายการเดิมและตรวจ ACL ใน transaction เดียว
- **ยกเลิกติดตั้งบนฐานใหม่ที่ยังไม่มีข้อมูลเกม** หลังหยุด traffic ให้ตรวจ backup
  แล้วใช้ [99-remove-empty.sql](migrations/staging/99-remove-empty.sql)
  สคริปต์ล็อกตารางและหยุดหากพบข้อมูลห้อง สมาชิก คำเชิญ ผล หรือประวัติโควตา
  คลังโจทย์ seed ที่สร้างซ้ำได้เป็นข้อยกเว้น ไฟล์นี้ลบเฉพาะ object ของเกม
  ด้วย DROP แบบ RESTRICT จึงหยุดหาก object อื่นยังอ้างอิง และเก็บ Auth users
  และ platform event trigger เดิมไว้ หลังสำเร็จใช้ `00-preflight.sql` ยืนยันฐานว่าง

## ตรวจซ้ำและหลักฐาน Local

`10-install.sql`, `20-verify.sql` และไฟล์ rollback สร้างจากส่วน bootstrap
และ migration ต้นทางของ PR #24 ไม่ต้องแก้ไฟล์ที่ generate ด้วยมือ

```sh
python3 -B scripts/security/build_staging_sql.py
python3 -B scripts/security/build_staging_sql.py --check
```

Local lab ชื่อ `math24-staging-review` ใช้ Supabase/GoTrue/PostgREST จริงบน
PostgreSQL 17.12 เริ่มจากฐานใหม่ของ CLI โดยไม่ใช้ restore dump และไม่มี
`math24_security_harness` เนื่องจาก CLI ไม่มี cloud event trigger ตั้งต้น
จึงทดสอบว่าถูก block เมื่อไม่มี trigger ก่อนสร้าง event trigger แบบเดียวกัน
สำหรับทดสอบเฉพาะ Local เปรียบเทียบ OID, body, ACL ของฟังก์ชันและ event trigger
รวม `public`, Auth, และ default ACL ก่อน/หลังติดตั้ง

ทดสอบทั้งกรณีเปิด default API grants ของ Local และกรณีปิดสำหรับ role ที่ติดตั้ง
ทดลองติดตั้งซ้ำและถอด schema ที่ว่าง รวมทั้งยืนยันว่าการถอด schema ที่มีข้อมูล
ล้มเหลว ส่วน disable/re-enable คืนสิทธิ์ได้โดยข้อมูลห้องเดิมยังอยู่
การทดสอบเหล่านี้ทำบน Docker โปรเจกต์ Local แยกจาก staging และ dev จริง

หลัง install ฝั่ง Local ให้ใช้ contract ที่ review แล้วโดยเปิด
`expected.admission_invites` และชี้ชุดทดสอบไปที่ Docker โปรเจกต์ใหม่

```sh
python3 -B scripts/security/run_security.py --staging-bootstrap --contract /path/to/reviewed-contract.json
```

ผลบน Local ใหม่ผ่าน RPC/RLS 18/18 และ browser flow 2/2 ผ่าน Auth กับ
PostgREST จริงทั้งโหมด Live และ Final รวมผู้ดูและคำเชิญแบบชุด
Browser regression เดิม 39 รายการ, offline harness 32 รายการ
และ SDK adapter 8 รายการผ่านทั้งหมด
