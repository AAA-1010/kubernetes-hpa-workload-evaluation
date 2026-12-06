#!/bin/bash
# Revision 4: restart an interrupted run queue on a load VM (run by cron every
# 10 minutes). If neither a queue script nor the runner is active, and the
# last line of queue.log is not "queue finished", the newest queue script is
# started again. The runner skips finished runs, so a restart only completes
# what is missing. Every action is logged to /home/ubuntu/watchdog.log.
set -u
LOG=/home/ubuntu/watchdog.log
QLOG=/home/ubuntu/queue.log
if pgrep -f '[q]ueue_[0-9]*\.sh' >/dev/null || pgrep -f '[r]un_experiments.py' >/dev/null; then
  exit 0
fi
last=$(grep -v '^\s*$' "$QLOG" 2>/dev/null | tail -1)
case "$last" in
  *"queue finished"*) exit 0 ;;
esac
script=$(ls -t /home/ubuntu/queue_[0-9]*.sh 2>/dev/null | head -1)
[ -n "$script" ] || exit 0
echo "$(date -u +%FT%TZ) no queue or runner active and queue not finished; restarting $script" >> "$LOG"
nohup bash "$script" >> "$QLOG" 2>&1 &
