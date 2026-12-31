#!/bin/sh
# 只读：后台读 /dev/at_ps 落盘，写入 AT 查询指令，结束后输出日志
LOG=/tmp/at.log
rm -f $LOG
cat /dev/at_ps > $LOG 2>/dev/null &
RPID=$!
sleep 1
for c in "$@"; do
  printf '%s\r\n' "$c" > /dev/at_ps &
  WPID=$!
  sleep 2
  kill $WPID 2>/dev/null
  sleep 1
done
sleep 1
kill $RPID 2>/dev/null
echo "=== AT LOG ==="
cat $LOG
echo "=== END ==="
