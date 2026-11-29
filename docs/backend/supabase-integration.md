# Multiplayer ผ่าน Local Supabase

สาขานี้อิง `main` ที่ `b35b878` ซึ่งรวม PR #22 แล้ว ใช้หน้า lobby เดิมจาก
PR #22 กับ SDK Supabase ที่ pin ไว้ และเปิดได้ผ่าน preview เฉพาะ loopback
หลังตรวจ baseline ของฐานข้อมูลทดสอบ หน้า GitHub Pages ยังแสดงตัวอย่างเดิม

ตามข้อมูลที่เจ้าของโปรเจกต์ตรวจล่าสุด dev เป็น `ACTIVE_HEALTHY` มีตารางห้อง
สมาชิก และ join limits ที่เปิด RLS มี RPC หกตัว ไม่มีตารางเกมใน Realtime publication
และ create RPC ยังรับ 9 พารามิเตอร์โดยไม่มีบทบาทเจ้าของห้อง สภาพแวดล้อม
งานนี้ยังไม่มี binding ของ PostgreSQL แบบอ่านอย่างเดียว, schema bundle ที่ผ่าน review
หรือ Local Supabase ที่ restore แล้ว จึงยังไม่ได้ export, apply SQL หรือทดสอบกับ dev

## สิ่งที่เจ้าของโปรเจกต์ต้องจัดเตรียม

ทางที่สั้นที่สุดคือใช้เครื่องที่มี PostgreSQL client major 17 และ metadata reader
ที่ได้รับอนุญาตอยู่แล้ว ยืนยัน project ref ของ dev และใช้การเชื่อมต่อแบบ
`sslmode=verify-full` ตาม [ขั้นตอน Phase 1](phase1/baseline.md) ส่งมอบ
`public.schema.sql` และ `dependencies.json` ที่ตรวจแล้วพร้อม `review.json`
ที่ระบุ SHA-256 ของทั้งสองไฟล์ ผ่านช่องทางภายในนอก Git หลังสแกนและตรวจ
function literals/comments/defaults ด้วยตนเอง ข้อมูลผู้เล่นและค่า Secret ไม่อยู่ใน bundle

หากต้องการให้ทำ export ใน Cloud แทน ให้จัดเตรียม endpoint/port, database, role
อ่าน metadata, TLS CA และ credential ผ่านช่องทางที่เครื่องอ่านได้จริง
(`PGPASSFILE` นอก checkout หรือ secure runtime ที่รองรับ PostgreSQL)
และอนุญาตเส้นทาง TCP ไป endpoint นั้น ตัวแปร Secret ที่แทนค่าเฉพาะ HTTPS
ผ่าน proxy ใช้แทน PostgreSQL login โดยตรงไม่ได้ ชื่อโปรเจกต์และ publishable key
เพียงอย่างเดียวไม่ให้สิทธิ์ export function definitions/grants ห้ามส่ง credential ในแชต

## หลังได้รับ baseline

1. Start Local Supabase project `math24-security-phase1` ในไดเรกทอรีแยกตาม Phase 1 ใช้ dedicated Local Auth และ test accounts จากนั้น restore และ verify metadata/baseline hash ก่อนปรับ SQL
2. เติม security contract จาก metadata จริง รัน `scripts/security/run_security.py` บันทึกผลและยืนยันว่ากรณี abuse ที่ใช้เกณฑ์เป้าหมายไม่ได้ถูกนับเป็นผ่านเพียงเพราะ harness ทำงาน ตรวจ HTTP ด้วย session Auth จริงเพิ่มเติม
3. คัดลอก `sandbox/supabase/mapping.example.json` ออกนอก checkout เติมชื่อคอลัมน์ทุกตัวจาก baseline ตรวจ return shapes, FK และ state `waiting`/`started`, และยืนยันว่า create เพิ่ม owner ลง membership ด้วย ใช้ hash เดียวกับ baseline marker แล้วตั้ง `reviewed: true` หลังตรวจจริง
4. ติดตั้ง SDK และเปิด preview จากราก repo ด้วย Node ≥22, Python ≥3.10 และ publishable key **ของ Local Supabase เท่านั้น** ตั้ง `MATH24_LOCAL_SUPABASE_PUBLISHABLE_KEY` ใน shell ถ้าพอร์ต API ทดสอบต่างจาก 54321 ให้ตั้ง `MATH24_LOCAL_SUPABASE_URL` เป็น loopback ของ instance ที่ restore ไว้

   ```sh
   npm ci --prefix sandbox/supabase
   python3 -B -m sandbox.supabase.preview --mapping /tmp/math24-security-export/ui-mapping.json
   ```

5. เปิด URL ที่โปรแกรมแสดงจากสอง browser profiles และอีก profile สำหรับทดสอบ non-member สร้างห้องจาก A, นำรหัสไปเข้าจาก B, ยืนยันว่าทั้งสองเห็นรายชื่อ/พร้อมตรงกันภายในรอบ polling ประมาณห้าวินาที ลองกดพร้อม เริ่ม ออกห้อง รีเฟรช และตัดต่อ network ตรวจว่า user id เดิมยังอยู่เมื่อ cookie/storage ของโปรไฟล์เดิมยังใช้ได้ ใช้ C สร้างห้องอีกใบและยืนยันว่าอ่านห้อง A หรือเรียก RPC แก้ห้อง A ไม่ได้ก่อนเข้าห้อง ตรวจผล HTTP และ RLS ต่างหากจากการซ่อนปุ่ม

Adapter ใช้ `signInAnonymously` เมื่อผู้ใช้กดสร้าง/เข้าห้อง และใช้ session เดิมของ SDK
เมื่อโหลดใหม่ ส่งเฉพาะ named arguments ของ RPC ตาม audit อ่าน snapshot ด้วย
SELECT ที่จำกัดเฉพาะห้องที่บัญชีเป็นสมาชิก การจำกัดสิทธิ์จริงอยู่ที่ RLS ของฐานข้อมูล
หากคำขอ mutation ไม่ทราบผล ให้โหลด snapshot ใหม่โดยไม่ replay อัตโนมัติ
รองรับ active membership เดียวต่อ session ใน preview และรายงานข้อผิดพลาดเมื่อพบหลายห้อง
การเลือก ranking จะส่งไปกับ create RPC ส่วนหน้า preview ยังไม่มีข้อมูลคะแนน
host ผู้ดูและจบรอบด้วยเจ้าของต้องรอ server contract ที่ผ่านการทดสอบ

## รายการแก้ไขสำหรับ review บน Local Supabase

| ประเด็น | delta ที่จะ review หลังมี baseline | เกณฑ์ผ่านก่อนเปิดใช้งาน |
|---|---|---|
| Anonymous และ SECURITY DEFINER | ตรวจ RLS, owner, grants, `search_path` และทุก overload ของ RPC เดิม อนุญาตเฉพาะ role ที่ต้องใช้และผูก actor กับ `auth.uid()` คงสิทธิ์ของ membership helper ที่ policy ต้องใช้ สำหรับ `rls_auto_enable()` ใช้ร่างใน Phase 1 หลังยืนยัน event-trigger dependency | ใช้ JWT แยกคนพิสูจน์ว่า unauthenticated เข้าไม่ได้ สมาชิกอ่านเฉพาะห้องตน และ direct writes/overloads ไม่มีทางเข้าที่ข้ามสิทธิ์ ตรวจพฤติกรรม event trigger ก่อนและหลัง |
| ห้องและรหัสเชิญ | ใช้ CSPRNG และ bounded collision retry ใน create RPC เดิม รักษารหัส 6 หลักและ unique constraint ตรวจ join ก่อน lookup และเก็บความพยายามที่ถูกปฏิเสธให้ commit รวม create/join budget ข้าม identity ในเส้นทางที่เรียก RPC ตรงแล้วเลี่ยงไม่ได้ | พิสูจน์ว่า failure นับจริง ทดสอบ สร้าง→ออก→สร้าง, หลาย identities, NAT, cooldown และ two joins ที่แย่งที่ว่างสุดท้าย เก็บผลจากฐานข้อมูลหลังจบ transaction |
| บทบาทเจ้าของ | เสนอเก็บค่า `player`/`observer` ที่ห้อง ให้ห้องเดิมมีค่า `player` ตรวจ create signature และ compatibility ก่อนเปลี่ยน ปรับ start/ready ของ RPC เดิมให้ผู้ดูไม่ต้องพร้อมและไม่นับเป็นผู้แข่งขัน ล็อกบทบาทเมื่อเริ่มรอบ | ผู้เล่นปลอม role/owner ไม่ได้ ผู้ดูเริ่มได้เมื่อมีผู้เล่นพร้อมสองคน เจ้าของที่เล่นต้องพร้อมตามกติกาเดียวกัน |
| Ranking | จำกัดการอ่านผลด้วย RLS หรือ RPC projection ที่ตรวจ actor และ phase ฝั่งฐานข้อมูล `live` ให้สมาชิกเห็นระหว่างแข่ง `final` ให้เฉพาะเจ้าของที่เป็นผู้ดูเห็นระหว่างแข่ง ผู้ดูไม่มีแถวคะแนนของตน | ตรวจผลดิบของ HTTP/Realtime จากผู้เล่น เจ้าของทั้งสองบทบาท non-member และสมาชิกที่ออกระหว่างรอบ ต้องไม่มีคะแนน Final รั่วก่อนจบ |
| Realtime | ใช้ polling ใน preview ก่อน เปิด publication เฉพาะตารางห้อง/สมาชิกหลัง authorization review และเมื่อทดสอบ revoke/reconnect ผ่าน | ทดสอบ session ที่ไม่ได้เป็นสมาชิกและเซสชันที่เพิ่งออกห้อง รวมกรณี event หายและ refresh JWT |

เอกสารนี้และ [ร่าง SQL Phase 1](phase1/hardening-draft.sql) ใช้ประกอบ review
การทำ migration ที่รันได้ต้องอ้างอิง function bodies, signatures, privileges และ constraints
ที่ restore แล้ว รวมผล regression และ rollback ก่อนเสนอให้เปลี่ยน dev ส่วนการแข่งขัน
ให้แยก parser และ arithmetic เดิมเป็นโมดูลใช้ร่วมกัน แล้วให้เซิร์ฟเวอร์กำหนดโจทย์,
ตรวจ 4 การ์ด, รักษา √, !, ยกกำลังและ log แบบแม่นยำ, ตัดสิน deadline/คะแนน/คำใบ้
และตัดคำขอซ้ำก่อนเขียนผล

## ขอบเขตของผลทดสอบใน PR นี้

`npm --prefix sandbox/supabase test` ใช้ SDK จริงกับ HTTP responses แบบ fixture
เพื่อทดสอบรูปคำขอ, session ที่กู้คืน, การแปลง snapshot และการปฏิเสธสัญญาที่ไม่รองรับ
ชุด Python ตรวจ preview guard และ regression เดิม รวมสอง browser sessions ของ SQLite
และ security harness แบบ offline ส่วนการ restore, RPC/RLS บน Supabase จริง,
Realtime และสอง browser sessions ผ่าน Supabase ยังรอ baseline
