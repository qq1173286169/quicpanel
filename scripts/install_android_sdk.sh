#!/usr/bin/env bash
# 安装打包 APK 需要的工具链：JDK + Android build-tools + platform(android.jar) + zip。
# 版本从官方仓库清单里取最新的稳定版；包体走国内镜像测速择优，官方 dl.google.com 兜底。
# 用法： bash install_android_sdk.sh [SDK目录]   默认 /www/server/android-sdk
set -euo pipefail

cd "$(dirname "$0")" && . ./lib.sh && . ./mirrors.sh

SDK="${1:-${QP_ANDROID_SDK:-/www/server/android-sdk}}"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT

REPO_CANDIDATES=(
    "https://mirrors.cloud.tencent.com/AndroidSDK/repository2-3.xml"
    "https://dl.google.com/android/repository/repository2-3.xml"
)

say "1/4 系统依赖：JDK、zip"
need_pkgs=()
command -v javac >/dev/null || need_pkgs+=(openjdk-17-jdk-headless)
command -v zip   >/dev/null || need_pkgs+=(zip)
command -v unzip >/dev/null || need_pkgs+=(unzip)
if [ "${#need_pkgs[@]}" -gt 0 ]; then
    progress 8 "安装 ${need_pkgs[*]}"
    switch_apt_mirror >/dev/null 2>&1 || true
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${need_pkgs[@]}"
fi
command -v javac >/dev/null || die "JDK 安装失败，请手动安装 openjdk-17-jdk-headless"

# ---------------------------------------------------------------- 取最新稳定版包名
say "2/4 读取官方仓库清单"
REPO=""
for u in "${REPO_CANDIDATES[@]}"; do
    if curl -fsSL --max-time 25 "$u" -o "$TMP/repo.xml" 2>/dev/null && [ -s "$TMP/repo.xml" ]; then
        REPO="$u"; break
    fi
done
[ -n "$REPO" ] || die "仓库清单拉不到，检查网络"
say "  清单来源：$REPO"

pick() {
    python3 - "$1" "$TMP/repo.xml" <<'PY'
import re, sys
kind, path = sys.argv[1], sys.argv[2]
xml = open(path, encoding="utf-8", errors="ignore").read()
urls = re.findall(r'<url>([^<]+\.zip)</url>', xml)
def base(u):
    return u.rsplit('/', 1)[-1]
def key(u):
    return tuple(int(x) for x in re.findall(r'\d+', base(u)))
if kind == "build-tools":
    cand = [u for u in urls
            if re.search(r'^build-tools_r[\d.]+_linux\.zip$', base(u)) and 'rc' not in base(u)]
else:
    cand = [u for u in urls
            if re.search(r'^platform-[\d.]+_r\d+\.zip$', base(u))
            and not any(t in base(u) for t in ('beta', 'ext', 'canary', 'preview'))]
cand.sort(key=key)
print(cand[-1] if cand else "")
PY
}

BT_FILE="$(pick build-tools)"
PL_FILE="$(pick platform)"
[ -n "$BT_FILE" ] && [ -n "$PL_FILE" ] || die "清单里找不到 build-tools / platform 包"
say "  build-tools：$(basename "$BT_FILE")"
say "  platform   ：$(basename "$PL_FILE")"

# ---------------------------------------------------------------- 下载（镜像测速）
say "3/4 下载（测速择优）"
dl() {
    local file="$1" out="$2" base
    base="$(pick_mirror \
        "https://mirrors.cloud.tencent.com/AndroidSDK/$(basename "$file")" \
        "$file")"
    progress 45 "下载 $(basename "$file") ← $(echo "$base" | cut -d/ -f3)"
    fetch "$base" "$out"
}
dl "$BT_FILE" "$TMP/bt.zip"
dl "$PL_FILE" "$TMP/pl.zip"

# ---------------------------------------------------------------- 解包到位
say "4/4 解包到 $SDK"
mkdir -p "$SDK/build-tools" "$SDK/platforms"
rm -rf "$TMP/bt" "$TMP/pl"
unzip -q -o "$TMP/bt.zip" -d "$TMP/bt"
unzip -q -o "$TMP/pl.zip" -d "$TMP/pl"
BT_DIR="$(find "$TMP/bt" -maxdepth 1 -mindepth 1 -type d | head -1)"
PL_DIR="$(find "$TMP/pl" -maxdepth 1 -mindepth 1 -type d | head -1)"
[ -n "$BT_DIR" ] && [ -n "$PL_DIR" ] || die "解包失败"

rm -rf "$SDK/build-tools/$(basename "$BT_DIR")" "$SDK/platforms/$(basename "$PL_DIR")"
mv "$BT_DIR" "$SDK/build-tools/"
mv "$PL_DIR" "$SDK/platforms/"
chmod +x "$SDK"/build-tools/*/aapt2 "$SDK"/build-tools/*/d8 "$SDK"/build-tools/*/zipalign \
         "$SDK"/build-tools/*/apksigner "$SDK"/build-tools/*/aapt 2>/dev/null || true

# 清掉旧版本，避免 build_apk.sh 的 sort -V 选到旧包
python3 - "$SDK" <<'PY'
import sys, pathlib
sdk = pathlib.Path(sys.argv[1])
def keep_latest(kind):
    d = sdk / kind
    subs = sorted([p for p in d.iterdir() if p.is_dir()], key=lambda p: [int(x) for x in p.name.replace('android-','').replace('_','.').split('.') if x.isdigit()])
    for p in subs[:-1]:
        import shutil; shutil.rmtree(p, ignore_errors=True)
for k in ("build-tools", "platforms"):
    keep_latest(k)
PY

BT_NAME="$(ls -1 "$SDK/build-tools" | tail -1)"
PL_NAME="$(ls -1 "$SDK/platforms" | tail -1)"
[ -f "$SDK/platforms/$PL_NAME/android.jar" ] || die "android.jar 不存在"
"$SDK/build-tools/$BT_NAME/aapt2" version >/dev/null || die "aapt2 无法运行（检查 glibc）"

say "完成"
echo "SDK=$SDK"
echo "BUILD_TOOLS=$BT_NAME"
echo "PLATFORM=$PL_NAME"
echo "JDK=$(javac -version 2>&1 | awk '{print $2}')"
