# 야간 자동 실행 런북 (1단계: 구현 T-10~T-17)

> 2026-12-13 사용자 결정 (0단계 T-01~T-07 완료·Approved·`main` 병합). 오케스트레이터(orch)는 매번 이 파일을 처음부터 읽고 따른다. 상태는 기억하지 말고 파일(`docs/tasks.md`, `ops/night-log.md`, git)에서 읽는다.

## 1. 역할
| 이름 | 에이전트 | 위치 | 하는 일 |
|---|---|---|---|
| `orch` | agy, Gemini 4 Neon xhigh, `--mode auto` | 메인 체크아웃 `C:\Users\guszh\uz_agents` (브랜치 `night/2026-12-14`) | 작업 고르기, 워크트리·코더 pane 만들기, 리뷰 요청, 병합·회귀 테스트, 정리, 기록. **구현 코드를 직접 쓰지 않는다** |
| `coder-t-1x` | Claude Opus, effort high, `--permission-mode auto` | 작업마다 새 워크트리 `.worktrees/T-1x` (브랜치 `task/T-1x`) | Approved spec 기반 테스트·코드 작성, 로컬 테스트 통과 확인 후 작업 브랜치에 커밋 |
| `reviewer` | agy, Gemini 4 Neon xhigh, `--mode auto` | 메인 체크아웃 | 검토만. 결과는 `ops/reviews/T-1x-rN.md`. 다른 파일은 고치지 않는다 |
| `watchdog` | 셸 스크립트 `ops/watchdog.sh` | 메인 체크아웃 (`w7:p3`) | orch가 멈춰 있으면 10분마다 "이어서 진행" 프롬프트, 한도 감지·복구 |

## 2. 이번 밤의 범위
- `docs/tasks.md` 1단계 구현 `T-10`~`T-17`만 한다(`Approved`된 `000`~`050` spec 기준).
- `Approved`된 spec과 `docs/research/`는 임의로 고치지 않는다. 스펙 결함이나 모순을 발견하면 구현을 지어내지 말고 `사용자 확인 필요`로 남긴다.
- 테스트에는 spec ID를 반드시 단다: pytest `@pytest.mark.spec("DT-020-07")`, vitest는 테스트 이름에 ID 포함. 코어 spec(`010`~`030`)의 DT·AC는 모두 테스트가 있어야 한다.

## 3. 자정 시작 절차 (2026-12-14 00:00 KST)
1. `ops/DONE` 삭제(`ops/STOP` 있으면 즉시 중단).
2. `agy usage` 확인(Gemini 주간 10% 미만이면 중단) 후 `ops/night-log.md`에 1단계 시작 기록.
3. `main`에서 `git checkout -b night/2026-12-14 main` 생성.
4. `reviewer`(`w7:p2`) 컨텍스트를 `/clear`로 비움.
5. `w7:p3`에서 `& 'C:\Program Files\Git\bin\bash.exe' ops/watchdog.sh`로 watchdog 재가동(`bash`는 WSL로 연결되므로 반드시 Git Bash 경로 사용).
6. 아래 루프 시작(첫 작업 `T-10`).

## 4. 루프 (orch)
매 회차 다음을 반복한다.

1. **멈춤 조건 확인(§7).** 해당하면 §8 아침 보고를 쓰고 `ops/DONE`을 만든 뒤 끝낸다.
2. **진행 중 작업 확인.** `herdr agent list`로 `coder-*`, `reviewer` 상태를 본다.
   - 코더가 `idle`/`done`이고 작업 브랜치에 새 커밋이 있으면 → 4단계(리뷰)로.
   - 코더가 `blocked`면 → `herdr agent read`로 확인한다. 권한·질문 창이면 답하지 않는다. `ops/night-log.md`에 적고, 그 작업을 `사용자 확인 필요`로 둔 뒤 코더를 정리한다.
   - 화면에 사용 한도 메시지가 보이면 → 코더를 닫지 말고 그대로 둔다. 재개는 watchdog이 맡는다(§9). `tasks.md`에 `한도 대기 (coder-t-1x)`로 적고 다른 작업을 계속한다.
3. **새 작업 띄우기(병렬, 최대 3개).** 동시에 도는 코더가 **3개 미만**이면, `docs/tasks.md`에서 의존이 모두 `완료`이고 상태가 `할 일`인 작업을 고른다. 서로 같은 파일을 고치지 않는 작업만 동시에 띄운다.
   - 예상 파도: `T-10`(단독) → `T-11`·`T-12`(2병렬) → `T-13`·`T-14`(2병렬) + `T-12`·`T-14` 완료 즉시 `T-15` → `T-16`·`T-17`(2병렬).
   - 작업마다:
     ```
     git worktree add .worktrees/T-1x -b task/T-1x night/2026-12-14
     herdr pane split <기준 pane> --direction right|down --cwd "C:/Users/guszh/uz_agents/.worktrees/T-1x" --no-focus
     herdr agent start coder-t-1x --kind claude --pane <새 pane> '--' --model opus --effort high --permission-mode auto
     herdr agent prompt coder-t-1x '<§5 코더 지시문>' --wait --timeout 1800000
     ```
   - `docs/tasks.md` 상태를 `진행 중 (coder-t-1x)`로 바꾸고 커밋한다.
4. **리뷰.** 코더가 끝난 작업을 `reviewer`에게 보낸다(한 번에 하나, `reviewer`가 `idle`/`done`일 때). 작업이 바뀔 때 필요하면 `/clear`를 보낸다.
   - 프롬프트에 변경 파일 목록과 `pytest`/`vitest`/`ruff` 실행 결과를 함께 전달한다(단, `.git/` 내부 직접 읽기 금지).
   - 판정 `PASS` → 5단계(병합·회귀 검증)로.
   - 판정 `FIX` 이고 N < 3 → 리뷰 파일 절대 경로(`C:/Users/guszh/uz_agents/ops/reviews/T-1x-rN.md`)를 코더에게 보내 고치고 테스트 재통과 후 커밋하게 한 뒤 N+1회차 리뷰.
   - 판정 `FIX` 이고 이미 3회차면 → `사용자 확인 필요`. 작업물은 병합(충돌 시 미병합)해 아침에 볼 수 있게 둔다.
5. **병합·회귀 테스트·정리.** 메인 체크아웃(`night/2026-12-14`)에서 실행한다.
   ```
   git merge --no-ff task/T-1x -m "merge T-1x"
   ```
   - 충돌이 나면 `git merge --abort` 후 `사용자 확인 필요`로 두고 워크트리를 남겨 둔다.
   - 병합 성공 후 메인 체크아웃에서 **전체 회귀 테스트**(`backend` 있으면 `uv run pytest`·`uv run ruff check`, `web` 있으면 `npm.cmd test`·`npm.cmd run build` — PowerShell 실행 정책 때문에 `npm` 대신 `npm.cmd` 사용)를 돌린다.
     - 실패하면 원인을 `ops/night-log.md`에 적고, `git reset --hard HEAD~1`로 병합을 되돌린 뒤 해당 코더에게 회귀 수정 요청(최대 1회; 재실패 시 `사용자 확인 필요`).
   - 통과하면:
     ```
     herdr pane close <코더 pane>          # orch가 만든 pane만
     git worktree remove .worktrees/T-1x
     git branch -d task/T-1x
     ```
   - `docs/tasks.md` 상태를 `완료 (리뷰 PASS)`(또는 `사용자 확인 필요`)로 바꾸고 `ops/night-log.md`에 한 줄 적으며, 코더가 보고한 주요 설계·기술 트레이드오프(선택·이유·대안)를 `docs/decisions/0005-implementation-decisions.md`에 누적한 뒤 커밋한다.
6. 1로 돌아간다. 할 일이 없고 진행 중 작업만 있으면 백그라운드 `--wait` 알림을 기다린다.

- 이번 밤의 배치: 워크스페이스 `w7`, `orch` = `w7:p1`, `reviewer` = `w7:p2`, `watchdog` = `w7:p3`. 코더 pane은 `w7:p2` 아래로 나눈다.

## 5. 코더 지시문 템플릿 (1단계 구현용)
```
너는 uz_agents의 coder다. AGENTS.md와 docs/constitution.md를 따른다. 지금 워크트리는 .worktrees/T-1x, 브랜치는 task/T-1x다.
작업: T-1x <작업 이름> (docs/tasks.md 및 해당 Approved spec 참고).
- 반드시 해당 Approved spec(docs/specs/NNN-*.md)과 docs/contracts/ 계약을 1:1로 구현한다. 스펙 파일과 docs/research/, docs/tasks.md, ops/는 고치지 않는다.
- 이 작업의 담당 디렉터리·파일만 고친다(병렬 작업과 충돌 방지).
- 모든 날짜 계산은 주입된 Clock(BusinessClock / RealClock)만 쓰고 date.today()·datetime.now()·Date.now()·new Date()를 직접 부르지 않는다.
- backend/app/rules/는 backend/app/llm/·DB·Clock을 import하지 않는다. 비밀값은 코드·테스트·커밋에 넣지 않는다.
- 테스트를 반드시 작성하고 spec ID를 단다(pytest: @pytest.mark.spec("DT-..."), vitest: 테스트 이름에 ID 포함). 외부 API(gov.uz, Qwen, Telegram)는 mock·로컬 픽스처만 쓴다.
- 큰 단계마다 "T-1x: wip ..." 커밋을 남긴다. 최종 커밋 전 반드시 워크트리 안에서 pytest / ruff / vitest(PowerShell에서는 npm.cmd 사용)를 실행해 모두 통과함을 확인하고 영문 커밋("T-1x: ...")으로 마무리한다(push 금지). 최종 커밋 본문과 완료 요약에는 구현 중 내린 주요 기술 선택과 이유(트레이드오프·대안)를 짧게 남긴다.
- 리뷰 파일(C:/Users/guszh/uz_agents/ops/reviews/T-1x-rN.md)을 받으면 지적마다 고치고 테스트를 다시 통과시킨 뒤 커밋한다.
```

## 6. 금지
- push, 배포, 원격 저장소 설정, 실제 비밀값(Qwen 키, 봇 토큰, DB URL) 사용·커밋.
- 다른 herdr 워크스페이스(`w3`, `w4`, `w5` 등)와 orch가 만들지 않은 pane을 건드리는 것.
- 승인·권한 창에 대신 답하는 것.
- `docs/research/` 및 `Approved` spec 임의 수정.
- 테스트·구현 중 실제 외부 API(gov.uz, Qwen, Telegram, Supabase) 라이브 호출. *(패키지 설치용 PyPI `uv`/`pip`와 `npm`만 허용한다.)*

## 7. 멈춤 조건 (하나라도 해당하면 멈춤)
1. `T-10`~`T-17`이 모두 `완료 (리뷰 PASS)` 또는 `사용자 확인 필요`.
2. 남은 `할 일`이 모두 `사용자 확인 필요`인 작업에 의존해 시작할 수 없음.
3. `agy usage`에서 Gemini 주간 잔량이 **10% 미만**.
4. `ops/STOP` 파일이 있음(사용자가 수동으로 멈출 때).

멈출 때는 진행 중인 코더가 끝나기를 기다렸다가 정리하고, 남은 워크트리가 없게 한다(충돌로 남긴 것은 예외, 보고서에 적음).

## 8. 아침 보고 `ops/morning-report-2026-12-14.md`
- 작업별 결과 표: ID, 결과(`완료 (리뷰 PASS)` / `사용자 확인 필요` / `실패`), 리뷰 회차, 테스트 결과, 한 줄 요약, 리뷰 파일 링크
- 최종 전체 회귀 테스트 결과(`pytest` 통과 수, `ruff` 상태, `vitest` 통과 수, `web` 빌드, `docs/contracts/` 스냅샷 일치 여부)
- `사용자 확인 필요` 항목 또는 구현 중 발견된 스펙·환경 확인 사항
- 남은 워크트리·브랜치(있으면 이유)
- 사용량: 시작·끝의 `agy usage`, 코더가 한도에 걸린 횟수
- 마지막에 커밋하고 `ops/DONE` 생성

## 9. 사용 한도 가드레일 (`ops/watchdog.sh`)
- Gemini 5시간 잔량 ≤ 3% → 초기화 시각 + 2분까지 대기 후 `orch` 재개.
- Claude 코더 한도 감지 → 30분마다 재개 프롬프트(워크트리·pane 유지).
- `orch` idle/done → 10분마다 재개 프롬프트.
- Gemini 주간 잔량 < 10% → §7-3 멈춤 조건으로 정리·종료.
- `blocked` → 답하지 않고 로그 기록.
