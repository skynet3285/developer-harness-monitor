# developer-harness-monitor

여러 개발자 하네스가 지금 무엇을 하고 있는지 보여 주는 상태 관리 프로그램입니다.

지켜볼 하네스 폴더를 등록하면, `developer-harness-monitor ps`가 `docker ps`처럼 작업 사이클 하나를 한 줄로 보여 줍니다. 하네스 이름, 사이클, 시작 시각, 상태, 세션, 위치, 실행 중인 에이전트, 마지막 활동, 지금 하는 일이 나옵니다. `history`는 하네스마다 사이클을 시작 시각 최신순으로 묶어, 사이클마다 시작, 끝, 걸린 시간, 결과, 요구사항, 대상 저장소와 브랜치, 피드백을 보여 줍니다. 세션 칸은 하네스 훅이 남긴 기록으로 판단한 Claude Code 세션의 상태(일하는 중, 사람 차례, 권한 대기, 비정상 종료 등)를 보여 줍니다. 지금 하는 일 칸은 에이전트가 마지막으로 부른 도구의 설명을 보여 주고, `show <하네스> <사이클>`은 에이전트가 마지막으로 한 보고를 보여 줍니다. 같은 내용을 데몬은 JSON API로, 웹 대시보드는 브라우저의 화면으로 보여 줍니다. 데몬과 웹 대시보드는 따로 켜고 끄는 별도 프로세스입니다.

하네스의 파일은 읽기만 합니다. 사이클을 시작하거나 멈추는 일은 각 하네스의 `./cycle`이 합니다.

## 준비

- Python 3.9 이상. 표준 라이브러리만 쓰므로 설치할 패키지가 없습니다.
- Linux와 macOS에서 돕니다. Windows는 지원하지 않습니다.
- 저장소 루트에서 바로 실행할 수 있습니다. 코드를 고치며 쓰는 개발용 실행입니다. 평소 쓰는 실행은 아래 "설치"를 따릅니다.

  ```bash
  ./developer-harness-monitor <명령>
  python3 -m developer_harness_monitor <명령>
  ```

## 설치

`./install [<위치>]`는 저장소의 작업 트리에서 실행 파일(`developer-harness-monitor`), 패키지(`developer_harness_monitor/`의 `.py`와 `dashboard.html`), `README.md`를 위치에 복사합니다. `tests/`, `__pycache__`, `.git`은 복사하지 않습니다. 위치는 기본 `~/.local/share/developer-harness-monitor`입니다.

```bash
./install                       # 승인된 커밋을 체크아웃한 저장소 루트에서
~/.local/share/developer-harness-monitor/developer-harness-monitor list
```

- 위치가 있고 비어 있지 않은데 설치 표시 파일 `INSTALLED.json`이 없으면 덮어쓰지 않고 1로 끝납니다. 위치가 원래 저장소 안이거나 원래 저장소를 품고 있어도 1로 끝납니다.
- 복사는 위치 아래 임시 폴더에서 끝낸 뒤 이전 설치 파일을 지우고 바꿔 넣습니다.
- `INSTALLED.json`에 `source`(원래 저장소 경로), `commit`(git HEAD), `dirty`(커밋하지 않은 변경이 있는지), `installed_at`을 씁니다. git이 없거나 저장소가 git 저장소의 최상위가 아니면 `commit`과 `dirty`는 `null`입니다.
- 설치가 끝나면 설치 위치, 커밋, 다시 띄우는 순서를 출력합니다. 커밋하지 않은 변경이 있는 작업 트리를 설치하면 경고를 함께 출력합니다(종료 코드 0).
- 설치한 실행 파일은 자기 폴더의 패키지만 씁니다. 원래 저장소가 바뀌거나 사라져도 설치한 프로그램은 그대로 돕니다.
- 어디서나 부르려면 `PATH`에 있는 폴더에 심볼릭 링크를 둡니다.

  ```bash
  ln -s ~/.local/share/developer-harness-monitor/developer-harness-monitor ~/.local/bin/developer-harness-monitor
  ```

### 다시 설치

설치한 뒤에 코드가 바뀌면 이 순서로 다시 설치합니다.

```bash
developer-harness-monitor web stop
developer-harness-monitor daemon stop
./install
developer-harness-monitor daemon start
developer-harness-monitor web start
```

데몬과 웹 서버는 띄울 때 읽은 코드로 돌고, `dashboard.html`은 요청마다 읽습니다. 설치한 파일만 새것이면 화면과 API의 값이 서로 맞지 않으므로, 두 서비스를 모두 끄고 설치한 뒤 다시 띄웁니다.

### 지우기

`./uninstall [--config-dir <폴더>] [--purge] [<위치>]`는 `./install`로 설치한 위치를 지웁니다. `./install`처럼 저장소에서만 실행하고, 설치 위치에는 복사되지 않습니다. 저장소가 없으면 `INSTALLED.json`의 `source`에 적힌 저장소를 다시 받아 실행합니다. 위치는 기본 `~/.local/share/developer-harness-monitor`입니다. 설정 폴더는 `--config-dir` > 환경 변수 `DEVELOPER_HARNESS_MONITOR_HOME` > `~/.developer-harness-monitor` 순서로 정합니다.

```bash
./uninstall                     # 기본 위치를 지우고 설정 폴더는 남김
./uninstall --purge             # 설정 폴더의 알려진 파일도 지움
```

- 먼저 설정 폴더의 웹과 데몬을 끕니다. 같은 설정 폴더를 쓰는 다른 실행본의 서비스도 꺼집니다.
- 설치 위치에서는 설치한 항목(실행 파일, 패키지, `README.md`, 복사 도중의 `.install-*` 임시 폴더)과 `INSTALLED.json`만 지웁니다. 다른 파일이 남으면 폴더와 그 파일을 남깁니다. 도중에 실패하면 다시 실행해 이어서 지웁니다.
- `PATH`의 폴더와 `~/.local/bin`에서 설치한 실행 파일을 가리키는 심볼릭 링크를 지웁니다. 링크 이름은 따지지 않습니다. 일반 파일과 다른 곳을 가리키는 링크는 건드리지 않습니다.
- 설정 폴더는 `--purge`를 줄 때만 지웁니다. 지우는 파일은 `config.json`, `daemon.json`, `web.json`, `daemon.log`, `web.log`, 그 로그의 `.<숫자>` 백업, `.<JSON 이름>.*.tmp` 임시 파일입니다. 다른 파일이 있으면 폴더와 그 파일을 남깁니다.
- 지운 것은 `지움: <경로>`, 남긴 것은 `남김: <경로> (<이유>)`로 출력합니다.
- 위치가 원래 저장소와 겹치거나, 없거나 폴더가 아니거나, `INSTALLED.json`이 없으면 서비스도 끄지 않고 아무것도 지우지 않은 채 1로 끝납니다. 지우다 실패한 것이 있으면 `지우지 못함:`을 출력하고 나머지를 지운 뒤 1로 끝납니다. 그 밖에는 0입니다.

## 하네스 등록

```bash
developer-harness-monitor add ~/work/penguin-harness   # 등록. 등록한 하네스의 이름을 출력
developer-harness-monitor list                         # 등록한 하네스: 이름, 경로, 진행 중인 사이클 수
developer-harness-monitor remove 펭귄                  # 등록 빼기
```

- `add`는 경로를 절대 경로로 바꿔 저장합니다. 폴더에 `harness.local.json`이나 `cycles/`가 있어야 하네스로 받습니다. 이미 등록한 경로면 그렇다고 알리고 끝냅니다.
- 하네스는 경로, 하네스 이름(`펭귄`), 표시 이름(`개발자 펭귄`), 구분 이름(`label`) 중 하나로 지정합니다. 이름이 같은 하네스가 둘 이상이면 구분 이름이나 경로로 지정합니다.
- 하네스 이름은 하네스의 `harness.local.json`의 `name` 값입니다. 표시 이름(`title`)은 `개발자 <이름>`이고, 이름이 없는 하네스는 `(이름 없음) <폴더 이름>`입니다.
- 구분 이름(`label`)은 모든 화면과 API가 하네스를 가리키는 이름입니다. 등록한 하네스 사이에서 `title`이 하나뿐이면 `title`, 겹치면 `title (경로의 마지막 폴더 이름)`, 그것도 겹치면 `title (전체 경로)`입니다. 예: `개발자 펭귄 (penguin-a)`. `label`에 `/`가 들어 있어도 지정할 수 있습니다.
- `list`는 하네스를 `label`로 보여 주고, 폴더가 없어진 하네스는 `오류: 폴더가 없습니다`로 나옵니다.

## 데몬 시작과 중지

데몬은 하네스 상태를 JSON API로 제공하는 프로세스입니다(`/`는 없고 404입니다). 웹 대시보드는 "웹 대시보드 켜고 끄기"의 `web` 명령으로 따로 띄웁니다. 데몬이 꺼져 있어도 `ps`, `history`, `show`, `watch`와 웹 대시보드는 하네스 파일을 직접 읽어 동작합니다.

```bash
developer-harness-monitor daemon start [--port N]   # 백그라운드로 띄운다
developer-harness-monitor daemon status             # pid, 주소, 시작 시각, 설정 폴더, 등록한 하네스 수
developer-harness-monitor daemon stop               # 끝낸다
developer-harness-monitor daemon run [--port N]     # 포그라운드에서 돌린다. Ctrl+C로 끝낸다
```

- 서버는 `127.0.0.1`에만 열고 인증이 없습니다. 포트는 `--port`, 없으면 설정의 `port`(기본 8765)입니다. `--port 0`이면 운영체제가 고른 포트를 씁니다.
- `daemon start`는 데몬이 `/api/health`에 응답할 때까지 최대 5초 기다리고, pid와 주소를 출력합니다. 데몬이 먼저 끝나거나(포트 사용 중 등) 시간이 지나면 `daemon.log`의 마지막 줄들을 보여 주고 종료 코드 1로 끝납니다.
- `daemon.log`에는 데몬 시작과 끝, 오류 응답(4xx, 5xx), 처리하지 못한 예외의 traceback만 씁니다. 성공한 요청(2xx, 3xx)은 쓰지 않습니다. 데몬이 파일을 직접 열고, 한 줄을 쓰면 한도에 닿을 것 같을 때 먼저 `daemon.log` → `daemon.log.1` → `.2` … 로 돌립니다. 한도는 바이트로 재며 기본 1 MiB(1048576바이트)입니다. `daemon.log`를 뺀 `.1`~`.N` 파일을 기본 3개(`log_backup_count`) 남기고 더 오래된 파일은 지웁니다. 그래서 파일은 모두 네 개까지 있습니다. 포그라운드 `daemon run`은 같은 줄을 터미널과 `daemon.log`에 함께 씁니다.
- 이미 응답하는 데몬이 있으면 `daemon start`는 "이미 실행 중"과 주소를 출력하고 0으로 끝납니다. `daemon run`은 같은 설정 폴더의 데몬이 떠 있으면 띄우지 않고 1로 끝납니다.
- 데몬은 이 설정 폴더의 `daemon.json`에 pid와 포트를 적고, 끝날 때 지웁니다. `daemon.json`이 남아 있지만 그 프로세스가 없으면, `daemon start`와 `daemon stop`이 남은 파일로 보고 지웁니다.
- `daemon stop`은 `daemon.json`의 pid가 `/api/health`의 pid와 같을 때 SIGTERM을 보내고, 5초 안에 끝나지 않으면 SIGKILL을 보냅니다. 실행 중이 아니면 "실행 중이 아님"을 출력하고 0으로 끝납니다.
- `daemon status`는 실행 중이면 0, 아니면 3으로 끝납니다.

### 응답하지 않는 데몬

`daemon.json`의 pid가 살아 있는데 `/api/health`가 1초 안에 응답하지 않으면 데몬이 멈춘 것으로 봅니다. Linux에서는 `/proc/<pid>/cmdline`이 이 설정 폴더의 `developer-harness-monitor daemon run`인지 확인해서, 다른 프로그램이 같은 pid를 다시 쓴 경우와 구분합니다.

| 명령 | 응답하지 않는 데몬이 있을 때 |
|---|---|
| `daemon start` | 새로 띄우지 않습니다. `daemon stop`을 먼저 실행하라고 알리고 1로 끝납니다 |
| `daemon status` | `응답하지 않음: pid <N>`을 출력하고 3으로 끝납니다 |
| `daemon stop` | 그 pid에 SIGTERM을 보내고, 5초 안에 끝나지 않으면 SIGKILL을 보냅니다. `daemon.json`을 지우고 0으로 끝납니다 |

시그널은 프로세스 그룹이 아니라 pid 하나에만 보냅니다. 셸에서 직접 띄운 `daemon run`은 셸과 같은 프로세스 그룹에 있기 때문입니다.

macOS에는 `/proc`이 없어 응답하지 않는 데몬을 알아볼 수 없습니다. 이때는 남은 `daemon.json`으로 보고 새로 띄우며, 옛 프로세스가 포트를 쥐고 있으면 `daemon start`가 `daemon.log`의 마지막 줄들을 보여 주고 1로 끝납니다. 옛 프로세스는 `kill <pid>`로 직접 끝냅니다.

### 설정 폴더가 다른 모니터 여러 벌

`daemon.json`, `web.json`, 로그, `config.json`이 모두 설정 폴더에 있으므로, 설정 폴더가 다른 모니터는 서로의 하네스, 상태 파일, 프로세스와 상관없이 따로 돕니다. 설정 폴더는 `--config-dir`이나 환경 변수로 고릅니다. 기본 포트(데몬 8765, 웹 8766)는 설정 폴더마다 같으므로, 두 벌을 함께 띄우려면 한 벌의 포트를 `config --port N --web-port N`으로 바꿉니다. 백그라운드 서비스는 띄운 폴더와 상관없이 설정 폴더를 현재 폴더로 삼아 돕니다.

## 웹 대시보드 켜고 끄기

```bash
developer-harness-monitor web start [--port N]   # 백그라운드로 띄운다
developer-harness-monitor web status             # pid, 주소, 시작 시각, 설정 폴더, 등록한 하네스 수, 데이터 출처
developer-harness-monitor web stop               # 끝낸다
developer-harness-monitor web run [--port N]     # 포그라운드에서 돌린다. Ctrl+C로 끝낸다
```

- 웹 대시보드는 데몬과 다른 프로세스입니다. 상태 파일은 `web.json`, 로그는 `web.log`이고, 시작, 중지, 상태 확인, 로그 돌리기, 응답하지 않을 때의 처리는 데몬과 같습니다(위 "데몬 시작과 중지", "응답하지 않는 데몬"의 `daemon`을 `web`으로, `daemon.json`과 `daemon.log`를 `web.json`과 `web.log`로 읽습니다). 로그 한도와 보관 개수는 데몬과 같은 설정(`log_max_bytes`, `log_backup_count`)을 씁니다.
- 포트는 `--port`, 없으면 설정의 `web_port`(기본 8766)입니다. `--port 0`이면 운영체제가 고른 포트를 씁니다. 기본 포트가 쓰이고 있으면 `web start`가 `web.log`의 마지막 줄들을 보여 주고 1로 끝납니다.
- `web status`는 실행 중이면 0, 아니면 3으로 끝납니다. 실행 중이면 `daemon status`와 같은 줄에 더해, 마지막 줄에 웹이 데이터를 어디서 받는지(`데몬 http://127.0.0.1:8765/ 에서 받음` 또는 `데몬이 꺼져 있어 하네스 파일을 직접 읽음`)를 보여 줍니다.
- 데몬과 웹 대시보드는 서로를 끄지 않습니다. `daemon stop`은 웹을, `web stop`은 데몬을 건드리지 않습니다. `web run`과 `daemon run`은 프로세스 명령 줄로 구분합니다.
- 웹 서버는 `127.0.0.1`에만 열고 인증이 없습니다.

## CLI

```
developer-harness-monitor [--config-dir 폴더] <명령>

  add <하네스 폴더>                          하네스 등록
  remove <하네스>                            등록 빼기
  list                                       등록한 하네스
  ps [-a|--all] [--json]                     사이클마다 한 줄, 시작 시각 최신순
  history [<하네스>] [--json]                하네스마다 사이클을 시작 시각 최신순으로 묶어 보기
  show <하네스> [<사이클>] [--json]          하네스 하나 또는 사이클 하나를 자세히
  watch [-a|--all] [-n 초] [--count 횟수]    ps를 주기적으로 새로 고침
  config [--port N] [--web-port N] [--log-max-bytes N] [--log-backup-count N]
                                             설정 보기와 바꾸기
  daemon start|stop|status|run [--port N]    데몬
  web start|stop|status|run [--port N]       웹 대시보드
```

`ps`, `history`, `show`, `watch`, `list`는 이 설정 폴더의 데몬이 응답하면 API로 받고, 데몬이 꺼져 있거나 API 호출이 실패하면 하네스 파일을 직접 읽습니다. 표 아래 한 줄에 어느 쪽에서 받았는지 나옵니다.

종료 코드는 성공 0, 사용자 입력 오류(없는 하네스, 등록할 수 없는 폴더, 모호한 지정) 1, `daemon status`와 `web status`에서 서비스가 꺼져 있음 3입니다. 오류 메시지는 stderr에 씁니다.

### `ps`

```
하네스       사이클                  시작              상태       세션       위치                               에이전트         마지막 활동       지금 하는 일
개발자 펭귄  harness-status-monitor  2026-12-03 01:40  작성 중    일하는 중  실행 · 구현 · v1                   execution-agent  02:10:31 12초 전  단위 테스트 실행
개발자 펭귄  coupon-discount         2026-12-02 23:15  검토 대기  사람 차례  설계 · 2회차 v5 · 피드백 개발자 4/5  -                02:08:10 2분 전   Read cycles/coupon-discount/brief.md
개발자 곰    -                       -                 쉬는 중    -          -                                  -                -                 -

데몬 http://127.0.0.1:8765/ 에서 받음
```

- 사이클 하나가 한 줄입니다. `-a`이면 끝난 사이클(`완료`, `중지`)도 나옵니다.
- 사이클 줄은 하네스와 상관없이 시작 시각 최신순입니다. 시작 시각이 같으면 하네스 `label`, 사이클 이름순이고, 시작 시각이 없는 사이클은 맨 뒤입니다. 사이클이 없는 하네스(`쉬는 중`)와 읽지 못한 하네스(`오류`)의 줄은 사이클 줄 뒤에 등록 순서로 나옵니다.
- 진행 중인 사이클이 없는 하네스는 사이클 칸과 세션 칸 `-`, 상태 칸 `쉬는 중`인 한 줄로 나옵니다.
- 폴더를 읽지 못한 하네스는 상태 칸에 `오류: <이유>`가 나옵니다. 사이클 파일을 읽지 못한 사이클도 그 사이클의 상태 칸에 `오류: <이유>`가 나오고, 다른 줄에는 영향이 없습니다.

| 칸 | 내용 |
|---|---|
| 하네스 | 구분 이름(`label`) |
| 사이클 | 사이클 이름(`cycles/` 아래 폴더 이름) |
| 시작 | 사이클을 시작한 시각 `YYYY-MM-DD HH:MM`. 아래 "시작 시각과 끝 시각" |
| 상태 | `record.md`의 상태: `준비`, `작성 중`, `검토 대기`, `사람 대기`, `완료`, `중지` |
| 세션 | Claude Code 세션의 상태. 아래 "세션 상태 판단 기준" |
| 위치 | `작업 · 단계 · 버전`. 아래 "위치 표기" |
| 에이전트 | 실행 중인 에이전트 종류를 쉼표로. 없으면 `-` |
| 마지막 활동 | `시각 경과 전`. 시각은 오늘이면 `HH:MM:SS`, 아니면 `MM-DD HH:MM`. 무엇을 했는지는 보이지 않는다. 도구 호출이 아닌 마지막 기록(턴 끝, 알림, API 오류, 세션 끝)은 세션 칸이 보여 준다 |
| 지금 하는 일 | 마지막 도구 호출. 훅이 남긴 설명(`description`)이 있고 대상(`target`)에 들어 있지 않으면 설명, 아니면 대상. 도구 기록이 없거나 끝난 사이클이면 `-`. 설명이 없는 옛 기록은 대상이 나온다 |

#### 위치 표기

위치 칸은 `record.md` 현재 위치의 작업, 단계, 회차, 버전, 피드백 횟수로 만듭니다. 하네스의 `./cycle status` 목록과 같은 표기입니다.

- **작업과 단계:** `실행 · 구현`. 단계가 없는 설계 작업은 `설계`만 나옵니다. 작업이 없으면(`준비`) 칸 전체가 `-`입니다.
- **버전:** 지금 만드는 산출물의 판. 피드백을 받아 다시 만들 때마다 올라갑니다(`v2`는 피드백을 한 번 받은 판).
- **회차:** 되돌린 뒤 같은 작업을 다시 하는 2회차부터 버전 앞에 붙습니다. 예: `설계 · 2회차 v1`.
- **피드백 경고:** 개발자나 사람의 피드백 횟수가 상한(회차마다 5번)보다 하나 적거나 상한이면, 그쪽 횟수를 `· 피드백 개발자 4/5`처럼 덧붙입니다. 웹에서는 위치 아래 줄에 경고 색으로 나옵니다. 모든 횟수는 `show <하네스> <사이클>`의 `피드백:` 줄에 나옵니다.

마지막 활동의 경과 시간은 훅이 남긴 시간대 없는 지역 시각을 모니터가 도는 기계의 지금 시각과 비교한 값입니다. 모니터와 하네스가 같은 기계에서 돈다고 봅니다.

지금 하는 일 칸의 설명은 에이전트가 도구에 붙인 글이고 100자 이하입니다. Agent 도구는 대상이 `<종류>: <설명>`이라 대상이 나옵니다.

출력이 터미널이면, 줄이 터미널 폭(`COLUMNS` 또는 터미널 크기)을 넘을 때 지금 하는 일 칸을 잘라 `…`을 붙입니다. 한글은 두 칸으로 셉니다. 지금 하는 일 앞의 칸들만으로 폭을 넘으면 지금 하는 일 칸에는 `…`만 남고 줄은 폭을 넘습니다. 파이프나 파일로 보내면(`ps | less`, `ps > 파일`) `COLUMNS`가 있어도 자르지 않습니다. `list`, `show`, `watch`의 표도 같습니다.

### `history`

`history`는 등록 순서로 하네스마다 사이클을 시작 시각 최신순으로 묶어 보여 주고, 하네스 사이에 빈 줄을 둡니다. `history <하네스>`는 그 하네스 하나만 보여 줍니다. 끝난 사이클도 모두 나옵니다.

```
개발자 펭귄 (penguin) · /home/me/harness/penguin
시작              끝                걸린 시간   사이클            상태     위치       세션       지금 하는 일
2026-12-03
2026-12-03 15:40  -                 1시간 5분   harness-timeline  작성 중  설계 · v1  일하는 중  Read brief.md
                  요구사항 첫 줄 · workspace/shop (feature/x)
2026-12-02
2026-12-02 09:10  2026-12-02 11:02  1시간 52분  coupon            완료     -          -          -
                  요구사항 첫 줄 · workspace/shop (feature/coupon)
```

- 시작 날짜가 바뀌는 곳마다 `YYYY-MM-DD` 한 줄이 나옵니다. 시작 시각이 없는 사이클은 `시작 시각 없음` 줄 아래에 모입니다.
- 사이클마다 표 한 줄과, 그 아래 들여 쓴 `요구사항 · 대상 저장소 (브랜치)` 한 줄이 나옵니다. 요구사항이나 옵션이 없으면 `-`입니다.
- 끝난 사이클은 위치, 세션, 지금 하는 일이 `-`입니다. 걸린 시간은 `1시간 5분`, `45분`, `30초`처럼 가장 큰 단위로 보여 줍니다(하루 이상이면 `N일`).
- 하네스를 읽지 못하면 머리 줄 아래 `오류: <이유>`가 나오고, 사이클을 읽지 못하면 그 사이클의 상태 칸에 `오류: <이유>`가 나옵니다. 이때도 종료 코드는 0이고 다른 하네스와 사이클은 그대로 나옵니다. 사이클이 없는 하네스는 `사이클이 없습니다.`가 나옵니다.
- 터미널이면 표 줄은 `ps`와 같은 규칙으로, 요구사항 줄은 폭에 맞춰 잘라 `…`을 붙입니다.
- `history --json`은 하네스를 주면 `/api/harness` 값, 주지 않으면 `/api/status?all=1` 값입니다.

### 시작 시각과 끝 시각

시작 시각은 하네스 `cycle`의 `started_at()`과 같은 기준으로 구합니다. `record.md` 옵션 `시작일`의 앞 4자리 연도와 이력에서 처음 맞는 `| MM-DD HH:MM |` 줄의 월, 일, 시, 분을 합칩니다. 이력 줄이 없거나 연도를 읽지 못하거나 없는 날짜이면 `record.md` 수정 시각을 씁니다.

끝 시각은 끝난 사이클(`완료`, `중지`)에만 구하며, 이력 마지막 줄의 시각입니다. 중지한 뒤 사람의 결정 줄이 붙을 수 있으므로 마지막 줄을 씁니다. 이력의 시각에는 연도가 없어, 시작 연도에서 출발해 이력을 따라가며 (월, 일)이 앞 줄보다 작아지면 연도를 1 늘립니다. 읽지 못하면 `record.md` 수정 시각을 씁니다. 진행 중인 사이클은 끝 시각이 없습니다.

걸린 시간은 끝난 사이클은 끝 시각 - 시작 시각, 진행 중인 사이클은 지금 - 시작 시각입니다. 0보다 작으면 0이고, 시작 시각이 없으면 없습니다.

### `show`

- `show <하네스>`: 구분 이름, 경로, 이름, 오류 줄 다음에 `history`와 같은 사이클 묶음 표.
- `show <하네스> <사이클>`: 머리 줄 `<label> / <사이클>`, 읽지 못했으면 `오류:` 줄, 요구사항 한 줄(`brief.md`), 대상 저장소와 브랜치, 검토 모드, 검사 명령, `시작:`, `끝:`, `걸린 시간:` 줄, `위치:`(위치 표기), `피드백:`(`개발자 N/5 · 사람 N/5`), 상태, 세션, 마지막 활동, `--here`로 연결된 세션 ID, 실행 중인 에이전트와 시작 시각, 최근 행동 10개, 마지막 보고, 이력 마지막 10줄.

`show <하네스> <사이클>`의 `마지막 활동:` 줄은 `시각 경과 전 에이전트 도구 대상` 형식이고, 도구 호출이 아닌 기록은 `세션 시작`, `세션 끝`, `턴 시작`, `턴 끝`, `API 오류`, `알림`, `시작`(에이전트), `끝`(에이전트), `막힘`, `보고`와 그 기록의 `detail`을 붙입니다. 예: `개발자 알림 permission_prompt`.

최근 행동 줄은 `시각 에이전트 도구 설명 · 대상`입니다. 설명이 없거나 대상에 들어 있으면 대상만, 대상이 비어 있으면 설명만 나옵니다. `막힘` 기록은 `시각 에이전트 막힘 도구` 형식입니다. 마지막 보고는 `마지막 보고 (에이전트 · 시각)` 제목 아래 보고 내용 한 줄이고, 자르지 않습니다. 보고가 없으면 제목만 있고 `없음`이 나옵니다.

`show <하네스> <사이클>`의 `세션:` 줄은 세션 상태와 그 근거입니다.

```
세션: 일하는 중 (프로세스 996003, 02:10:53 기록 기준)
세션: 알 수 없음 (02:10:53 기록 기준, 프로세스 ID 없음)
세션: 기록 없음
```

- 프로세스는 판단에 쓴 기록의 Claude Code 프로세스 ID이고, 시각은 그 기록의 시각입니다(오늘이면 `HH:MM:SS`, 아니면 `MM-DD HH:MM`).
- 세션 상태가 알 수 없음이면 기록의 `pid` 값이 무엇이든 `프로세스 ID 없음`으로 나옵니다.
- `--here 세션 ID:` 줄은 `--here`로 연결된 세션 ID(사이클 폴더의 `session` 파일)입니다. 세션 상태와는 따로 읽는 값입니다.

### `watch`

화면을 지우고 `ps`를 출력하기를 `-n`초(기본 2초)마다 되풀이합니다. `--count N`이면 N번 출력하고 끝나고, 없으면 Ctrl+C로 끝냅니다.

### `--json`

`ps --json`, `history --json`, `show ... --json`은 API와 같은 JSON을 출력합니다(아래 "웹 대시보드와 API"). 한글은 이스케이프하지 않습니다. `ps --json`의 `source`는 데몬에서 받았으면 `"daemon"`, 직접 읽었으면 `"local"`입니다.

## 웹 대시보드와 API

웹 대시보드가 떠 있으면 `web status`의 주소(`http://127.0.0.1:<port>/`)를 브라우저로 엽니다. 화면은 주소의 해시로 나뉘고, 3초마다 웹 서버의 API를 받아 다시 그립니다. 마지막 갱신 시각, 데이터 출처, 웹 서버 응답 실패 표시가 있습니다. 모든 값은 텍스트로 넣습니다.

| 화면 | 주소 | 내용 |
|---|---|---|
| 하네스별 보기(기본) | `#/` | `/api/status?all=1`로 하네스마다 카드 하나. 카드 머리는 `label`, 경로, 오류. 그 아래 "진행 중" 표(사이클, 상태, 위치, 세션, 에이전트, 마지막 활동, 지금 하는 일, 시작, 걸린 시간), "끝난 사이클" 표(시작, 끝, 걸린 시간, 사이클, 결과)가 시작 시각 최신순이고, 끝난 사이클은 시작 날짜가 바뀌는 곳마다 날짜 줄이 있습니다. 사이클마다 요구사항과 `대상 저장소 (브랜치)`가 사이클 이름 아래에 나옵니다. 사이클 오류는 그 줄에만 오류로 보입니다 |
| 사이클 표 | `#/cycles` | `ps`와 같은 칸(하네스는 `label`, `시작` 칸 포함)과 같은 순서의 표. "끝난 사이클 포함" 체크박스는 이 화면에만 있습니다 |
| 사이클 | `#/cycle?harness=<경로>&cycle=<이름>` | 사이클 이름을 누르면 오는 화면. `/api/cycle`로 `show <하네스> <사이클>`과 같은 내용(요구사항, 대상 저장소, 검토 모드, 검사 명령, 시작, 끝, 걸린 시간, 위치, 피드백, 상태, 세션, 실행 중인 에이전트, 최근 행동, 마지막 보고, 이력)을 보이고, 하네스별 보기로 돌아가는 링크가 있습니다. 링크의 인자는 `encodeURIComponent`로 넣습니다 |

웹 서버의 `/api/status`는 `ps`와 같은 경로로 값을 만듭니다. 같은 설정 폴더의 데몬이 응답하면 데몬의 `/api/status` 응답을 넘기고(`source`가 `"daemon"`), 데몬이 꺼져 있거나 호출이 실패하면 하네스 파일을 직접 읽어 만듭니다(`source`가 `"local"`). 툴바는 `source`에 따라 `데몬에서 받음` 또는 `데몬이 꺼져 있어 하네스 파일을 직접 읽음`을 보여 줍니다. 웹 서버가 응답하지 않으면 `웹 서버 응답 실패: <이유>`를 보여 줍니다.

아래 설명은 사이클 표 화면과 "진행 중" 표의 칸에 해당합니다.

마지막 활동 칸은 시각과 경과 시간(`02:10:53 12초 전`)이고, 칸에 마우스를 올리면 마지막 기록의 에이전트, 도구, 대상이 보입니다. 지금 하는 일 칸은 첫 줄에 설명, 그 아래 작은 회색 글로 대상을 보여 줍니다. 설명이 없거나 대상에 들어 있으면 대상만 한 줄입니다. `last_report`가 있는 사이클은 그 줄 바로 아래에 모든 칸을 합친 줄 하나로 `마지막 보고 (<에이전트> · <시각>) <내용>`을 보여 줍니다. 끝난 사이클도 보입니다.

세션 칸은 첫 줄에 세션 상태, 그 아래 작은 회색 글로 근거(`프로세스 996003 · 02:10:53`)를 보여 줍니다. 알 수 없음이면 근거가 `프로세스 ID 없음 · <시각>`이고, 기록 없음이면 근거 줄이 없습니다.

진행 중인 사이클의 줄은 세션 상태에 따라, 하네스 줄은 오류가 있으면 색으로 구분합니다. 표 위의 범례가 이 네 가지를 보여 줍니다.

| 줄 | 색 |
|---|---|
| 세션이 비정상 종료인 사이클 | 빨강. 세션 칸은 굵게 |
| 세션이 권한 대기나 입력 대기인 사이클 | 노랑 |
| 세션이 사람 차례인 사이클 | 파랑 |
| 오류가 있는 하네스 | 연한 빨강 |

끝난 사이클(`완료`, `중지`)은 세션 상태와 상관없이 색을 넣지 않습니다. `--here`로 연 세션은 사이클이 끝난 뒤에도 살아 있어 계속 사람 차례로 나오기 때문입니다.

API는 모두 `GET`이고 응답은 `application/json; charset=utf-8`입니다. 데몬의 경로입니다.

| 경로 | 응답 |
|---|---|
| `/api/health` | `{"app": "developer-harness-monitor", "pid", "port", "started_at"}` |
| `/api/status` | 전체 값. `?all=1`이면 끝난 사이클 포함 |
| `/api/harness?harness=<하네스>` | 하네스 하나. 끝난 사이클 포함 |
| `/api/cycle?harness=<하네스>&cycle=<사이클>` | 사이클 자세히 |

`<하네스>`는 경로, 이름, 표시 이름, `label` 중 하나입니다. 하네스나 사이클이 없으면 404, 같은 이름의 하네스가 둘 이상이면 409, 필수 인자가 없으면 400이고, 본문은 `{"error": "<설명>"}`입니다. 그 밖의 경로(`/` 포함)는 404입니다.

웹 서버의 경로입니다.

| 경로 | 응답 |
|---|---|
| `/` | 대시보드 HTML(`text/html`) |
| `/api/health` | 데몬과 같은 형식 |
| `/api/status` | 데몬의 `/api/status`와 같은 값. `source`가 `"daemon"` 또는 `"local"`. `?all=1`이면 끝난 사이클 포함 |
| `/api/harness?harness=<하네스>` | 데몬의 `/api/harness`와 같은 값 |
| `/api/cycle?harness=<하네스>&cycle=<사이클>` | 데몬의 `/api/cycle`과 같은 값 |

`/api/harness`와 `/api/cycle`도 같은 설정 폴더의 데몬이 응답하면 데몬의 값을, 아니면 하네스 파일을 직접 읽은 값을 줍니다. 하네스는 먼저 이 설정 폴더의 등록 목록에서 경로 하나로 정한 뒤 데몬에는 절대 경로를 보냅니다. 오류 응답(404, 409, 400)은 데몬과 같습니다. 그 밖의 경로는 404이고 본문은 `{"error": "<설명>"}`입니다. `config.json`을 읽지 못하면 500입니다.

전체 값:

```json
{
  "generated_at": "2026-12-03T01:50:00",
  "source": "daemon",
  "include_finished": false,
  "harnesses": [
    {
      "path": "/home/me/work/penguin-harness",
      "name": "펭귄",
      "title": "개발자 펭귄",
      "label": "개발자 펭귄",
      "error": null,
      "cycles": [
        {
          "name": "harness-status-monitor",
          "task": "설계", "stage": "-", "round": "1", "version": "v1", "state": "작성 중",
          "feedback": {"developer": 0, "human": 0},
          "is_finished": false,
          "started_at": "2026-12-03T01:42:00",
          "ended_at": null,
          "duration_seconds": 480,
          "requirement": "하네스 상태를 한눈에 보는 모니터를 만든다.",
          "error": null,
          "running_agents": [{"agent": "design-agent", "agent_id": "ae33a2f73604f229f", "since": "2026-12-03T01:43:01"}],
          "current_action": {"time": "2026-12-03T01:43:06", "agent": "design-agent", "agent_id": "ae33a2f73604f229f", "event": "tool", "tool": "Bash", "target": "cat cycles/...", "description": "브리프 읽기"},
          "last_report": {"time": "2026-12-03T01:42:30", "agent": "개발자", "event": "turn_end", "report": "설계를 시작합니다."},
          "last_activity": {"time": "2026-12-03T01:43:06", "agent": "design-agent", "event": "tool", "tool": "Bash", "target": "cat cycles/...", "detail": null},
          "idle_seconds": 414,
          "session": {"state": "일하는 중", "pid": 996003, "time": "2026-12-03T01:43:06", "event": "tool", "detail": null, "session_id": "f18f1e57-5f5c-4791-aed7-6282a37a19d3"},
          "session_id": null,
          "options": {"시작일": "2026-12-03", "대상 저장소": "workspace/developer-harness-monitor", "브랜치": "feature/harness-status-monitor"}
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
| `started_at` | 시작 시각. 초까지 쓴 ISO 문자열. 구하는 방법은 "시작 시각과 끝 시각". 구하지 못하면 `null` |
| `ended_at` | 끝난 사이클의 끝 시각. 진행 중이면 `null` |
| `duration_seconds` | 걸린 시간(초). 끝난 사이클은 끝 - 시작, 진행 중은 지금 - 시작. 0 미만이면 0, `started_at`이 `null`이면 `null` |
| `requirement` | `brief.md` 요구사항의 첫 줄. 없으면 `null` |
| `error` | 사이클을 읽지 못한 이유. 정상이면 `null` |
| `running_agents` | `agent_start`가 있고 `agent_stop`이 없는 에이전트. 끝난 사이클은 빈 목록 |
| `current_action` | 마지막 `tool` 항목. 필드는 `time`, `agent`, `agent_id`, `event`, `tool`, `target`, `description`이고 항목에 없는 필드(설명이 없는 옛 기록의 `description` 등)는 `null`. 설명이 문자열이 아니거나 비어 있으면 `null`. 도구 기록이 없거나 끝난 사이클이면 `null` |
| `last_report` | `report`가 비어 있지 않은 문자열인 마지막 항목(`turn_end`, `agent_stop`, `report`). 필드는 `time`, `agent`, `event`, `report`. 없으면 `null`. 끝난 사이클도 값을 가진다 |
| `last_activity` | `activity.log`의 마지막 항목과 `record.md` 수정 시각 중 늦은 것. 필드는 `time`, `agent`, `event`, `tool`, `target`, `detail`이고 항목에 없는 필드는 `null`. `record.md`가 늦으면 `event`가 `"record"`, `target`이 `"record.md 수정"`. 둘 다 없으면 `null` |
| `idle_seconds` | 마지막 활동부터 지난 초. 활동 시각이 미래이면 0, 활동이 없으면 `null` |
| `session` | 세션 상태와 근거. 아래 표 |
| `session_id` | `--here`로 연결된 세션 ID(`session` 파일). 없으면 `null` |
| `options` | `record.md` 옵션. 키는 한국어 그대로 |

| `session` 필드 | 값 |
|---|---|
| `state` | 세션 상태. 아래 "세션 상태 판단 기준"의 아홉 가지 중 하나. 사이클 상태(`완료`, `중지` 포함)와 상관없이 판단한다 |
| `pid`, `time`, `event`, `detail`, `session_id` | 판단에 쓴 기록의 값. `pid`는 기록에 적힌 값이다(알 수 없음이면 `null`이거나 기록에 있던 잘못된 값). 기록 없음이면 모두 `null` |

`session.session_id`는 판단에 쓴 기록을 남긴 Claude Code 세션의 ID이고, 사이클 값의 `session_id`는 `--here`로 연결된 세션의 ID입니다. 둘은 서로 다른 값이고, 같은 세션을 가리킬 수도 다른 세션을 가리킬 수도 있습니다.

하네스 값에서 `error`는 폴더를 읽지 못한 이유이고, 이때 `cycles`는 빈 목록입니다. `label`은 등록한 하네스 사이에서 정한 구분 이름입니다(`/api/status`, `/api/harness`, `/api/cycle`의 `harness` 모두 등록 목록 전체로 계산합니다). 하네스 안의 사이클은 `started_at` 내림차순이고, `started_at`이 `null`인 사이클은 맨 뒤, 시작 시각이 같으면 이름순입니다(`/api/status`, `?all=1`, `/api/harness` 모두).

사이클 하나를 읽지 못하면(파일 읽기 권한이 없거나, `activity.log`가 폴더이거나, `record.md`에 "현재 위치" 줄이 없는 등) 그 사이클의 `error`에 이유(`읽을 수 없습니다: <이유>` 또는 `record.md에 현재 위치가 없습니다`)를 넣습니다. 읽을 수 없는 사이클은 `task`, `stage`, `round`, `version`, `state`가 `"-"`이고 나머지 값은 `null`이거나 빈 값입니다. "현재 위치" 줄만 없으면 읽은 값은 그대로 채웁니다. 하네스 하나나 사이클 하나의 오류는 다른 하네스와 사이클의 결과를 막지 않습니다.

사이클 자세히(`/api/cycle`)는 사이클 값에 `harness`(`path`, `title`, `label`), `history`(이력 마지막 10줄: `time`, `task`, `version`, `action`, `actor`, `content`), `recent_actions`(`activity.log`의 `tool`, `blocked` 항목 마지막 10개)를 더합니다. `recent_actions`의 항목은 `current_action`과 같은 형식입니다.

`last_report`는 `activity.log`만 읽어 만듭니다. 훅이 로그를 돌린 직후에는 마지막 보고가 `activity.log.1`에 있어 `null`로 보일 수 있고, 다음 턴 끝이나 에이전트 끝에 다시 생깁니다.

## 세션 상태 판단 기준

세션 칸과 `session.state`는 하네스의 훅(`.claude/hooks/cycle-activity.py`)이 `activity.log`에 남긴 마지막 기록으로 판단합니다. 기록 사이의 시간으로는 판단하지 않습니다. 모델이 생각하거나 긴 글을 만드는 동안에는 몇 분씩 기록이 없을 수 있기 때문입니다. 기준은 하네스 `cycle`의 `session_state()`와 같고, 상태 이름도 `./cycle status`에 나오는 글과 같습니다. 끝난 사이클(`완료`, `중지`)도 같은 규칙으로 판단합니다.

| 세션 | 마지막 기록 |
|---|---|
| 일하는 중 | 세션 시작, 턴 시작, 도구 호출, 막힌 도구 호출, 에이전트 시작과 끝 |
| 사람 차례 | 턴 끝. 개발자가 답을 마쳐, 사람이 질문에 답하거나 다음 지시를 줄 차례 |
| 권한 대기 | `permission_prompt` 알림 |
| 입력 대기 | `idle_prompt`, `elicitation_dialog` 알림 |
| API 오류 | API 오류로 턴이 끝남 |
| 세션 끝남 | 세션이 닫힘 |
| 비정상 종료 | 세션이 닫힌 기록 없이, 기록에 남은 Claude Code 프로세스가 사라짐(강제 종료 등) |
| 알 수 없음 | 마지막 기록에 Claude Code 프로세스 ID가 없음 |
| 기록 없음 | `activity.log`가 없거나 판단에 쓸 기록이 없음 |

판단 순서:

1. 위 표에 없는 알림(`auth_success` 등)은 건너뛴다. 남은 기록이 없으면 기록 없음.
2. 남은 기록 중 마지막 것을 본다. 세션 끝 기록이면 세션 끝남.
3. 그 기록에 프로세스 ID(`pid`, 양의 정수)가 없으면 알 수 없음.
4. 그 프로세스가 살아 있는 Claude Code가 아니면 비정상 종료.
5. 턴 끝이면 사람 차례, 권한 대기나 입력 대기 알림이면 그 상태, 턴 오류면 API 오류, 그 밖은 일하는 중.

프로세스 확인은 기록된 pid에 시그널 0을 보내 프로세스가 있는지 보고, `/proc/<pid>/comm`이 있으면 그 내용에 `claude`가 들어 있어야 Claude Code로 봅니다. `/proc`이 없는 운영체제(macOS)에서는 살아 있는지만 봅니다. 다른 사용자의 프로세스는 살아 있는 Claude Code로 봅니다. 모니터와 Claude Code가 같은 기계에서 같은 사용자로 돈다고 봅니다.

알아 둘 점:

- 사람이 Esc로 턴을 끊으면 Claude Code가 턴의 끝을 알리지 않아, 다음 입력이나 알림이 올 때까지 일하는 중으로 보입니다.
- 세션이 비정상으로 끝나 `agent_stop`이 남지 않은 에이전트는 진행 중인 사이클에서 계속 실행 중으로 나옵니다. 이때 세션 칸이 비정상 종료로 드러납니다. 끝난 사이클에서는 실행 중인 에이전트를 비웁니다.
- 기록된 pid를 다른 Claude Code 프로세스가 다시 쓰면 끝난 세션이 살아 있는 것으로 보입니다. 좀비가 된 Claude Code 프로세스도 살아 있는 것으로 봅니다. 하네스 `cycle`과 같은 한계입니다.
- 프로세스 ID가 없는 옛 형식의 기록이 마지막이면 알 수 없음입니다.

## 설정 폴더와 파일

설정 폴더 위치는 이 순서로 정합니다.

1. 전역 옵션 `--config-dir <폴더>`
2. 환경 변수 `DEVELOPER_HARNESS_MONITOR_HOME`
3. `~/.developer-harness-monitor`

`add`, `remove`, `config`, `daemon start`, `daemon run`, `web start`, `web run`이 폴더가 없으면 만듭니다. 읽기만 하는 명령은 폴더를 만들지 않고 빈 설정으로 봅니다.

| 파일 | 내용 | 쓰는 쪽 |
|---|---|---|
| `config.json` | `{"port": 8765, "web_port": 8766, "harnesses": ["/절대/경로", ...], "log_max_bytes": 1048576, "log_backup_count": 3}`. 없는 키는 기본값. 모르는 키는 읽을 때 무시하고, 다음에 설정을 쓸 때 파일에서 빠진다 | `add`, `remove`, `config` |
| `daemon.json` | `{"pid", "host", "port", "started_at", "config_dir"}`. 데몬이 실제로 연 포트 | 데몬. 끝날 때 지운다 |
| `daemon.log` | 데몬 시작과 끝, 오류 응답, 처리하지 못한 예외 | 데몬 |
| `daemon.log.1` … `daemon.log.N` | 돌린 옛 로그. 번호가 클수록 오래됨. `N`은 `log_backup_count` | 데몬 |
| `web.json` | `{"pid", "host", "port", "started_at", "config_dir"}`. 웹 서버가 실제로 연 포트 | 웹 서버. 끝날 때 지운다 |
| `web.log`, `web.log.1` … `web.log.N` | 웹 서버 시작과 끝, 오류 응답, 처리하지 못한 예외. 돌리는 방식은 `daemon.log`와 같다 | 웹 서버 |

```bash
developer-harness-monitor config                      # 설정 보기
developer-harness-monitor config --port 9000          # 데몬 포트
developer-harness-monitor config --web-port 9100      # 웹 대시보드 포트(0~65535)
developer-harness-monitor config --log-max-bytes 2097152 --log-backup-count 5   # 로그 한도(바이트)와 보관 개수, 둘 다 1 이상
```

데몬은 요청마다 `config.json`을 다시 읽습니다. 하네스 등록과 등록 빼기는 데몬을 다시 띄우지 않아도 다음 요청부터 반영됩니다. 포트와 로그 설정은 `daemon stop` 뒤 `daemon start`로, 웹 대시보드는 `web stop` 뒤 `web start`로 다시 띄워야 반영됩니다. `config.json`의 로그 설정이 1 이상의 정수가 아니면 `daemon start`, `daemon run`, `web start`, `web run`이 1로 끝나고 원인을 보여 줍니다. `config.json`은 임시 파일에 쓴 뒤 바꿔 넣으므로 데몬이 쓰는 도중의 파일을 읽지 않습니다.

## 읽는 하네스 파일

모니터는 하네스 폴더의 아래 파일을 읽기만 합니다. 쓰거나 지우거나 만들지 않습니다.

| 파일 | 읽는 것 |
|---|---|
| `harness.local.json` | `name` 값. JSON이 깨졌거나 `name`이 없으면 이름 없음 |
| `cycles/<사이클>/record.md` | 옵션, 현재 위치, 이력. `record.md`가 있는 폴더가 사이클이다 |
| `cycles/<사이클>/activity.log` | 한 줄에 JSON 하나인 활동 기록. `time`, `event`, `agent`, `agent_id`, `tool`, `target`, `description`, `report`, `detail`, `session_id`, `pid`를 읽는다. 디코딩되지 않는 줄(UTF-8이 아닌 바이트가 든 줄), JSON으로 읽히지 않는 줄(훅이 쓰는 중인 마지막 줄 등), `time`이나 `event`가 없는 줄은 건너뛴다 |
| `cycles/<사이클>/session` | `--here`로 연결된 세션 ID |
| `cycles/<사이클>/brief.md` | `## 요구사항` 다음 첫 줄 |

`activity.log`는 줄(`\n` 바이트)마다 UTF-8로 엄격하게 디코딩합니다. 깨진 바이트는 그 줄에만 머물고, 훅이 쓰는 중이라 한글 글자의 바이트 가운데에서 잘린 마지막 줄도 건너뛰는 줄 하나로 끝납니다. 나머지 줄은 항목으로 읽힙니다. 모니터는 훅의 잠금(`activity.lock`)을 잡지 않고 돌리는 중에도 읽습니다. 훅이 `activity.log`를 `.1`로 미는 순간에 읽으면 그 한 번은 기록이 없는 것으로 보일 수 있고(세션 칸이 `기록 없음`), 다음 읽기에 돌아옵니다. 파일이 없는 경우 말고 파일을 읽지 못하면(폴더이거나 권한이 없는 경우) 그 사이클의 `error`가 됩니다.

하네스 밖에서는 세션 상태를 판단하려고 `activity.log`에 기록된 pid의 `/proc/<pid>/comm`을 읽기만 합니다.

하네스 파일의 형식과 세션 상태 판단 규칙에 기대는 코드는 `developer_harness_monitor/harness_files.py`와 `developer_harness_monitor/processes.py`에만 있습니다. 하네스의 형식이나 규칙이 바뀌면 이 두 파일을 고칩니다.

## 코드 구성

```
developer-harness-monitor    실행 파일
install                      설치 실행 파일
uninstall                    설치한 위치를 지우는 실행 파일
developer_harness_monitor/
  harness_files.py           하네스 파일 읽기, 세션 상태 판단
  processes.py               기록된 프로세스가 살아 있는 Claude Code인지 확인
  snapshot.py                하네스들의 상태를 JSON 값으로 모으기
  config.py                  설정 폴더, config.json과 서비스 정보 파일(daemon.json, web.json)
  service.py                 데몬과 웹이 함께 쓰는 HTTP 서버 기반, 시작, 중지, 상태 확인, 로그
  daemon.py                  JSON API 경로(`/api/status` 등)와 데몬 명령
  data_source.py             데몬 API를 먼저 쓰고 실패하면 하네스 파일을 직접 읽기
  web.py                     대시보드(`/`)와 `/api/status`, `/api/harness`, `/api/cycle`을 제공하는 웹 서버
  dashboard.html             웹 대시보드 화면
  cli.py                     명령, 표 출력
  installer.py               작업 트리를 다른 위치에 복사해 설치
  uninstaller.py             설치한 위치, 서비스, PATH의 링크 지우기
tests/                       unittest 테스트와 도우미(support.py)
```

## 테스트 실행

저장소 루트에서 실행합니다.

```bash
python3 -m unittest discover -s tests
```

테스트는 임시 폴더에 가짜 하네스와 설정 폴더를 만들고, 자식 프로세스의 `HOME`과 `DEVELOPER_HARNESS_MONITOR_HOME`도 임시 폴더로 둡니다. 사용자의 `~/.developer-harness-monitor`와 데몬에 닿지 않습니다. 데몬과 웹 테스트는 `--port 0`으로 빈 포트를 쓰고, 로그 테스트는 수백 바이트의 작은 한도로 데몬을 띄워 돌리기를 확인하며, 끝나면 띄운 데몬과 웹 서버를 모두 끝냅니다. 세션 상태 테스트는 `sleep`하는 Python 프로세스를 직접 띄우고(일부는 `claude`라는 이름의 심볼릭 링크로 띄워 Claude Code로 보이게 함), 테스트가 끝날 때 모두 끝냅니다. 터미널 출력의 자르기 테스트는 가상 터미널(pty)을 씁니다. 응답하지 않는 데몬 테스트는 Linux에서만 돌고, `daemon stop`의 5초 대기 때문에 몇 초 걸립니다. 설치 테스트는 저장소의 실행 파일과 패키지를 임시 폴더에 복사한 가짜 원본으로 임시 위치에 설치하며 `~/.local/share`에 쓰지 않습니다. 지우기 테스트도 임시 HOME과 임시 PATH 폴더만 써서 `~/.local/bin`과 실제 설치 위치를 보지 않습니다. 동시 읽기 테스트는 훅처럼 `activity.log`에 한글 줄을 쓰고 돌리는 스레드와 `build_status` 반복 읽기를 2초 동안 함께 돌립니다. 읽기 권한을 빼는 테스트는 root로 돌면 건너뜁니다.
