# AI Web บน Termux

เว็บแชต AI แบบ self-hosted ที่รันบน Termux (Android), Linux หรือ macOS และใช้งานผ่านเบราว์เซอร์ในเครือข่ายเดียวกัน เซิร์ฟเวอร์ Flask ขนาดเล็กเก็บ API key และประวัติการสนทนาไว้บนเครื่องของคุณเอง และหน้าเว็บใช้ได้ทั้งภาษาอังกฤษและภาษาไทย

- คู่มือติดตั้ง: **[docs/INSTALL.th.md](docs/INSTALL.th.md)** · [docs/INSTALL.md](docs/INSTALL.md)
- นโยบายความปลอดภัย: **[docs/SECURITY.th.md](docs/SECURITY.th.md)** · [docs/SECURITY.md](docs/SECURITY.md)

## ฟีเจอร์

- **ผู้ให้บริการ 6 ราย** ผ่านหน้าแชตเดียว: OpenAI (หรือ API ที่เข้ากันได้กับ OpenAI), Google Gemini, Anthropic, Hugging Face, OpenRouter และ Groq
- **เลือก model และระดับการคิดต่อข้อความ** (`อัตโนมัติ`, `low`, `medium`, `high`) พร้อม fallback provider/model ที่ลองซ้ำให้หนึ่งครั้ง
- **ไฟล์แนบ**: แนบได้ทุกชนิดไม่เกิน 10 MB — ไฟล์ข้อความอ่านในเบราว์เซอร์และส่งเพียง 20,000 ตัวอักษรแรก รูปภาพ/เสียง/วิดีโอ/PDF ส่งแบบ inline ส่วนไฟล์ไบนารีอื่นส่งเฉพาะชื่อ ชนิด และขนาด
- **Skill**: โฟลเดอร์ใน `skills/` ที่มี `SKILL.md` (frontmatter YAML พร้อมแนวทาง ขั้นตอนทำงาน และตัวอย่าง) และโฟลเดอร์เสริม `scripts/`, `references/`, `assets/` ตามที่จำเป็น เลือกใช้ใน Settings หรือใช้กับข้อความเดียวด้วย `/`
- **คำสั่งประจำ host**: ไฟล์ `workspace/AGENTS.md` จะถูกส่งใน prompt ทุกครั้งเมื่อเปิดใช้งานใน Settings → Agent และ Agent อ่านหรือแก้ไขไฟล์ได้ด้วยเครื่องมือไฟล์ใน workspace หรือ `update_agents_md` หลังได้รับการอนุมัติ
- **การจับคู่อุปกรณ์**: หน้าเว็บป้องกันด้วย Pairing Key ที่ใช้ได้ครั้งเดียว และ session ของอุปกรณ์ที่ยกเลิกได้
- **ประวัติการสนทนา** แยกตามวัน/เวลา เปลี่ยนชื่อ ปักหมุด ล็อก/ปลดล็อก และลบได้
- **เครื่องมือบนเครื่อง**: โมเดลสามารถ list/read/write ไฟล์ และรันคำสั่ง shell บนเซิร์ฟเวอร์ โดยต้องอนุมัติทุกครั้ง
- **MCP servers**: เชื่อม Model Context Protocol server ภายนอกผ่าน stdio หรือ Streamable HTTP จาก Settings โดย tool ปรากฏเป็น `mcp__<server>__<tool>` และต้องอนุมัติทุกครั้งเป็นค่าเริ่มต้น
- **Scheduler แบบ cron**, **หน้า Log ระบบ/Agent**, **อัปเดตจากหน้าเว็บ** และ **สั่ง start/stop/restart เซิร์ฟเวอร์**
- **ระบบ evaluation ในเครื่อง**: suite แบบ JSON ใน `evals/suites/` พร้อม check แบบกำหนดผลได้ (contains, regex, JSON, ความยาว, latency, secret leak, no tool claim) และ LLM judge แบบ strict JSON ตามต้องการ ใช้ CLI `python3 -m core.eval` และ endpoint `/api/evals/*` โดยเก็บผลไว้ที่ `logs/evals/` ในเครื่อง
- **ระบบคัดกรองความจำ**: ระยะ Light/REM/Deep ทำงานตอนเครื่องว่าง เพื่อย่อยประวัติแชทเป็น `MEMORY.md` (และ `DREAMS.md` ที่อ่านเล่นได้) โดยคำนวณคะแนนในเครื่อง และให้โมเดลช่วยสรุปความหมายได้ตามต้องการ
- **ฟีเจอร์เสริมของ Gemini**: รายงาน capabilities, Decisions API, managed agents และ Live API token อายุสั้น
- **Discord bot** พร้อม allowlist ของช่องและผู้ใช้
- **สลับ HTTP/HTTPS จากหน้าเว็บ** ด้วยไฟล์ใบรับรองหรือใบรับรองชั่วคราว
- เลย์เอาต์รองรับมือถือ, Enter เพื่อส่ง, Shift+Enter ขึ้นบรรทัดใหม่ และปุ่มสลับภาษาไทย/อังกฤษ

## สิ่งที่ต้องมี

- Python **3.10 ขึ้นไป**
- `openssl` เฉพาะเมื่อต้องการให้เซิร์ฟเวอร์ทำ HTTPS เอง
- API key ของผู้ให้บริการอย่างน้อยหนึ่งราย

## เริ่มใช้งานแบบเร็ว

```bash
git clone https://github.com/Taraphong/Agents-mux.git ~/ai-web
cd ~/ai-web
bash install.sh
```

ตั้ง `AI_PROVIDER` และ API key ที่ตรงกันใน `.env` แล้วเริ่มเซิร์ฟเวอร์:

```bash
./start_web.sh --start
```

เปิด `http://127.0.0.1:5000` (หรือ `http://<ip-ของเครื่อง>:5000` จากอุปกรณ์อื่น) การเริ่มครั้งแรกที่ยังไม่มีอุปกรณ์จับคู่ เซิร์ฟเวอร์จะแสดง Pairing Key ให้ เปิด `/pair` แล้วใส่คีย์นั้น

หรือติดตั้งเองทีละขั้น:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python app.py
```

## การตั้งค่า

`install.sh` สร้าง `.env` จาก `.env.example` ไฟล์นี้ถูกอ่านตอนเริ่มโปรเซส และเป็นเพียงค่าเริ่มต้นเท่านั้น

### ผู้ให้บริการ

| `AI_PROVIDER` | ผู้ให้บริการ | API key | model เริ่มต้น |
| --- | --- | --- | --- |
| `openai` | OpenAI หรือ API ที่เข้ากันได้ | `OPENAI_API_KEY` | `OPENAI_MODEL` |
| `gemini` | Google Gemini | `GEMINI_API_KEY` | เลือก model ของ Gemini ใน Settings |
| `anthropic` | Anthropic (Claude) | `ANTHROPIC_API_KEY` | เลือก model ของ Claude ใน Settings |
| `hf` | Hugging Face | `HF_API_KEY` | เลือก model ใน Settings |
| `or` | OpenRouter | `OPENROUTER_API_KEY` | เลือก model ใน Settings |
| `groq` | Groq | `GROQ_API_KEY` | เลือก model ใน Settings |

- **Model ตอนเริ่มระบบ:** `OPENAI_MODEL` กำหนด model ที่บันทึกไว้ตอนเริ่มครั้งแรกของทุกผู้ให้บริการ เลือก model ใน **Settings** เมื่อมี key แล้ว
- **Base URL:** ตั้ง endpoint เองได้ใน `.env` (`AI_BASE_URL`) หรือใน Settings ระบบจะส่ง API key ผ่าน HTTPS เท่านั้น และปฏิเสธ HTTP ปกติยกเว้น loopback (เซิร์ฟเวอร์ OpenAI-compatible ในเครื่อง) เว้นแต่ตั้ง `AI_WEB_ALLOW_INSECURE_PROVIDER_HTTP=1`
- **ระดับการคิด:** `อัตโนมัติ` (ค่าเริ่มต้นของผู้ให้บริการ ซึ่งเก็บเป็น `off`), `low`, `medium`, `high` เลือกใน Settings หรือต่อข้อความจากแถบเครื่องมือในหน้าแชต
- **Fallback:** เปิด fallback provider และ model ใน Settings คำขอแรกที่ล้มเหลวจะถูกลองใหม่หนึ่งครั้งด้วยค่านั้น

### Settings กับ `.env`

- ค่าที่บันทึกใน **Settings** ถูกเก็บใน `.app-settings.json` และทับค่าใน `.env` รวมถึง provider, model และ API key
- ถ้าแก้ `.env` แล้วไม่เห็นผล ให้แก้ใน Settings แทน หรือกด **Reset** ที่ด้านล่างของ Settings (ลบ `.app-settings.json`) แล้วรีสตาร์ต
- API key และ Discord token ถูกเก็บฝั่งเซิร์ฟเวอร์ใน `.app-settings.json` หน้าเว็บได้รับเพียงค่าที่ปิดบังไว้เท่านั้น

### ตัวแปรสภาพแวดล้อมอื่น ๆ

| ตัวแปร | ความหมาย |
| --- | --- |
| `PORT` | พอร์ตที่รับฟัง (ค่าเริ่มต้น `5000`) |
| `AI_FALLBACK_PROVIDER`, `AI_FALLBACK_MODEL` | ค่า fallback เริ่มต้น |
| `GEMINI_LIVE_MODEL`, `GEMINI_AGENT`, `GEMINI_DECISION_MODEL` | ค่าเริ่มต้นของฟีเจอร์ Gemini |
| `DISCORD_BOT_TOKEN`, `DISCORD_BOT_PREFIX` | ข้อมูล Discord bot และ prefix ของข้อความ |
| `DISCORD_ALLOWED_USER_IDS`, `DISCORD_ALLOWED_CHANNEL_IDS` | allowlist ของ Discord (คั่นด้วยจุลภาค) |
| `AI_WEB_AUTH` | `on` (ค่าเริ่มต้น) หรือ `off` เพื่อปิดการจับคู่อุปกรณ์ |
| `AI_WEB_AUTH_FILE` | ไฟล์เก็บ Pairing Key และ session (ค่าเริ่มต้น `.app-auth.json`) |
| `AI_WEB_PAIRING_TTL_MINUTES` | อายุของ Pairing Key (ค่าเริ่มต้น `30` นาที) |
| `AI_WEB_SESSION_DAYS` | อายุ session ของอุปกรณ์ (ค่าเริ่มต้น `30` วัน) |
| `AI_WEB_TRUST_PROXY` | ตั้งเป็น `1` เมื่อมี reverse proxy ที่ terminate TLS |
| `AI_WEB_TLS_CERT`, `AI_WEB_TLS_KEY`, `AI_WEB_TLS_ADHOC` | โหมด HTTPS |
| `AI_WEB_ENABLE_SCHEDULER` | ตั้งเป็น `1` เพื่อเปิด Scheduler เมื่อรันใต้ WSGI หรือ `0` เพื่อปิดเมื่อรันด้วย `python app.py` |
| `AI_WEB_MAX_CONTENT_BYTES` | ขนาดสูงสุดของ request body (ค่าเริ่มต้น 16 MB) |
| `AI_WEB_LOG_MAX_ENTRIES` | จำนวนรายการ log ในหน่วยความจำ (ค่าเริ่มต้น `1000`) |
| `AI_WEB_LOG_RETENTION_DAYS` | ลบ log ที่เก็บถาวรเมื่อเก่ากว่าจำนวนวันนี้ (ค่าเริ่มต้น `30`, `0` คือเก็บไว้ตลอด) |
| `AI_WEB_LOG_MAX_BYTES`, `AI_WEB_LOG_BACKUPS` | หมุน log เอาต์พุตของเซิร์ฟเวอร์ `logs/ai-web.log` ตอนเริ่มเมื่อถึงขนาดนี้ (ค่าเริ่มต้น 5 MB) และเก็บไฟล์เก่าไว้ตามจำนวนนี้ (ค่าเริ่มต้น `3`, `0` คือปิดการหมุน) |
| `AI_WEB_LOG_FILE`, `AI_WEB_SETTINGS_FILE`, `AI_WEB_HISTORY_DIR`, `AI_WEB_SKILLS_DIR`, `AI_WEB_SCHEDULE_FILE`, `AI_WEB_WORKSPACE_DIR` | เปลี่ยนที่เก็บข้อมูล |
| `AI_WEB_MEMORY_DIR`, `AI_WEB_MEMORY_FILE`, `AI_WEB_DREAMS_FILE`, `AI_WEB_MEMORY_DB`, `AI_WEB_MEMORY_VEC_EXT` | ที่เก็บ vault ความจำ ไฟล์ Markdown ดัชนี SQLite และไลบรารี `sqlite-vec` (ไม่บังคับ) |

## หน้าแชต

- **Provider, model และระดับการคิด** เลือกได้ใน Settings และเปลี่ยนเฉพาะข้อความถัดไปได้จากแถบเครื่องมือเหนือช่องแชต
- **โหมดการรันคำสั่ง** อยู่ข้างกัน: `แมนนวล` (ค่าเริ่มต้น) จะหยุดขออนุมัติก่อนเรียกเครื่องมือที่ต้องอนุมัติ ส่วน `อัตโนมัติ` ให้โมเดลใช้เครื่องมือในเทิร์นนั้นได้โดยไม่ถาม — นโยบายรายเครื่องมือใน Settings ตั้งให้ถามเสมอหรือไม่ถามเลยได้ และ **สิทธิ์เข้าถึงเครื่อง** ยังเป็นตัวกำหนดว่าเครื่องมือเข้าถึง path และคำสั่งใดได้
- **โหมดงาน** (ฝั่งงานของตัวสลับโหมดบนหน้าแชต) stream ผลเครื่องมือระหว่างเทิร์นทำงาน และทำเทิร์นที่ใช้รอบเครื่องมือจนครบต่อบนเซิร์ฟเวอร์ คำตอบจึงไม่ขึ้นกับว่าหน้าเว็บยังเชื่อมต่ออยู่หรือไม่ ปุ่มหยุดยกเลิกเทิร์นและ kill คำสั่งที่กำลังรัน การรีโหลดหน้าหรือการเชื่อมต่อหลุดจะไม่ยกเลิกเทิร์น: หน้าเว็บจะกลับไปเกาะเทิร์นเดิม แสดงสถานะกำลังทำงานพร้อมเวลาที่ผ่านไปต่อเนื่อง และบันทึกคำตอบเมื่อเสร็จ
- **โหมดแชท** ไม่มีเครื่องมือเลย: ถ้าขอให้สร้างหรือแก้ไฟล์ AI จะบอกว่างานนี้ต้องทำในโหมดงานและชี้ไปที่ปุ่ม **ส่งไปทำต่อในโหมดงาน** ซึ่งยืนยันแล้วคัดลอกบทสนทนาไปทำต่อในโหมดงาน แทนที่จะส่งโค้ดมาให้เฉย ๆ ถ้าเลือกคุยต่อในโหมดแชทหรือปล่อยให้คำถามปิดเอง AI จะคุยต่อเรื่องเดิมตามปกติด้วยภาษาเดียวกับบทสนทนา
- **ไฟล์แนบ:** แนบได้ทุกชนิดไม่เกิน 10 MB ไฟล์ข้อความอ่านในเบราว์เซอร์และส่งเป็นข้อความ โดยตัดเหลือ 20,000 ตัวอักษรแรกพร้อมแจ้งเตือน รูปภาพ/เสียง/วิดีโอ/PDF ส่งแบบ inline ส่วนไฟล์ไบนารีอื่นแนบได้เฉพาะชื่อ ชนิด และขนาด เพราะผู้ให้บริการไม่มีตัวรับข้อมูลไบนารีใด ๆ
- ปิดการแสดง Markdown ได้ใน Settings คัดลอกข้อความได้ และ Enter เพื่อส่ง / Shift+Enter เพื่อขึ้นบรรทัดใหม่

### คำสั่ง /

พิมพ์ `/` ในช่องแชตเพื่อเปิดเมนูคำสั่ง

| คำสั่ง | การทำงาน |
| --- | --- |
| `/clear` | ล้างบริบทการสนทนาปัจจุบัน |
| `/compact` | บีบอัด context window ด้วยการสรุปข้อความเก่า |
| `/ping` | วัดเวลาตอบกลับของเซิร์ฟเวอร์ |
| `/skill <ชื่อ> [ข้อความ]` | ใช้ Skill กับข้อความถัดไป หรือกับข้อความที่ระบุทันที |
| `/skills` | แสดงรายการ Skill |

`/clear` และ `/compact` จะแสดงในเมนูคำสั่งเมื่อเริ่มการสนทนาแล้วเท่านั้น

Skill ที่เรียกผ่านคำสั่ง `/` มีผลเฉพาะคำขอนั้น และไม่เปลี่ยน Skill ที่เลือกไว้ใน Settings

## ประวัติการสนทนา

การสนทนาถูกเก็บเป็น JSON แยกตามวัน: `history/YYYY-MM-DD/HH-MM-SS_<conversation-id>.json` โฟลเดอร์ `history/` ไม่ถูก commit เข้า Git

- เปลี่ยนชื่อ ปักหมุด ล็อก/ปลดล็อก และลบการสนทนาได้จากแถบด้านข้าง
- การสนทนาที่ล็อกไว้จะปฏิเสธการแก้ข้อความและชื่อ จนกว่าจะปลดล็อก
- API เปิด `/api/history` และ `/api/history/<id>` ให้หน้าเว็บใช้ โดยทุกคำขอต้องมี session ที่จับคู่แล้ว

## หน้า Settings

หน้า Settings แบ่งเป็นการ์ดต่าง ๆ:

- **การเชื่อมต่อ** — provider, API key, Base URL, รายการ model, ทดสอบการเชื่อมต่อ, Custom API key ที่ Agent เรียกใช้ผ่านชื่อใน `run_command` ได้ (prompt มีเพียงชื่อคีย์ และค่าคีย์ที่รู้จักถูกปิดบังในผลลัพธ์ของเครื่องมือ) และการ์ด Gemini
- **Gemini** — รายงาน capabilities ของ key ที่เก็บไว้ (multimodal, Live, Decisions, agents), ตัวรัน Decisions, ตัวรัน managed agent และปุ่มเริ่ม Live API ที่สร้าง token อายุสั้นให้เบราว์เซอร์
- **Agent** — ชื่อและบทบาทของ agent, system prompt, คำสั่งประจำ host ใน `workspace/AGENTS.md` พร้อมตัวเปิด/ปิดและช่องแก้ไข, คำสั่งทบทวนความจำ, Skill ที่ใช้กับการสนทนาทุกครั้ง, เวลาจำกัดของคำสั่ง และนโยบายอนุมัติรายเครื่องมือ ส่วนโหมดงานเลือกได้จากตัวสลับตอนเปิดแชทใหม่ และมีรายการบทสนทนาของตัวเองแยกจากโหมดแชท
- **การตอบ** — ภาษาคำตอบ (`auto`, ไทย, อังกฤษ), สไตล์คำตอบ, Markdown, คำถามเพื่อความชัดเจน, temperature, top-p, max tokens, streaming, ระดับการคิด และ fallback model
- **การเชื่อมต่อภายนอก** — MCP servers (stdio หรือ Streamable HTTP, env/header แบบเข้ารหัส, tool allowlist, ทดสอบและดึง tools ใหม่), สิทธิ์เข้าถึงเครื่อง และ Discord bot (token, prefix, allowlist)
- **ความปลอดภัย** — Pairing Key และอุปกรณ์ที่เชื่อมต่อ พร้อมยกเลิกทีละเครื่องหรือออกจากระบบทั้งหมด
- **อัปเดต** — เวอร์ชันที่ติดตั้ง, เลือก Release หรือ Branch ที่จะติดตั้ง (ค่าเริ่มต้นคือ branch `main`, Release ที่ระบุ, หรือ Releases ล่าสุด), ตรวจสอบแบบ dry run, อัปเดตจริง และ log ของการอัปเดต
- **เซิร์ฟเวอร์** — start, stop, restart ผ่าน `start_web.sh` พร้อม PID และเวลาทำงาน
- **เว็บและ HTTPS** — โหมด HTTP/HTTPS, สถานะใบรับรอง และข้อความแจ้งรีสตาร์ตพร้อมที่อยู่ใหม่

## เครื่องมือบนเครื่องและการอนุมัติ

path แบบ relative ที่ส่งให้ `list_files`, `read_file`, `write_file` และโฟลเดอร์เริ่มต้นของ `run_command` คือโฟลเดอร์ทำงานของ agent (`workspace/` ในโปรเจกต์, เปลี่ยนได้ด้วย `AI_WEB_WORKSPACE_DIR`) ทุก agent — แชต งานตามเวลา และ Discord bot — ทำงานบนโฟลเดอร์นี้ ไฟล์จึงอยู่รวมกันและไม่ถูก commit

เมื่อ **สิทธิ์เข้าถึงเครื่อง** เปิดอยู่ (ค่าเริ่มต้น) โมเดลใช้เครื่องมือเหล่านี้ได้ทั่วทั้งเครื่อง:

| เครื่องมือ | หน้าที่ |
| --- | --- |
| `list_files` | แสดงรายการในโฟลเดอร์ |
| `read_file` | อ่านไฟล์ได้สูงสุด 200 KB |
| `write_file` | เขียนไฟล์ได้สูงสุด 200 KB |
| `run_command` | รันคำสั่ง shell (เวลาจำกัดจาก `agent_tool_timeout` ค่าเริ่มต้น 120 วินาที ผลลัพธ์ 100 KB) |
| `use_skill` | โหลด `SKILL.md` ของ Skill หนึ่งตัวตามต้องการ เพื่อทำตามแล้วโหลดตัวถัดไปได้ |
| `create_skill` | สร้างโฟลเดอร์ Skill ใน `skills/`: `SKILL.md` พร้อม frontmatter ชื่อ/คำอธิบาย และไฟล์ใน `scripts/`, `references/`, `assets/` ตามที่ระบุ |
| `update_agents_md` | เขียนทับไฟล์คำสั่ง `workspace/AGENTS.md` บน host (ต้องได้รับการอนุมัติ) |
| `list_schedules` | แสดงงานตามเวลาทั้งหมดพร้อม id, cron, prompt และ Discord channel |
| `create_schedule`, `update_schedule` | สร้างหรือแก้งานตามเวลาแบบ cron (หา id ของงานได้จาก `list_schedules`) |

ในโหมดแมนนวล ทุกครั้งที่เรียกที่ไม่ได้ตั้งนโยบายเป็น `never` — รวมถึงการอ่านไฟล์ — ต้องอนุมัติในแชต การอนุมัติใช้ได้ครั้งเดียว ผูกกับชื่อเครื่องมือและ arguments ตรงตัว และมีอายุ 15 นาที ส่วนโหมดอัตโนมัติรันภายในเทิร์น นโยบายรายเครื่องมือตั้งให้ถามเสมอหรือไม่ถามเลยได้โดยไม่ขึ้นกับโหมด API key, token และ PEM private key ที่ระบบรู้จักจะถูกปิดบังในผลลัพธ์

ปิด **Settings → สิทธิ์เข้าถึงเครื่อง** เพื่อจำกัดเครื่องมือให้อยู่ในโฟลเดอร์โปรเจกต์ และใช้ allowlist `pwd` / `ls` / `git status|diff|log` (ไม่มี shell)

> ⚠️ คำสั่งที่อนุมัติแล้วจะรันด้วยสิทธิ์ของผู้ใช้ที่รันแอป รวมถึง `sudo` เมื่อผู้ใช้นั้นใช้ได้โดยไม่ต้องรหัสผ่าน โปรดอ่านคำสั่งก่อนอนุมัติทุกครั้ง

## MCP servers

Settings → การเชื่อมต่อภายนอก → **MCP servers** ใช้เชื่อม [Model Context Protocol](https://modelcontextprotocol.io) server ภายนอก แต่ละ server มี id (`[a-z0-9_-]`), ชื่อที่แสดง, transport (`stdio` หรือ Streamable HTTP), tool allowlist (ไม่บังคับ) และ timeout (5–600 วินาที)

- **stdio** รันคำสั่งและ argument ที่ตั้งไว้โดยตรง (ไม่ผ่าน shell) ด้วย environment ขั้นต่ำบวก `env` ของ server เอง
- **Streamable HTTP** รับเฉพาะ HTTPS หรือ HTTP บน loopback เท่านั้น ปฏิเสธ redirect และเก็บ header `Mcp-Session-Id` ระหว่างคำขอ
- ค่า `command`/`args` ของ stdio ที่ดูเป็นข้อมูลลับ และค่า `env`/`headers` ทั้งหมด ถูกเข้ารหัสใน `.app-settings.json` (เมื่อเปิดใช้คีย์เข้ารหัสการตั้งค่า) และ API ไม่คืนค่าจริง — คืนเพียง `••••••••` และการบันทึกค่า mask กลับจะเก็บค่าเดิมไว้
- tool ที่ค้นพบถูกเปิดเป็น `mcp__<server>__<tool>` ผลลัพธ์ถูกจำกัดขนาดและปิดบังข้อมูลลับ และถือเป็นข้อมูลภายนอกที่ไม่น่าเชื่อถือ
- tool ของ MCP ต้องอนุมัติทุกครั้งเป็นค่าเริ่มต้น แม้อยู่ในโหมดอัตโนมัติ ตั้งนโยบายรายเครื่องมือเป็น `never` หากต้องการข้าม
- งานตามเวลาและ Discord bot จะไม่แสดงหรือเรียก tool ของ MCP
- `GET /api/mcp/status`, `POST /api/mcp/<id>/test` และ `POST /api/mcp/<id>/refresh` รายงานและทดสอบ server โดยไม่คืนข้อมูลลับ
- AI แก้ `mcp_servers` ผ่าน `update_settings` ไม่ได้ ต้องแก้ในหน้า Settings เท่านั้น

## ระบบ Evaluation

รันชุดตรวจสอบ prompt และโมเดลซ้ำได้จาก terminal หรือ API ในเครื่อง:

```bash
python3 -m core.eval list
python3 -m core.eval run evals/suites/guardrails.json --provider openai --model gpt-4.1-mini --json
python3 -m core.eval show <run_id>
```

- suite คือไฟล์ JSON ใน `evals/suites/` (ไฟล์ตั้งต้น: `basic.json`, `guardrails.json`, `json-output.json`) แต่ละ suite มี `name`, `system_prompt` (ไม่บังคับ), `settings_overrides`, `judge` (ไม่บังคับ) และ `cases` สูงสุด 50 รายการ แต่ละ case มี `id` ไม่ซ้ำ, `messages` ของ user/assistant และ `checks` แบบกำหนดผลได้: `contains`, `not_contains`, `equals`, `regex`, `json_valid`, `json_path_equals`, `min_chars`, `max_chars`, `latency_ms_max`, `does_not_leak_secret`, `no_tool_claim`
- การรันใช้สำเนาการตั้งค่าผู้ให้บริการแยกต่างหาก พร้อม `system_prompt` และ override ของ suite โดยปิด memory retrieval, `AGENTS.md`, ประวัติแชต และ fallback model คำตอบและข้อผิดพลาดถูกปิดบังข้อมูลลับและจำกัดขนาดก่อนบันทึก
- judge (ถ้าเปิด) ถามโมเดลที่ temperature 0 ให้ตอบ JSON `{score, passed, reason}` แบบ strict ลองใหม่แบบจำกัดครั้งเมื่อรูปแบบผิด และถ้ายังผิดจะ mark case เป็น error (ไม่ถือว่าผ่าน)
- ผลถูกเขียนแบบ atomic ลง `logs/evals/` ในเครื่อง (ถูก gitignore) เก็บ 50 run ล่าสุด พร้อม usage, latency และการเทียบกับ run ก่อนหน้าของ suite เดียวกัน (regression/improvement ต่อ case)
- API: `GET /api/evals/suites`, `POST /api/evals/run` (`{"suite": "guardrails"}`, สูงสุด 10 case ต่อครั้ง), `GET /api/evals/runs` และ `GET /api/evals/runs/<run_id>` ใช้ auth ของอุปกรณ์ที่จับคู่และ CSRF ตามปกติ มี rate limit และรับเฉพาะไฟล์ suite ใต้ `evals/suites/` (ปฏิเสธ path traversal) และหน้า **Eval** ในแถบด้านข้างแสดง suites, รัน suite กับโมเดลที่ตั้งไว้ และดูผล run ล่าสุดกับผลของแต่ละ case ผ่าน endpoint เหล่านี้
- ข้อจำกัดที่ทราบ: Python หยุด thread ที่กำลังรันอยู่ไม่ได้ หาก provider call หมดเวลาจะยังใช้ worker ของ shared pool ต่อจนกว่าจะคืนค่า shared daemon pool จำกัด worker ไว้ไม่เกิน 8 ต่อ process ไม่บล็อกการปิด process และ case ที่หมดเวลายังถูกบันทึกเป็น error พร้อม latency จริงที่รอ

## Scheduler

หน้า **Schedule** เก็บงานแบบ cron (5 ช่อง) ไว้ใน `scheduled-jobs.json` และรันขณะเซิร์ฟเวอร์ทำงาน โดยใช้ timezone ของเซิร์ฟเวอร์

- แต่ละงานมีชื่อ, ตารางเวลา, prompt, model (ไม่บังคับ), สถานะเปิด/ปิด และ Discord Channel ID (ไม่บังคับ) สำหรับส่งผลลัพธ์
- งานรันเองโดยไม่มีคนดูแล จึงเรียกเครื่องมือได้เองโดยไม่ต้องอนุมัติในแชต (ไม่เกิน 6 รอบต่อการรัน) และจะถือว่าสำเร็จ/ส่งเฉพาะคำตอบจริงเท่านั้น ถ้าได้ข้อความ placeholder, tool call ที่อ่านไม่ได้ หรือคำตอบว่าง งานจะถูกบันทึกเป็นล้มเหลวพร้อมเหตุผลและไม่ส่งเข้า Discord
- งานแต่ละรอบรันแล้วจบโดยไม่สร้างหรืออัปเดตบทสนทนาในแชท และบันทึกไว้เพียงเวลาและสถานะการรันครั้งล่าสุดกับข้อผิดพลาด
- `AI_WEB_ENABLE_SCHEDULER` ควบคุมงานพื้นหลัง เมื่อรันด้วย `python app.py` งานจะเริ่มทำงานตามค่าเริ่มต้น ถ้าตั้งเป็น `0` จะปิด Scheduler, การรวมความจำ และการเช็กอัปเดตตอน idle ส่วนเมื่อรันใต้ WSGI ภายนอกจะไม่ทำงานจนกว่าจะตั้งเป็น `1`

## ระบบความจำ

หน้า **Memory** รันตัวกรองเบื้องหลังที่ย่อยบทสนทนาเป็นความจำระยะยาว โดยไม่อยู่บนเส้นทางแชต: ยังไม่มีการดึงความจำมาใส่คำตอบ

- **Light Sleep** อ่านประวัติใหม่ ตัดข้อความซ้ำแบบตรงตัวและใกล้เคียง เขียน `memory/YYYY-MM-DD.md` และพักผู้สมัครไว้ให้คะแนน
- **REM Sleep** วิเคราะห์ย้อนหลัง 7 วัน (ปรับได้) จัดกลุ่มหัวข้อที่พูดซ้ำ และตั้งชื่อธีมด้วยโมเดลที่ตั้งไว้
- **Deep Sleep** คำนวณคะแนนด้วยโค้ดในเครื่อง (ความใหม่ ความถี่ ความสำคัญจากโมเดล ความแปลกใหม่ และคำสั่ง “จำไว้” ชัดเจน) โปรโมตเฉพาะรายการที่ถึงเกณฑ์ (ค่าเริ่มต้น `0.65`) ลง `MEMORY.md` และเขียนสรุปคืนนั้นลง `DREAMS.md`
- ตารางเวลาเริ่มต้นคือ `0 3 * * *` การรันจะเริ่มเมื่อเครื่องว่างครบตามเวลาที่ตั้ง (15 นาที) และลองซ้ำได้ถึงเวลา `06:00` ถ้ามีบทสนทนาเริ่มขึ้นหลังการรันเริ่มแล้ว จะไม่หยุดการรันนั้น
- เก็บข้อมูลสองชั้น: Markdown ธรรมดาใน `memory/`, `MEMORY.md`, `DREAMS.md` (เปิด/แก้ใน Obsidian ได้) และ `.app-memory.db` ไฟล์ SQLite ที่เก็บคะแนน vector และดัชนี FTS5 โดยไม่ต้องมี database server
- ถ้ามี `vec0.so` ของ `sqlite-vec` ที่ `vendor/sqlite-vec/vec0.so` จะใช้เป็นดัชนี vector ถ้าไม่มีจะเก็บ vector ในไฟล์ SQLite เดียวกันและเทียบใน Python ส่วน FTS5 ใช้เมื่อ SQLite ของเครื่องรองรับ
- ปิด **ให้โมเดลช่วยสรุปความหมาย** เพื่อรันออฟไลน์ทั้งหมด (ความสำคัญจะมาจาก heuristic ในเครื่อง) และตั้ง Base URL เฉพาะงานสรุปได้ เพื่อให้แชตอยู่บน Cloud แต่สรุปความจำในเครื่องผ่าน llama-server หรือ Ollama ทุกรายการที่โปรโมตมี marker ซ่อนใน `MEMORY.md` จึงกด **ลืม** เพื่อลบออกจากทั้งสองชั้นได้

## Log

หน้า **Logs** แสดงเหตุการณ์ของระบบและกิจกรรมของ agent/เครื่องมือล่าสุด: การเรียกผู้ให้บริการ, การอนุมัติเครื่องมือ, งานตามเวลา และการสั่งเซิร์ฟเวอร์ โดยไม่แสดง API key หรือเนื้อหาไฟล์

- หน่วยความจำเก็บรายการล่าสุด 1000 รายการ และไฟล์ `logs/app-log.jsonl` เก็บ log แบบถาวร
- รายการที่เก่ากว่า `AI_WEB_LOG_RETENTION_DAYS` (ค่าเริ่มต้น 30 วัน, `0` คือเก็บไว้ตลอด) จะถูกลบอัตโนมัติตอนเริ่มเซิร์ฟเวอร์ และอย่างมากชั่วโมงละครั้งขณะเซิร์ฟเวอร์ทำงาน
- log เอาต์พุตของเซิร์ฟเวอร์ `logs/ai-web.log` ลบตามอายุไม่ได้ (ถูกต่อท้ายตลอดเวลาที่เซิร์ฟเวอร์รัน) `start_web.sh` จึงหมุนไฟล์ตามขนาดตอนเริ่ม: เมื่อถึง `AI_WEB_LOG_MAX_BYTES` (ค่าเริ่มต้น 5 MB) ไฟล์จะเป็น `logs/ai-web.log.1` และเก็บไฟล์เก่าไว้เพียง `AI_WEB_LOG_BACKUPS` ไฟล์ (ค่าเริ่มต้น 3)
- ดาวน์โหลดเป็นไฟล์หรือลบรายการได้จากหน้าเว็บ

## การอัปเดตและการควบคุมเซิร์ฟเวอร์

- **อัปเดต** แสดงเวอร์ชันที่ติดตั้งและผลการรันครั้งล่าสุด และสั่ง dry run (`update.sh --dry-run --no-restart`) หรืออัปเดตจริงได้ ตัวเลือก **เวอร์ชันที่จะอัปเดต** ใช้เลือก Branch (ค่าเริ่มต้น `main`), Release ที่ระบุ, หรือ Releases ล่าสุด ทั้งการตรวจสอบและการติดตั้งใช้ตัวเลือกนี้ และพิมพ์ชื่อ tag หรือ branch ได้โดยตรง การตรวจอัตโนมัติตอน idle ใช้ tag หรือ branch ที่บันทึกไว้ และใช้ branch `main` เมื่อแหล่งที่บันทึกไว้เป็น Releases ล่าสุดหรือยังไม่เคยบันทึก ระบบจะรัน `update.sh` พร้อม `--tag` หรือ `--branch` ซึ่งแทนที่เฉพาะไฟล์แอป และไม่แตะ `.env`, settings, สถานะการจับคู่, ใบรับรอง, ประวัติ, log, งานตามเวลา หรือ `.venv`
- **เซิร์ฟเวอร์** ส่ง start, stop หรือ restart ให้ `start_web.sh` ซึ่งเป็นสคริปต์เดียวกับที่ใช้บน CLI การรีสตาร์ตจากหน้าเว็บจะรอ 2 วินาทีเพื่อให้คำตอบถึงเบราว์เซอร์ก่อน

## Discord bot

แอปรัน Discord bot คู่กับ Flask ได้ และตอบด้วย provider/model ที่ตั้งไว้

1. สร้าง bot ใน [Discord Developer Portal](https://discord.com/developers/applications)
2. เปิด **Message Content Intent** แล้วเชิญ bot ด้วย scope `bot` และสิทธิ์ส่งข้อความ
3. ใน Settings ใส่ bot token เปิดใช้งาน Discord แล้วบันทึก
4. ใน Discord ให้ mention bot หรือพิมพ์ `!ai <ข้อความ>` (เปลี่ยน prefix ได้)

คำสั่ง slash: `/help` แสดงคำสั่งทั้งหมด, `/new` เปิดแชทใหม่พร้อมประวัติบนเว็บ, `/clear` ล้างบริบทของห้อง, `/model` ดูหรือเปลี่ยน model ที่ใช้งาน, `/models` เปลี่ยน provider/model, `/status` ดูความพร้อม, `/ping` ตรวจความหน่วง, `/fallback` ตั้ง fallback ของห้อง, `/skill ชื่อ [ข้อความ]` ใช้ Skill กับข้อความถัดไปหรือข้อความที่ระบุ และ `/skills` แสดงรายการ Skill การเปลี่ยน model และการตั้ง fallback ต้องมีสิทธิ์ **Administrator** ใน Discord

คำสั่งเปิดเพลงทำงานคล้าย Jockie Music: `/play ชื่อเพลงหรือลิงก์` เข้าห้องเสียงของคุณ แล้วเพิ่มผลการค้นหา YouTube วิดีโอ เพลย์ลิสต์ หรือสตรีมที่รองรับเข้าคิว; `/pause`, `/resume`, `/skip`, `/stop`, `/leave`, `/nowplaying`, `/queue`, `/volume [0-200]`, `/loop [off|track|queue]`, `/shuffle`, `/remove ตำแหน่ง` และ `/seek วินาที` ควบคุมการเล่น เมื่อคิวว่างและโหมด loop เป็น off bot จะเล่นเพลง YouTube ที่เกี่ยวข้องต่ออัตโนมัติเหมือน autoplay ของ YouTube และจะโหลดเพลงถัดไปล่วงหน้าระหว่างเพลงปัจจุบันเล่นอยู่ เพื่อให้เล่นต่อได้เร็วขึ้น พร้อมข้ามเพลงที่เพิ่งเล่นและชื่อเพลงซ้ำ เพื่อไม่ให้ autoplay วนเล่นเพลงเดิมซ้ำ สำหรับเพลย์ลิสต์ `/play` จะอ่านรายการเพลย์ลิสต์ก่อนโดยไม่ดึงสตรีมของทุกเพลง เริ่มเล่นเพลงแรกหลังดึงสตรีมเพียงครั้งเดียว และดึงลิงก์สตรีมของเพลงถัดไปสามเพลงในคิวพร้อมกันล่วงหน้าในเบื้องหลังพร้อมแคชช่วงสั้นและจำกัดจำนวนการดึงข้อมูล yt-dlp ที่ทำพร้อมกันทั้งระบบ เชิญ bot พร้อมสิทธิ์ **Connect** และ **Speak** การเล่นเสียงต้องมี `ffmpeg` บนเครื่อง (Termux: `pkg install ffmpeg`) `yt-dlp`, `davey` 0.1.x (การเข้ารหัสเสียง DAVE ของ Discord; `discord.py` 2.7.1 ยังไม่รองรับ 0.2.x) และ `PyNaCl==1.5.0` ติดตั้งด้วย `pip` จาก `requirements.txt` บนเครื่องที่ไม่ใช่ Termux บน Termux `install.sh` และ `update.sh` ติดตั้ง `PyNaCl` ผ่าน `pkg install python-pynacl` และไม่ให้ `pip` ติดตั้ง PyNaCl พร้อมติดตั้ง `rust` และ `maturin` เพื่อ build `davey` ต้องรีสตาร์ตแอปหลังติดตั้งแพ็กเกจเหล่านี้

**จำกัดผู้ที่ใช้งาน bot ได้** ใน Settings มี allowlist สองช่อง: *จำกัดเฉพาะช่อง* และ *จำกัดเฉพาะผู้ใช้* ถ้าเว้นว่างจะไม่จำกัด เมื่อใส่รายการแล้ว ข้อความและ slash command จากช่องหรือผู้ใช้อื่นจะถูกเพิกเฉย ทำให้เฉพาะคนและห้องที่ระบุเท่านั้นใช้เครดิต API ได้ DM จะได้รับอนุญาตตาม Channel ID ของ DM เอง — เปิด **Developer Mode** ใน Discord แล้วใช้ *Copy ID* ค่าใน `.env` ที่เทียบเท่าคือ `DISCORD_ALLOWED_CHANNEL_IDS` และ `DISCORD_ALLOWED_USER_IDS` งานตามเวลาที่ส่งเข้า Discord ยังต้องมีสิทธิ์ Administrator

## การจับคู่อุปกรณ์

หน้าเว็บต้องจับคู่อุปกรณ์ก่อนใช้งาน และ Pairing Key ถูกสร้างจากฝั่งเซิร์ฟเวอร์เท่านั้น

- สร้างคีย์ด้วย `python app.py --pairing-key` (หรือ `./start_web.sh --pair`) การเริ่มครั้งแรกที่ยังไม่มีอุปกรณ์จับคู่จะสร้างให้อัตโนมัติ
- ที่ฝั่ง client เปิด `http://<ip-ของเครื่อง>:5000/pair` แล้วใส่คีย์ ระบบจะออกคุกกี้ session แบบ `HttpOnly` อายุ `AI_WEB_SESSION_DAYS` (ค่าเริ่มต้น 30 วัน)
- คีย์ใช้ได้ครั้งเดียวและหมดอายุใน `AI_WEB_PAIRING_TTL_MINUTES` (ค่าเริ่มต้น 30 นาที) ระบบเก็บเฉพาะ hash SHA-256 ใน `.app-auth.json` ซึ่งไม่ถูก commit
- ดู ยกเลิก หรือเพิ่มอุปกรณ์ได้ที่ **Settings → ความปลอดภัย** และใช้ `python app.py --revoke-sessions` เพื่อยกเลิกทุกอุปกรณ์
- `AI_WEB_AUTH=off` ปิดการจับคู่ ใช้เฉพาะในเครือข่ายที่เชื่อถือได้ทั้งหมด หน้าเว็บที่ยังไม่จับคู่จะถูกพาไป `/pair` ส่วน `/api/auth/status` ยังเข้าถึงได้เพื่อตรวจสถานะ
- เมื่อมี reverse proxy ที่ terminate TLS ให้ตั้ง `AI_WEB_TRUST_PROXY=1` เพื่อให้เชื่อถือ `X-Forwarded-Proto` และคุกกี้ session ถูกตั้งเป็น `Secure`

## HTTPS

แอปทำ HTTPS เองได้ โดยต้องมี `openssl` อย่างเดียว

- **จากหน้าเว็บ:** **Settings → เว็บและ HTTPS** เลือก HTTP, HTTPS ด้วยไฟล์ใบรับรอง หรือ HTTPS ด้วยใบรับรองชั่วคราว แล้วบันทึกและรีสตาร์ต หน้าเว็บไม่สามารถตามการรีสตาร์ตที่เปลี่ยนโปรโตคอลได้ จึงแสดงที่อยู่ใหม่ให้เปิดแทน
- สร้างใบรับรอง self-signed สำหรับ IP ใน LAN: `./start_web.sh --make-cert 192.168.0.50` (บน Termux ติดตั้ง `openssl` ด้วย `pkg install openssl-tool`) ไฟล์จะอยู่ที่ `certs/cert.pem` และ `certs/key.pem` ซึ่งไม่ถูก commit
- ตั้ง `AI_WEB_TLS_CERT` และ `AI_WEB_TLS_KEY` ใน `.env` แล้วรัน `./start_web.sh --restart` เปิด `https://<ip-ของเครื่อง>:5000` คุกกี้ session จะถูกตั้งเป็น `Secure` อัตโนมัติ
- โหมด "HTTPS ด้วยไฟล์ใบรับรอง" ในหน้าเว็บใช้ `certs/cert.pem` + `certs/key.pem` ก่อน ถ้าไม่มีไฟล์จะใช้คู่ไฟล์ที่ตั้งไว้ใน `.env` อยู่แล้ว แทนการปฏิเสธโหมดที่เซิร์ฟเวอร์กำลังรันอยู่
- `AI_WEB_TLS_ADHOC=1` (หรือโหมดใบรับรองชั่วคราวในหน้าเว็บ) สร้างใบรับรอง self-signed ด้วย `openssl` ครอบคลุม `localhost`, `127.0.0.1`, ชื่อเครื่อง และ IP ใน LAN แล้วใช้ไฟล์เดิม `certs/adhoc-cert.pem` / `certs/adhoc-key.pem` ทุกครั้งที่สตาร์ต ไม่ต้องใช้แพ็กเกจ `cryptography`
- การสลับ HTTPS → HTTP ไม่รักษาการลงชื่อเข้าใช้เดิม: เบราว์เซอร์ไม่ส่งคุกกี้ `Secure` ผ่าน HTTP และ `ai-web-session-http` จะถูกสร้างหลังจับคู่ใหม่เท่านั้น ชื่อคุกกี้ที่แยกกันคือสิ่งที่ทำให้อุปกรณ์จับคู่ใหม่บน HTTP ได้
- ใบรับรอง self-signed ทำให้เบราว์เซอร์เตือนครั้งแรก ใช้ใบรับรองจาก CA ที่เชื่อถือได้ หรือติดตั้ง CA ของคุณในอุปกรณ์แต่ละเครื่อง เพื่อไม่ให้มีคำเตือน
- ถ้าใช้ reverse proxy (Caddy, nginx, `tailscale serve`) ให้เว้น `AI_WEB_TLS_*` ว่างและตั้ง `AI_WEB_TRUST_PROXY=1` โดย proxy ต้องเขียนทับ `X-Forwarded-Proto` ทุก request
- `tailscale cert` ต้องรันบนเครื่องที่เป็นเจ้าของชื่อนั้น แอป Tailscale บน Android ไม่มี CLI เครื่อง Termux/Android จึงออกใบรับรอง Tailscale ของตัวเองไม่ได้ ให้รัน `tailscale serve` บนเครื่องอื่นใน tailnet ที่ proxy มาที่นี่ หรือใช้ใบรับรองจาก CA ที่เชื่อถือได้

## ไฟล์และข้อมูล

| Path | เนื้อหา | commit ไว้ |
| --- | --- | --- |
| `app.py` | จุดประกอบแอป Flask และ entrypoint (app, hooks, blueprints, เซิร์ฟเวอร์) | ใช่ |
| `core/` | การตั้งค่า, ที่เก็บข้อมูล, provider, เครื่องมือ, TLS และตัวช่วยที่ใช้ร่วมกัน | ใช่ |
| `services/` | Scheduler แบบ cron และ Discord bot (ถ้าเปิดใช้) | ใช่ |
| `routes/` | Blueprint ของหน้าแชตและหน้าจับคู่ | ใช่ |
| `core/memory/` | ระบบคัดกรองความจำเบื้องหลัง (Light/REM/Deep) | ใช่ |
| `templates/index/` | entrypoint ของหน้าแชต โดย `modules/` เก็บฟีเจอร์ JavaScript และ `styles/` เก็บ CSS ของแต่ละส่วน | ใช่ |
| `templates/pair/` | HTML, CSS, JS ของหน้าจับคู่ | ใช่ |
| `scripts/checks/` | การตรวจสอบ CSS, accessibility และ UI สองภาษาแบบอัตโนมัติ | ใช่ |
| `scripts/hooks/` | Git hooks สำหรับตรวจความปลอดภัยของ repository | ใช่ |
| `skills/` | Skill หนึ่งโฟลเดอร์ต่อหนึ่ง Skill: `SKILL.md` และ `scripts/`, `references/`, `assets/` ตามที่จำเป็น | ใช่ (ยกเว้น Skill ที่คุณเพิ่มเอง) |
| `install.sh`, `start_web.sh`, `update.sh` | ตัวติดตั้ง ตัวควบคุมโปรเซส และตัวอัปเดต | ใช่ |
| `.env` | API key และการตั้งค่าตอนรัน | ไม่ |
| `.app-settings.json` | ค่าที่บันทึกจากหน้าเว็บ | ไม่ |
| `workspace/AGENTS.md` | คำสั่งประจำ host ที่ส่งใน prompt เมื่อเปิดใช้งานใน Settings → Agent | ไม่ |
| `.app-auth.json` | hash ของ Pairing Key และ session | ไม่ |
| `certs/` | ใบรับรอง TLS, private key และไฟล์ ad-hoc | ไม่ |
| `history/` | ประวัติการสนทนา | ไม่ |
| `logs/` | log ของแอปและเซิร์ฟเวอร์ | ไม่ |
| `scheduled-jobs.json` | งานตามเวลา | ไม่ |
| `memory/`, `MEMORY.md`, `DREAMS.md` | บันทึกประจำวันและความจำระยะยาวที่โปรโมตแล้ว | ไม่ |
| `.app-memory.db` | ดัชนีความจำ SQLite: คะแนน, vector, FTS5 | ไม่ |

ห้าม commit `.env`, `.app-settings.json`, `.app-auth.json`, `certs/` (โดยเฉพาะ `key.pem`), `history/`, `logs/`, `scheduled-jobs.json`, `memory/`, `MEMORY.md`, `DREAMS.md` หรือ `.app-memory.db` และห้ามคัดลอกไฟล์เหล่านี้ข้ามเครื่อง
