# ☁️ 사진·영상 첨부 — Cloudflare R2 업로드 Worker (5줄 설정)

1. **R2 버킷 만들기** — Cloudflare 대시보드 → R2 Object Storage → Create bucket → 이름 `yeoreum-workspace-media` (무료 10GB · 전송 egress 0원).
2. **설정 파일** — 이 폴더의 `wrangler.toml.example` 을 `wrangler.toml` 로 복사(값은 이미 프로젝트에 맞춰져 있어요).
3. **배포** — `cd cloudflare && npx wrangler login && npx wrangler deploy` → 출력된 주소 `https://yeoreum-ws-r2-upload.<계정>.workers.dev` 복사.
4. **사이트 설정** — 저장소 `js/config.js` 의 `R2_UPLOAD_URL` 에 그 주소를 넣고 커밋 → 사진·영상 첨부가 바로 켜집니다.
5. **(선택) 공개 버킷** — 버킷 Settings → Public Development URL(r2.dev) 켜고 주소를 `wrangler.toml` 의 `R2_PUBLIC_BASE` 에 넣으면 더 빠른 CDN 주소로 열립니다. 비워 두면 Worker 가 `/files/...` 로 내려줍니다.

- 허용 형식: 이미지 jpeg·png·webp·gif(10MB 이하) · 영상 mp4·webm·quicktime(50MB 이하), 메시지당 10개까지.
- 인증: 사이트와 같은 여름이네 작업실 토큰(`X-WS-Token`, 또는 `Authorization: Bearer <토큰>`)을 Supabase `ws_auth_check` 로 확인한 뒤 저장합니다. 토큰이 없거나 틀리면 401.
- 저장 경로: `{workspace_id}/{channel_id}/{YYYY-MM}/{uuid}.{ext}` · 응답: `{ url, type, name, size, contentType, key }`.
- CORS 허용 출처: `https://duck-mui1.github.io`, `http://localhost`, `http://127.0.0.1` (`ALLOWED_ORIGINS` 로 변경 가능).
