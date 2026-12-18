#!/bin/bash
set -u
echo 'TATA SIM · 换卡前后检查'
echo '本次只检查状态，不拨号、不发短信、不会关机。'
echo '如需认证，请在终端中输入树莓派的登录密码。'
ssh -t -o StrictHostKeyChecking=yes -o ConnectTimeout=8 -o ClearAllForwardings=yes \
  "${TATA_SSH:?请先设置 TATA_SSH 为 用户名@网关地址}" \
  'sudo /opt/tatasim/current/venv/bin/python -I -B /opt/tatasim/current/tools/card_check.py'
result=$?
if [ "$result" -ne 0 ]; then
  echo '检查未通过。先不要取卡，稍后再试。'
fi
if [ -t 0 ]; then read -rp '按回车关闭窗口。' _; fi
exit "$result"
