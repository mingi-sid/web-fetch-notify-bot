# 유튜브 링크 요약 봇 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 허용된 텔레그램 채팅방에 유튜브 링크를 보내면, 지정된 4항목 형식으로 요약해 답장하는 상주 봇을 만든다.

**Architecture:** `youtube_summary`에 새 mode `link`(프롬프트+렌더)를 추가하고, 링크 추출·요약 오케스트레이션은 `src/youtube_link.py`에, 결과 캐시는 `youtube_store`의 새 테이블에, 텔레그램 long-polling 봇은 `youtube_bot.py`에 둔다(`card_bot.py` 구조). 정기 요약 `_process`는 건드리지 않고 `youtube.*`/`youtube_summary.*`를 공유한다.

**Tech Stack:** python-telegram-bot(`Application`), yt-dlp(`src/youtube.py`), `LLMClient.complete_json`, sqlite3, pytest.

**Spec:** `docs/superpowers/specs/2026-12-21-youtube-link-summary-design.md`

## Global Constraints

- 요약 형식 4항목: 전체 요약(한 문단) / 출연자의 주장 / 핵심 발언 / 반대 주장에 대한 재반박과 비판 발언. 모든 영상에 동일 적용(채널 mode 무시).
- 각 항목은 "t"(초 정수)를 갖고 `ts_link`로 렌더. 자동 자막 오인식 고지 문구 유지.
- 허용 목록(`youtube.bot.allowed_chat_ids`) 밖 채팅은 응답하지 않음. 비어 있으면 아무에게도 응답 안 함.
- 토큰: `youtube.telegram.bot_token` → `telegram.bot_token`. `allowed_updates=[Update.MESSAGE]`.
- 텔레그램 메시지 ≤ 4096자(`_split`), 모든 LLM 출력은 `html.escape`.
- 자막 없음/차단 시 재시도 없이 즉시 사유 답장.
- 캐시 테이블은 `videos` 테이블과 분리, `data/youtube.db` 사용.
- 한국어 사용자 메시지, 로그는 기존 loguru 스타일.

## Review Focus

- 정상 URL이지만 `?si=...&t=30`, `m.youtube.com`, `music.youtube.com`이 붙은 링크 → 영상 ID 정상 추출.
- `notyoutube.com/watch?v=...`, 11자가 아닌 ID, 재생목록 전용 URL → 추출하지 않음.
- 한 메시지에 같은 영상 링크 2번 + 다른 영상 1개 → 2건만 요약.
- 텍스트 하이퍼링크(text_link entity)·캡션 안의 링크 → 추출.
- LLM이 일부 키 누락/`null`/문자열 `t`를 반환 → 렌더가 예외 없이 해당 섹션 생략.
- 항목이 매우 많아 4096자 초과 → 여러 메시지로 분할, 각 ≤ 4096.
- 요약 실패(LLM 예외) → "요약에 실패했습니다" 답장, 봇은 계속 동작, 캐시에 저장 안 함.

---

### Task 1: `link` 모드 프롬프트와 렌더

**Files:**
- Modify: `src/youtube_summary.py`
- Test: `tests/test_youtube_summary.py`

**Interfaces:**
- Consumes: 기존 `build_prompt`, `render`, `_bullet`, `_esc`, `_header`, `_split`.
- Produces: `build_prompt("link", ...)`가 아래 JSON을 요구하는 system 프롬프트를 반환하고, `render("link", video, summary, channel_name)`가 `List[str]` 반환. summary 스키마:
  `{"overview": str, "claims": [{"t": int, "speaker": str|null, "text": str}], "quotes": [{"t": int, "speaker": str|null, "quote": str}], "rebuttals": [{"t": int, "against": str, "text": str, "quote": str|null}]}`

- [ ] **Step 1: 실패하는 테스트 작성** (`tests/test_youtube_summary.py`)
  - `test_build_prompt_link_asks_four_sections`: `system, _ = build_prompt("link", V, [(0, "a")], {})` → system에 `overview`, `claims`, `quotes`, `rebuttals` 포함.
  - `test_render_link_sections_in_order`: 4항목이 모두 있는 summary → 출력에서 `index("전체 요약") < index("주장") < index("핵심 발언") < index("재반박")`, 헤더에 channel_name, 타임스탬프 링크 `t=` 포함.
  - `test_render_link_missing_keys_and_bad_values`: `{}` 와 `{"claims": [None, {"t": "x", "text": "a"}], "quotes": "bad"}` 입력에서 예외 없이 문자열 반환, 빈 섹션은 헤더도 출력 안 함.
  - `test_render_link_escapes_and_splits`: `<b>&` 이스케이프 확인; claims 40개 × 300자 → 메시지 수 > 1, 모두 ≤ 4096.
- [ ] **Step 2: 실행해 실패 확인** — `pytest tests/test_youtube_summary.py -v` → 새 테스트 FAIL.
- [ ] **Step 3: 구현** — `_LINK_SYSTEM` 템플릿 추가(`_COMMON_RULES` 재사용, 4항목 스키마와 "재반박·비판 발언은 누구의 어떤 주장에 대한 것인지 `against`에 적을 것" 지시, 인용은 자막 원문에 가깝게). `build_prompt`에서 mode가 `"link"`면 이 템플릿 사용(mention_rules 불필요). `render`에 `mode == "link"` 분기 추가: 헤더 → `📝 <b>전체 요약</b>` 문단 → `🗣 <b>출연자의 주장</b>`(`speaker`가 있으면 `<b>speaker</b>:` 접두) → `💬 <b>핵심 발언</b>`(`“quote”`) → `↩️ <b>반대 주장에 대한 재반박·비판</b>`(`against` → text, quote 있으면 다음 줄) → 자동 자막 고지. 비 dict 항목과 비 list 값은 무시.
- [ ] **Step 4: 통과 확인** — `pytest tests/test_youtube_summary.py -v` → 전부 PASS.
- [ ] **Step 5: 커밋** — `git add src/youtube_summary.py tests/test_youtube_summary.py && git commit -m "feat: 유튜브 링크 요약용 link 모드 추가"`

### Task 2: 링크 추출과 영상 정보에 제목 추가

**Files:**
- Create: `src/youtube_link.py`
- Modify: `src/youtube.py` (`fetch_video_info` 반환에 `"title"`, `"channel"`(=`uploader` 또는 `channel`) 추가)
- Test: `tests/test_youtube_link.py`

**Interfaces:**
- Produces: `extract_video_ids(text: str, extra_urls: Iterable[str] = ()) -> List[str]` — 등장 순서, 중복 제거. 허용 호스트: `youtube.com`, `www.`/`m.`/`music.` 서브도메인, `youtu.be`. 경로: `watch?v=`, `/live/`, `/shorts/`, `/embed/`, `youtu.be/<id>`. ID는 `[A-Za-z0-9_-]{11}`.

- [ ] **Step 1: 실패하는 테스트 작성** — Review Focus의 URL 케이스를 그대로 어서트: `https://youtu.be/dQw4w9WgXcQ?si=x&t=30`, `https://m.youtube.com/watch?v=dQw4w9WgXcQ&list=L`, `/live/`, `/shorts/` → `["dQw4w9WgXcQ"]`; `https://notyoutube.com/watch?v=dQw4w9WgXcQ` → `[]`; `watch?v=short` → `[]`; `https://www.youtube.com/playlist?list=PL1` → `[]`; 중복 링크 + 다른 영상 → 2개, 순서 유지; `extra_urls=["https://youtu.be/AAAAAAAAAAA"]` → 포함.
- [ ] **Step 2: 실행해 실패 확인** — `pytest tests/test_youtube_link.py -v`
- [ ] **Step 3: 구현** — 텍스트에서 URL 정규식으로 후보를 뽑고 `urllib.parse`로 호스트·경로·쿼리를 검사(호스트는 정확 일치/서브도메인 접미 검사). `fetch_video_info` 확장은 기존 정기 파이프라인 호출부(`info.get("duration")`, `upload_date`)와 호환되는 추가 키만 넣음.
- [ ] **Step 4: 통과 확인** — `pytest tests/test_youtube_link.py tests/test_youtube.py -v` → PASS.
- [ ] **Step 5: 커밋** — `git commit -m "feat: 유튜브 링크 추출 및 영상 제목 조회"`

### Task 3: 요약 캐시 저장소

**Files:**
- Modify: `src/youtube_store.py`
- Test: `tests/test_youtube_store.py`

**Interfaces:**
- Produces: `setup_database()`가 `link_summaries(video_id TEXT PRIMARY KEY, messages TEXT NOT NULL, created_at TEXT NOT NULL)`도 생성; `get_link_summary(video_id: str) -> Optional[List[str]]`; `save_link_summary(video_id: str, messages: List[str]) -> None`(JSON 직렬화, 덮어쓰기).

- [ ] **Step 1: 실패하는 테스트** — 기존 `tests/test_youtube_store.py`의 DB 격리 방식(`DB_PATH` monkeypatch)을 따라: 저장 전 `None`; 저장 후 같은 리스트 반환(한글 포함); 재저장 시 덮어씀; `videos` 테이블 행 수 불변.
- [ ] **Step 2: 실패 확인** — `pytest tests/test_youtube_store.py -v`
- [ ] **Step 3: 구현** — 위 시그니처대로.
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS.
- [ ] **Step 5: 커밋** — `git commit -m "feat: 링크 요약 결과 캐시 테이블"`

### Task 4: 링크 요약 오케스트레이션

**Files:**
- Modify: `src/youtube_link.py`
- Test: `tests/test_youtube_link.py`

**Interfaces:**
- Consumes: `extract_video_ids`(Task 2), `youtube_store.get/save_link_summary`(Task 3), `youtube.fetch_subtitles/fetch_video_info/group_lines`, `youtube_summary.summarize/render`(Task 1).
- Produces: `class LinkSummaryError(Exception)`(속성 `user_message: str`); `summarize_link(video_id: str, llm, model: str) -> List[str]` — 캐시 적중 시 즉시 반환. 자막 없음 → `LinkSummaryError("이 영상은 한국어 자막이 없어 요약할 수 없습니다.")`; `SubtitleFetchError` → blocked면 차단 안내(쿠키 설정 언급), 아니면 일반 조회 실패 메시지; 그 외 예외 → `"요약에 실패했습니다."`(캐시 저장 안 함). 성공 시 캐시 저장. 채널명은 `info["channel"]` 또는 `"YouTube"`.

- [ ] **Step 1: 실패하는 테스트** — `youtube.fetch_subtitles`/`fetch_video_info`/`youtube_store`를 monkeypatch, 가짜 `llm.complete_json`이 4항목 JSON 반환: (a) 정상 → 메시지 리스트 반환 + 캐시 저장, `mode`가 `"link"`로 호출됨; (b) 두 번째 호출은 자막 조회 없이 캐시 반환; (c) 자막 `None` → `LinkSummaryError`, 캐시 없음; (d) `SubtitleFetchError(blocked=True)` → 메시지에 "쿠키"; (e) LLM 예외 → `LinkSummaryError`, 캐시 없음.
- [ ] **Step 2: 실패 확인** — `pytest tests/test_youtube_link.py -v`
- [ ] **Step 3: 구현** — 동기 함수(봇에서 `asyncio.to_thread`로 호출). `youtube_main._process`의 `group_lines(lines, WINDOW_SEC)` 방식을 따르되 `WINDOW_SEC=30`은 `youtube_main` import 없이 상수 재정의하지 말고 `youtube_main`에서 가져오지 않도록 `src/youtube.py`의 기존 기본값(30)을 사용.
- [ ] **Step 4: 통과 확인** — 같은 명령 PASS.
- [ ] **Step 5: 커밋** — `git commit -m "feat: 유튜브 링크 요약 오케스트레이션"`

### Task 5: 텔레그램 봇

**Files:**
- Create: `youtube_bot.py`, `run_youtube_bot.sh`
- Modify: `config/config.yaml.example`, `README.md`(섹션 한 단락)
- Test: `tests/test_youtube_bot.py`

**Interfaces:**
- Consumes: `is_allowed`(`card_bot`에서 import), `extract_video_ids`, `summarize_link`, `LinkSummaryError`, `LLMClient`, `load_config`/`setup_logging`(`main`).
- Produces: `build_app(config: dict, llm) -> Application`; 핸들러는 `card_bot`과 동일 필터(`UpdateType.MESSAGE & (TEXT|CAPTION) & ~COMMAND`); `main()`.
- 설정: `youtube.bot.allowed_chat_ids: []`, 모델은 `youtube.model` → `llm.<provider>.digest_model`.

- [ ] **Step 1: 실패하는 테스트** — `test_card_bot.py` 방식으로 `build_app`에서 핸들러를 꺼내고 가짜 `Update`/`message`(AsyncMock `reply_text`)와 monkeypatch된 `summarize_link`로: (a) 허용 채팅 + 링크 1개 → "요약 중" 답장 후 결과 메시지들이 `parse_mode="HTML"`로 답장됨; (b) 비허용 채팅 → 답장 없음; (c) 링크 없는 메시지 → 답장 없음; (d) `LinkSummaryError` → `user_message` 답장; (e) 같은 영상 2회 링크 → `summarize_link` 1회 호출; (f) `allowed_updates`에 편집 메시지 제외(기존 card_bot 테스트와 동일 검증).
- [ ] **Step 2: 실패 확인** — `pytest tests/test_youtube_bot.py -v`
- [ ] **Step 3: 구현** — 영상마다 순차 처리, `asyncio.to_thread(summarize_link, ...)`, `disable_web_page_preview=True`. 예상 못한 예외는 `logger.exception` 후 "요약에 실패했습니다." 답장하고 계속. `run_youtube_bot.sh`는 `run_card_bot.sh`를 복사해 `youtube_bot.py` 실행과 systemd 예시로 바꿈. 설정 예시에 `youtube.bot` 항목과 "다른 polling 프로세스와 토큰 분리" 주의 추가.
- [ ] **Step 4: 전체 통과 확인** — `pytest -q` → 전부 PASS(기존 테스트 포함).
- [ ] **Step 5: 수동 확인** — `python youtube_bot.py` 실행 후 허용 채팅에서 실제 링크 1개로 4항목 답장 확인(설정·토큰이 있을 때만; 없으면 보고에 "미확인"으로 명시).
- [ ] **Step 6: 커밋** — `git commit -m "feat: 유튜브 링크 요약 텔레그램 봇"`
