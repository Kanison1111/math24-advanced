# เตรียมทดสอบ Multiplayer ผ่าน HTTPS จากมือถือ

GitHub Pages และเกมคนเดียวใช้ URL และเส้นทางเดิม หน้า Multiplayer ออนไลน์จะ
ทดสอบจาก URL HTTPS ของ staging แยกต่างหาก เปิด URL นั้นบนมือถือของครูและ
มือถือผู้เล่นได้โดยไม่มีเครื่องของเจ้าของโปรเจกต์ทำหน้าที่เป็นเซิร์ฟเวอร์

## ตัวเลือกโฮสต์ก่อนเลือกแผน

| บริการ | เหมาะกับ | ข้อจำกัดที่ต้องยืนยันก่อนสร้าง |
|---|---|---|
| Render Free Web Service | ตัวเลือกแรกสำหรับทดสอบจากมือถือ รองรับ Docker, URL HTTPS และการตั้งค่า secret บน Dashboard | แผน Free พักหลังไม่มี traffic มีกระบวนการ cold start และจำกัดชั่วโมง/ทรัพยากรต่อ workspace ตรวจ Dashboard ว่ายังเลือก Free ได้และจะ suspend เมื่อเกินโควตา หลีกเลี่ยงการเปิด paid instance, persistent disk หรือบริการเสริม [Free plan](https://render.com/docs/free) · [Web services](https://render.com/docs/web-services) |
| Google Cloud Run | ตัวสำรองถ้าต้องการ container ที่ scale to zero และมีบัญชีองค์กรอนุมัติ billing อยู่แล้ว | มี free tier แต่ต้องผูก billing ค่า requests, network หรือ artifacts ที่เกินสิทธิ์อาจเกิดค่าใช้จ่าย จึงเว้นไว้ในรอบที่ห้ามเกิดค่าใช้จ่าย [ราคา Cloud Run](https://cloud.google.com/run/pricing) |

เครื่อง Cloud อ่านเอกสาร Render และ Google Cloud โดยตรงไม่ได้ในรอบนี้
เพราะปลายทางตอบ HTTP 403 ให้ยืนยันข้อกำหนด Free ปัจจุบันใน Dashboard ก่อนเลือก
ไม่มีการสร้างหรือ Deploy บริการบนผู้ให้บริการทั้งสองราย

## สิ่งที่เจ้าของโปรเจกต์ต้องทำหลังอนุมัติ staging

1. เลือก Supabase staging ที่แยกจาก `math24-advanced-dev` ตรวจโควตา Free
   ก่อนสร้าง ใช้ schema bootstrap สำหรับ staging ที่ได้รับอนุมัติและผ่าน review
   ไฟล์ baseline ที่ได้รับในงานก่อนหน้านี้ใช้เฉพาะ Local ตามข้อกำหนดเดิม
   สำรอง schema/ACL ของ staging แล้วตรวจและ apply migration ตามลำดับในช่วงไม่มีรอบค้าง
   ตัว guard ในไฟล์ `local-*.sql` ตรวจ marker เฉพาะ Local จึงต้องจัดทำ
   precondition ของ staging จาก schema และ revision ที่ตรวจจริงก่อน apply
   [ลำดับ migration และ rollback](online-rollout.md)
2. เพิ่ม migration [local-classroom-release.sql](migrations/local-classroom-release.sql)
   หลัง `local-authoritative-match.sql` เพื่อเปิด RPC ออกคำเชิญแบบชุดและ RPC
   อ่านสถานะ/อันดับสำหรับ polling ในครั้งเดียว ก่อน release ให้ตรวจ grants
   ของทั้งสอง RPC และคง RPC บันทึกคะแนน/seed ไว้เฉพาะ server role
3. ใน Render เลือก **Web Service → Docker → Free** ใช้ repository นี้และ commit
   ที่ได้รับอนุมัติ ตั้ง root เป็นราก repo, Dockerfile path เป็น `./Dockerfile`,
   health-check path เป็น `/healthz` และปิด auto-deploy ก่อนอนุมัติ
   แอปอ่าน `PORT` ที่แพลตฟอร์มกำหนดและใช้ HTTPS ที่ผู้ให้บริการออกให้
   เลือก region ใกล้ staging ของ Supabase เท่าที่แผน Free รองรับ
4. ตั้งค่าด้านล่างใน Environment ของ Node ใช้คีย์จาก **staging เท่านั้น**
   เปิด Auto Deploy หรือกด Manual Deploy หลังได้รับอนุมัติเท่านั้น

| ตัวแปร | ค่าและแหล่งที่มา |
|---|---|
| `MATH24_ONLINE_ORIGIN` | Origin HTTPS ของ Web Service ตาม Dashboard ไม่มี path หรือ slash ท้าย |
| `MATH24_ONLINE_SUPABASE_URL` | Origin HTTPS ของ Supabase staging |
| `MATH24_ONLINE_SUPABASE_PUBLISHABLE_KEY` | Publishable key ของ staging |
| `MATH24_ONLINE_SUPABASE_SERVER_KEY` | Secret key ของ staging เก็บเฉพาะในผู้ให้บริการโฮสต์และหมุนคีย์เมื่อสงสัยว่ารั่ว |
| `MATH24_TURNSTILE_SITE_KEY` | Public site key จาก Turnstile ที่อนุญาตเฉพาะ hostname staging |

หน้าเว็บรับเฉพาะ publishable key และ public site key ฝั่งเซิร์ฟเวอร์ส่งคำขอ
ไป Supabase ด้วย secret key จาก runtime ห้ามใส่ค่า secret ใน Docker build
Git, GitHub Pages, log หรือไฟล์ที่ส่งให้ผู้เล่น Docker build ใช้ allowlist
เพื่อกันไฟล์ export/config หลุดเข้า build context หาก build ผ่าน proxy
ที่ต้องมี CA เพิ่ม ให้ส่ง CA ด้วย BuildKit secret ชื่อ `npm_ca`
โดยคงการตรวจ TLS ตามปกติ

## CAPTCHA และ Auth สำหรับห้องเรียน

1. ใน Cloudflare Turnstile สร้าง widget สำหรับ hostname ของ staging
   นำ **secret ของ Turnstile** ไปใส่ใน Supabase staging ที่
   **Authentication → Attack Protection → CAPTCHA protection → Turnstile**
   เปิด Anonymous Sign-ins ที่ staging หน้าเว็บส่ง `captchaToken` ให้ Supabase
   ตอนเปิด session ใหม่ Supabase ต้องปฏิเสธคำขอตรงที่ไม่มี token
   หรือใช้ token ซ้ำ ทดสอบทั้งกรณีผ่านและไม่ผ่านก่อนเปิดลิงก์ให้ชั้นเรียน
   [Supabase CAPTCHA](https://supabase.com/docs/guides/auth/auth-captcha)
2. ตรวจ `rate_limit_anonymous_users` ของ staging ค่าเริ่มต้นของ Local ในงานนี้
   คือ 30 ต่อชั่วโมงต่อ IP จึงต่ำกว่าห้องเต็ม 50 บัญชี ทดสอบเริ่มที่ 80
   ต่อชั่วโมงต่อ IP เพื่อเผื่อการเปิด session ใหม่ แล้วปรับตามผลจริงของจำนวน
   ห้องเรียนที่แชร์ NAT เดียวกันและนโยบาย abuse อย่าปิด rate limit หรือ
   ส่ง IP ปลอมผ่าน proxy แอปสมัครตรงกับ Supabase และกลับใช้ session เดิมหลังรีเฟรช
   [พฤติกรรมและวิธีตั้งค่า Auth rate limits](https://supabase.com/docs/guides/auth/rate-limits)
3. ให้ครูสร้างห้อง เลือกจำนวนคำเชิญ 30–49 แล้วส่งลิงก์คนละหนึ่งรายการ
   ลิงก์จะใส่รหัสห้องกับคำเชิญให้และล้าง fragment จาก URL คำเชิญใช้ได้
   ครั้งเดียวภายใน 15 นาที รวมคำเชิญที่ยังใช้ได้สูงสุด 49 ต่อห้อง
   ใช้มือถือสองเครื่องทดสอบทั้ง Wi-Fi เดียวกันและ Wi-Fi กับเครือข่ายมือถือ
   ลองครบ 50 สมาชิกแล้วทดสอบคำเชิญซ้ำ การอนุญาตคนที่ 51 และสลับไปกลับ
   ระหว่างเบราว์เซอร์กับแอปอื่น ตรวจทั้ง Live, Final และผู้ดู
4. หากทดสอบ timeout จริง ให้ตั้งเวลาแข่งหนึ่งนาทีและเหลือผู้เล่นที่ยังไม่จบ
   ตรวจว่าผล Final แสดงเมื่อเซิร์ฟเวอร์หมดเวลาและไม่รับคำตอบเพิ่ม
   อีกรอบให้ทุกคนเล่นครบก่อน deadline และตรวจผลรวมเหมือนเดิม

## Polling และหลักฐานบน Local

- ห้องรออ่าน roster ทุกประมาณ 5 วินาที ขณะแข่งขันเพิ่ม RPC สถานะ/อันดับ
  หนึ่งครั้งต่อรอบ polling รวมประมาณ 20 browser requests/วินาทีเมื่อ
  ทั้ง 50 คนเปิดหน้า แข่งแต่ละครั้งที่ส่งคำตอบยังตรวจ session ฝั่ง Node
  ส่วน polling ใช้ JWT กับ PostgREST โดยตรง เว้น polling ขณะแท็บซ่อน
  และหยุดหลังขึ้นสรุปผล กลับมาอ่านใหม่เมื่อเปิดแท็บหรือเน็ตกลับมา
- วัดกับ Supabase Auth/PostgREST จริงผ่าน HTTPS บน loopback เมื่อกำหนด
  Auth limit เฉพาะ Local เป็น 80 ต่อ IP พบว่า 50 บัญชีจากต้นทางเดียว
  สมัคร เข้าห้อง และกดพร้อมได้ คนที่ 51 ถูกปฏิเสธแม้มีคำเชิญถูกต้อง
  ทำ polling 150 คู่รวม 300 requests ด้วย 12 workers
  ได้ p50 42 ms, p95 1,045 ms และ median JSON 2,627 bytes ต่อคู่
  การวัดนี้ใช้ roster projection แบบย่อ และไม่รวม latency จากมือถือหรือ free host
- ให้เก็บข้อมูล HTTPS staging จากเครื่องจริงก่อนพิจารณา Realtime
  วัด p95 การโหลดสถานะ เวลาที่เห็นอันดับเปลี่ยน และ egress ช่วงแข่งเต็มห้อง
  เลื่อน Realtime ไว้จนกว่าจะพบว่ารอบ 5 วินาทีไม่พอสำหรับผู้เล่นหรือฐานข้อมูล
  รับโหลด polling ไม่ไหว หากต้องเปิด Realtime ให้ทดสอบ RLS ของ subscription
  และการกลับเข้าใหม่แยกต่างหาก

สคริปต์ `sandbox.supabase.classroom_smoke` ใช้ทดสอบครบ 50 บัญชีผ่าน
Supabase Local ที่เพิ่ม Auth limit แล้ว ตัว CAPTCHA จริงยังต้องทดสอบ
บน staging เพราะ Cloud machine ได้ HTTP 403 จาก Turnstile script

คำสั่งทดสอบโหลดใช้ publishable key ของ Local ใน shell หากทดสอบผ่าน
HTTPS loopback ให้ตั้ง `MATH24_LOCAL_SUPABASE_LOAD_URL` เป็น endpoint ของ
ชุดทดสอบและ `MATH24_LOCAL_HTTPS_CA` เป็น path ของ CA ที่เชื่อถือได้

```sh
python3 -B -m sandbox.supabase.classroom_smoke
```

ถ้าต้องย้อนเฉพาะ release นี้ ให้ย้อนอิมเมจของ Web Service ก่อน
RPC ใหม่เป็นส่วนเพิ่มและ client รุ่นก่อนยังใช้ RPC เดิมได้
หากต้องถอน migration ด้วย ให้คืนนิยาม `math24_issue_invite(uuid)` จาก
`local-join-admission.sql` ก่อนถอน EXECUTE ของ `math24_issue_invites`
และ `math24_match_snapshot` ใน transaction เดียว คงตาราง digest และ
กติกา admission เดิมไว้เพื่อให้คำเชิญที่เพิ่งส่งยังใช้ได้จนหมดอายุ

อิมเมจ Docker รันด้วยผู้ใช้ `node` แล้วผ่าน `/healthz` จาก HTTPS loopback
Chromium ใช้ certificate pin ของชุดทดสอบและผ่านการแข่งขัน Live/Final
สอง flow รวมการเปิดลิงก์คำเชิญในแท็บเดิม การจบเมื่อทุกคนเล่นครบ
และการปฏิเสธคำตอบหลังหมดเวลา ตรวจว่า runtime config สาธารณะไม่มี server key
และ endpoint ปฏิเสธ Origin อื่น ซ้อมถอนสิทธิ์ RPC รุ่นใหม่นี้ใน transaction
บน Local แล้ว โดยอนุญาตให้ใช้คำเชิญเดิมและย้อน transaction หลังตรวจ
