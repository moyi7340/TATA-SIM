# 安装与回滚


## 准备系统盘与扩展板

1. **系统盘**　本项目用一张 128 GB microSD 卡安装 64 位 Debian GNU/Linux 13（trixie）。容量可按系统、短信和备份的存储需求选择。写入系统镜像会覆盖目标卡，请先备份并核对目标磁盘。
2. **主机**　实测为 Raspberry Pi 4 Model B（4 GB，Rev 1.4）。关机断电后装好系统卡，按[微雪硬件说明](https://www.waveshare.com/wiki/SIM7600NA-H_4G_HAT)连接天线，将运营商实体 SIM 插入 Waveshare SIM7600NA-H 4G HAT 的 SIM 卡槽。
3. **数据连接**　用支持数据传输的 USB 线连接扩展板的模组 USB 接口与树莓派。项目通过 USB 使用 AT 控制口和 PCM 音频口。仅连接 GPIO 排针或 UART 调试口不能覆盖这套语音接线。
4. **开机检查**　运行下方命令。确认系统识别到模组和串口后，再按下一节识别各端口用途。不同固件和 USB 设备可能改变端口编号。

```sh
cat /etc/os-release
uname -m
lsusb
ls -l /dev/serial/by-id/
```

实测基带版本为 `LE20B02SIM7600NA`，子版本为 `B02V01`，供排查差异时参考。安装网关无需先刷写这一版本。

## 安装树莓派网关

建议使用专用设备。先备份原脚本、服务定义、配置和库文件，记录原服务名与启停状态。不要在未确认端口用途时探测。项目没有接管现有设备，也不会自动停止旧程序。安装阶段不启动新服务。

将源码目录拷到树莓派，在项目根目录执行。需要 Python 3.11+、venv、pip、systemd 和 dialout。远程连接另需配置 Cloudflare Tunnel。依赖如需本地编译，按系统环境补齐开发工具。

```sh
sudo apt install python3-venv
sudo bash deploy/manage install
ls -l /dev/serial/by-id/
sudo /opt/tatasim/current/venv/bin/python tools/probe.py
```

安排切换窗口，停止占用目标串口的原服务。通过硬件资料和稳定的 by-id 路径选定 AT 接口，用 fuser 检查独占。不要把 GPS、诊断口或音频口作为 AT 口。没有稳定路径时依据 udevadm info 实际设备序列号和接口号建立本机 udev 链接，避免猜测 ttyUSB 编号。把下方路径替换为确认后的实际路径。

```sh
sudo /opt/tatasim/current/venv/bin/python tools/probe.py /dev/serial/by-id/实际路径
sudoedit /etc/tatasim/gateway.env
```

填入 AT_PORT 和探测输出的 SIM_HASH，保留 MODE=serial。核对型号包含 7600、CPIN READY 及网络注册。读不到 ICCID 时服务保持不可用，应核对固件指令。master.key 是随机生成的主密钥，另行离线保存，丢失后无法恢复。将数据放在加密卷上，限制物理访问。无人值守解锁与整机失窃保护存在取舍。

**正式接入前先在测试 SIM 演练。** 启动即会扫描当前短信存储，成功入库后删除相应模块记录，并尝试静默拒绝来电。先单独备份 SIM 中短信。仅允许一个进程控制串口。确认没有并发短信任务再停止或升级。

```sh
sudo bash deploy/manage start
sudo systemctl status tatasim
sudo journalctl -u tatasim -n 40
sudo bash deploy/manage pair
```

默认服务只监听本机回环地址。按 [手机入口说明](CLOUDFLARE.md) 设置受限的 Unix 套接字及专用 Tunnel。不要把局域网 HTTPS、串口或 SSH 端口直接映射到公网。局域网连接前单独配置服务器证书并同步更新客户端证书固定值。仅在自己的设备上使用五分钟局域网配对码。

## iPhone

1. 用带 iOS 26.4 或更新 SDK 的 Xcode 打开 ios/TATASIM.xcodeproj，选择现有开发团队，使用自己的唯一 Bundle ID 和自动签名。部署目标为 iOS 17+。当前工程已声明推送和通话后台模式。
2. 在已启用开发者模式的 iPhone 上运行。远程模式用邮箱验证及设备配对，局域网模式使用已固定证书的地址和本地配对码。手机系统解锁后先核对线路与信号，在「电话」中做不计费的连接测试。不要自动重发未确认的短信或通话。
3. 新网关参考 [推送设置](CALLKIT.md) 与 [服务配置样例](../deploy/push.conf.example)。开发版使用 development 和 APNs Sandbox，生产分发另配生产密钥。不要把密钥放入 App 或项目。
4. 远程模式下先检查普通提醒，再验证真实锁屏来电和双向音频。仅在明确要接听时使用系统接听按钮。网页外呼仍需前台使用。

## 运维和回滚

- 每日系统时区 03:00 加密 SQLite 一致性快照，按 UTC 日期存档，保留 7 日份及 4 个星期日份。同日手动快照更新当日文件。sudo bash deploy/manage backup 可手动执行。异机另存加密文件和密钥，二者分开管理。
- sudo bash deploy/manage restore-check /var/lib/tatasim/backups/指定文件.enc 会解密到新的 checked-时间.db 并检查完整性。正式恢复前停止服务与备份计时器，另存当前 gateway.db、-wal、-shm，移走这三个文件，拷贝验证后的库为 gateway.db，属主 tatasim:tatasim，权限 600。撤销所有旧凭证再启服务和计时器。核对恢复点之后的短信差异，避免重发。恢复旧快照无法恢复之后已从模块删除的新短信。
- 升级用 sudo bash deploy/manage upgrade。先在新版本目录装依赖和跑测试，停服后备份，再切换 current；若中途失败检查 systemctl status，确认当前版本与备份后重启。数据库初始化由 server/store.py 执行，当前仅 schema 1，拒绝更新的库。sudo bash deploy/manage rollback 切回 previous，适用于同库版本。升级前另存的 pre-upgrade 快照需手工清理。
- 返回原有短信服务时，先停用 tatasim-cloud、移除本项目专用的 Cloudflare 路由，再执行 sudo bash deploy/manage uninstall，确认串口释放再恢复旧配置和服务。卸载保留数据、密钥与版本。不要直接覆盖原有脚本。
- 端口离线时检查供电、数据线、权限、型号、ICCID、旧进程、SIM 就绪和注册状态。网关在线不保证运营商可达。验证码未出现时检查原文和分段。无法配对先核对 HTTPS、受信任邮箱或局域网配对码的时效。APNs 无提醒检查签名、环境、系统权限和静音名单。不要把完整日志、号码、密钥或 PDU 发到公开渠道。