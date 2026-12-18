#!/bin/bash
set -eu
echo "只读检查两类通知的登记和最近推送结果。不会发送短信、推送或拨号。"
ssh -t -o StrictHostKeyChecking=yes -o ConnectTimeout=8 "${TATA_SSH:?请先设置 TATA_SSH 为 用户名@网关地址}" 'sudo -u tatasim /opt/tatasim/current/venv/bin/python -IB /opt/tatasim/current/tools/notification_check.py'
read -rp "按回车关闭。" _
