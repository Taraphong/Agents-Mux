# Agent mode, การทำงานต่อเนื่อง และ streaming

Agent mode ทำให้เทิร์นแชตเดียวทำงานต่อได้หลายรอบเครื่องมือมากกว่างบปกติ เป็นการตั้งค่าระดับเครื่อง (**Settings → Agent → การอนุมัติเครื่องมือ**) และไม่เปลี่ยนสิทธิ์ใด ๆ ด้วยตัวเอง: การอนุมัติยังเป็นไปตามโหมดคำสั่งและนโยบายรายเครื่องมือ

## การตั้งค่า

| คีย์ | ค่าเริ่มต้น | ความหมาย |
| --- | --- | --- |
| `agent_mode` | `false` | ให้เทิร์นทำงานต่อเนื่อง, stream ผลเครื่องมือ และทำงานต่ออัตโนมัติเมื่อครบรอบ |
| `agent_tool_timeout` | `120` | เวลาจำกัด (วินาที) ของ `run_command` หนึ่งครั้งในเทิร์นแชต (5–600) |
| `agent_tool_timeouts` | `{}` | ค่าเฉพาะเครื่องมือ (Settings ไม่แก้ค่านี้แล้ว ค่าที่บันทึกไว้ยังถูกใช้ตามเดิม) |
| `tool_approval_policies` | `{}` | นโยบายอนุมัติรายเครื่องมือ: `always`, `never` หรือ `default` (`always` ถามแม้อยู่ในโหมดอัตโนมัติ, `never` ข้ามแม้อยู่ในโหมดแมนนวล) |
| `command_mode` | `manual` | `manual` ถามก่อนใช้เครื่องมือที่ต้องอนุมัติ, `auto` รันภายในเทิร์น |

AI เปลี่ยน `agent_mode` หรือ `tool_approval_policies` ผ่าน `update_settings` ไม่ได้ เพราะเป็นคีย์สิทธิ์ที่ล็อกไว้ เปลี่ยนได้จากหน้า Settings เท่านั้น ส่วนเวลาจำกัดเป็นข้อจำกัดทรัพยากรและแก้ไขได้

## Endpoint

ทุก endpoint ต้องมีอุปกรณ์ที่จับคู่แล้ว และเป็นคำขอ same-origin

### `POST /api/chat`

```json
{
  "messages": [{"role": "user", "content": "ดูรายการไฟล์ในโฟลเดอร์"}],
  "command_mode": "auto",
  "thinking_level": "off",
  "model": "gpt-4.1-mini",
  "skills": ["notes"],
  "lang": "th",
  "agent_mode": true,
  "turn_id": "browser-turn-id",
  "stream": true
}
```

- `turn_id` ไม่บังคับ เซิร์ฟเวอร์สร้างให้และส่งกลับเสมอ ใช้หนึ่ง id ต่อหนึ่งเทิร์นเพื่อให้ปุ่มหยุดยกเลิกได้ตรงเทิร์น
- `stream: true` ตอบเป็น Server-Sent Events แทน JSON ก้อนเดียว
- `agent_mode` ไม่บังคับ ถ้าไม่ส่งจะใช้ค่าที่บันทึกไว้

ผลลัพธ์:

| สถานะ | เนื้อหา |
| --- | --- |
| 200 | คำตอบสุดท้าย: `answer`, `reasoning`, `provider`, `model`, `fallback_used`, `duration_ms`, `usage`, `turn_id` |
| 200 | การ์ดอนุมัติ: `answer` (ข้อความแทน), `tool_request`, `approval_id`, `approval_expires_at`, `server_time`, `turn_id` |
| 200 | คำถาม: `question_request` พร้อม `question` และ `options`, และ `turn_id` |
| 202 | ทำงานต่อ: `continue_needed: true`, `turn_id`, `new_messages`, `answer`, `provider`, `model`, `usage`, `reasoning`, `duration_ms` |
| 409 | `cancelled: true`, `turn_id`, `error` — เทิร์นถูกยกเลิก |
| 502 | งบเครื่องมือหมด (เมื่อปิด agent mode), tool call อ่านไม่ได้ หรือผู้ให้บริการผิดพลาด |
| 503 / 504 | ผู้ให้บริการไม่พร้อม / เครือข่ายหมดเวลา |

`202` เกิดเฉพาะใน agent mode และเฉพาะเมื่อครบชุดรอบแล้วยังมี native tool call ค้างอยู่ `new_messages` เก็บเฉพาะข้อความที่คำขอนี้เพิ่ม หน้าเว็บจึง append ต่อ transcript ที่ถืออยู่ได้ทันที และไฟล์แนบ (base64) จะไม่ถูกส่งกลับมาทั้งก้อน

### `POST /api/agent/continue`

body เหมือน `/api/chat` โดย `messages` ต้องเป็น transcript ที่ append `new_messages` จาก response ก่อนหน้าแล้ว จึงลงท้ายด้วย assistant turn ที่มี `tool_calls` ค้างอยู่ เซิร์ฟเวอร์จะรัน tool calls เหล่านั้น เรียกผู้ให้บริการอีกครั้ง และตอบรูปแบบเดียวกับ `/api/chat` รวมถึง `202` ใหม่เมื่อรอบถัดไปหมดอีก เซิร์ฟเวอร์ไม่เก็บ checkpoint: หน้าเว็บเป็นเจ้าของบทสนทนา และไฟล์ history ที่บันทึกไว้จะไม่ถูกเขียนทับจาก continuation

### `POST /api/agent/cancel`

```json
{"turn_id": "browser-turn-id"}
```

ตอบ `{"ok": true, "turn_id": "...", "cancelled": true}` การยกเลิกเป็นแบบร่วมมือในลูปของเทิร์น: เทิร์นตรวจก่อนเรียกผู้ให้บริการและก่อนเรียกเครื่องมือทุกครั้ง และ `run_command` ที่กำลังรันจะถูก kill ทั้ง process group ภายในประมาณ 100 ms คำขอผู้ให้บริการที่ส่งไปแล้วจะถูกตัดด้วย: เทิร์นที่ถูกยกเลิกจะปิด connection ทันที ผู้ให้บริการจึงเห็นว่าลูกค้าหายไปแทนที่จะตอบลงในที่ที่ไม่มีใครอ่าน แล้วเทิร์นจึงหยุดด้วย `409` โดยไม่ใช้คำตอบนั้น

## Streaming

`stream: true` ตอบเป็น `text/event-stream` มีสองชนิด event:

| Event | ข้อมูล |
| --- | --- |
| `tool_result` | `turn_id`, `round`, `index`, `call_id`, `tool`, `ok`, `duration_ms`, `result` |
| `final` | `{"status": <http status>, "payload": <body เดียวกับแบบไม่ stream>}` |

response ตั้ง `Cache-Control: no-store` และ `X-Accel-Buffering: no` เพื่อไม่ให้ reverse proxy หน่วง event ไว้จนจบ

ถ้า client ปิด stream ก่อนถึง event `final` เทิร์นจะถูกยกเลิกที่ checkpoint ถัดไป (และคำสั่งที่รันอยู่ถูก kill) แท็บที่ปิดแล้วจึงไม่ทิ้ง agent ไว้ทำงานต่อ

## เวลาจำกัด การอนุมัติ และ trace

- เฉพาะ `run_command` ที่มี deadline หยุดงานได้จริง โดย kill ทั้ง process group เครื่องมืออื่นเป็นการอ่าน/เขียนไฟล์สั้น ๆ และรันบน thread ของคำขอโดยตรง ไม่มี worker ที่ถูกทิ้งไว้
- ผลเครื่องมือมีรูปแบบมาตรฐาน `{"tool": name, "ok": true|false, ...}`; เมื่อล้มเหลวจะส่ง `{"tool": name, "ok": false, "error": ...}` ให้โมเดล
- ทุกครั้งที่เครื่องมือจบ จะ log `tool.call` พร้อม `turn_id`, `parent`, `round`, `index`, `call_id`, `tool`, `duration_ms`, `ok` จึง grep ตาม chain ได้ทั้งเส้น
- `use_skill` โหลด `SKILL.md` ของ Skill หนึ่งตัวตามต้องการ โมเดลจึงทำตาม Skill แล้วโหลดตัวถัดไปเพื่อทำงานหลายขั้นตอนได้

ดูเพิ่ม: [เครื่องมือบนเครื่องและการอนุมัติ](../README.th.md#เครื่องมือบนเครื่องและการอนุมัติ) และฉบับภาษาอังกฤษ [AGENT.md](AGENT.md)
