# 유튜브 라이브 아카이브 요약 — 설계

## 의도

사용자는 시사 유튜브 채널의 라이브 방송을 추적하려 한다. 채널은 두 종류다.

- **지지 채널** (예: `@minhahq`): 넓은 범위의 뉴스를 다루며 진행자 견해를 짧게 끼워 넣는다. 전부 보기 어려우므로 *무슨 뉴스를 다뤘는지* 훑고, *진행자의 견해·논평*을 뽑아 받고 싶다.
- **감시 채널** (예: `@xsfm2729`): 보기는 힘들지만 내용은 알아야 한다. *다룬 주제 목록*과, 특히 *진보정당·노동·인권 의제 언급이 있었는지, 어떻게 말했는지*가 핵심이다.

라이브 아카이브가 올라올 때마다 한국어 자막을 받아 LLM으로 요약하고 텔레그램으로 보낸다.

## 목표

- 설정된 채널의 **라이브 아카이브만** 처리한다. 전체 방송에서 잘라낸 클립·일반 업로드는 처리하지 않는다.
- 채널별 모드(`support` / `monitor`)에 따라 다른 요약 양식을 쓴다.
- 감시 모드의 관심 의제는 **넓게** 잡는다: 정당·정치인 직접 언급과, 이름이 나오지 않더라도 의제 자체(예: 노란봉투법, 산재, 파업, 차별금지법)를 다룬 경우를 모두 포착하되 **직접 언급 / 의제 언급을 구분 표시**한다.
- 감시 모드에서 포착된 언급은 발언을 가능한 한 원문에 가깝게 옮기고 **타임스탬프 링크**(`https://youtu.be/<id>?t=<초>`)를 붙인다. 자동 자막의 고유명사 오인식을 사용자가 바로 확인할 수 있게 하기 위함이다.
- 관련 언급이 없으면 "관련 언급 없음"을 명시한다.
- 방송 하나당 메시지 하나(필요 시 분할)를 즉시 보낸다.

## 비목표

- 영상·음성 자체 분석(STT, 멀티모달). 자막만 쓴다.
- 일반 업로드·클립·쇼츠 요약.
- 과거 방송 백필. 첫 실행 시 이미 있는 아카이브는 "본 것"으로만 기록한다.
- 기존 뉴스 다이제스트와의 통합 메시지.

## 반목표 (돌아가도 실패인 경우)

- 기존 기능(`main.py` 뉴스 알림, `digest_main.py` 다이제스트, `card_bot.py`)의 동작·설정·DB가 깨지거나 바뀌는 것.
- 클립까지 처리해 같은 내용이 여러 번 오거나 토큰을 낭비하는 것.
- 자막 오인식을 사실처럼 전달하는 것(근거 타임스탬프 없이 "○○당을 비판했다"고 단정).
- 자막이 아직 없다는 이유로 방송을 영영 놓치거나, 같은 방송을 반복 전송하는 것.

## 조사 결과 (2026-11-29)

- 두 예시 채널 모두 클립은 `/videos` 탭에 `live_status=NA`, 라이브 아카이브는 `/streams` 탭에 `live_status=was_live`로 나온다.
  `yt-dlp --flat-playlist --playlist-end N --print "%(id)s|%(live_status)s|%(duration)s|%(title)s" https://www.youtube.com/@<handle>/streams` 한 번으로 판별 가능 (영상별 추가 조회 불필요).
- `/streams` 탭에는 진행 중(`is_live`)·예정(`is_upcoming`) 항목도 나올 수 있다 → `was_live`만 처리.
- 한 채널에 여러 프로그램이 섞인다 (xsfm: `[NEWS BY DAYLIGHT]`, `[요즘은 팟캐스트시대]`).
- 자막: `yt-dlp --skip-download --write-auto-subs --write-subs --sub-langs "ko.*,ko" --sub-format json3` 로 `ko` / `ko-orig` json3 획득 확인. 이벤트마다 `tStartMs`, `segs[].utf8`이 있어 타임스탬프 구성 가능. 1.5~2.3시간 방송의 텍스트는 약 4만~7만 자.
- yt-dlp가 "JS 런타임(deno) 없음" 경고를 낸다. 현재는 자막 획득에 지장 없으나, 향후 막힐 수 있다.

## 접근 방식

| 방식 | 내용 | 트레이드오프 |
|---|---|---|
| **A. `/streams` 탭 + yt-dlp (채택)** | yt-dlp로 `/streams` 탭을 조회해 `was_live` 판별, 같은 도구로 자막 획득 | API 키 불필요, 의존성 1개. yt-dlp는 유튜브 변경 시 업데이트 필요 |
| B. YouTube Data API + youtube-transcript-api | 공식 API로 라이브 판별, 비공식 라이브러리로 자막 | API 키·쿼터 관리 필요, 자막 쪽은 어차피 비공식이라 복잡도만 늘어남 |
| C. Gemini에 유튜브 URL 직접 전달 | 영상 자체를 모델이 분석 | 2~3시간 방송은 토큰 한도·비용·실패 위험이 큼 |

사용자는 A를 선택했다. 원안의 "채널 RSS로 새 영상 감지"는 RSS가 클립과 라이브를 구분하지 못하므로 `/streams` 탭 조회로 바꿨다 (클립 배제 요구를 반영).

## 설계

### 구성

- 새 진입점 `youtube_main.py` + `run_youtube.sh`. cron으로 1시간마다 실행. 기존 진입점과 프로세스·cron이 분리된다.
- 새 모듈:
  - `src/youtube.py` — yt-dlp 호출(Python API `yt_dlp.YoutubeDL` 또는 subprocess; 빌더 판단), `/streams` 목록 조회, json3 자막 다운로드·파싱(타임스탬프 붙은 줄 목록으로).
  - `src/youtube_store.py` — 별도 SQLite 파일(`data/youtube.db`)에 영상 상태 기록. 기존 DB는 건드리지 않는다.
  - `src/youtube_summary.py` — 모드별 프롬프트 구성, LLM 호출, 텔레그램 메시지 포맷.
- 재사용 (수정 없이): `src/llm.py`의 `LLMClient`, `src/notifier.send_messages`, `main.setup_logging` / `load_config`.
- `requirements.txt`에 `yt-dlp` 추가.

### 처리 흐름 (실행 1회)

1. 채널마다 `/streams`를 최근 N개(기본 10) 조회.
2. `was_live`이고, 채널의 제목 필터를 통과하고, DB에 없는 영상 → `pending`으로 기록.
   - 해당 채널의 **첫 실행**이면 발견한 영상을 전부 `skipped`로 기록하고 처리하지 않는다 (백필 방지).
3. `pending` 영상마다 한국어 자막 시도.
   - 없으면 시도 횟수·마지막 시도 시각만 갱신하고 다음 실행으로 넘긴다.
   - 처음 발견 후 `subtitle_wait_hours`(기본 24) 지나도 없으면 `no_subtitles`로 바꾸고 "자막이 없어 요약하지 못함" 짧은 알림을 1회 보낸다.
4. 자막이 있으면 모드별 프롬프트로 요약 → 텔레그램 전송 → 성공 시 `sent`. 실패 시 `pending` 유지(다음 실행에서 재시도). 연속 실패가 상한(기본 5회)에 닿으면 `failed`로 바꾸고 "요약 실패" 짧은 알림을 1회 보낸다. *(설계자 판단)*
   - 자막 마지막 타임스탬프가 영상 길이보다 크게 짧으면(예: 80% 미만) 경고 로그만 남기고 그대로 요약한다. *(설계자 판단: 자동 자막이 부분적으로 게시되는지는 확인되지 않음)*
   - 방송 날짜는 flat-playlist에 없으므로 영상별 메타데이터 조회 1회로 얻는다.

### 영상 상태 (youtube_store)

`video_id`(PK), `channel_id`(설정 키), `title`, `duration`, `status`(`pending`/`sent`/`skipped`/`no_subtitles`/`failed`), `first_seen_at`, `last_attempt_at`, `attempts`, `sent_at`.

### 설정 (`config.yaml`에 새 최상위 키 `youtube`, 없으면 기존 기능에 영향 없음)

```yaml
youtube:
  telegram:            # 선택: 최상위 telegram을 덮어씀 (digest와 같은 방식)
    chat_id: "..."
  subtitle_wait_hours: 24
  scan_limit: 10
  model: "claude-sonnet-5-5"   # 선택: 현재 llm.provider용 모델명. 없으면 llm.<provider>.digest_model
  interests:                   # 감시 모드 관심 의제 (넓게)
    parties: ["정의당", "진보당", "녹색당", "노동당", "기본소득당", "사회민주당"]
    topics: ["노동", "노조", "파업", "산재", "중대재해", "노란봉투법", "최저임금", "비정규직",
             "인권", "차별금지법", "장애인 권리", "이주민", "성소수자", "여성", "기후정의"]
  channels:
    minhahq:
      url: "https://www.youtube.com/@minhahq"
      name: "민하 HQ"
      mode: "support"
    xsfm:
      url: "https://www.youtube.com/@xsfm2729"
      name: "XSFM"
      mode: "monitor"
      title_include: []        # 정규식, 비어 있으면 전부
      title_exclude: []
```

관심 의제 목록은 프롬프트에 *예시*로 들어가며, LLM이 목록에 없는 관련 의제도 넓게 잡도록 지시한다. 위 목록은 초안이며 사용자가 고친다.

### 요약 양식

요약의 **모든 항목**(다룬 뉴스, 진행자 견해, 의제 언급)에 해당 시점 영상 링크를 건다. 표시 텍스트는 `HH:MM:SS`, 링크는 `https://youtu.be/<id>?t=<초>`이며, 발언 앞부분이 잘리지 않도록 구간 시작보다 5초 앞으로 잡는다(0 미만이면 0). *(설계자 판단)*

공통 머리: 채널명, 방송 제목, 날짜, 길이, 영상 링크.

**support 모드**
- 다룬 뉴스 목록 (각 1~2줄, 시작 타임스탬프 링크)
- 진행자 견해·논평: 뉴스별로 진행자가 덧붙인 의견을 요약 (타임스탬프 링크)
- 감시 모드의 관심 의제가 나왔다면 별도 표시 (부가 기능, 짧게)

**monitor 모드**
- 다룬 주제 목록 (각 1줄, 타임스탬프 링크)
- 관심 의제 언급
  - 🎯 직접 언급 (정당·정치인 이름): 발언 요지 + 원문에 가까운 인용 + 타임스탬프 링크
  - 📌 의제 언급: 같은 형식
  - 없으면 "관련 언급 없음"
- 자막은 자동 생성이라 인명·당명이 틀릴 수 있다는 한 줄 주의

### LLM 입력

- 자막을 `[HH:MM:SS] 텍스트` 줄로 만들되, 짧은 이벤트는 약 30초 단위로 묶어 토큰을 줄인다.
- 2.5시간 방송 기준 한 번의 호출로 충분하다고 본다. 컨텍스트 초과 시 분할 요약은 빌더 판단.
- 출력은 JSON(`complete_json`)으로 받고 코드에서 텔레그램 HTML로 렌더링한다 → 타임스탬프 링크를 코드가 생성해 형식 오류를 막는다. 모델은 초 단위 정수만 낸다.
- 텔레그램 4096자 제한 초과 시 섹션 단위로 분할 (`notifier.send_messages`가 메시지 목록을 받음).

## 기존 기능 보호

- 기존 파일 중 수정 대상은 `requirements.txt`(yt-dlp 추가), `config/config.yaml.example`(youtube 섹션 추가), `README.md`(설명 추가)뿐이다. `src/llm.py`, `src/notifier.py`, `main.py`는 import만 한다. 수정이 꼭 필요하면 하위 호환을 유지하고 기존 테스트로 확인한다.
- 별도 DB 파일, 별도 cron, 별도 로그 라벨.
- 기존 테스트(`tests/`)가 계속 통과해야 한다.

## 빌더에게 맡기는 것

- yt-dlp 호출 방식(Python API vs subprocess), 임시 자막 파일 위치와 정리.
- 프롬프트 문구 세부, JSON 스키마 세부.
- 자막 이벤트 묶음 단위, 메시지 분할 규칙.
- 연속 실패 상한, 로그 형식.
- 테스트: json3 파싱, 상태 전이, 첫 실행 백필 방지, 제목 필터, 렌더링은 단위 테스트(fixture json3 축약본). 네트워크·LLM은 목으로.
