# harness-monitor

여러 개발자 하네스가 지금 무엇을 하고 있는지 보여 주는 상태 관리 프로그램입니다.

지켜볼 하네스 폴더를 등록하면, `harness-monitor ps`가 `docker ps`처럼 작업 사이클 하나를 한 줄로 보여 줍니다. 하네스 이름, 사이클, 작업, 단계, 회차, 상태, 피드백 횟수, 실행 중인 에이전트, 마지막 활동이 나옵니다. 데몬을 띄우면 같은 내용을 웹 대시보드와 JSON API로도 봅니다. 상태가 "작성 중"이나 "검토 대기"인데 활동이 오래 없는 사이클은 "멈춘 듯"으로 표시합니다.

하네스의 파일은 읽기만 합니다. 사이클을 시작하거나 멈추는 일은 각 하네스의 `./cycle`이 합니다.

## 준비

- Python 3.9 이상. 표준 라이브러리만 쓰므로 설치할 패키지가 없습니다.
- Linux와 macOS에서 돕니다. Windows는 지원하지 않습니다.
- 설치 없이 저장소 루트에서 실행합니다.

  ```bash
  ./harness-monitor <명령>
  python3 -m harness_monitor <명령>
  ```

- 어디서나 `harness-monitor`로 부르려면 `PATH`에 있는 폴더에 심볼릭 링크를 둡니다.

  ```bash
  ln -s "$PWD/harness-monitor" ~/.local/bin/harness-monitor
  ```

## 하네스 등록

```bash
harness-monitor add ~/work/penguin-harness   # 등록. 등록한 하네스의 이름을 출력
harness-monitor list                         # 등록한 하네스: 이름, 경로, 진행 중인 사이클 수
harness-monitor remove 펭귄                  # 등록 빼기
```

- `add`는 경로를 절대 경로로 바꿔 저장합니다. 폴더에 `harness.local.md`나 `cycles/`가 있어야 하네스로 받습니다. 이미 등록한 경로면 그렇다고 알리고 끝냅니다.
- 하네스는 경로, 하네스 이름(`펭귄`), 표시 이름(`개발자 펭귄`) 중 하나로 지정합니다. 이름이 같은 하네스가 둘 이상이면 경로로 지정합니다.
- 하네스 이름은 하네스의 `harness.local.md`에 있는 `- 이름: <이름>` 줄에서 읽습니다. 표시 이름은 `개발자 <이름>`이고, 이름이 없는 하네스는 `(이름 없음) <폴더 이름>`입니다.
- `list`에서 폴더가 없어진 하네스는 `오류: 폴더가 없습니다`로 나옵니다.

## 데몬 시작과 중지

```bash
harness-monitor daemon start [--port N]   # 백그라운드로 띄운다
harness-monitor daemon status             # pid, 주소, 시작 시각, 설정 폴더, 등록한 하네스 수
harness-monitor daemon stop               # 끝낸다
harness-monitor daemon run [--port N]     # 포그라운드에서 돌린다. Ctrl+C로 끝낸다
```

- 서버는 `127.0.0.1`에만 열고 인증이 없습니다. 포트는 `--port`, 없으면 설정의 `port`(기본 8765)입니다. `--port 0`이면 운영체제가 고른 포트를 씁니다.
- `daemon start`는 데몬이 `/api/health`에 응답할 때까지 최대 5초 기다리고, pid와 주소를 출력합니다. 데몬이 먼저 끝나거나(포트 사용 중 등) 시간이 지나면 `daemon.log`의 마지막 줄들을 보여 주고 종료 코드 1로 끝납니다.
- 이미 응답하는 데몬이 있으면 `daemon start`는 "이미 실행 중"과 주소를 출력하고 0으로 끝납니다. `daemon run`은 같은 설정 폴더의 데몬이 떠 있으면 띄우지 않고 1로 끝납니다.
- 데몬은 이 설정 폴더의 `daemon.json`에 pid와 포트를 적고, 끝날 때 지웁니다. `daemon.json`이 남아 있지만 그 프로세스가 없으면, `daemon start`와 `daemon stop`이 남은 파일로 보고 지웁니다.
- `daemon stop`은 `daemon.json`의 pid가 `/api/health`의 pid와 같을 때 SIGTERM을 보내고, 5초 안에 끝나지 않으면 SIGKILL을 보냅니다. 실행 중이 아니면 "실행 중이 아님"을 출력하고 0으로 끝납니다.
- `daemon status`는 실행 중이면 0, 아니면 3으로 끝납니다.

### 응답하지 않는 데몬

`daemon.json`의 pid가 살아 있는데 `/api/health`가 1초 안에 응답하지 않으면 데몬이 멈춘 것으로 봅니다. Linux에서는 `/proc/<pid>/cmdline`이 이 설정 폴더의 `harness-monitor daemon run`인지 확인해서, 다른 프로그램이 같은 pid를 다시 쓴 경우와 구분합니다.

| 명령 | 응답하지 않는 데몬이 있을 때 |
|---|---|
| `daemon start` | 새로 띄우지 않습니다. `daemon stop`을 먼저 실행하라고 알리고 1로 끝납니다 |
| `daemon status` | `응답하지 않음: pid <N>`을 출력하고 3으로 끝납니다 |
| `daemon stop` | 그 pid에 SIGTERM을 보내고, 5초 안에 끝나지 않으면 SIGKILL을 보냅니다. `daemon.json`을 지우고 0으로 끝납니다 |

시그널은 프로세스 그룹이 아니라 pid 하나에만 보냅니다. 셸에서 직접 띄운 `daemon run`은 셸과 같은 프로세스 그룹에 있기 때문입니다.

macOS에는 `/proc`이 없어 응답하지 않는 데몬을 알아볼 수 없습니다. 이때는 남은 `daemon.json`으로 보고 새로 띄우며, 옛 프로세스가 포트를 쥐고 있으면 `daemon start`가 `daemon.log`의 마지막 줄들을 보여 주고 1로 끝납니다. 옛 프로세스는 `kill <pid>`로 직접 끝냅니다.

## CLI

```
harness-monitor [--config-dir 폴더] <명령>

  add <하네스 폴더>                          하네스 등록
  remove <하네스>                            등록 빼기
  list                                       등록한 하네스
  ps [-a|--all] [--json]                     사이클마다 한 줄
  show <하네스> [<사이클>] [--json]          하네스 하나 또는 사이클 하나를 자세히
  watch [-a|--all] [-n 초] [--count 횟수]    ps를 주기적으로 새로 고침
  config [--port N] [--stall-minutes N]      설정 보기와 바꾸기
  daemon start|stop|status|run [--port N]    데몬
```

`ps`, `show`, `watch`, `list`는 이 설정 폴더의 데몬이 응답하면 API로 받고, 데몬이 꺼져 있거나 API 호출이 실패하면 하네스 파일을 직접 읽습니다. 표 아래 한 줄에 어느 쪽에서 받았는지 나옵니다.

종료 코드는 성공 0, 사용자 입력 오류(없는 하네스, 등록할 수 없는 폴더, 모호한 지정) 1, `daemon status`에서 데몬이 꺼져 있음 3입니다. 오류 메시지는 stderr에 씁니다.

### `ps`

```
하네스       사이클                  작업  단계  회차  상태     피드백  에이전트         마지막 활동
개발자 펭귄  harness-status-monitor  실행  구현  1 v1  작성 중  0/0     execution-agent  02:10:31 12초 전 execution-agent Bash python3 -m unittest
개발자 곰    -                       -     -     -     쉬는 중  -       -                -

데몬 http://127.0.0.1:8765/ 에서 받음
```

- 등록한 하네스마다 진행 중인 사이클 하나가 한 줄입니다. `-a`이면 끝난 사이클(`완료`, `중지`)도 나옵니다.
- 진행 중인 사이클이 없는 하네스는 사이클 칸 `-`, 상태 칸 `쉬는 중`인 한 줄로 나옵니다.
- 폴더를 읽지 못한 하네스는 상태 칸에 `오류: <이유>`가 나옵니다.

| 칸 | 내용 |
|---|---|
| 하네스 | 표시 이름(`개발자 <이름>`) |
| 사이클 | 사이클 이름(`cycles/` 아래 폴더 이름) |
| 작업, 단계 | `record.md` 현재 위치의 작업과 단계 |
| 회차 | 회차와 버전. 예: `1 v1` |
| 상태 | `준비`, `작성 중`, `검토 대기`, `사람 대기`, `완료`, `중지`. 멈춘 듯하면 `작성 중 (멈춘 듯)` |
| 피드백 | 이번 회차의 피드백 횟수 `개발자/사람`. 예: `0/0` |
| 에이전트 | 실행 중인 에이전트 종류를 쉼표로. 없으면 `-` |
| 마지막 활동 | `시각 경과 전 에이전트 도구 대상`. 시각은 오늘이면 `HH:MM:SS`, 아니면 `MM-DD HH:MM`. 에이전트 시작과 끝, 막힌 도구 호출은 `시작`, `끝`, `막힘`을 붙인다 |

줄이 터미널 폭(`COLUMNS` 또는 터미널 크기, 알 수 없으면 80)을 넘으면 마지막 활동 칸을 잘라 `…`을 붙입니다. 한글은 두 칸으로 셉니다.

### `show`

- `show <하네스>`: 표시 이름, 경로, 이름, 오류, 끝난 사이클을 포함한 사이클 표(`ps`와 같은 칸).
- `show <하네스> <사이클>`: 요구사항 한 줄(`brief.md`), 대상 저장소와 브랜치, 검토 모드, 검사 명령, 위치(작업, 단계, 회차, 버전, 피드백 `개발자 N/5, 사람 N/5`), 상태, 마지막 활동, `--here`로 연결된 세션 ID, 실행 중인 에이전트와 시작 시각, 최근 행동 10개, 이력 마지막 10줄.

### `watch`

화면을 지우고 `ps`를 출력하기를 `-n`초(기본 2초)마다 되풀이합니다. `--count N`이면 N번 출력하고 끝나고, 없으면 Ctrl+C로 끝냅니다.

### `--json`

`ps --json`과 `show ... --json`은 API와 같은 JSON을 출력합니다(아래 "웹 대시보드와 API"). 한글은 이스케이프하지 않습니다. `ps --json`의 `source`는 데몬에서 받았으면 `"daemon"`, 직접 읽었으면 `"local"`입니다.

## 웹 대시보드와 API

데몬이 떠 있으면 `daemon status`의 주소(`http://127.0.0.1:<port>/`)를 브라우저로 엽니다. 대시보드는 3초마다 `/api/status`를 받아 `ps`와 같은 칸의 표를 다시 그립니다. "끝난 사이클 포함" 체크박스, 마지막 갱신 시각, 데몬 응답 실패 표시가 있고, 멈춘 듯한 사이클 줄과 오류가 있는 하네스 줄은 색으로 구분합니다.

API는 모두 `GET`이고 응답은 `application/json; charset=utf-8`입니다.

| 경로 | 응답 |
|---|---|
| `/` | 대시보드 HTML |
| `/api/health` | `{"app": "harness-monitor", "pid", "port", "started_at"}` |
| `/api/status` | 전체 값. `?all=1`이면 끝난 사이클 포함 |
| `/api/harness?harness=<하네스>` | 하네스 하나. 끝난 사이클 포함 |
| `/api/cycle?harness=<하네스>&cycle=<사이클>` | 사이클 자세히 |

`<하네스>`는 경로, 이름, 표시 이름 중 하나입니다. 하네스나 사이클이 없으면 404, 같은 이름의 하네스가 둘 이상이면 409, 필수 인자가 없으면 400이고, 본문은 `{"error": "<설명>"}`입니다. 그 밖의 경로는 404입니다.

전체 값:

```json
{
  "generated_at": "2026-12-03T01:50:00",
  "source": "daemon",
  "stall_minutes": 10,
  "include_finished": false,
  "harnesses": [
    {
      "path": "/home/me/work/penguin-harness",
      "name": "펭귄",
      "title": "개발자 펭귄",
      "error": null,
      "cycles": [
        {
          "name": "harness-status-monitor",
          "task": "설계", "stage": "-", "round": "1", "version": "v1", "state": "작성 중",
          "feedback": {"developer": 0, "human": 0},
          "is_finished": false,
          "running_agents": [{"agent": "design-agent", "agent_id": "ae33a2f73604f229f", "since": "2026-12-03T01:43:01"}],
          "last_activity": {"time": "2026-12-03T01:43:06", "agent": "design-agent", "event": "tool", "tool": "Bash", "target": "cat cycles/..."},
          "idle_seconds": 414,
          "is_stalled": false,
          "session_id": null,
          "options": {"시작일": "2026-12-03", "대상 저장소": "workspace/harness-monitor", "브랜치": "feature/harness-status-monitor"}
        }
      ]
    }
  ]
}
```

| 사이클 필드 | 값 |
|---|---|
| `task`, `stage`, `round`, `version`, `state` | `record.md` 현재 위치의 작업, 단계, 회차, 버전, 상태. 없으면 `"-"` |
| `feedback` | 피드백 횟수. 읽지 못하면 `null` |
| `is_finished` | 상태가 `완료`나 `중지`이면 `true` |
| `running_agents` | `agent_start`가 있고 `agent_stop`이 없는 에이전트. 끝난 사이클은 빈 목록 |
| `last_activity` | `activity.log`의 마지막 항목과 `record.md` 수정 시각 중 늦은 것. `record.md`가 늦으면 `event`가 `"record"`, `target`이 `"record.md 수정"`. 둘 다 없으면 `null` |
| `idle_seconds` | 마지막 활동부터 지난 초. 활동 시각이 미래이면 0, 활동이 없으면 `null` |
| `is_stalled` | 아래 "멈춘 듯" 판단 |
| `session_id` | `session` 파일의 세션 ID. 없으면 `null` |
| `options` | `record.md` 옵션. 키는 한국어 그대로 |

하네스 값에서 `error`는 폴더를 읽지 못한 이유이고, 이때 `cycles`는 빈 목록입니다. 하네스 하나의 오류는 다른 하네스의 결과를 막지 않습니다.

사이클 자세히(`/api/cycle`)는 사이클 값에 `harness`(`path`, `title`), `requirement`(요구사항 한 줄, 없으면 `null`), `history`(이력 마지막 10줄: `time`, `task`, `version`, `action`, `actor`, `content`), `recent_actions`(`activity.log`의 `tool`, `blocked` 항목 마지막 10개)를 더합니다.

## "멈춘 듯" 판단 기준

아래가 모두 참이면 `is_stalled`가 `true`이고, `ps` 상태 칸에 `(멈춘 듯)`이 붙고 대시보드에서 그 줄이 강조됩니다.

1. 상태가 `작성 중` 또는 `검토 대기`다. 이 두 상태는 에이전트나 개발자가 일하는 중이라 활동이 계속 남는다. `사람 대기`, `준비`, `완료`, `중지`는 판단하지 않는다.
2. 마지막 활동이 있고, 그 뒤로 멈춤 기준 시간(`stall_minutes`, 기본 10분) 이상 지났다.

활동 시각은 하네스의 훅이 남긴 시간대 없는 지역 시각이고, 모니터가 도는 기계의 지금 시각과 비교합니다. 모니터와 하네스가 같은 기계에서 돈다고 봅니다.

세션이 비정상으로 끝나 `agent_stop`이 남지 않은 에이전트는 계속 실행 중으로 보입니다. 사이클이 진행 중이면 활동이 끊겨 "멈춘 듯"으로 드러나고, 끝난 사이클에서는 실행 중인 에이전트를 비웁니다.

## 설정 폴더와 파일

설정 폴더 위치는 이 순서로 정합니다.

1. 전역 옵션 `--config-dir <폴더>`
2. 환경 변수 `HARNESS_MONITOR_HOME`
3. `~/.harness-monitor`

`add`, `remove`, `config`, `daemon start`, `daemon run`이 폴더가 없으면 만듭니다. 읽기만 하는 명령은 폴더를 만들지 않고 빈 설정으로 봅니다.

| 파일 | 내용 | 쓰는 쪽 |
|---|---|---|
| `config.json` | `{"port": 8765, "stall_minutes": 10, "harnesses": ["/절대/경로", ...]}`. 없는 키는 기본값 | `add`, `remove`, `config` |
| `daemon.json` | `{"pid", "host", "port", "started_at", "config_dir"}`. 데몬이 실제로 연 포트 | 데몬. 끝날 때 지운다 |
| `daemon.log` | 데몬의 stdout, stderr와 요청 로그 | 데몬 |

```bash
harness-monitor config                      # 설정 보기
harness-monitor config --stall-minutes 5    # 멈춤 기준 시간(분)
harness-monitor config --port 9000          # 데몬 포트
```

데몬은 요청마다 `config.json`을 다시 읽습니다. 하네스 등록, 등록 빼기, 멈춤 기준 시간은 데몬을 다시 띄우지 않아도 다음 요청부터 반영됩니다. 포트는 `daemon stop` 뒤 `daemon start`로 다시 띄워야 반영됩니다. `config.json`은 임시 파일에 쓴 뒤 바꿔 넣으므로 데몬이 쓰는 도중의 파일을 읽지 않습니다.

## 읽는 하네스 파일

모니터는 하네스 폴더의 아래 파일을 읽기만 합니다. 쓰거나 지우거나 만들지 않습니다.

| 파일 | 읽는 것 |
|---|---|
| `harness.local.md` | `- 이름: <이름>` 줄 |
| `cycles/<사이클>/record.md` | 옵션, 현재 위치, 이력. `record.md`가 있는 폴더가 사이클이다 |
| `cycles/<사이클>/activity.log` | 한 줄에 JSON 하나인 활동 기록. JSON으로 읽히지 않는 줄(훅이 쓰는 중인 마지막 줄 등)과 `time`이나 `event`가 없는 줄은 건너뛴다 |
| `cycles/<사이클>/session` | `--here`로 연결된 세션 ID |
| `cycles/<사이클>/brief.md` | `## 요구사항` 다음 첫 줄 |

하네스 파일의 형식에 기대는 코드는 `harness_monitor/harness_files.py`에만 있습니다. 하네스의 형식이 바뀌면 이 파일을 고칩니다.

## 코드 구성

```
harness-monitor              실행 파일
harness_monitor/
  harness_files.py           하네스 파일 읽기
  snapshot.py                하네스들의 상태를 JSON 값으로 모으기, 멈춤 판단
  config.py                  설정 폴더, config.json과 daemon.json
  daemon.py                  HTTP 서버, 데몬 시작, 중지, 상태 확인
  dashboard.html             웹 대시보드
  cli.py                     명령, 표 출력
tests/                       unittest 테스트와 도우미(support.py)
```

## 테스트 실행

저장소 루트에서 실행합니다.

```bash
python3 -m unittest discover -s tests
```

테스트는 임시 폴더에 가짜 하네스와 설정 폴더를 만들고, 자식 프로세스의 `HOME`과 `HARNESS_MONITOR_HOME`도 임시 폴더로 둡니다. 사용자의 `~/.harness-monitor`와 데몬에 닿지 않습니다. 데몬 테스트는 `--port 0`으로 빈 포트를 쓰고, 끝나면 띄운 데몬을 모두 끝냅니다. 응답하지 않는 데몬 테스트는 Linux에서만 돌고, `daemon stop`의 5초 대기 때문에 몇 초 걸립니다.
