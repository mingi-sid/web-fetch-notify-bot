# 유튜브 라이브 아카이브 요약 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 설정된 유튜브 채널의 라이브 아카이브를 감지해 한국어 자막을 받아, 채널 모드(support/monitor)별 요약을 타임스탬프 링크와 함께 텔레그램으로 보낸다.

**Architecture:** 새 진입점 `youtube_main.py`가 cron으로 매시 실행된다. `src/youtube.py`(yt-dlp: `/streams` 조회·자막·파싱), `src/youtube_store.py`(별도 SQLite 상태), `src/youtube_summary.py`(프롬프트·JSON→HTML 렌더링)로 나누고, LLM·텔레그램은 기존 `src/llm.py`, `src/notifier.py`를 수정 없이 재사용한다.

**Tech Stack:** Python 3.12, yt-dlp (Python API `yt_dlp.YoutubeDL`), sqlite3, loguru, pytest, 기존 LLMClient / python-telegram-bot.

**Spec:** `docs/superpowers/specs/2026-11-29-youtube-live-summary-design.md`

## Global Constraints

- 기존 파일 중 수정은 `requirements.txt`, `config/config.yaml.example`, `README.md`만. `src/llm.py`, `src/notifier.py`, `main.py`는 import만 한다.
- DB 파일은 `data/youtube.db` (기존 `sent_news.db`, `digest.db`와 분리).
- 처리 대상: `/streams` 탭에서 `live_status == "was_live"`인 항목만.
- 상태: `pending` / `sent` / `skipped` / `no_subtitles` / `failed`.
- 기본값: `scan_limit: 10`, `subtitle_wait_hours: 24`, 실패 상한 5회, 자막 묶음 30초, 링크 오프셋 −5초(0 미만이면 0), 자막 커버리지 경고 기준 80%.
- 타임스탬프 링크: `https://youtu.be/<id>?t=<초>`, 표시 `HH:MM:SS`.
- `youtube.model` 미지정 시 `llm.<provider>.digest_model`.
- 텔레그램 메시지는 HTML parse mode, 4096자 이하로 분할.
- 기존 테스트(`.venv/bin/pytest`)가 계속 통과.

## Review Focus

1. 채널의 첫 실행에서 기존 아카이브 10개가 한꺼번에 요약·전송되는 것 → 전부 `skipped`여야 함 (Task 4 `test_first_run_skips_existing`).
2. 진행 중(`is_live`)·예정(`is_upcoming`) 항목이 `pending`으로 들어가는 것 → 무시해야 함 (Task 2 `test_filter_streams_only_was_live`).
3. LLM이 영상 길이를 넘는 초나 음수, 문자열 초를 낼 때 → 0~duration으로 클램프, 숫자 아니면 링크 없이 표시 (Task 3 `test_render_clamps_bad_timestamps`).
4. 자막·요약 텍스트의 `<`, `&` 등이 텔레그램 HTML을 깨는 것 → escape (Task 3 `test_render_escapes_html`).
5. 전송 실패가 반복될 때 같은 방송이 무한 재시도되거나 중복 전송되는 것 → 5회 후 `failed` + 알림 1회 (Task 4 `test_failure_cap_marks_failed_once`).

---

### Task 1: 상태 저장소 `src/youtube_store.py`

**Files:**
- Create: `src/youtube_store.py`
- Test: `tests/test_youtube_store.py`

**Interfaces:**
- Produces:
  - `DB_PATH: str` (모듈 변수, 테스트에서 monkeypatch로 `tmp_path` 지정)
  - `setup_database() -> None`
  - `has_channel(channel_id: str) -> bool` — 해당 채널 행이 하나라도 있으면 True
  - `add_video(video_id: str, channel_id: str, title: str, duration: int | None, status: str) -> bool` — 신규면 True, 이미 있으면 False(무변경)
  - `get_pending() -> list[dict]` — `pending` 행들, `first_seen_at` 오름차순
  - `record_attempt(video_id: str) -> int` — attempts +1, last_attempt_at 갱신, 새 attempts 반환
  - `set_status(video_id: str, status: str) -> None` — `sent`이면 sent_at도 기록
- 시각은 UTC ISO 문자열, 행은 dict(`video_id, channel_id, title, duration, status, first_seen_at, last_attempt_at, attempts, sent_at`).

- [ ] **Step 1: Write the failing tests**

```python
def test_add_video_is_idempotent(store):
    assert store.add_video("v1", "ch", "t", 100, "pending") is True
    assert store.add_video("v1", "ch", "t2", 100, "skipped") is False
    assert [r["status"] for r in store.get_pending()] == ["pending"]

def test_has_channel(store):
    assert store.has_channel("ch") is False
    store.add_video("v1", "ch", "t", None, "skipped")
    assert store.has_channel("ch") is True

def test_attempts_and_status(store):
    store.add_video("v1", "ch", "t", 100, "pending")
    assert store.record_attempt("v1") == 1
    assert store.record_attempt("v1") == 2
    store.set_status("v1", "sent")
    assert store.get_pending() == []
```

`store` fixture: `monkeypatch.setattr(youtube_store, "DB_PATH", str(tmp_path / "y.db"))`, `setup_database()` 호출 후 모듈 반환.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_youtube_store.py -v` → FAIL (ModuleNotFoundError)
- [ ] **Step 3: Implement** — `digest_store.py`와 같은 패턴(`_connect`, `row_factory`), 테이블 `videos`, `INSERT OR IGNORE`로 신규 여부 판별 (`cursor.rowcount`).
- [ ] **Step 4: Run** same → PASS
- [ ] **Step 5: Commit** `feat: add youtube video state store`

---

### Task 2: yt-dlp 연동·자막 파싱 `src/youtube.py`

**Files:**
- Create: `src/youtube.py`, `tests/fixtures/sample.ko.json3` (실제 json3 구조를 축약: `events` 6~8개, `tStartMs` 0~95000, `segs` 없는 이벤트와 `"\n"`만 있는 seg 포함)
- Modify: `requirements.txt` (`yt-dlp` 추가)
- Test: `tests/test_youtube.py`

**Interfaces:**
- Produces:
  - `list_streams(channel_url: str, limit: int) -> list[dict]` — `{"id","title","live_status","duration"}`; `<channel_url>/streams`를 `YoutubeDL({"extract_flat": "in_playlist", "playlistend": limit, "quiet": True})`로 조회. 실패 시 로그 후 `[]`.
  - `filter_streams(entries: list[dict], include: list[str], exclude: list[str]) -> list[dict]` — `was_live`만; include 정규식 중 하나라도 제목에 맞아야(비면 통과), exclude 중 하나라도 맞으면 제외.
  - `fetch_video_info(video_id: str) -> dict | None` — `{"upload_date": "YYYYMMDD" | None, "duration": int | None}`, 메타데이터 1회 조회 (`skip_download`).
  - `fetch_subtitles(video_id: str, workdir: str) -> list[tuple[int, str]] | None` — `ko` 자동/수동 json3 다운로드(`writesubtitles`, `writeautomaticsub`, `subtitleslangs: ["ko", "ko-orig"]`, `subtitlesformat: "json3"`, `skip_download`), 파일 없으면 None. 반환은 `parse_json3` 결과.
  - `parse_json3(data: dict) -> list[tuple[int, str]]` — `(시작 ms, 텍스트)`; `segs` 없는 이벤트·공백 텍스트 제외, seg 내 `\n`은 공백으로.
  - `group_lines(lines: list[tuple[int, str]], window_sec: int = 30) -> list[tuple[int, str]]` — `(구간 시작 초, 합친 텍스트)`; 각 구간은 첫 줄의 시각부터 `window_sec` 미만 범위의 줄을 합침.
  - `format_ts(seconds: int) -> str` — `HH:MM:SS`.

- [ ] **Step 1: Write the failing tests**

```python
def test_filter_streams_only_was_live():
    e = [{"id": "a", "title": "x", "live_status": "was_live"},
         {"id": "b", "title": "x", "live_status": "is_live"},
         {"id": "c", "title": "x", "live_status": "is_upcoming"},
         {"id": "d", "title": "x", "live_status": None}]
    assert [x["id"] for x in filter_streams(e, [], [])] == ["a"]

def test_filter_streams_title_patterns():
    e = [{"id": "a", "title": "[NEWS BY DAYLIGHT] 11월", "live_status": "was_live"},
         {"id": "b", "title": "[요즘은 팟캐스트시대] 642", "live_status": "was_live"}]
    assert [x["id"] for x in filter_streams(e, [r"NEWS BY DAYLIGHT"], [])] == ["a"]
    assert [x["id"] for x in filter_streams(e, [], [r"팟캐스트시대"])] == ["a"]

def test_parse_json3_skips_empty_events():  # fixture 기준 기대값을 fixture 작성 시 함께 고정
    lines = parse_json3(json.loads((FIX / "sample.ko.json3").read_text()))
    assert all(text.strip() for _, text in lines)
    assert lines[0][0] == <첫 유효 이벤트 tStartMs>

def test_group_lines_30s_windows():
    lines = [(0, "a"), (10_000, "b"), (31_000, "c"), (59_000, "d"), (61_000, "e")]
    assert group_lines(lines) == [(0, "a b"), (31, "c d"), (61, "e")]

def test_format_ts():
    assert format_ts(0) == "00:00:00"
    assert format_ts(3725) == "01:02:05"
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_youtube.py -v` → FAIL
- [ ] **Step 3: Implement** — `list_streams`/`fetch_*`는 네트워크라 단위 테스트 없이 Step 5에서 수동 확인.
- [ ] **Step 4: Run** same → PASS
- [ ] **Step 5: 수동 확인**

```bash
.venv/bin/pip install -r requirements.txt
.venv/bin/python -c "from src.youtube import *; s=filter_streams(list_streams('https://www.youtube.com/@xsfm2729',5),[],[]); print(s[:2]); print(len(fetch_subtitles(s[0]['id'],'/tmp/yt')))"
```
Expected: `was_live` 항목들과 수천 개의 자막 줄 수.

- [ ] **Step 6: Commit** `feat: add yt-dlp stream listing and json3 subtitle parsing`

---

### Task 3: 요약 생성·렌더링 `src/youtube_summary.py`

**Files:**
- Create: `src/youtube_summary.py`
- Test: `tests/test_youtube_summary.py`

**Interfaces:**
- Consumes: `group_lines`, `format_ts` (Task 2); `LLMClient.complete_json(model, system, prompt, max_tokens, stage)` (기존).
- Produces:
  - `build_prompt(mode: str, video: dict, grouped: list[tuple[int, str]], interests: dict) -> tuple[str, str]` — `(system, prompt)`. 본문은 `[HH:MM:SS] 텍스트` 줄.
  - `summarize(llm, model: str, mode: str, video: dict, grouped, interests: dict) -> dict` — `complete_json(..., max_tokens=16000, stage="youtube")`.
  - `render(mode: str, video: dict, summary: dict, channel_name: str) -> list[str]` — 텔레그램 HTML 메시지 목록(각 ≤4096자, 항목 경계에서 분할).
  - `ts_link(video_id: str, sec, duration: int | None) -> str` — 숫자면 `max(0, min(sec, duration))-5`를 0 이상으로 한 초로 `<a href="https://youtu.be/<id>?t=<초>">HH:MM:SS</a>`, 숫자 아니면 `""`. 표시 텍스트는 오프셋 전 시각.
  - `video` dict: `{"id","title","duration","upload_date"}`.
- JSON 스키마 (프롬프트에 명시, 초는 정수):
  - support: `{"topics": [{"t": int, "title": str, "summary": str, "opinion": str | null}]}`
  - monitor: `{"topics": [{"t": int, "title": str}], "mentions": [{"t": int, "kind": "direct" | "topic", "target": str, "summary": str, "quote": str}]}`
- 프롬프트 요구 (스펙 그대로): 관심 의제 목록은 *예시*이며 목록 밖 관련 의제도 넓게 포착; 직접 언급(정당·정치인 이름)과 의제 언급 구분; quote는 자막 원문에 가깝게; 자동 자막 오인식 가능성을 감안해 단정하지 말 것; support 모드에서도 관심 의제가 나오면 `opinion`과 별개로 monitor식 `mentions`를 선택적으로 포함 가능.
- 렌더링 양식:
  - 머리: `📺 <b>채널명</b> · 제목` / `YYYY-MM-DD · H:MM:SS · <a href=영상>영상</a>`
  - support: `🗂 다룬 뉴스` 항목 `• <ts> <b>title</b> — summary`, opinion 있으면 다음 줄 `  💬 opinion`; mentions 있으면 아래 monitor 블록.
  - monitor: `🗂 다룬 주제` `• <ts> title`; `🎯 직접 언급` / `📌 의제 언급` 항목 `• <ts> <b>target</b>: summary` + 다음 줄 `  “quote”`; 둘 다 없으면 `관련 언급 없음`; 마지막 줄 `<i>자동 자막 기반이라 인명·당명이 틀릴 수 있습니다.</i>`

- [ ] **Step 1: Write the failing tests**

```python
V = {"id": "vid", "title": "방송", "duration": 1000, "upload_date": "20261126"}

def test_ts_link_offset_and_clamp():
    assert ts_link("vid", 100, 1000) == '<a href="https://youtu.be/vid?t=95">00:01:40</a>'
    assert 't=0"' in ts_link("vid", 3, 1000)

def test_render_clamps_bad_timestamps():
    s = {"topics": [{"t": 99999, "title": "a"}, {"t": -4, "title": "b"}, {"t": "x", "title": "c"}], "mentions": []}
    out = "".join(render("monitor", V, s, "XSFM"))
    assert "t=995" in out and "t=0" in out and "c" in out

def test_render_monitor_no_mentions():
    out = "".join(render("monitor", V, {"topics": [], "mentions": []}, "XSFM"))
    assert "관련 언급 없음" in out and "자동 자막" in out

def test_render_monitor_splits_direct_and_topic():
    s = {"topics": [], "mentions": [
        {"t": 10, "kind": "direct", "target": "정의당", "summary": "s", "quote": "q"},
        {"t": 20, "kind": "topic", "target": "산재", "summary": "s", "quote": "q"}]}
    out = "".join(render("monitor", V, s, "XSFM"))
    assert out.index("🎯") < out.index("정의당") < out.index("📌") < out.index("산재")

def test_render_escapes_html():
    s = {"topics": [{"t": 1, "title": "<b>&", "summary": "x", "opinion": None}]}
    assert "&lt;b&gt;&amp;" in "".join(render("support", V, s, "민하"))

def test_render_splits_long_output():
    s = {"topics": [{"t": i, "title": "가" * 300, "summary": "나" * 300, "opinion": None} for i in range(30)]}
    msgs = render("support", V, s, "민하")
    assert len(msgs) > 1 and all(len(m) <= 4096 for m in msgs)

def test_build_prompt_contains_lines_and_interests():
    system, prompt = build_prompt("monitor", V, [(65, "안녕")], {"parties": ["정의당"], "topics": ["산재"]})
    assert "[00:01:05] 안녕" in prompt and "정의당" in system + prompt and "산재" in system + prompt
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_youtube_summary.py -v` → FAIL
- [ ] **Step 3: Implement** (HTML escape는 `html.escape(..., quote=False)`).
- [ ] **Step 4: Run** same → PASS
- [ ] **Step 5: Commit** `feat: add youtube live summary prompt and renderer`

---

### Task 4: 파이프라인 `youtube_main.py` + 설정·문서

**Files:**
- Create: `youtube_main.py`, `run_youtube.sh` (`run_digest.sh`와 같은 형식, 매시 `0 * * * *` cron 안내), `tests/test_youtube_main.py`
- Modify: `config/config.yaml.example` (스펙의 `youtube:` 블록 추가), `README.md` (기능·실행법 절 추가)

**Interfaces:**
- Consumes: Task 1~3 전부; `main.setup_logging`, `main.load_config`; `notifier.send_messages(bot_token, chat_id, messages) -> bool` (async).
- Produces:
  - `async def run_once(config: dict, llm, dry_run: bool = False, now: datetime | None = None) -> None`
  - `def run() -> None` — argparse `--dry-run`, `setup_logging`, `load_config`, `youtube_store.setup_database`, `LLMClient(config["llm"])`, `asyncio.run(run_once(...))`; 예외는 `logger.critical`. `youtube` 키가 없으면 경고 후 종료.
- `run_once` 동작 (스펙 "처리 흐름" 그대로):
  1. 채널마다 `list_streams(url, scan_limit)` → `filter_streams(..., title_include, title_exclude)`. `has_channel` 이 False였고 목록이 비지 않았으면 전부 `skipped`로 add, 아니면 신규를 `pending`으로 add. (`list_streams`가 `[]`면 첫 실행 처리도 하지 않음 — 일시 장애로 백필 방지가 풀리지 않게.)
  2. `get_pending()` 각 행: 설정에서 사라진 채널이면 건너뜀. `fetch_subtitles`(임시 디렉터리 `tempfile.TemporaryDirectory`).
     - None: `first_seen_at`으로부터 `subtitle_wait_hours` 경과 시 `no_subtitles` + 알림 `⚠️ <채널> · <제목>\n자막이 없어 요약하지 못했습니다. <링크>`; 아니면 다음 실행.
     - 있음: `fetch_video_info` → 마지막 자막 시각 < duration×0.8 이면 경고 로그 → `group_lines` → `summarize` → `render` → `send_messages`. 성공 `sent`. 예외 또는 False면 `record_attempt`; 5 이상이면 `failed` + 알림 `⚠️ <채널> · <제목>\n요약에 실패했습니다. <링크>`.
  - `dry_run`: 메시지를 print하고 상태를 바꾸지 않음 (첫 실행 `skipped` 기록도 하지 않음).
  - telegram 설정: `{**config["telegram"], **(youtube.telegram or {})}`, 채널별 `chat_id` 우선.
  - model: `youtube.model` 또는 `config["llm"][provider]["digest_model"]`.

- [ ] **Step 1: Write the failing tests** — `monkeypatch`로 `src.youtube.list_streams/fetch_subtitles/fetch_video_info`, `src.youtube_summary.summarize`, `notifier.send_messages`를 대체, store는 tmp DB.

```python
def test_first_run_skips_existing(env):
    env.streams = [{"id": "a", "title": "t", "live_status": "was_live", "duration": 100}]
    asyncio.run(run_once(CONFIG, llm=None))
    assert env.sent == [] and env.store.get_pending() == []

def test_new_stream_after_first_run_is_sent(env):
    # 1회차 a skipped, 2회차 b 추가 → b만 전송, status sent
    ...
    assert len(env.sent) == 1 and "b" in env.sent[0][0]

def test_waits_then_gives_up_without_subtitles(env):
    # 자막 None: now=first_seen+1h → 전송 없음, pending 유지; now=+25h → no_subtitles, 알림 1회
    ...

def test_failure_cap_marks_failed_once(env):
    # send_messages False 반환: 5회 run_once 후 status failed, 실패 알림 정확히 1회, 6회차엔 아무것도 안 보냄
    ...

def test_dry_run_changes_nothing(env, capsys):
    ...
    assert env.store.has_channel("xsfm") is False
```

(`...` 부분은 위 주석의 시나리오를 그대로 코드로: 각 테스트의 단언은 주석에 적힌 값.)

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_youtube_main.py -v` → FAIL
- [ ] **Step 3: Implement** `youtube_main.py`, `run_youtube.sh`(실행 권한), config 예시, README 절.
- [ ] **Step 4: Run** `.venv/bin/pytest -v` → 전체 PASS (기존 테스트 포함)
- [ ] **Step 5: 실제 확인** — 로컬 `config/config.yaml`에 `youtube` 블록이 있을 때 `.venv/bin/python youtube_main.py --dry-run` 실행. 첫 실행 dry-run은 아무것도 출력하지 않아야 정상이므로, 한 채널의 `scan_limit`에서 최신 1개를 수동으로 `pending` 처리하는 대신 Python에서 `run_once`에 임시 DB로 `add_video(<최신 id>, ..., "pending")` 후 dry-run 해 메시지 형식·링크를 눈으로 확인.
- [ ] **Step 6: Commit** `feat: add YouTube live archive summary pipeline`
