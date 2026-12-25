#!/bin/bash
# ダッシュボードの更新（denya の Mac、launchd com.denya.ppt-dashboard: 22:05 / 23:50 / 08:30）
#   BOPS は二次認証必須で GitHub Actions からログインできないため、2026-12-25 から本機で実行する。
#   専用 clone（~/.local/share/bops-ppt-dashboard/repo）の中で動く。普段の作業コピーには触らない。
#   昼 12 時より前の実行は「前日」を基準日にする（日付が変わった直後に当日 0 件で上書きしないため）。
#   DRY=1 で push しない。DATE=YYYY-MM-DD で基準日を指定。
export PATH="/Users/agent2025/.nvm/versions/node/v24.15.0/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
export HOME="/Users/agent2025" TZ=Asia/Tokyo LANG=en_US.UTF-8
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BASE="$HOME/.local/share/bops-ppt-dashboard"
mkdir -p "$BASE/logs"; LOG="$BASE/logs/$(date +%Y%m%d).log"
find "$BASE/logs" -name '*.log' -mtime +30 -delete 2>/dev/null
log() { echo "$(date '+%F %T') $*" >> "$LOG"; }
if [ -n "$DATE" ]; then DAY="$DATE"
elif [ "$(date +%H)" -lt 12 ]; then DAY="$(date -v-1d +%F)"; else DAY="$(date +%F)"; fi

alert() {   # 同じ日に何度も送らない
  [ -n "$DRY" ] && { log "(DRY) alert: $1"; return; }
  local mark="$BASE/.alert_$(date +%Y%m%d)"; [ -e "$mark" ] && return
  # shellcheck disable=SC1091
  source "$HOME/.claude/skills/dy-ppt-quality-monitor/scripts/env.local" 2>/dev/null
  [ -z "$PPT_MONITOR_LARK_WEBHOOK" ] && return
  MSG="⚠️ PPT 仪表盘更新失败（基准日 $DAY）
$1
页面上会显示数据停在哪一天。日志: $LOG" python3 -c 'import json,os;print(json.dumps({"msg_type":"text","content":{"text":os.environ["MSG"]}}))' |
    curl -sS --http1.1 --max-time 15 -X POST "$PPT_MONITOR_LARK_WEBHOOK" -H 'Content-Type: application/json; charset=utf-8' -d @- >> "$LOG" 2>&1 \
    && { rm -f "$BASE"/.alert_*; : > "$mark"; }
}
g() {       # Tina0529 名義。token は環境変数経由で渡し、コマンドラインに出さない
  GH_TK="$(gh auth token --user Tina0529 2>/dev/null)" git -C "$ROOT" -c credential.helper= \
    -c 'credential.helper=!f(){ echo username=x-access-token; echo "password=$GH_TK"; }; f' "$@"
}

log "=== start 基準日=$DAY ==="
if ! curl -sS --max-time 10 -o /dev/null https://api.github.com 2>/dev/null; then log "ネットワーク不通 → 次の枠へ"; exit 75; fi
python3 "$HOME/.claude/skills/dy-bops-web/scripts/bops_web.py" status >> "$LOG" 2>&1; RC=$?
if [ $RC -ne 0 ]; then
  # 未ログインの通知は 21:30 の監視が同じ群に出しているので、ここでは記録だけ
  log "=== BOPS 使用不可 rc=$RC ==="; exit 75
fi
if [ -z "$DRY" ]; then g pull --rebase -q origin main >> "$LOG" 2>&1 || { log "pull 失敗"; alert "git pull 失败"; exit 1; }; fi
python3 "$ROOT/scripts/fetch_local.py" --minutes 25 >> "$LOG" 2>&1; RC=$?
if [ $RC -ne 0 ]; then log "=== 取得失敗 rc=$RC ==="; alert "BOPS 取数没有完成（rc=$RC）"; exit 1; fi
if ! python3 "$ROOT/scripts/build_local.py" --date "$DAY" ${MONTHS:+--months "$MONTHS"} >> "$LOG" 2>&1; then
  g checkout -q -- docs/data; log "=== 集計失敗 ==="; alert "统计脚本出错"; exit 1; fi
[ -n "$DRY" ] && { log "=== DRY end ==="; exit 0; }
g add docs/data
if g diff --cached --quiet; then log "差分なし"; exit 0; fi
g -c user.name=Tina0529 -c user.email=194119517+Tina0529@users.noreply.github.com \
  commit -q -m "data: dashboard update $DAY" >> "$LOG" 2>&1
for _ in 1 2 3; do
  g push -q origin HEAD:main >> "$LOG" 2>&1 && { log "=== push OK ==="; exit 0; }
  sleep 5; g pull --rebase -q origin main >> "$LOG" 2>&1
done
log "=== push 失敗 ==="; alert "数据已算好，但推送到 GitHub 失败"; exit 1
