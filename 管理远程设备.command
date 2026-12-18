#!/bin/bash
set -eu
echo "只列出远程配对设备。若手机丢失，可单独撤销。不会显示短信、通话或密钥。"
ssh -t -o StrictHostKeyChecking=yes "${TATA_SSH:?请先设置 TATA_SSH 为 用户名@网关地址}" 'sudo /opt/tatasim/current/deploy/manage phones'
read -rp "按回车关闭。" _
