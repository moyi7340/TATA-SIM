# 安装 iPhone 客户端并启用 CallKit

1. 按 [局域网与配置](CLIENTS.md) 生成私有副本，填写自己的唯一 Bundle ID。远程模式先按 [远程访问](CLOUDFLARE.md) 配置 /phone/ 设备认证。
2. 用 Xcode 打开私有副本 ios/TATASIM.xcodeproj，选择 TATASIM 目标、自己的开发者团队和自动签名。核对 Push Notifications、VoIP、音频及远程通知后台能力。部署目标 iOS 17+。连接、信任并选择自己的 iPhone，点击运行。需要符合要求的 Apple 开发者团队和签名。
3. 在自己的开发者账户创建适用于该应用和开发环境的 APNs 密钥。通过私密途径将密钥存入树莓派 /etc/tatasim/tatasim-dev.p8，属主 root、权限 0600。不要在项目或 App 中放置私钥。参见 [Apple 来电处理说明](https://developer.apple.com/documentation/pushkit/responding-to-voip-notifications-from-pushkit)。
4. 在树莓派私有副本根目录执行以下命令。

```sh
sudo install -D -m 600 deploy/push.conf.example /etc/systemd/system/tatasim.service.d/push.conf
sudoedit /etc/systemd/system/tatasim.service.d/push.conf
```

将 TEAM_ID 和 KEY_ID 换成自己的 Apple 团队和密钥标识。BUNDLE_ID 须与 Xcode 和 server/alerts.py 的值一致。开发签名对应 development，正式分发需要匹配的生产密钥、签名和 production 配置。保存后在线路空闲时执行以下命令。

```sh
sudo systemctl daemon-reload
sudo systemctl restart tatasim
sudo systemctl is-active tatasim
```

5. 每台手机独立完成邮箱配对，点铃铛，允许通知和麦克风，分别登记短信与未接提醒、系统来电。先发本机测试通知，再做语音连接检查。
6. 确认资费后开启通话。若已开启过滤，把测试主叫加入 TATA SIM 联系人。锁屏拨入，检查响铃、接听、双向声音、挂断及其他设备停止响铃。模拟器编译或收到普通推送均不能验证这一步。

日常更新使用 Xcode。批量更新工具仅用于另行准备了签名包和本机 phones.json 允许列表的维护者，项目不附带设备名单。签名过期后重新签名安装。
