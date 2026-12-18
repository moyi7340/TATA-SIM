# 手机远程访问

本项目通过专用 Cloudflare Tunnel 连接树莓派本地 Unix 套接字。Cloudflare 会代理 HTTPS 和语音流量。先决定是否接受第三方代理，再使用自有域名、账户和邮箱。不要直接公开网关端口。

1. 在自己的 Cloudflare 账户为独立子域建立 Access 自托管应用，启用一次性邮箱验证码，仅允许指定邮箱。记录团队短名和该应用的 AUD。先设访问限制，再启用专用 Tunnel。默认路由指向 `unix:/run/tatasim-web/mobile.sock`，启用对应的 Access 校验。查看 [JWT 校验文档](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/)。
2. 在树莓派安装 cloudflared，核对 deploy/tatasim-cloud.service 的可执行路径。使用以下命令准备文件。令牌只写入 tunnel.token，不加引号或变量名。

```sh
getent group tatasim-tunnel >/dev/null || sudo groupadd --system tatasim-tunnel
sudo install -d -m 700 /etc/tatasim-cloud
sudoedit /etc/tatasim-cloud/tunnel.token
sudo chmod 600 /etc/tatasim-cloud/tunnel.token
sudoedit /etc/tatasim/cloud.json
sudo chown root:tatasim /etc/tatasim/cloud.json
sudo chmod 640 /etc/tatasim/cloud.json
```

cloud.json 样例如下。所有值都要替换，aud 是应用提供的 64 位十六进制值。

```json
{
  "host": "sim.example.invalid",
  "team": "your-team",
  "aud": "REPLACE_APP_AUD",
  "email": "owner@example.invalid"
}
```

3. 在树莓派私有副本根目录运行以下命令。

```sh
sudo install -D -m 644 deploy/mobile.conf /etc/systemd/system/tatasim.service.d/mobile.conf
sudo install -m 644 deploy/tatasim-cloud.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl restart tatasim
sudo systemctl enable --now tatasim-cloud
sudo systemctl is-active tatasim tatasim-cloud
```

4. 先用隐私窗口检查未经验证不能读短信、联系人或通话记录。再通过根路径登录并验证手机浏览器配对。请勿公开验证码、Cookie 或设备凭证。
5. 原生 iPhone 和长期设备登录使用 /phone/。在 cloud.json 加入字段 `"device_entry": "/phone/"` 并重启网关。确认网关已生效后，仅在该专属主机上把 /phone/* 交给网关设备认证。为该路径配置独立 Access 例外及优先于默认路由的 Tunnel 路径规则 `^/phone/`，指向同一套接字。这个路径依靠网关验证设备，根路径及其他接口继续要求 Access。不要对整个域名绕过登录。未配对访问 /phone/api/v1/contacts 应被拒绝，若能返回联系人立即停用隧道。
6. 在手机上关闭 Wi-Fi，用蜂窝网络打开自己的 /phone/ 入口，按提示验证邮箱、信任设备。重新打开并检查短信和语音连接。手机丢失时在树莓派运行 `sudo bash deploy/manage phones` 撤销对应凭证。需要停用远程访问时执行 `sudo systemctl disable --now tatasim-cloud` 并移除对应域名路由。
