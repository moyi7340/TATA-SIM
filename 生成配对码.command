#!/bin/bash
set -eu
echo "在树莓派上生成一次性配对码，有效期五分钟。请勿转发。"
ssh -t -o StrictHostKeyChecking=yes "${TATA_SSH:?请先设置 TATA_SSH 为 用户名@网关地址}" 'sudo /opt/tatasim/current/deploy/manage pair'
read -rp "按回车关闭窗口。" _
