#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
app="TATA SIM.app/Contents"
mkdir -p "$app/MacOS" "$app/Resources"
cat > "$app/Info.plist" <<'XML'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleName</key><string>TATA SIM</string>
<key>CFBundleIdentifier</key><string>local.tatasim.live</string>
<key>CFBundleExecutable</key><string>Desktop</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleIconFile</key><string>Icon</string>
<key>CFBundleVersion</key><string>3</string>
<key>CFBundleShortVersionString</key><string>1.6.0</string>
<key>NSMicrophoneUsageDescription</key><string>拨打或接听远程 SIM 电话时传输你的声音</string>
<key>NSLocalNetworkUsageDescription</key><string>连接树莓派私人短信网关</string>
<key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict></plist>
XML
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/Icon.iconset"
for i in 16 32 128 256 512; do
 for s in 1 2; do
   suffix=""; if [ "$s" = 2 ]; then suffix=@2x; fi
   sips -Z $((s*i)) ios/Assets.xcassets/AppIcon.appiconset/icon.png --out "$tmp/Icon.iconset/icon_${i}x${i}$suffix.png" >/dev/null
 done
done
iconutil -c icns "$tmp/Icon.iconset" -o "$app/Resources/Icon.icns"
xcrun swiftc -swift-version 5 mac/main.swift -o "$app/MacOS/Desktop"
codesign --force --sign - "TATA SIM.app"
