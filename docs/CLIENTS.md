# 从树莓派到 Mac 和 iPhone

先在专用树莓派按 [安装教程](INSTALL.md) 完成串口核对和基础安装。下面的证书步骤仅用于全新部署。已部署的机器请保留原密钥及服务配置。变更前先确认线路空闲、短信队列已清空，并单独备份。

## 1　准备局域网证书

为树莓派分配稳定的局域网 IPv4。示例地址 192.0.2.10 仅用于文档，必须改成自己的地址。在树莓派上运行以下命令，证书已存在时不要覆盖。

```sh
IP=192.0.2.10
sudo bash -e -c '
  cd /etc/tatasim
  test ! -e lan.key && test ! -e lan.crt || exit 1
  umask 077
  openssl req -x509 -newkey rsa:3072 -nodes -days 365 -keyout lan.key -out lan.crt \
    -subj "/CN=$1" -addext "subjectAltName=IP:$1" -addext "extendedKeyUsage=serverAuth"
  chown root:tatasim lan.key lan.crt
  chmod 640 lan.key lan.crt
' _ "$IP"
sudo openssl x509 -in /etc/tatasim/lan.crt -outform DER | sha256sum
```

在可信终端核对并记录 64 位小写摘要。不要复制私钥。证书更新或 IP 变化后同步更新客户端并重新构建。

## 2　生成私有副本

在 Mac 公开源码根目录执行，先用自己的值替换样例。仅做局域网部署可省略 host 和 team，仅用远程入口可省略 ip 和 pin。team 指 Cloudflare 团队短名。bundle 要与 Apple 项目及推送主题一致。

```sh
python3 tools/configure_copy.py ../tata-private \
  --ip 192.0.2.10 --pin '替换为64位证书摘要' \
  --host sim.example.invalid --team your-team --bundle com.example.tatasim
```

脚本要求目标目录不存在。生成目录包含部署和构建代码，不含本教程及根目录快捷脚本。私有副本不要放到 Git 仓库。把私有副本中的 server、deploy、tools 一起复制到树莓派同一新目录。在该目录执行首次 install 或已有环境的 upgrade。只在新装时编辑 gateway.env 中的串口与 SIM_HASH，详见 [安装教程](INSTALL.md)。

## 3　启用 HTTPS 和客户端

在树莓派私有副本目录执行。此配置会把默认回环监听改为指定局域网 IP 上的 HTTPS。

```sh
sudo install -D -m 644 deploy/lan.conf /etc/systemd/system/tatasim.service.d/lan.conf
sudo systemctl daemon-reload
sudo systemctl restart tatasim
sudo systemctl is-active tatasim
sudo bash deploy/manage pair
```

在 Mac 私有副本目录执行 `bash mac/build.sh`，再用 `open "TATA SIM.app"` 启动。根据提示输入本地配对码。iPhone 从 Xcode 安装后选择局域网入口。连接失败先查地址、证书有效期和摘要，保留证书校验。仅允许可信内网访问，勿将 8443 端口映射到公网。

根目录 SSH 快捷脚本可从终端使用。先正常 SSH 登录并核对主机密钥，再设置 `export TATA_SSH='用户名@网关地址'`，例如运行 `bash 生成配对码.command`。不要在脚本里写口令。

## 4　语音和转发

- 网关需独占 AT 口。用硬件文档确认独立 USB PCM 口，再向 /etc/tatasim/gateway.env 增加 `PCM_PORT=/dev/serial/by-id/实际音频端口`。未配置时先做短信测试。空闲时重启 tatasim。
- 先确认运营商支持语音、IMS 已注册且确有语音服务。再打开通话开关，运行语音连接检查。数据往返成功还需要真实通话验证双向听感。涉及资费时先确认。通话过滤使用网关联系人，与系统通讯录分开。
- 可选的只读无线状态和 QMI 试拨仅适用于已核实 /dev/cdc-wdm0 的兼容设备。对应文件为 tools/voice-status、server/qmi_voice.py 和 deploy 下 radio、qmi 单元。按单元文件中的路径安装，按需配备 qmicli。默认不启用。tools 中 carrier-profile 和 *-trial 会更改真实网络或模组状态，切勿作为常规安装步骤执行。
- Telegram 默认关闭。确需转发才在网关受保护文件中分别写 BOT_TOKEN 和 CHAT_ID 两行键值，权限 root:tatasim 0640。在 gateway.env 以 TELEGRAM_CONFIG 指向该路径。转发会将短信内容交给外部服务，先核实接收者。请勿让旧转发程序同时操作串口。
