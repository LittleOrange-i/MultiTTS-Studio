#!/usr/bin/env bash
# =============================================================================
# sherpa-onnx 端侧部署 · Android 真机测试脚本
#
# 覆盖三层验证：
#   1) 本地制品自检：离线包 config.yaml/param/模型目录/权重哈希/无 ConvInteger；
#   2) 原生 sherpa-onnx 真机推理：用 NDK 交叉编译 C API 探针，push 官方 Android
#      版 libsherpa-onnx-c-api.so + libonnxruntime.so + 模型目录到设备，在手机
#      CPU 上加载模型、合成 5 条文本、拉回 WAV 做波形校验，并扫描 logcat 崩溃；
#   3) MultiTTS 应用级部署：推送离线包到 /sdcard/Download，等待/检测 UI 导入，
#      校验设备端 model.onnx 哈希与 config.yaml，启动应用检查无崩溃，并用一个
#      极小的 TTS 探针 APK 绑定 MultiTTS 的 TTS_SERVICE 走标准 Android
#      TextToSpeech.synthesizeToFile 完成端到端合成（可选自动构建）。
#
# 用法（Git Bash / Linux / macOS）：
#   scripts/android_sherpa_device_test.sh
#   scripts/android_sherpa_device_test.sh --serial <设备序列号> --package-zip dist/real-voice-run/真实音色.zip
#   scripts/android_sherpa_device_test.sh --build-only      # 无设备时只构建探针/APK 自检
#
# 依赖：
#   - adb（Android platform-tools）
#   - Android NDK（交叉编译 C 探针；或 --probe-bin 传入预编译二进制）
#   - Android SDK build-tools + JDK（构建 TTS 探针 APK；缺省自动跳过并记 SKIP）
#   - python3/python（主机侧解析与 WAV 校验）
# =============================================================================
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
HOST_PY="$SCRIPT_DIR/android_test_host.py"
PROBE_C="$SCRIPT_DIR/android_sherpa_probe.c"
TTS_PROBE_SRC="$SCRIPT_DIR/android_tts_probe"
APP_PKG="org.nobody.multitts"
PROBE_PKG="com.mtts.deviceprobe"

IS_MSYS=0
case "$(uname -s 2>/dev/null || true)" in
  MINGW*|MSYS*|CYGWIN*) IS_MSYS=1 ;;
esac

# ── 默认参数 ────────────────────────────────────────────────────────────────
SERIAL="${ANDROID_SERIAL:-}"
PKG_ZIP="$REPO_ROOT/dist/real-voice-run/真实音色.zip"
MODEL_DIR_OVERRIDE=""
SID_OVERRIDE=""
NS_OVERRIDE=""
NSW_OVERRIDE=""
LS_OVERRIDE=""
VOICE_NAME_OVERRIDE=""
VOICE_CODE_OVERRIDE=""
SHERPA_VERSION="1.12.40"
ANDROID_LIBS_DIR=""
C_API_HEADER=""
PROBE_BIN=""
NDK_DIR=""
SDK_DIR=""
ADB_PATH=""
OUT_DIR="$REPO_ROOT/build/android-test/run"
SKIP_NATIVE=0
SKIP_MULTITTS=0
SKIP_TTS_PROBE=0
NO_WAIT_IMPORT=0
IMPORT_TIMEOUT=180
KEEP_DEVICE_FILES=0
KEEP_PROBE_APP=0
BUILD_ONLY=0
THREADS=4
TEST_TEXT="今天天气很好"

usage() {
  awk 'NR>1 { if ($0 !~ /^#/) exit; sub(/^# ?/, ""); print }' "${BASH_SOURCE[0]}"
  cat <<'EOF'

选项：
  --serial <id>            指定 adb 设备序列号（默认：唯一在线设备）
  --package-zip <path>     MultiTTS 离线包 zip（默认 dist/real-voice-run/真实音色.zip）
  --model-dir <path>       原生探针使用的模型目录（默认从离线包解包提取）
  --sid <n>                覆盖 speakerId（默认从包内 param 解析）
  --noise-scale <f>        覆盖 noiseScale（默认包内值）
  --noise-scale-w <f>      覆盖 noiseScaleW
  --length-scale <f>       覆盖 lengthScale
  --voice-name <name>      覆盖音色显示名（默认包内 name）
  --voice-code <code>      覆盖音色代号（默认包内 code）
  --sherpa-version <ver>   Android 官方库版本（默认 1.12.40）
  --android-libs-dir <dir> 已有 Android jniLibs 目录（含 jniLibs/<abi>/*.so 或 <abi>/*.so）
  --c-api-header <file>    已有 c-api.h（默认自动下载/缓存）
  --probe-bin <file>       使用预编译探针二进制（跳过 NDK 编译）
  --ndk <dir>              Android NDK 根目录
  --sdk <dir>              Android SDK 根目录
  --adb <path>             adb 可执行文件
  --out-dir <dir>          本地产物目录（默认 build/android-test/run）
  --test-text <text>       TTS 探针文本（默认「今天天气很好」）
  --threads <n>            原生探针线程数（默认 4）
  --skip-native            跳过原生 sherpa-onnx 真机推理
  --skip-multitts          跳过 MultiTTS 导入/启动检查
  --skip-tts-probe         跳过 TTS 探针 APK 合成
  --no-wait-import         不等待手动 UI 导入（要求已导入）
  --import-timeout <sec>   等待 UI 导入超时秒数（默认 180）
  --keep-device-files      保留设备 /data/local/tmp 探针文件与 Download zip
  --keep-probe-app         保留 com.mtts.deviceprobe 探针 APK
  --build-only             无设备模式：只做本地制品检查 + 编译探针 + 构建 APK
  --help                   显示帮助
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --serial) SERIAL="$2"; shift 2 ;;
    --package-zip) PKG_ZIP="$2"; shift 2 ;;
    --model-dir) MODEL_DIR_OVERRIDE="$2"; shift 2 ;;
    --sid) SID_OVERRIDE="$2"; shift 2 ;;
    --noise-scale) NS_OVERRIDE="$2"; shift 2 ;;
    --noise-scale-w) NSW_OVERRIDE="$2"; shift 2 ;;
    --length-scale) LS_OVERRIDE="$2"; shift 2 ;;
    --voice-name) VOICE_NAME_OVERRIDE="$2"; shift 2 ;;
    --voice-code) VOICE_CODE_OVERRIDE="$2"; shift 2 ;;
    --sherpa-version) SHERPA_VERSION="$2"; shift 2 ;;
    --android-libs-dir) ANDROID_LIBS_DIR="$2"; shift 2 ;;
    --c-api-header) C_API_HEADER="$2"; shift 2 ;;
    --probe-bin) PROBE_BIN="$2"; shift 2 ;;
    --ndk) NDK_DIR="$2"; shift 2 ;;
    --sdk) SDK_DIR="$2"; shift 2 ;;
    --adb) ADB_PATH="$2"; shift 2 ;;
    --out-dir) OUT_DIR="$2"; shift 2 ;;
    --test-text) TEST_TEXT="$2"; shift 2 ;;
    --threads) THREADS="$2"; shift 2 ;;
    --skip-native) SKIP_NATIVE=1; shift ;;
    --skip-multitts) SKIP_MULTITTS=1; shift ;;
    --skip-tts-probe) SKIP_TTS_PROBE=1; shift ;;
    --no-wait-import) NO_WAIT_IMPORT=1; shift ;;
    --import-timeout) IMPORT_TIMEOUT="$2"; shift 2 ;;
    --keep-device-files) KEEP_DEVICE_FILES=1; shift ;;
    --keep-probe-app) KEEP_PROBE_APP=1; shift ;;
    --build-only) BUILD_ONLY=1; shift ;;
    --help|-h) usage; exit 0 ;;
    *) echo "未知参数：$1（--help 查看用法）" >&2; exit 2 ;;
  esac
done

# ── 工具函数 ────────────────────────────────────────────────────────────────
to_host_path() {
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -m "$1"
  else
    printf '%s' "$1"
  fi
}

find_python() {
  local c
  for c in "${MTTS_PYTHON:-}" "$REPO_ROOT/../../MultiTTS-Studio/runtimes/envs/engine-py312/Scripts/python.exe" \
           "$REPO_ROOT/runtimes/envs/engine-py312/Scripts/python.exe" \
           python3 python; do
    [ -n "$c" ] || continue
    if "$c" -c 'import sys; sys.exit(0 if sys.version_info[0] >= 3 else 1)' >/dev/null 2>&1; then
      printf '%s' "$c"
      return 0
    fi
  done
  return 1
}

find_adb() {
  local c
  for c in "$ADB_PATH" "${ADB:-}" \
           "/c/platform-tools-latest-windows/platform-tools/adb.exe" \
           "/c/Users/30264/Desktop/QtScrcpy-win-x64-v4.2.1/adb.exe" \
           "$HOME/AppData/Local/Android/Sdk/platform-tools/adb.exe" \
           "$HOME/Android/Sdk/platform-tools/adb" \
           "/opt/android-sdk/platform-tools/adb"; do
    [ -n "$c" ] || continue
    if [ -x "$c" ] || [ -f "$c" ]; then
      printf '%s' "$c"
      return 0
    fi
  done
  if command -v adb >/dev/null 2>&1; then
    command -v adb
    return 0
  fi
  return 1
}

adb_run() {
  if [ "$IS_MSYS" = 1 ]; then
    MSYS_NO_PATHCONV=1 "$ADB" "$@"
  else
    "$ADB" "$@"
  fi
}
adb_dev() { adb_run -s "$SERIAL" "$@"; }
adb_sh() { adb_run -s "$SERIAL" shell "$@"; }

PASS_N=0; WARN_N=0; SKIP_N=0; FAIL_N=0
record() {
  local status="$1" stage="$2" detail="${3:-}"
  local clean
  clean="$(printf '%s' "$detail" | tr '\t\n' '  ')"
  printf '%s\t%s\t%s\n' "$stage" "$status" "$clean" >> "$RESULTS_TSV"
  case "$status" in
    PASS) PASS_N=$((PASS_N + 1)) ;;
    WARN) WARN_N=$((WARN_N + 1)) ;;
    SKIP) SKIP_N=$((SKIP_N + 1)) ;;
    FAIL) FAIL_N=$((FAIL_N + 1)) ;;
  esac
  printf '  [%-4s] %-26s %s\n' "$status" "$stage" "$clean"
}

section() { printf '\n── %s ──\n' "$1"; }

logcat_has_fatal() {
  local log="$1"
  [ -f "$log" ] || return 1
  grep -E -q 'FATAL EXCEPTION|AndroidRuntime: |OfflineTts_newFromFile|Could not find an implementation for|ConvInteger|Fatal signal|SIGSEGV|SIGABRT' "$log"
}

find_sdk() {
  local c
  for c in "$SDK_DIR" "${ANDROID_HOME:-}" "${ANDROID_SDK_ROOT:-}" \
           "/c/Users/30264/AppData/Local/REA-Toolchain/android-sdk" \
           "$HOME/AppData/Local/Android/Sdk" "$HOME/Android/Sdk" \
           "/opt/android-sdk" "/usr/lib/android-sdk"; do
    [ -n "$c" ] || continue
    if [ -d "$c" ] && { [ -d "$c/build-tools" ] || [ -d "$c/platforms" ] || [ -d "$c/ndk" ]; }; then
      printf '%s' "$c"
      return 0
    fi
  done
  return 1
}

find_ndk() {
  local c d
  for c in "$NDK_DIR" "${ANDROID_NDK_HOME:-}" "${ANDROID_NDK_ROOT:-}"; do
    [ -n "$c" ] || continue
    if [ -d "$c/toolchains/llvm/prebuilt" ]; then
      printf '%s' "$c"
      return 0
    fi
  done
  local sdk=""
  sdk="$(find_sdk || true)"
  if [ -n "$sdk" ] && [ -d "$sdk/ndk" ]; then
    d="$(ls -1 "$sdk/ndk" 2>/dev/null | sort -V | tail -1)"
    if [ -n "$d" ] && [ -d "$sdk/ndk/$d/toolchains/llvm/prebuilt" ]; then
      printf '%s' "$sdk/ndk/$d"
      return 0
    fi
  fi
  for c in /c/Users/30264/AppData/Local/REA-Toolchain/android-sdk/ndk/*; do
    if [ -d "$c/toolchains/llvm/prebuilt" ]; then
      printf '%s' "$c"
      return 0
    fi
  done
  return 1
}

# 构建原生 sherpa-onnx C 探针；成功时设置 NATIVE_PROBE_BIN
build_native_probe() {
  local abi="$1"
  local build_dir="$OUT_DIR/native_build"
  if [ -n "$PROBE_BIN" ]; then
    if [ ! -f "$PROBE_BIN" ]; then
      echo "probe-bin 不存在：$PROBE_BIN"
      return 1
    fi
    NATIVE_PROBE_BIN="$PROBE_BIN"
    local pb_dir
    pb_dir="$(dirname "$PROBE_BIN")"
    if [ -n "$ANDROID_LIBS_DIR" ]; then
      if [ -d "$ANDROID_LIBS_DIR/jniLibs/$abi" ]; then
        NATIVE_LIBS_ABI="$ANDROID_LIBS_DIR/jniLibs/$abi"
      elif [ -d "$ANDROID_LIBS_DIR/$abi" ]; then
        NATIVE_LIBS_ABI="$ANDROID_LIBS_DIR/$abi"
      else
        echo "android-libs-dir 下找不到 $abi：$ANDROID_LIBS_DIR"
        return 1
      fi
    elif [ -f "$pb_dir/libsherpa-onnx-c-api.so" ] && [ -f "$pb_dir/libonnxruntime.so" ]; then
      NATIVE_LIBS_ABI="$pb_dir"
    else
      echo "使用 --probe-bin 时需同时提供 --android-libs-dir，或把两个 .so 放在探针同目录"
      return 1
    fi
    return 0
  fi
  local libs_root="$ANDROID_LIBS_DIR"
  local libs_abi=""
  local header=""
  if [ -n "$libs_root" ]; then
    if [ -d "$libs_root/jniLibs/$abi" ]; then
      libs_abi="$libs_root/jniLibs/$abi"
    elif [ -d "$libs_root/$abi" ]; then
      libs_abi="$libs_root/$abi"
    else
      echo "android-libs-dir 下找不到 $abi：$libs_root"
      return 1
    fi
    header="$C_API_HEADER"
    if [ -z "$header" ] && [ -f "$libs_root/c-api.h" ]; then header="$libs_root/c-api.h"; fi
    if [ -z "$header" ]; then
      header="$OUT_DIR/sherpa_libs/c-api-$SHERPA_VERSION.h"
      if [ ! -f "$header" ]; then
        mkdir -p "$(dirname "$header")"
        if command -v curl >/dev/null 2>&1; then
          curl -fsSL --max-time 60 -o "$header" \
            "https://raw.githubusercontent.com/k2-fsa/sherpa-onnx/v${SHERPA_VERSION}/sherpa-onnx/c-api/c-api.h" || true
        elif command -v wget >/dev/null 2>&1; then
          wget -q -O "$header" \
            "https://raw.githubusercontent.com/k2-fsa/sherpa-onnx/v${SHERPA_VERSION}/sherpa-onnx/c-api/c-api.h" || true
        fi
      fi
    fi
  else
    libs_root="$OUT_DIR/sherpa_libs/sherpa-onnx-v$SHERPA_VERSION"
    libs_abi="$libs_root/jniLibs/$abi"
    header="$libs_root/c-api.h"
    if [ ! -f "$libs_abi/libsherpa-onnx-c-api.so" ] || [ ! -f "$libs_abi/libonnxruntime.so" ] || [ ! -f "$header" ]; then
      mkdir -p "$libs_root"
      local tar="$libs_root/android.tar.bz2"
      local url="https://github.com/k2-fsa/sherpa-onnx/releases/download/v${SHERPA_VERSION}/sherpa-onnx-v${SHERPA_VERSION}-android.tar.bz2"
      echo "  下载官方 Android 库：$url"
      if command -v curl >/dev/null 2>&1; then
        curl -fsSL --max-time 180 -o "$tar" "$url" || { echo "下载失败：$url"; return 1; }
        curl -fsSL --max-time 60 -o "$header" \
          "https://raw.githubusercontent.com/k2-fsa/sherpa-onnx/v${SHERPA_VERSION}/sherpa-onnx/c-api/c-api.h" || { echo "c-api.h 下载失败"; return 1; }
      elif command -v wget >/dev/null 2>&1; then
        wget -q -O "$tar" "$url" || { echo "下载失败：$url"; return 1; }
        wget -q -O "$header" \
          "https://raw.githubusercontent.com/k2-fsa/sherpa-onnx/v${SHERPA_VERSION}/sherpa-onnx/c-api/c-api.h" || { echo "c-api.h 下载失败"; return 1; }
      else
        echo "缺 curl/wget，无法下载 sherpa-onnx Android 库；请用 --android-libs-dir 提供"
        return 1
      fi
      tar -xjf "$tar" -C "$libs_root" || { echo "解压 Android 库失败"; return 1; }
    fi
  fi
  if [ -z "$header" ] || [ ! -f "$header" ]; then
    echo "缺少 c-api.h（可用 --c-api-header 指定）"
    return 1
  fi
  if [ ! -f "$libs_abi/libsherpa-onnx-c-api.so" ] || [ ! -f "$libs_abi/libonnxruntime.so" ]; then
    echo "$abi 缺少 libsherpa-onnx-c-api.so / libonnxruntime.so：$libs_abi"
    return 1
  fi

  local ndk=""
  ndk="$(find_ndk || true)"
  if [ -z "$ndk" ]; then
    echo "未找到 Android NDK（可用 --ndk 指定，或 --probe-bin 传入预编译探针）"
    return 1
  fi
  local prebuilt=""
  prebuilt="$(ls -1d "$ndk"/toolchains/llvm/prebuilt/*/bin 2>/dev/null | head -1)"
  if [ -z "$prebuilt" ]; then
    echo "NDK 缺 toolchains/llvm/prebuilt/*/bin：$ndk"
    return 1
  fi
  local triple
  case "$abi" in
    arm64-v8a) triple="aarch64-linux-android" ;;
    armeabi-v7a) triple="armv7a-linux-androideabi" ;;
    x86_64) triple="x86_64-linux-android" ;;
    x86) triple="i686-linux-android" ;;
    *) echo "不支持的 ABI：$abi"; return 1 ;;
  esac
  local cc="$prebuilt/${triple}24-clang"
  if [ "$IS_MSYS" = 1 ] && [ -f "$cc.cmd" ]; then cc="$cc.cmd"; fi
  if [ ! -f "$cc" ]; then
    echo "找不到 NDK clang：$cc"
    return 1
  fi
  mkdir -p "$build_dir"
  cp -f "$PROBE_C" "$build_dir/android_sherpa_probe.c"
  cp -f "$header" "$build_dir/c-api.h"
  local lib_dir_native
  lib_dir_native="$(to_host_path "$libs_abi")"
  echo "  编译 $abi 探针（NDK: $ndk）"
  if ! (cd "$build_dir" && "$cc" -O2 -fPIE -pie -I . android_sherpa_probe.c \
        -L "$lib_dir_native" -lsherpa-onnx-c-api -lonnxruntime -lm \
        "-Wl,-rpath,\$ORIGIN" -o android_sherpa_probe) ; then
    echo "NDK 编译失败"
    return 1
  fi
  if [ ! -f "$build_dir/android_sherpa_probe" ]; then
    echo "编译产物不存在"
    return 1
  fi
  NATIVE_PROBE_BIN="$build_dir/android_sherpa_probe"
  NATIVE_LIBS_ABI="$libs_abi"
  return 0
}

# 构建 TTS 探针 APK；成功时设置 TTS_PROBE_APK
build_tts_probe_apk() {
  local sdk=""
  sdk="$(find_sdk || true)"
  if [ -z "$sdk" ]; then
    echo "未找到 Android SDK，无法构建 TTS 探针 APK"
    return 1
  fi
  local bt_dir=""
  bt_dir="$(ls -1d "$sdk"/build-tools/* 2>/dev/null | sort -V | tail -1)"
  if [ -z "$bt_dir" ]; then
    echo "Android SDK 缺 build-tools"
    return 1
  fi
  local aapt2="$bt_dir/aapt2" d8="$bt_dir/d8" zipalign="$bt_dir/zipalign" apksigner="$bt_dir/apksigner"
  [ -x "$aapt2" ] || aapt2="$aapt2.exe"
  [ -x "$d8" ] || d8="$d8.bat"
  [ -x "$zipalign" ] || zipalign="$zipalign.exe"
  [ -x "$apksigner" ] || apksigner="$apksigner.bat"
  local aj=""
  aj="$(ls -1 "$sdk"/platforms/android-*/android.jar 2>/dev/null | sort -V | tail -1)"
  if [ -z "$aj" ] || [ ! -f "$aj" ]; then
    echo "Android SDK 缺 platforms/android-*/android.jar"
    return 1
  fi
  local javac keytool jar_bin
  javac="$(command -v javac || true)"
  keytool="$(command -v keytool || true)"
  jar_bin="$(command -v jar || true)"
  if [ -z "$javac" ] || [ -z "$keytool" ] || [ -z "$jar_bin" ]; then
    echo "缺 JDK（javac/keytool/jar），无法构建 TTS 探针 APK"
    return 1
  fi
  local bdir="$OUT_DIR/tts_probe_build"
  rm -rf "$bdir"
  mkdir -p "$bdir/src"
  cp -f "$TTS_PROBE_SRC/AndroidManifest.xml" "$bdir/AndroidManifest.xml"
  cp -R "$TTS_PROBE_SRC/src/." "$bdir/src/"
  local aj_host
  aj_host="$(to_host_path "$aj")"
  (
    cd "$bdir" || exit 1
    "$aapt2" link -o unsigned.apk -I "$aj_host" --manifest AndroidManifest.xml || exit 1
    mkdir -p classes dex
    if ! "$javac" --release 11 -classpath "$aj_host" -d classes \
        src/com/mtts/deviceprobe/ProbeActivity.java >/dev/null 2>&1; then
      "$javac" -source 8 -target 8 -classpath "$aj_host" -d classes \
        src/com/mtts/deviceprobe/ProbeActivity.java || exit 1
    fi
    "$d8" --lib "$aj_host" --output dex classes/com/mtts/deviceprobe/*.class || exit 1
    cp unsigned.apk app.apk
    "$jar_bin" uf app.apk -C dex classes.dex || exit 1
    "$zipalign" -f 4 app.apk aligned.apk || exit 1
    if [ ! -f debug.keystore ]; then
      "$keytool" -genkeypair -keystore debug.keystore -storepass android \
        -keypass android -alias androiddebugkey \
        -dname "CN=Android Debug,O=Android,C=US" -keyalg RSA -keysize 2048 \
        -validity 10000 >/dev/null 2>&1 || exit 1
    fi
    "$apksigner" sign --ks debug.keystore --ks-pass pass:android \
      --key-pass pass:android --out tts-probe.apk aligned.apk || exit 1
  ) || { echo "TTS 探针 APK 构建失败"; return 1; }
  if [ ! -f "$bdir/tts-probe.apk" ]; then
    echo "TTS 探针 APK 未生成"
    return 1
  fi
  TTS_PROBE_APK="$bdir/tts-probe.apk"
  return 0
}

# ── 初始化本地环境 ──────────────────────────────────────────────────────────
PYTHON_BIN="$(find_python || true)"
if [ -z "$PYTHON_BIN" ]; then
  echo "错误：找不到 Python 3（可用 MTTS_PYTHON 指定解释器）" >&2
  exit 2
fi
mkdir -p "$OUT_DIR"
OUT_DIR="$(cd "$OUT_DIR" && pwd)"
RESULTS_TSV="$OUT_DIR/results.tsv"
DEVICE_TSV="$OUT_DIR/device.tsv"
: > "$RESULTS_TSV"
: > "$DEVICE_TSV"

echo "== Android sherpa-onnx 真机测试 =="
echo "仓库：$REPO_ROOT"
echo "输出：$OUT_DIR"

section "1. 本地制品自检"
if [ ! -f "$PKG_ZIP" ]; then
  record FAIL "package_prep" "离线包不存在：$PKG_ZIP"
  echo "请先生成离线包或通过 --package-zip 指定" >&2
  exit 2
fi
PREP_OUT="$("$PYTHON_BIN" "$HOST_PY" prep-package "$PKG_ZIP" "$OUT_DIR" 2>"$OUT_DIR/prep_package.err")"
PREP_RC=$?
if [ $PREP_RC -ne 0 ]; then
  record FAIL "package_prep" "$(tr '\n' ' ' < "$OUT_DIR/prep_package.err")"
  exit 2
fi
eval "$PREP_OUT"
[ -n "$SID_OVERRIDE" ] && SID="$SID_OVERRIDE"
[ -n "$NS_OVERRIDE" ] && NS="$NS_OVERRIDE"
[ -n "$NSW_OVERRIDE" ] && NSW="$NSW_OVERRIDE"
[ -n "$LS_OVERRIDE" ] && LS="$LS_OVERRIDE"
[ -n "$VOICE_NAME_OVERRIDE" ] && VOICE_NAME="$VOICE_NAME_OVERRIDE"
[ -n "$VOICE_CODE_OVERRIDE" ] && VOICE_CODE="$VOICE_CODE_OVERRIDE"
NATIVE_MODEL_DIR="${MODEL_DIR_OVERRIDE:-$MODEL_DIR}"
if [ ! -f "$NATIVE_MODEL_DIR/model.onnx" ]; then
  record FAIL "model_dir" "模型目录无效：$NATIVE_MODEL_DIR"
  exit 2
fi
record PASS "package_prep" "zip=$(basename "$ZIP_ABS") engine=$PKG_ENGINE code=$VOICE_CODE name=$VOICE_NAME sid=$SID sr=$SR ns=$NS model=$(printf '%s' "$MODEL_SHA256" | cut -c1-12)… bytes=$MODEL_BYTES convInteger=${CONV_INTEGER:-na}"
if [ "$PKG_OK" != "1" ]; then
  record FAIL "package_verify" "离线包自检未通过（缺失：$REQUIRED_MISSING）"
else
  record PASS "package_verify" "config.yaml/engines.yaml/必需文件/模型体积/无 ConvInteger 均通过"
fi

# ── 无设备模式：只构建探针 ──────────────────────────────────────────────────
if [ "$BUILD_ONLY" = 1 ]; then
  section "2. 构建探针（--build-only，默认 arm64-v8a）"
  TARGET_ABI="arm64-v8a"
  if build_native_probe "$TARGET_ABI"; then
    record PASS "native_build" "$TARGET_ABI 探针编译成功：$(basename "$NATIVE_PROBE_BIN")"
  else
    record FAIL "native_build" "原生探针构建失败"
  fi
  if [ "$SKIP_TTS_PROBE" = 0 ]; then
    if build_tts_probe_apk; then
      record PASS "tts_probe_build" "APK 构建成功：$(basename "$TTS_PROBE_APK") ($(wc -c < "$TTS_PROBE_APK") B)"
    else
      record SKIP "tts_probe_build" "APK 构建不可用（缺 SDK/JDK）"
    fi
  else
    record SKIP "tts_probe_build" "--skip-tts-probe"
  fi
  "$PYTHON_BIN" "$HOST_PY" build-report "$OUT_DIR" "$RESULTS_TSV" "$DEVICE_TSV"
  exit $?
fi

# ── 设备探测 ────────────────────────────────────────────────────────────────
section "2. 设备探测"
ADB="$(find_adb || true)"
if [ -z "$ADB" ]; then
  record FAIL "adb" "找不到 adb（可用 --adb 指定）"
  "$PYTHON_BIN" "$HOST_PY" build-report "$OUT_DIR" "$RESULTS_TSV" "$DEVICE_TSV"
  exit 2
fi
echo "adb：$ADB"
DEVS="$(adb_run devices | awk 'NR>1 && NF>=2 {print $1"\t"$2}')"
if [ -z "$DEVS" ]; then
  record FAIL "device" "未检测到 Android 设备（请开启 USB 调试并连接后重试）"
  "$PYTHON_BIN" "$HOST_PY" build-report "$OUT_DIR" "$RESULTS_TSV" "$DEVICE_TSV"
  exit 2
fi
if [ -z "$SERIAL" ]; then
  ONLINE="$(printf '%s\n' "$DEVS" | awk -F'\t' '$2=="device" {print $1}')"
  CNT="$(printf '%s\n' "$ONLINE" | sed '/^$/d' | wc -l | tr -d ' ')"
  if [ "$CNT" -eq 1 ]; then
    SERIAL="$ONLINE"
  else
    echo "检测到多台/无在线设备：" >&2
    printf '%s\n' "$DEVS" | sed 's/^/  /' >&2
    record FAIL "device" "请用 --serial 指定唯一在线设备"
    "$PYTHON_BIN" "$HOST_PY" build-report "$OUT_DIR" "$RESULTS_TSV" "$DEVICE_TSV"
    exit 2
  fi
else
  ST="$(printf '%s\n' "$DEVS" | awk -F'\t' -v s="$SERIAL" '$1==s {print $2}')"
  if [ -z "$ST" ]; then
    record FAIL "device" "未找到指定设备：$SERIAL"
    "$PYTHON_BIN" "$HOST_PY" build-report "$OUT_DIR" "$RESULTS_TSV" "$DEVICE_TSV"
    exit 2
  fi
  if [ "$ST" != "device" ]; then
    record FAIL "device" "设备状态为 $ST（请确认 USB 调试授权）"
    "$PYTHON_BIN" "$HOST_PY" build-report "$OUT_DIR" "$RESULTS_TSV" "$DEVICE_TSV"
    exit 2
  fi
fi
echo "设备：$SERIAL"
MODEL="$(adb_sh "getprop ro.product.model" | tr -d '\r')"
ANDROID_VER="$(adb_sh "getprop ro.build.version.release" | tr -d '\r')"
SDK_VER="$(adb_sh "getprop ro.build.version.sdk" | tr -d '\r')"
ABI_LIST="$(adb_sh "getprop ro.product.cpu.abilist" | tr -d '\r')"
if [ -z "$ABI_LIST" ]; then ABI_LIST="$(adb_sh "getprop ro.product.cpu.abi" | tr -d '\r')"; fi
TARGET_ABI=""
for cand in arm64-v8a armeabi-v7a x86_64 x86; do
  case ",$ABI_LIST," in *",$cand,"*) TARGET_ABI="$cand"; break ;; esac
done
{
  printf 'serial\t%s\n' "$SERIAL"
  printf 'model\t%s\n' "$MODEL"
  printf 'android\t%s\n' "$ANDROID_VER"
  printf 'sdk\t%s\n' "$SDK_VER"
  printf 'abilist\t%s\n' "$ABI_LIST"
  printf 'abi\t%s\n' "$TARGET_ABI"
} >> "$DEVICE_TSV"
record PASS "device" "$MODEL / Android $ANDROID_VER (API $SDK_VER) / ABI=$ABI_LIST"
if [ -z "$TARGET_ABI" ]; then
  record FAIL "abi" "设备 ABI 不受支持：$ABI_LIST"
  "$PYTHON_BIN" "$HOST_PY" build-report "$OUT_DIR" "$RESULTS_TSV" "$DEVICE_TSV"
  exit 2
fi

# 应用安装检查
APP_PATH="$(adb_sh "pm path $APP_PKG" | tr -d '\r' | head -1)"
APP_INSTALLED=0
if [ -n "$APP_PATH" ]; then
  APP_INSTALLED=1
  APP_VER="$(adb_sh "dumpsys package $APP_PKG" | tr -d '\r' | grep -E 'versionName=|versionCode=' | head -2 | tr '\n' ' ')"
  printf 'multitts_version\t%s\n' "$APP_VER" >> "$DEVICE_TSV"
  record PASS "multitts_installed" "org.nobody.multitts 已安装（$APP_VER）"
else
  record FAIL "multitts_installed" "未安装 MultiTTS（$APP_PKG）"
fi

# ── 3. 原生 sherpa-onnx 真机推理 ─────────────────────────────────────────────
section "3. 原生 sherpa-onnx 真机推理"
if [ "$SKIP_NATIVE" = 1 ]; then
  record SKIP "native_build" "--skip-native"
else
  if build_native_probe "$TARGET_ABI"; then
    record PASS "native_build" "$TARGET_ABI 探针就绪：$(basename "$NATIVE_PROBE_BIN")"
  else
    record FAIL "native_build" "原生探针构建失败（需 NDK 或 --probe-bin）"
  fi
  if [ -n "${NATIVE_PROBE_BIN:-}" ]; then
    DEV_DIR="/data/local/tmp/mtts_sherpa_probe"
    adb_sh "rm -rf $DEV_DIR && mkdir -p $DEV_DIR/model $DEV_DIR/texts" >/dev/null 2>&1
    echo "  推送探针/库/模型到 $DEV_DIR（模型约 $(du -m "$NATIVE_MODEL_DIR" | awk '{print $1}') MB）…"
    adb_dev push "$(to_host_path "$NATIVE_PROBE_BIN")" "$DEV_DIR/android_sherpa_probe" >/dev/null || record FAIL "native_push" "探针 push 失败"
    adb_dev push "$(to_host_path "$NATIVE_LIBS_ABI/libsherpa-onnx-c-api.so")" "$DEV_DIR/libsherpa-onnx-c-api.so" >/dev/null || record FAIL "native_push" "libsherpa-onnx-c-api.so push 失败"
    adb_dev push "$(to_host_path "$NATIVE_LIBS_ABI/libonnxruntime.so")" "$DEV_DIR/libonnxruntime.so" >/dev/null || record FAIL "native_push" "libonnxruntime.so push 失败"
    adb_sh "chmod 755 $DEV_DIR/android_sherpa_probe" >/dev/null 2>&1
    if adb_dev push "$(to_host_path "$NATIVE_MODEL_DIR")/." "$DEV_DIR/model" >/dev/null 2>&1; then
      record PASS "native_push" "探针/库/模型已推送（$DEV_DIR）"
    else
      record FAIL "native_push" "模型目录 push 失败"
    fi

    TAGS=(zh zh_punct zh_en en ref_like)
    TEXTS=(
      "今天天气很好"
      "你好，世界！"
      "MeloTTS 中文语音合成测试。"
      "Hello world, this is a test."
      "首先呢就是这一轮全球金融动荡的表现"
    )
    mkdir -p "$OUT_DIR/native"
    for idx in "${!TAGS[@]}"; do
      tag="${TAGS[$idx]}"
      printf '%s' "${TEXTS[$idx]}" > "$OUT_DIR/native/text_$tag.txt"
      adb_dev push "$(to_host_path "$OUT_DIR/native/text_$tag.txt")" "$DEV_DIR/texts/$tag.txt" >/dev/null 2>&1
    done
    adb_dev logcat -c >/dev/null 2>&1 || true
    NATIVE_OK=1
    for idx in "${!TAGS[@]}"; do
      tag="${TAGS[$idx]}"
      probe_log="$OUT_DIR/native/${tag}.log"
      probe_out="$(adb_sh "cd $DEV_DIR && LD_LIBRARY_PATH=$DEV_DIR ./android_sherpa_probe --model-dir $DEV_DIR/model --sid $SID --text-file $DEV_DIR/texts/$tag.txt --out $DEV_DIR/out_$tag.wav --noise-scale $NS --noise-scale-w $NSW --length-scale $LS --speed 1.0 --threads $THREADS" 2>&1 | tr -d '\r')"
      probe_rc=$?
      printf '%s\n' "$probe_out" > "$probe_log"
      json_line="$(printf '%s\n' "$probe_out" | grep '^{"ok"' | tail -1)"
      wav_local="$OUT_DIR/native/$tag.wav"
      adb_dev pull "$DEV_DIR/out_$tag.wav" "$(to_host_path "$wav_local")" >/dev/null 2>&1 || true
      wav_json="$("$PYTHON_BIN" "$HOST_PY" verify-wav "$wav_local" --expect-sr "$SR" 2>/dev/null || true)"
      if [ $probe_rc -eq 0 ] && printf '%s' "$json_line" | grep -q '"ok":true' \
         && printf '%s' "$wav_json" | grep -q '"ok": true'; then
        detail="$(printf '%s' "$json_line" | sed -E 's/.*"sample_rate":([0-9]+).*"samples":([0-9]+).*"rms":([0-9.]+).*"peak":([0-9.]+).*/\1Hz \2 samples rms=\3 peak=\4/')"
        record PASS "native:$tag" "$detail"
      else
        NATIVE_OK=0
        record FAIL "native:$tag" "rc=$probe_rc probe=$(printf '%s' "$json_line" | cut -c1-160) wav=$(printf '%s' "$wav_json" | cut -c1-160)"
      fi
    done
    adb_dev logcat -d > "$OUT_DIR/logcat_native.txt" 2>/dev/null || true
    if logcat_has_fatal "$OUT_DIR/logcat_native.txt"; then
      record FAIL "native_logcat" "logcat 命中崩溃/算子缺失关键字（见 logcat_native.txt）"
    else
      record PASS "native_logcat" "未出现 OfflineTts_newFromFile/ConvInteger/Fatal signal 等错误"
    fi
    if [ "$KEEP_DEVICE_FILES" = 0 ]; then
      adb_sh "rm -rf $DEV_DIR" >/dev/null 2>&1 || true
    fi
  fi
fi

# ── 4. MultiTTS 离线包部署 / 启动 / TTS 服务探针 ─────────────────────────────
section "4. MultiTTS 离线包部署与应用级验证"
VOICE_DIR="/sdcard/Android/data/$APP_PKG/files/voice"
VOICE_MODEL_DIR="$VOICE_DIR/$PKG_ENGINE/$MODEL_DIR_REL"
VOICE_MODEL_PATH="$VOICE_MODEL_DIR/model.onnx"
if [ "$SKIP_MULTITTS" = 1 ]; then
  record SKIP "multitts_push" "--skip-multitts"
elif [ "$APP_INSTALLED" != "1" ]; then
  record SKIP "multitts_push" "未安装 MultiTTS，跳过应用级部署测试"
else
  UPLOAD_ZIP="$OUT_DIR/upload_package.zip"
  cp -f "$ZIP_ABS" "$UPLOAD_ZIP"
  if adb_dev push "$(to_host_path "$UPLOAD_ZIP")" "/sdcard/Download/$ZIP_BASENAME" >/dev/null 2>&1; then
    record PASS "multitts_push" "已推送 /sdcard/Download/$ZIP_BASENAME"
  else
    record FAIL "multitts_push" "推送离线包到 /sdcard/Download 失败"
  fi
  # 等待导入（支持已导入或手动 UI 导入）
  imported=0
  if adb_sh "test -f $VOICE_MODEL_PATH && echo yes || echo no" 2>/dev/null | tr -d '\r' | grep -q yes; then
    imported=1
    record PASS "multitts_import" "检测到已导入：$VOICE_MODEL_PATH"
  elif [ "$NO_WAIT_IMPORT" = 1 ]; then
    record FAIL "multitts_import" "未导入且指定了 --no-wait-import"
  else
    echo
    echo "  >>> 请在手机上完成导入：打开 MultiTTS → 右上角 ⋮ → 导入数据"
    echo "  >>> 选择 /sdcard/Download/$ZIP_BASENAME（不要先解压），脚本将等待最多 ${IMPORT_TIMEOUT}s …"
    waited=0
    while [ "$waited" -lt "$IMPORT_TIMEOUT" ]; do
      sleep 3
      waited=$((waited + 3))
      if adb_sh "test -f $VOICE_MODEL_PATH && echo yes || echo no" 2>/dev/null | tr -d '\r' | grep -q yes; then
        imported=1
        break
      fi
      if [ $((waited % 15)) -eq 0 ]; then echo "  … 已等待 ${waited}s"; fi
    done
    if [ "$imported" = 1 ]; then
      record PASS "multitts_import" "检测到导入完成：$VOICE_MODEL_PATH"
    else
      record FAIL "multitts_import" "等待 ${IMPORT_TIMEOUT}s 未检测到导入（请手动导入后重跑）"
    fi
  fi

  if [ "$imported" = 1 ]; then
    mkdir -p "$OUT_DIR/multitts"
    # 拉取配置并核对
    adb_dev pull "$VOICE_DIR/config.yaml" "$(to_host_path "$OUT_DIR/multitts/config.yaml")" >/dev/null 2>&1 || true
    adb_dev pull "$VOICE_DIR/engines.yaml" "$(to_host_path "$OUT_DIR/multitts/engines.yaml")" >/dev/null 2>&1 || true
    if [ -f "$OUT_DIR/multitts/config.yaml" ] \
       && grep -q "code: '$VOICE_CODE'" "$OUT_DIR/multitts/config.yaml" \
       && grep -qF "\"speakerId\":\"$SID\"" "$OUT_DIR/multitts/config.yaml"; then
      record PASS "multitts_config" "设备端 config.yaml 含 code=$VOICE_CODE / speakerId=$SID"
    else
      record FAIL "multitts_config" "设备端 config.yaml 缺 code=$VOICE_CODE 或 speakerId=$SID（见 multitts/config.yaml）"
    fi
    # 设备端模型哈希
    dev_sha="$(adb_sh "sha256sum $VOICE_MODEL_PATH" 2>/dev/null | tr -d '\r' | awk '{print $1}')"
    if [ -n "$dev_sha" ] && [ "$dev_sha" = "$MODEL_SHA256" ]; then
      record PASS "multitts_model_file" "设备端 model.onnx SHA-256 与主机一致（$(printf '%s' "$dev_sha" | cut -c1-12)…）"
    else
      dev_size="$(adb_sh "stat -c %s $VOICE_MODEL_PATH" 2>/dev/null | tr -d '\r')"
      if [ -n "$dev_sha" ]; then
        record FAIL "multitts_model_file" "设备端 SHA-256 不一致：dev=$dev_sha host=$MODEL_SHA256"
      elif [ -n "$dev_size" ] && [ "$dev_size" = "$MODEL_BYTES" ]; then
        record WARN "multitts_model_file" "设备无 sha256sum，仅核对体积一致（$dev_size B）"
      else
        record FAIL "multitts_model_file" "无法核对设备端模型（sha=$dev_sha size=$dev_size host_bytes=$MODEL_BYTES）"
      fi
    fi
    # 必需资源检查
    miss=""
    for f in tokens.txt lexicon.txt phone.fst date.fst number.fst new_heteronym.fst dict/jieba.dict.utf8; do
      if ! adb_sh "test -f $VOICE_MODEL_DIR/$f && echo yes || echo no" 2>/dev/null | tr -d '\r' | grep -q yes; then
        miss="$miss $f"
      fi
    done
    if [ -z "$miss" ]; then
      record PASS "multitts_files" "设备端模型目录必需资源齐全（tokens/lexicon/fst/dict）"
    else
      record FAIL "multitts_files" "设备端缺少资源：$miss"
    fi

    # 启动应用并检查崩溃
    adb_sh "am force-stop $APP_PKG" >/dev/null 2>&1 || true
    adb_dev logcat -c >/dev/null 2>&1 || true
    ACT="$(adb_sh "cmd package resolve-activity --brief $APP_PKG" 2>/dev/null | tr -d '\r' | tail -1)"
    case "$ACT" in
      */*) adb_sh "am start -n $ACT" >/dev/null 2>&1 || true ;;
      *) adb_sh "monkey -p $APP_PKG -c android.intent.category.LAUNCHER 1" >/dev/null 2>&1 || true ;;
    esac
    sleep 5
    pid="$(adb_sh "pidof $APP_PKG" 2>/dev/null | tr -d '\r')"
    adb_dev logcat -d > "$OUT_DIR/logcat_multitts_launch.txt" 2>/dev/null || true
    if [ -n "$pid" ] && ! logcat_has_fatal "$OUT_DIR/logcat_multitts_launch.txt"; then
      record PASS "multitts_launch" "应用启动存活 pid=$pid，logcat 无崩溃/算子缺失"
    elif [ -z "$pid" ]; then
      record FAIL "multitts_launch" "应用启动后进程不存在（疑似闪退，见 logcat_multitts_launch.txt）"
    else
      record FAIL "multitts_launch" "logcat 命中崩溃/算子缺失关键字（见 logcat_multitts_launch.txt）"
    fi

    # TTS 探针 APK：标准 Android TextToSpeech → MultiTTS TTS_SERVICE → wav
    if [ "$SKIP_TTS_PROBE" = 1 ]; then
      record SKIP "tts_probe" "--skip-tts-probe"
    else
      if build_tts_probe_apk; then
        record PASS "tts_probe_build" "APK 构建成功（$(wc -c < "$TTS_PROBE_APK") B）"
        if adb_dev install -r -t "$(to_host_path "$TTS_PROBE_APK")" 2>&1 | tr -d '\r' | grep -q 'Success'; then
          record PASS "tts_probe_install" "com.mtts.deviceprobe 安装成功"
          adb_sh "am force-stop $PROBE_PKG" >/dev/null 2>&1 || true
          probe_res_dir="/sdcard/Android/data/$PROBE_PKG/files"
          adb_sh "rm -f $probe_res_dir/result.txt $probe_res_dir/probe.wav" >/dev/null 2>&1 || true
          adb_dev logcat -c >/dev/null 2>&1 || true
          text_b64="$(printf '%s' "$TEST_TEXT" | base64 | tr -d '\r\n')"
          voice_b64="$(printf '%s' "$VOICE_NAME" | base64 | tr -d '\r\n')"
          adb_sh "am start -n $PROBE_PKG/.ProbeActivity --ez b64 true --es text_b64 $text_b64 --es voice_b64 $voice_b64" >/dev/null 2>&1 || true
          waited=0
          got=0
          while [ "$waited" -lt 60 ]; do
            sleep 2
            waited=$((waited + 2))
            if adb_sh "test -f $probe_res_dir/result.txt && echo yes || echo no" 2>/dev/null | tr -d '\r' | grep -q yes; then
              got=1
              break
            fi
          done
          mkdir -p "$OUT_DIR/tts_probe"
          if [ "$got" = 1 ]; then
            adb_dev pull "$probe_res_dir/result.txt" "$(to_host_path "$OUT_DIR/tts_probe/result.txt")" >/dev/null 2>&1 || true
            adb_dev pull "$probe_res_dir/probe.wav" "$(to_host_path "$OUT_DIR/tts_probe/probe.wav")" >/dev/null 2>&1 || true
            res_txt="$(tr '\n' ' ' < "$OUT_DIR/tts_probe/result.txt" 2>/dev/null || true)"
            wav_json="$("$PYTHON_BIN" "$HOST_PY" verify-wav "$OUT_DIR/tts_probe/probe.wav" 2>/dev/null || true)"
            if printf '%s' "$res_txt" | grep -q '^OK' && printf '%s' "$wav_json" | grep -q '"ok": true'; then
              chosen="$(printf '%s\n' "$res_txt" | sed -n 's/.*voice=\([^ ]*\).*/\1/p')"
              record PASS "tts_probe_synth" "synthesizeToFile 成功：$wav_json"
              if printf '%s' "$chosen" | grep -Fq "$VOICE_NAME"; then
                record PASS "tts_probe_voice" "命中目标音色：$chosen"
              elif [ -z "$chosen" ] || [ "$chosen" = "default" ]; then
                record WARN "tts_probe_voice" "引擎返回默认音色（未能确认选中「$VOICE_NAME」）"
              else
                record FAIL "tts_probe_voice" "选中的是「$chosen」而非目标「$VOICE_NAME」"
              fi
            else
              record FAIL "tts_probe_synth" "result=$res_txt wav=$wav_json"
            fi
          else
            record FAIL "tts_probe_synth" "60s 内未收到 result.txt（见 logcat_tts_probe.txt）"
          fi
          adb_dev logcat -d > "$OUT_DIR/logcat_tts_probe.txt" 2>/dev/null || true
          if logcat_has_fatal "$OUT_DIR/logcat_tts_probe.txt"; then
            record FAIL "tts_probe_logcat" "logcat 命中崩溃/算子缺失关键字（见 logcat_tts_probe.txt）"
          else
            record PASS "tts_probe_logcat" "logcat 无崩溃/算子缺失关键字"
          fi
          if [ "$KEEP_PROBE_APP" = 0 ]; then
            adb_run -s "$SERIAL" uninstall "$PROBE_PKG" >/dev/null 2>&1 || true
          fi
        else
          record FAIL "tts_probe_install" "探针 APK 安装失败"
        fi
      else
        record SKIP "tts_probe_build" "缺 Android SDK/JDK，跳过 TTS 服务探针"
      fi
    fi
  fi
fi

# ── 5. 汇总 ─────────────────────────────────────────────────────────────────
"$PYTHON_BIN" "$HOST_PY" build-report "$OUT_DIR" "$RESULTS_TSV" "$DEVICE_TSV"
RC=$?
echo
echo "本地产物：$OUT_DIR"
echo "  report.json           结构化结果"
echo "  native/*.wav          原生探针真机合成样例（拉回主机）"
echo "  tts_probe/probe.wav   MultiTTS TTS 服务合成样例（如启用）"
echo "  logcat_*.txt          各阶段设备日志"
exit $RC
