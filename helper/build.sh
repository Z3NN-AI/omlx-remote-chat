#!/bin/bash
# Builds helper/build/ImageHelper.app (needs the Xcode command line tools and macOS 15.4+).
set -euo pipefail
cd "$(dirname "$0")"
APP="build/ImageHelper.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS"
cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>io.github.omlx-remote-chat.image-helper</string>
  <key>CFBundleName</key><string>oMLX Remote Chat Image</string>
  <key>CFBundleExecutable</key><string>ImageHelper</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSMinimumSystemVersion</key><string>15.4</string>
</dict>
</plist>
PLIST
swiftc -O ImageHelper.swift -o "$APP/Contents/MacOS/ImageHelper"
codesign -s - --force "$APP" >/dev/null 2>&1 || true
echo "✓ Image helper built"
