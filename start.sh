#!/usr/bin/env bash
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
PID_FILE="$DIR/data/server.pid"
LOG_FILE="$DIR/data/server.log"
mkdir -p "$DIR/data"

case "${1:-start}" in
  start)
    if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
      echo "服务已在运行 (PID $(cat "$PID_FILE")) -> http://127.0.0.1:8890"
      exit 0
    fi
    nohup /usr/bin/python3 "$DIR/backend/server.py" > "$LOG_FILE" 2>&1 < /dev/null &
    echo $! > "$PID_FILE"
    sleep 1.2
    if kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
      echo "服务已启动 (PID $(cat "$PID_FILE")) -> http://127.0.0.1:8890"
    else
      echo "服务启动失败，请查看日志: $LOG_FILE"
      tail -n 30 "$LOG_FILE"
      exit 1
    fi
    ;;
  stop)
    if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
      kill "$(cat "$PID_FILE")"
      rm -f "$PID_FILE"
      echo "服务已停止"
    else
      echo "服务未在运行"
    fi
    ;;
  restart)
    "$0" stop || true
    sleep 0.5
    "$0" start
    ;;
  status)
    if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
      echo "运行中 (PID $(cat "$PID_FILE")) -> http://127.0.0.1:8890"
    else
      echo "未运行"
    fi
    ;;
  *)
    echo "用法: $0 {start|stop|restart|status}"
    exit 1
    ;;
esac
