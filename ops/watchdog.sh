#!/usr/bin/env bash
# 야간 실행 감시자(LLM 아님). ops/night-run.md §8.
# - orch가 멈춰 있으면 이어서 하라고 보낸다.
# - Gemini 5시간 한도가 바닥이면 초기화 시각까지 기다렸다가 orch를 깨운다.
# - Claude 코더가 사용 한도로 멈췄으면 30분마다 "이어서" 프롬프트를 보낸다.
# - ops/DONE 또는 ops/STOP이 생기면 끝난다.
cd "$(dirname "$0")/.." || exit 1
LOG=ops/watchdog.log
INTERVAL=600                 # 기본 확인 간격 10분
CODER_RETRY=1800             # 한도 걸린 코더 재시도 간격 30분
GEMINI_MIN_5H=3              # 5시간 잔량이 이 % 이하이면 초기화까지 대기
LIMIT_RE='usage limit|limit reached|hit your .*limit|rate.?limit|quota|resource_exhausted|\b429\b|limit will reset|resets? at'

log() { echo "$(date '+%F %T') $*" | tee -a "$LOG"; }

status_of() {  # $1 = 에이전트 이름 → idle/working/blocked/done/unknown/(빈값)
  herdr agent get "$1" 2>/dev/null | grep -o '"agent_status":"[a-z]*"' | head -1 | cut -d'"' -f4
}

limited() {    # $1 = 에이전트 이름. 화면 끝부분에 한도 메시지가 있으면 0
  herdr agent read "$1" --source recent-unwrapped --lines 25 2>/dev/null | grep -qiE "$LIMIT_RE"
}

gemini_5h() {  # "잔량% 초기화시각" 출력
  agy usage 2>/dev/null | awk -F'\t' '/Gemini/ && /Five Hour/ {gsub("%","",$3); print $3, $4}'
}

resume_orch() {
  herdr agent prompt orch "ops/night-run.md를 처음부터 다시 읽고, docs/tasks.md·ops/night-log.md·git 상태에서 현재 상황을 파악해 루프를 이어서 진행하라. 직전에 reviewer나 coder에게 보낸 요청이 한도로 끊겼을 수 있으니 결과 파일과 커밋이 실제로 있는지 확인하고, 없으면 다시 보내라. 멈춤 조건에 해당하면 아침 보고를 쓰고 ops/DONE을 만들어라." >/dev/null 2>&1
}

log "watchdog 시작"
while true; do
  if [ -f ops/DONE ] || [ -f ops/STOP ]; then log "DONE/STOP 발견, 종료"; exit 0; fi

  # 1) Gemini 5시간 한도: 바닥이면 초기화 시각 + 2분까지 잔다
  read -r g_left g_reset <<<"$(gemini_5h)"
  if [ -n "$g_left" ] && [ "$g_left" -le "$GEMINI_MIN_5H" ] && [ -n "$g_reset" ]; then
    now=$(date +%s); until_ts=$(( $(date -d "$g_reset" +%s) + 120 ))
    if [ "$until_ts" -gt "$now" ]; then
      log "Gemini 5시간 잔량 ${g_left}% → ${g_reset}까지 대기 ($(( (until_ts-now)/60 ))분)"
      sleep $(( until_ts - now ))
      log "Gemini 초기화 → orch 재개"
      resume_orch
      continue
    fi
  fi

  # 2) Claude 코더: 한도로 멈췄으면 30분마다 이어서 하라고 보낸다
  for name in $(herdr agent list 2>/dev/null | grep -o '"name":"coder-[a-z0-9-]*"' | cut -d'"' -f4); do
    st=$(status_of "$name"); mark="ops/.limit-$name"
    if { [ "$st" = "idle" ] || [ "$st" = "done" ] || [ "$st" = "unknown" ]; } && limited "$name"; then
      now=$(date +%s); first=$(cat "$mark" 2>/dev/null || echo "$now"); [ -f "$mark" ] || echo "$now" > "$mark"
      last=$(cat "$mark.last" 2>/dev/null || echo 0)
      if [ $(( now - last )) -ge "$CODER_RETRY" ] && [ $(( now - first )) -ge "$CODER_RETRY" ]; then
        log "$name 한도 상태 감지($(( (now-first)/60 ))분째) → 이어서 프롬프트"
        herdr agent prompt "$name" "사용 한도로 작업이 끊겼다면 워크트리와 git 상태를 확인하고 이어서 끝내라. 이미 끝났다면 아무것도 하지 말고 '완료'라고만 답하라." >/dev/null 2>&1
        echo "$now" > "$mark.last"
      fi
    else
      rm -f "$mark" "$mark.last"
    fi
  done

  # 3) orch: 한가하면(멈췄으면) 이어서 하라고 보낸다
  st=$(status_of orch)
  if [ "$st" = "idle" ] || [ "$st" = "done" ]; then
    log "orch=$st → 이어서 진행 프롬프트"
    resume_orch
  elif [ "$st" = "blocked" ]; then
    log "orch=blocked → 승인 창일 수 있음. 답하지 않음(아침 확인)"
  else
    log "orch=${st:-없음}, Gemini 5h=${g_left:-?}%"
  fi
  sleep "$INTERVAL"
done
