#!/bin/bash
# Builds helper/build/PhotosHelper.app (needs the Xcode command line tools). It reads the Photos library for the
# decide tool; macOS asks the user for permission the first time.
set -euo pipefail
cd "$(dirname "$0")"
APP="build/PhotosHelper.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS"
cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>io.github.omlx-remote-chat.photos-helper</string>
  <key>CFBundleName</key><string>oMLX Remote Chat Photos</string>
  <key>CFBundleExecutable</key><string>PhotosHelper</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSUIElement</key><true/>
  <key>NSPhotoLibraryUsageDescription</key><string>oMLX Remote Chat reads your photos, on this Mac, to classify them with your own models when you ask it to.</string>
  <key>NSPhotoLibraryAddUsageDescription</key><string>oMLX Remote Chat adds photos to an album only when you ask it to.</string>
</dict>
</plist>
PLIST
swiftc -O PhotosHelper.swift -o "$APP/Contents/MacOS/PhotosHelper"
codesign -s - --force "$APP" >/dev/null 2>&1 || true
echo "✓ Photos helper built"
