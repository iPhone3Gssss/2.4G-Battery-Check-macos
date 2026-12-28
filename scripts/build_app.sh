#!/bin/bash
# 构建 2.4G Battery Check.app（Swift / AppKit + IOKit 原生版）。
# 用法：scripts/build_app.sh [debug|release]
# 可选环境变量 ARCHS：指定构建架构，如 ARCHS="arm64 x86_64" 生成通用二进制；不设置则只构建本机架构。
set -euo pipefail
cd "$(dirname "$0")/.."

CONFIG="${1:-release}"
APP_NAME="2.4G Battery Check"
BUNDLE_ID="com.vgn.2gbatterychk"
VERSION="$(sed -n 's/.*static let version = "\(.*\)".*/\1/p' Sources/BatteryCheckKit/AppInfo.swift | head -1)"
if [ -z "$VERSION" ]; then
  echo "无法从 AppInfo.swift 读取版本号" >&2
  exit 1
fi

BUILD_ARGS=()
if [ -n "${ARCHS:-}" ]; then
  for arch in $ARCHS; do
    BUILD_ARGS+=("--arch" "$arch")
  done
fi
# bash 3.2 在 set -u 下展开空数组会报错，因此按参数数量分开调用。
build() {
  if [ "${#BUILD_ARGS[@]}" -gt 0 ]; then
    swift build -c "$CONFIG" "${BUILD_ARGS[@]}" "$@"
  else
    swift build -c "$CONFIG" "$@"
  fi
}
build
BIN_DIR="$(build --show-bin-path)"
APP_DIR="dist/${APP_NAME}.app"

rm -rf "$APP_DIR"
mkdir -p "$APP_DIR/Contents/MacOS" "$APP_DIR/Contents/Resources"
cp "$BIN_DIR/BatteryCheck" "$APP_DIR/Contents/MacOS/$APP_NAME"
printf 'APPL????' > "$APP_DIR/Contents/PkgInfo"

ICON_KEY=""
if [ -f Resources/app.png ]; then
  WORK="$(mktemp -d)"
  ICONSET="$WORK/AppIcon.iconset"
  mkdir -p "$ICONSET"
  ok=1
  for size in 16 32 128 256 512; do
    sips -z "$size" "$size" Resources/app.png --out "$ICONSET/icon_${size}x${size}.png" >/dev/null 2>&1 || ok=0
    sips -z "$((size * 2))" "$((size * 2))" Resources/app.png --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null 2>&1 || ok=0
  done
  if [ "$ok" = 1 ] && iconutil -c icns "$ICONSET" -o "$APP_DIR/Contents/Resources/AppIcon.icns" >/dev/null 2>&1; then
    ICON_KEY="<key>CFBundleIconFile</key><string>AppIcon</string>"
  fi
  rm -rf "$WORK"
fi

cat > "$APP_DIR/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>${APP_NAME}</string>
  <key>CFBundleDisplayName</key><string>${APP_NAME}</string>
  <key>CFBundleExecutable</key><string>${APP_NAME}</string>
  <key>CFBundleIdentifier</key><string>${BUNDLE_ID}</string>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>${VERSION}</string>
  <key>CFBundleVersion</key><string>${VERSION}</string>
  <key>LSMinimumSystemVersion</key><string>26.0</string>
  <key>LSUIElement</key><true/>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSBluetoothAlwaysUsageDescription</key><string>用于读取已连接蓝牙键盘、鼠标等外设的电池电量。</string>
  <key>NSHumanReadableCopyright</key><string>macOS port of 2.4G Battery Check</string>
  ${ICON_KEY}
</dict>
</plist>
PLIST

# ad-hoc 签名：HID 访问的「输入监控」授权与代码签名绑定，重新构建后需重新勾选
codesign --force --deep --sign - "$APP_DIR" >/dev/null
codesign --verify --deep --strict "$APP_DIR"
echo "已生成：${APP_DIR}（v${VERSION}，${CONFIG}）"
