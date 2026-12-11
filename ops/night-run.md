# 야간 자동 실행 런북

> 2026-12-12 사용자 결정. 오케스트레이터(orch)는 매번 이 파일을 처음부터 읽고 따른다. 상태는 기억하지 말고 파일(`docs/tasks.md`, `ops/night-log.md`, git)에서 읽는다.

## 1. 역할
| 이름 | 에이전트 | 위치 | 하는 일 |
|---|---|---|---|
| `orch` | agy, Gemini 4 Neon xhigh, `--mode auto` | 메인 체크아웃 `C:\Users\guszh\uz_agents` (브랜치 `night/2026-12-12`) | 작업 고르기, 워크트리·코더 pane 만들기, 리뷰 요청, 병합, 정리, 기록. **spec·코드를 직접 쓰지 않는다** |
| `coder-T-xx` | Claude Opus, effort high, `--permission-mode auto` | 작업마다 새 워크트리 `.worktrees/T-xx` (브랜치 `task/T-xx`) | spec·픽스처 작성, 작업 브랜치에 커밋 |
| `reviewer` | agy, Gemini 4 Neon xhigh, `--mode auto` | 메인 체크아웃 | 검토만. 결과는 `ops/reviews/T-xx-rN.md`. 다른 파일은 고치지 않는다 |
| `watchdog` | 셸 스크립트 `ops/watchdog.sh` | 메인 체크아웃 | orch가 멈춰 있으면 10분마다 "이어서 진행" 프롬프트 |

## 2. 이번 밤의 범위
- `docs/tasks.md` 0단계 T-01~T-07만 한다. spec 작성, 실제 공지 스냅샷, 기대 판정값.
- **구현 코드는 쓰지 않는다.** spec이 사용자 승인(Approved)을 받기 전이기 때문이다.
- spec 상태는 리뷰를 통과해도 `Draft`로 둔다. 승인은 아침에 사용자가 한다.

## 3. 루프 (orch)
매 회차 다음을 반복한다.

1. **멈춤 조건 확인(§6).** 해당하면 §7 아침 보고를 쓰고 `ops/DONE`을 만든 뒤 끝낸다.
2. **진행 중 작업 확인.** `herdr agent list`로 `coder-*`, `reviewer` 상태를 본다.
   - 코더가 `idle`/`done`이고 작업 브랜치에 새 커밋이 있으면 → 4단계(리뷰)로.
   - 코더가 `blocked`면 → `herdr agent read`로 확인한다. 권한·질문 창이면 답하지 않는다. `ops/night-log.md`에 적고, 그 작업을 `사용자 확인 필요`로 둔 뒤 코더를 정리(§5)한다.
   - 화면에 사용 한도 메시지가 보이면 → 코더를 닫지 말고 그대로 둔다. 재개는 watchdog이 맡는다(§8). orch는 다른 작업을 계속한다. 그 작업은 tasks.md에 `한도 대기 (coder-t-xx)`로 적는다.
3. **새 작업 띄우기(병렬).** 동시에 도는 코더가 **3개 미만**이면, tasks.md에서 의존이 모두 `완료` 또는 `리뷰 PASS`이고 상태가 `할 일`인 작업을 고른다. 서로 같은 파일을 고치지 않는 작업만 동시에 띄운다. 작업마다:
   ```bash
   git worktree add .worktrees/T-xx -b task/T-xx night/2026-12-12
   herdr pane split <reviewer-pane> --direction down --cwd "C:/Users/guszh/uz_agents/.worktrees/T-xx" --no-focus
   herdr agent start coder-t-xx --kind claude --pane <새 pane> -- --model opus --effort high --permission-mode auto
   herdr agent prompt coder-t-xx "<§4 코더 지시문>"
   ```
   tasks.md 상태를 `진행 중 (coder-t-xx)`로 바꾸고 커밋한다.
4. **리뷰.** 코더가 끝난 작업을 reviewer에게 보낸다(한 번에 하나, reviewer가 `idle`일 때).
   ```bash
   herdr agent prompt reviewer "ops/prompts/reviewer.md에 따라 T-xx 리뷰 N회차를 하라. 워크트리: .worktrees/T-xx, 비교 기준: night/2026-12-12" --wait --timeout 3600000
   ```
   - 판정 `PASS` → 5단계(병합)로.
   - 판정 `FIX` 이고 N < 3 → 리뷰 파일 경로를 코더에게 보내 고치게 하고, 끝나면 N+1회차로 다시 리뷰한다.
   - 판정 `FIX` 이고 이미 3회차면(수정 2번 뒤에도 안 끝남) → `사용자 확인 필요`. 그래도 작업물은 병합해 둔다(아침에 볼 수 있게).
5. **병합·정리.** 메인 체크아웃에서 실행한다.
   ```bash
   git merge --no-ff task/T-xx -m "merge T-xx"
   herdr pane close <코더 pane>          # orch가 만든 pane만
   git worktree remove .worktrees/T-xx
   git branch -d task/T-xx
   ```
   충돌이 나면 `git merge --abort` 후 `사용자 확인 필요`로 두고, 워크트리는 남겨 둔다(아침에 확인).
   tasks.md 상태를 `리뷰 PASS (승인 대기)`나 `사용자 확인 필요`로 바꾸고, `ops/night-log.md`에 한 줄 적고 커밋한다.
6. 1로 돌아간다. 할 일이 없고 진행 중 작업만 있으면 `herdr agent wait <코더> --timeout 1800000`으로 기다린다.

- 참고: 이 PC의 셸은 Git Bash다. `/clear` 같은 슬래시 명령을 herdr로 보낼 때는 앞에 `MSYS_NO_PATHCONV=1`을 붙인다(안 붙이면 경로로 바뀐다).
- 이번 밤의 배치: 워크스페이스 `w7`, orch = `w7:p1`, reviewer = `w7:p2`(에이전트 이름 `reviewer`), watchdog = `w7:p3`. 코더 pane은 `w7:p2` 아래로 나눈다.

## 4. 코더 지시문 (orch가 작업마다 채워 보낸다)
```
너는 uz_agents의 coder다. AGENTS.md를 따른다. 지금 워크트리는 .worktrees/T-xx, 브랜치는 task/T-xx다.
작업: T-xx <작업 이름> (docs/tasks.md 참고).
- spec 작성이면 docs/specs/_template.md 틀과 ADR-0004 표기 규칙(EARS=REQ, 결정표=DT, Given/When/Then=AC)을 따른다. 근거는 docs/intent.md, docs/constitution.md, docs/decisions/, 필요하면 docs/research/problem-definition-v4.md(지금 설계와 다른 결정이 있음, intent §6 확인).
- 상태는 Draft로 두고 변경 이력에 "coder(Claude)"로 적는다. 150~300줄.
- 이 작업의 파일만 고친다. docs/tasks.md, ops/는 고치지 않는다. 용어집에 넣을 말은 spec의 '열린 질문'에 적는다.
- 확신이 없는 사실(법 조문, 우즈벡어 번역, 공지 내용)은 지어내지 말고 '열린 질문'에 적는다.
- 큰 단계(절 하나)를 끝낼 때마다 "T-xx: wip ..." 커밋을 남긴다. 사용 한도로 끊겨도 이어서 할 수 있게 하기 위해서다.
- 끝나면 작업 브랜치에 커밋한다(push 금지). 메시지는 영어로 "T-xx: ..." 형식.
- 리뷰 파일(ops/reviews/T-xx-rN.md)을 받으면 지적마다 고치거나, 고치지 않는 이유를 '열린 질문'에 적고 다시 커밋한다.
```

## 5. 금지
- push, 배포, 원격 저장소 설정, 비밀값 사용.
- 다른 herdr 워크스페이스(portpolio, DT_process 등)와 orch가 만들지 않은 pane을 건드리는 것.
- 승인·권한 창에 대신 답하는 것.
- `docs/research/` 수정, spec 상태를 Approved로 바꾸는 것.
- 외부 접속은 T-07의 gov.uz 공지 원문 받기만 허용한다.

## 6. 멈춤 조건 (하나라도 해당하면 멈춤)
1. T-01~T-07이 모두 `리뷰 PASS (승인 대기)` 또는 `사용자 확인 필요`.
2. 남은 `할 일`이 모두 `사용자 확인 필요`인 작업에 의존해 시작할 수 없음.
3. `agy usage`에서 Gemini 주간 잔량이 **30% 미만**.
4. `ops/STOP` 파일이 있음(사용자가 수동으로 멈출 때).

멈출 때는 진행 중인 코더가 끝나기를 기다렸다가 §3-5로 정리하고, 남은 워크트리가 없게 한다(충돌로 남긴 것은 예외, 보고서에 적음).

## 7. 아침 보고 `ops/morning-report.md`
- 작업별 결과 표: ID, 결과(리뷰 PASS / 사용자 확인 필요 / 실패), 리뷰 회차, 한 줄 요약, 리뷰 파일 링크
- 사용자가 승인할 spec 목록과 각 spec의 '열린 질문' 모음
- 남은 워크트리·브랜치(있으면 이유)
- 사용량: 시작·끝의 `agy usage`, 코더가 한도에 걸린 횟수
- 마지막에 커밋하고 `ops/DONE` 생성

## 8. 사용 한도 가드레일
한도에 걸려도 초기화되면 저절로 이어지게 한다. 감시는 LLM이 아닌 `ops/watchdog.sh`가 한다. orch도 agy라 Gemini 한도에 같이 걸리기 때문이다.

| 상황 | 감지 | 대응 |
|---|---|---|
| Gemini 5시간 한도 (orch·reviewer 멈춤) | `agy usage`의 5시간 잔량 ≤ 3% | 표시된 초기화 시각 + 2분까지 잠든다 → orch에게 "상태 파일을 다시 읽고 이어서 하라" |
| Claude 사용 한도 (코더 멈춤) | 코더 화면 끝 25줄에 한도 메시지 | 처음 본 뒤 30분부터 30분마다 "끊겼으면 이어서, 끝났으면 '완료'만" 프롬프트. 코더 pane과 워크트리는 그대로 둔다 |
| orch가 할 일 중에 멈춤(턴이 끝나 버림) | orch 상태가 idle/done | 10분마다 "이어서 진행" 프롬프트 |
| Gemini 주간 한도 | `agy usage` 주간 잔량 < 30% | §6-3 멈춤 조건으로 orch가 정리하고 끝낸다 |
| 승인·질문 창 (blocked) | herdr 상태 blocked | 답하지 않는다. 로그에 남기고 아침에 사용자가 본다 |

재개가 안전한 이유:
- 모든 상태가 파일(tasks.md, night-log.md, 리뷰 파일)과 git(작업 브랜치, wip 커밋)에 있다. orch는 기억에 기대지 않고 매번 다시 읽는다.
- 재개 프롬프트는 "이미 끝났으면 아무것도 하지 말라"를 포함해, 잘못 감지돼도 일을 두 번 하지 않는다.
- orch는 재개 때 직전 요청(리뷰·코더 지시)의 결과 파일·커밋이 실제로 있는지 확인하고, 없으면 다시 보낸다.

watchdog 기록은 `ops/watchdog.log`에 남는다.
