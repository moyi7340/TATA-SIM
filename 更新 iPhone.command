#!/bin/bash
cd "$(dirname "$0")" || exit 1
echo "TATA SIM 1.10.0 · 第 9 版 · 短信会话与通讯录选人"
echo "只更新允许列表中的 iPhone，保留已配对数据。"
echo "请保存草稿并结束通话，连接并解锁需要更新的手机。"
read -rp "准备好后按回车更新，按 Control-C 退出。" _ || exit 1
/usr/bin/python3 -IB tools/update_iphone.py --install
read -rp "按回车关闭。" _
