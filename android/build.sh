#!/bin/bash
# 构建腕麦 APK（无 Gradle，aapt2 + javac + d8 + apksigner）
#
# 需要：Android SDK（build-tools + 一个 platform）、JDK 17。
# 默认值按 Windows + Git Bash 写，其他环境用环境变量覆盖：
#   ANDROID_SDK   SDK 根目录        BUILD_TOOLS_DIR  build-tools 目录
#   PLATFORM_JAR  android.jar       JDK17_DIR        JDK 17 目录
set -e
cd "$(dirname "$0")"

SDK="${ANDROID_SDK:-$HOME/AppData/Local/Android/Sdk}"
BT="${BUILD_TOOLS_DIR:-$SDK/build-tools/37.0.0}"
PLATFORM="${PLATFORM_JAR:-$SDK/platforms/android-36.1/android.jar}"
JDK="${JDK17_DIR:-/c/Program Files/Java/jdk-17}"

# javac 在 Windows 上要 C:/ 形式的路径
PLATFORM_WIN="$(cygpath -m "$PLATFORM" 2>/dev/null || echo "$PLATFORM")"
export JAVA_HOME="$JDK"
export PATH="$JDK/bin:$PATH"

for f in "$BT/aapt2.exe" "$BT/zipalign.exe" "$PLATFORM"; do
  [ -e "$f" ] || { echo "缺少 $f —— 请改脚本开头的路径，或用环境变量指定"; exit 1; }
done

OUT=build
rm -rf "$OUT"
mkdir -p "$OUT/gen" "$OUT/classes" "$OUT/dex"

echo "[1/7] aapt2 compile res"
"$BT/aapt2.exe" compile --dir res -o "$OUT/res.zip"

echo "[2/7] aapt2 link"
"$BT/aapt2.exe" link \
  -I "$PLATFORM" \
  --manifest AndroidManifest.xml \
  --java "$OUT/gen" \
  --min-sdk-version 23 --target-sdk-version 30 \
  -o "$OUT/base.apk" \
  "$OUT/res.zip"

echo "[3/7] javac"
find src -name "*.java" > "$OUT/sources.txt"
# javac 的错误信息是 GBK，直接管进 grep 会被吞成"Binary file matches"，
# 所以先落文件再判断返回码。
if ! javac -source 8 -target 8 -encoding UTF-8 -nowarn \
  -classpath "$PLATFORM_WIN;$OUT/gen" \
  -d "$OUT/classes" @"$OUT/sources.txt" > "$OUT/javac.log" 2>&1; then
  echo "!! javac 编译失败："
  cat "$OUT/javac.log"
  exit 1
fi
grep -av "^注:" "$OUT/javac.log" || true

echo "[4/7] d8"
find "$OUT/classes" -name "*.class" > "$OUT/classes.txt"
if ! "$BT/d8.bat" --lib "$PLATFORM_WIN" --min-api 23 --output "$OUT/dex" @"$OUT/classes.txt" 2>/dev/null; then
  "$JDK/bin/java" -cp "$BT/lib/d8.jar" com.android.tools.r8.D8 \
    --lib "$PLATFORM_WIN" --min-api 23 --output "$OUT/dex" @"$OUT/classes.txt"
fi

echo "[5/7] 打包 dex"
cp "$OUT/base.apk" "$OUT/unsigned.apk"
python -c "import zipfile,sys;z=zipfile.ZipFile(sys.argv[1],'a',zipfile.ZIP_DEFLATED);z.write(sys.argv[2],'classes.dex');z.close();print('  dex packed')" "$OUT/unsigned.apk" "$OUT/dex/classes.dex"

echo "[6/7] zipalign"
"$BT/zipalign.exe" -f -p 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"

echo "[7/7] 签名"
# 仓库里不放私钥。默认读 release.keystore，可用环境变量覆盖：
#   SIGN_KEYSTORE / SIGN_ALIAS / SIGN_PASS
# 没有这个文件时会生成一个仅用于本地测试的调试密钥——它不能用于分发，
# 因为任何人拿到仓库都能签出「同源」的包覆盖安装。
SIGN_KS="${SIGN_KEYSTORE:-release.keystore}"
SIGN_ALIAS="${SIGN_ALIAS:-watchmic}"
SIGN_PASS="${SIGN_PASS:-watchmic2026}"

if [ ! -f "$SIGN_KS" ]; then
  echo "  !! 没有找到 $SIGN_KS，生成一次性调试密钥（仅供本机测试）"
  keytool -genkeypair -keystore "$SIGN_KS" -storepass "$SIGN_PASS" -keypass "$SIGN_PASS" \
    -alias "$SIGN_ALIAS" -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=Android Debug,O=Android,C=US" >/dev/null 2>&1
fi

"$BT/apksigner.bat" sign --ks "$SIGN_KS" --ks-pass "pass:$SIGN_PASS" \
  --key-pass "pass:$SIGN_PASS" --ks-key-alias "$SIGN_ALIAS" \
  --out watchmic.apk "$OUT/aligned.apk"
"$BT/apksigner.bat" verify --print-certs watchmic.apk | head -3
ls -la watchmic.apk
echo "OK"
