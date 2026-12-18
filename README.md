# TATA SIM

**公开源码 · 仅限非商业使用**　[许可全文](LICENSE) · [树莓派安装](docs/INSTALL.md) · [iPhone 与远程访问](docs/CLOUDFLARE.md) · [GitHub 发布](docs/PUBLISH.md)

把实体 SIM 留在家中的树莓派上，用手机或 Mac 收发短信、接听和拨打电话。项目以 SIM7600NA-H 和中国联通卡为参考，语音依赖模块固件、USB 音频接口、号码业务和当地网络。其他组合需自行验证。项目不提供 eSIM 下载、号码、套餐或 iMessage 服务。

## 从哪里开始

| 想做什么 | 阅读顺序 |
| --- | --- |
| 只看效果，不接 SIM | 运行下面的本机演示 |
| 部署真实网关 | [安装和回滚](docs/INSTALL.md) → [局域网与语音](docs/CLIENTS.md) |
| 出门用 iPhone | [Cloudflare 与配对](docs/CLOUDFLARE.md) → [iOS 和来电推送](docs/CALLKIT.md) |
| 分享或修改代码 | [测试和发布检查](docs/PUBLISH.md) → [非商业许可](LICENSE) |

## 本机演示

使用 Python 3.11+，在解压后的项目根目录执行以下命令。建议用全新的虚拟环境，不要加载真实网关配置。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r server/requirements.txt
MODE=demo DATA_DIR="$PWD/demo-data" .venv/bin/python -m uvicorn main:app --app-dir server --host 127.0.0.1 --port 8765
```

打开 http://127.0.0.1:8765/ ，按 Ctrl+C 停止。演示使用虚构数据和简化界面，不发送运营商短信、不拨号。新版头像、通话过滤和系统来电需要对应的真实客户端或隔离测试环境。

## 运行方式

```text
实体 SIM ↔ SIM7600 模组 ↔ USB 串口和 PCM 音频 ↔ 树莓派网关
                                              ├─ 局域网 HTTPS ↔ Mac / iPhone
                                              ├─ Cloudflare Tunnel ↔ 配对的手机
                                              ├─ Apple 推送 → iOS 通知和 CallKit
                                              └─ Telegram 转发（可选）
```

- 短信支持会话、置顶、搜索和归档。联系人可裁剪头像。发送、多段短信和漫游可能收费。
- 电话页可查看记录和切换来电过滤。开启「仅允许联系人来电」后，按网关通讯录判断，陌生和隐藏号码直接拒接。联系人为空时会拦截所有来电。通话总开关独立生效。
- 网关独占串口，默认仅监听本机。请先备份 SIM 短信，真实模式会在入库后清除模块中的相应记录。请使用本地手机拨打紧急电话。

## 源码目录

| 目录 | 内容 |
| --- | --- |
| server | FastAPI、SQLite、短信编解码、音频、网页、设备认证和推送 |
| ios | Swift、Xcode 工程、PushKit、CallKit 和原生音频 |
| mac | macOS 客户端和构建脚本 |
| deploy | systemd 服务、配置样例、备份和回滚工具 |
| tools | 本地配置副本生成器、检测脚本及自动化测试 |
| docs | 教程和 [Lucide 第三方声明](docs/Lucide-LICENSE) |

本仓库不含运行数据、证书、推送私钥和已签名的 App。所有地址与签名标识均为样例。私有部署副本请与公开仓库分开存放。第三方依赖按各自许可使用。
