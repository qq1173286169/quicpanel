#!/usr/bin/env bash
# 把站点打包成可安装的 APK：aapt2 编译资源 → javac → d8 生成 dex → zipalign → apksigner 签名
# 不依赖 gradle，只用 Android build-tools 里的 aapt2/d8/zipalign/apksigner。
#
# 必需环境变量：APP_NAME APP_URL PKG OUT
# 可选：VER_NAME VER_CODE ICON QP_SDK_DIR QP_JAVA_HOME KEYSTORE KS_PASS KS_ALIAS
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
TPL="$here/../templates/android"

# 支持把参数写成 KEY=VALUE 依次传入（面板后台任务用这种方式，避免拼 shell 字符串）
for a in "$@"; do
    case "$a" in
        *=*) export "${a%%=*}=${a#*=}" ;;
    esac
done

: "${APP_NAME:?缺少 APP_NAME}"
: "${APP_URL:?缺少 APP_URL}"
: "${PKG:?缺少 PKG}"
: "${OUT:?缺少 OUT}"

VER_NAME="${VER_NAME:-1.0.0}"
VER_CODE="${VER_CODE:-1}"
KS_ALIAS="${KS_ALIAS:-quicpanel}"
KS_PASS="${KS_PASS:-quicpanel}"
SDK="${QP_SDK_DIR:-/www/server/android-sdk}"

step() { printf '[QP] %s %s\n' "$1" "$2"; }

# ---------------------------------------------------------------- 环境定位
[ -d "$SDK/build-tools" ] || { echo "缺少 Android build-tools：$SDK/build-tools" >&2; exit 10; }
[ -d "$SDK/platforms" ]   || { echo "缺少 Android platform（android.jar）：$SDK/platforms" >&2; exit 11; }

BT_NAME="$(ls -1 "$SDK/build-tools" | sort -V | tail -1)"
PL_NAME="$(ls -1 "$SDK/platforms" | sort -V | tail -1)"
BT="$SDK/build-tools/$BT_NAME"
ANDROID_JAR="$SDK/platforms/$PL_NAME/android.jar"

if [ -n "${QP_JAVA_HOME:-}" ] && [ -x "$QP_JAVA_HOME/bin/javac" ]; then
    JAVA_BIN="$QP_JAVA_HOME/bin"
else
    JAVA_BIN="$(dirname "$(command -v javac || true)")"
fi
[ -x "$JAVA_BIN/javac" ] || { echo "缺少 JDK（javac）：请安装 openjdk-17-jdk-headless" >&2; exit 12; }
export JAVA_HOME="${JAVA_HOME:-$(dirname "$JAVA_BIN")}"
export PATH="$JAVA_BIN:$PATH"

for t in aapt2 d8 zipalign apksigner; do
    [ -x "$BT/$t" ] || { echo "build-tools 缺少 $t：$BT" >&2; exit 13; }
done
command -v zip >/dev/null || { echo "缺少 zip 命令：apt-get install -y zip" >&2; exit 14; }

step 5 "工具链：JDK $(javac -version 2>&1 | awk '{print $2}') · build-tools $BT_NAME · platform $PL_NAME"

# ---------------------------------------------------------------- 工程骨架
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$WORK/gen" "$WORK/classes" "$WORK/dex" "$WORK/res"

PKG_PATH="$(echo "$PKG" | tr '.' '/')"
mkdir -p "$WORK/src/$PKG_PATH" "$WORK/res/values" "$WORK/res/mipmap-xxxhdpi"

HOME_HOST="$(echo "$APP_URL" | sed -E 's#^[a-z]+://([^/:]+).*#\1#')"

sed -e "s#__PKG__#$PKG#g" -e "s#__VER_NAME__#$VER_NAME#g" -e "s#__VER_CODE__#$VER_CODE#g" \
    "$TPL/AndroidManifest.xml" > "$WORK/AndroidManifest.xml"
sed -e "s#__PKG__#$PKG#g" -e "s#__APP_URL__#$APP_URL#g" -e "s#__HOME_HOST__#$HOME_HOST#g" \
    "$TPL/src/MainActivity.java" > "$WORK/src/$PKG_PATH/MainActivity.java"
sed -e "s#__APP_NAME__#$APP_NAME#g" "$TPL/res/values/strings.xml" > "$WORK/res/values/strings.xml"
cp "$TPL/res/values/styles.xml" "$WORK/res/values/styles.xml"
if [ -n "${ICON:-}" ] && [ -f "$ICON" ]; then
    cp "$ICON" "$WORK/res/mipmap-xxxhdpi/ic_launcher.png"
    step 8 "图标：使用上传图片"
else
    cp "$TPL/res/mipmap-xxxhdpi/ic_launcher.png" "$WORK/res/mipmap-xxxhdpi/ic_launcher.png"
    step 8 "图标：使用默认图标"
fi
step 12 "工程：$PKG · $APP_URL"

# ---------------------------------------------------------------- 编译资源
step 20 "aapt2 编译资源"
"$BT/aapt2" compile --dir "$WORK/res" -o "$WORK/res.zip"

step 32 "aapt2 链接清单（生成 R.java）"
"$BT/aapt2" link -o "$WORK/base.apk" \
    -I "$ANDROID_JAR" \
    --manifest "$WORK/AndroidManifest.xml" \
    --java "$WORK/gen" \
    --min-sdk-version 24 --target-sdk-version 35 \
    --auto-add-overlay \
    "$WORK/res.zip"

# ---------------------------------------------------------------- 编译 Java
step 45 "javac 编译（--release 8）"
find "$WORK/gen" "$WORK/src" -name '*.java' > "$WORK/sources.txt"
javac --release 8 -nowarn -encoding UTF-8 -cp "$ANDROID_JAR" -d "$WORK/classes" @"$WORK/sources.txt" 2>&1 \
    | grep -v "^Note:" || true

step 60 "d8 生成 classes.dex"
find "$WORK/classes" -name '*.class' > "$WORK/classes.txt"
[ -s "$WORK/classes.txt" ] || { echo "没有编译出 class，构建失败" >&2; exit 20; }
"$BT/d8" --release --min-api 24 --lib "$ANDROID_JAR" --output "$WORK/dex" @"$WORK/classes.txt" >/dev/null

step 72 "合并 dex 进 APK"
( cd "$WORK/dex" && zip -q -j "$WORK/base.apk" classes.dex )

# ---------------------------------------------------------------- 对齐与签名
step 82 "zipalign 4 字节对齐"
"$BT/zipalign" -f -p 4 "$WORK/base.apk" "$WORK/aligned.apk"

if [ -n "${KEYSTORE:-}" ]; then
    mkdir -p "$(dirname "$KEYSTORE")"
    if [ ! -f "$KEYSTORE" ]; then
        step 88 "生成签名证书（首次）"
        keytool -genkeypair -keystore "$KEYSTORE" -alias "$KS_ALIAS" \
            -keyalg RSA -keysize 2048 -validity 10950 \
            -storepass "$KS_PASS" -keypass "$KS_PASS" \
            -dname "CN=QuicPanel App, O=QuicPanel, C=CN" >/dev/null 2>&1
    fi
fi

step 92 "apksigner 签名"
mkdir -p "$(dirname "$OUT")"
if [ -n "${KEYSTORE:-}" ] && [ -f "$KEYSTORE" ]; then
    "$BT/apksigner" sign --ks "$KEYSTORE" --ks-key-alias "$KS_ALIAS" \
        --ks-pass "pass:$KS_PASS" --key-pass "pass:$KS_PASS" \
        --v1-signing-enabled true --v2-signing-enabled true --v4-signing-enabled false \
        --out "$OUT" "$WORK/aligned.apk"
    "$BT/apksigner" verify --print-certs "$OUT" 2>/dev/null | head -3 || true
else
    warn_msg="未提供签名证书，产出未签名 APK（无法直接安装）"
    echo "$warn_msg" >&2
    cp "$WORK/aligned.apk" "$OUT"
fi

step 98 "校验产物"
SIZE="$(stat -c %s "$OUT" 2>/dev/null || echo 0)"
SUM="$(sha256sum "$OUT" | awk '{print $1}')"
"$BT/aapt2" dump badging "$OUT" 2>/dev/null | grep -E "^package:|^application-label:|^sdkVersion|^targetSdkVersion" | sed 's/^/    /' || true

step 100 "完成"
echo "APK=$OUT"
echo "SIZE=$SIZE"
echo "SHA256=$SUM"
echo "PACKAGE=$PKG"
echo "VERSION=$VER_NAME($VER_CODE)"

# 产物旁边落一份元信息，面板列表页直接读它，不用再解析日志
python3 - "$OUT" "$APP_NAME" "$PKG" "$VER_NAME" "$VER_CODE" "$SIZE" "$SUM" "$APP_URL" <<'PY'
import json, os, sys, time
out, name, pkg, ver, code, size, sha, url = sys.argv[1:9]
meta = {
    "file": os.path.basename(out),
    "name": name,
    "package": pkg,
    "version": ver,
    "version_code": int(code),
    "size": int(size),
    "sha256": sha,
    "url": url,
    "created": int(time.time()),
}
with open(out + ".json", "w", encoding="utf-8") as fh:
    json.dump(meta, fh, ensure_ascii=False, indent=2)
PY
