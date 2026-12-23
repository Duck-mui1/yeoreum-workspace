/* ================================================================
   여름이네 작업실 — 백엔드 설정 (Supabase 별도 프로젝트)
   ----------------------------------------------------------------
   아래 두 값을 채워 넣으면 시안(로컬) 모드 → Supabase 실시간 모드로
   자동 전환됩니다. (값은 git 에 올라가도 되는 공개 정보입니다)

   · SUPABASE_URL       : Supabase 프로젝트 > Project Settings > API > Project URL
                          (예: https://abcd1234.supabase.co)
   · SUPABASE_ANON_KEY  : 같은 화면의 Publishable key (sb_publishable_…)
                          (예전 JWT anon public key 도 동작합니다)
                          이 키만으로는 테이블을 읽고 쓸 수 없습니다. RLS 로
                          전부 잠겨 있고, 모든 동작은 개별 토큰(p_token)을
                          SHA-256 으로 검증하는 RPC 함수를 통해서만 이뤄집니다.

   비워 두면 지금처럼 브라우저 localStorage 시안 모드로 동작하며 화면에
   "Supabase 연결 대기 중" 배지가 작게 표시됩니다.


   사진·영상 첨부(Cloudflare R2)
   · R2_UPLOAD_URL  : cloudflare/ 폴더의 Worker 를 배포한 주소
                      (예: https://yeoreum-ws-r2-upload.<계정>.workers.dev). 비워 두면
                      첨부 버튼은 보이지만 "R2 연결 후 바로 동작해요" 안내만 떠요.
   · R2_PUBLIC_BASE : (선택) 공개 버킷 주소(r2.dev·커스텀 도메인). 비워 두면 Worker 가
                      돌려준 URL 을 그대로 씁니다.


   웹 푸시 알림 (VAPID 공개 키 — 공개 정보)
   · PUSH_VAPID_PUBLIC_KEY : VAPID P-256 공개 키(base64url, 65바이트 uncompressed).
                             구독(PushManager.subscribe)에만 쓰는 공개 값입니다.
                             같은 쌍의 비공개 키는 Cloudflare Worker Secret
                             VAPID_PRIVATE_KEY 에만 있습니다.
   ================================================================ */
window.WS_CONFIG = {
  SUPABASE_URL: 'https://pusizqctpsodwwpewhjq.supabase.co',
  SUPABASE_ANON_KEY: 'sb_publishable_0PvZVVL1_oanmusaXIdigg_GL69qNt5',
  R2_UPLOAD_URL: 'https://yeoreum-ws-r2-upload.jhlee6033.workers.dev',
  R2_PUBLIC_BASE: '',
  PUSH_VAPID_PUBLIC_KEY: 'BIOBFKY1WnbQQRjsVE4E_l385pt9H4CnPVbLirXLy516tEUDL6UTnD5wNy2OMPOyPidxrUVBxDuTnzTJeAOafoE'
};
