# ☁️ 사진·영상·문서 첨부 + 웹 푸시 — Cloudflare Worker (5줄 설정)

1. **R2 버킷 만들기** — Cloudflare 대시보드 → R2 Object Storage → Create bucket → 이름 `yeoreum-ws-media` (무료 10GB · 전송 egress 0원).
2. **설정 파일** — 이 폴더의 `wrangler.toml.example` 을 `wrangler.toml` 로 복사(값은 이미 프로젝트에 맞춰져 있어요).
3. **배포** — `cd cloudflare && npx wrangler login && npx wrangler deploy` → 출력된 주소 `https://yeoreum-ws-r2-upload.<계정>.workers.dev` 복사.
4. **사이트 설정** — 저장소 `js/config.js` 의 `R2_UPLOAD_URL` 에 그 주소를 넣고 커밋 → 사진·영상 첨부가 바로 켜집니다.
5. **(선택) 공개 버킷** — 버킷 Settings → Public Development URL(r2.dev) 켜고 주소를 `wrangler.toml` 의 `R2_PUBLIC_BASE` 에 넣으면 더 빠른 CDN 주소로 열립니다. 비워 두면 Worker 가 `/files/...` 로 내려줍니다.

- 허용 형식: 이미지 jpeg·png·webp·gif(10MB 이하) · 영상 mp4·webm·quicktime(50MB 이하) · 문서 csv·txt·json·pdf·zip(10MB 이하), 메시지당 10개까지. 문서는 Content-Type 이 비거나 `application/octet-stream` 이어도 파일 이름 확장자가 csv·txt·json·pdf·zip 이면 허용합니다(응답 `type: 'file'`, 저장 Content-Type 은 text/csv·text/plain·application/json·application/pdf·application/zip).
- 인증: 사이트와 같은 여름이네 작업실 토큰(`X-WS-Token`, 또는 `Authorization: Bearer <토큰>`)을 Supabase `ws_auth_check` 로 확인한 뒤 저장합니다. 토큰이 없거나 틀리면 401.
- 저장 경로: `{workspace_id}/{channel_id}/{YYYY-MM}/{uuid}.{ext}` · 응답: `{ url, type, name, size, contentType, key }`.
- CORS 허용 출처: `https://duck-mui1.github.io`, `http://localhost`, `http://127.0.0.1` (`ALLOWED_ORIGINS` 로 변경 가능).

## 🔔 웹 푸시 발송 (`POST /push/notify`)
- 같은 Worker 에 라우트를 추가했습니다. `GET /health` 의 `push: true` 로 설정 여부를 확인할 수 있습니다.
- **Secrets (대시보드 → Worker → Settings → Variables and Secrets, 또는 `wrangler secret put`)**
  - `PUSH_WEBHOOK_SECRET` — Supabase Database Webhook 이 헤더 `X-Push-Secret` 으로 보내는 공유 비밀. DB `push_config` 에는 SHA-256 해시만 저장합니다.
  - `VAPID_PRIVATE_KEY` — VAPID P-256 비공개 키 JWK JSON. 공개 키만 `js/config.js` 의 `PUSH_VAPID_PUBLIC_KEY` 에 둡니다.
  - (선택) `VAPID_SUBJECT` — 기본 `mailto:jhlee6033@gmail.com`.
- **발송 트리거**: `supabase/migration-push.sql` 이 `public.messages` INSERT 트리거(`ws_push_on_message`)를 만든다. `pg_net` 으로 `POST https://yeoreum-ws-r2-upload.jhlee6033.workers.dev/push/notify` 를 호출하고, 헤더 `X-Push-Secret` 은 Supabase Vault 비밀 `yeoreum_ws_push_webhook_secret` 에서 읽는다(비밀 원문은 트리거·저장소에 남지 않음).
- 발송 흐름: 트리거(pg_net) → Worker 가 Supabase RPC `ws_push_targets(p_secret, p_message_id)` 로 문구·구독자(작성자 제외)를 받아 VAPID(ES256) + RFC 8291 `aes128gcm` 으로 암호화해 각 푸시 서비스로 POST → 404/410 만료 구독은 `ws_push_prune` 으로 정리.
- 무료 티어: Worker 요청 10만/일 · CPU 10ms/요청(현재 암호화 연산은 수 ms) — 가족 규모 트래픽에는 충분합니다.
