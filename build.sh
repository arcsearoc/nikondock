#!/bin/bash
# NikonDock 构建脚本：多架构 Docker 镜像 + fnpack 打包 FPK
#
# 用法:
#   ./build.sh image            # 只构建镜像（本机架构，推送可选）
#   ./build.sh image --push     # 构建并推送多架构镜像
#   ./build.sh fpk              # 只打 FPK 包（需 fnpack 在 PATH）
#   ./build.sh all              # 镜像(多架构) + FPK
#
# 说明:
#   - 镜像 tag 由 nikondock/manifest 的 version 字段决定。
#   - 本地调试可用 fnpack build --nosign 跳过签名。
#   - fnpack build 失败时退出码可能仍是 0，必须同时检查 .fpk 产物是否存在
#     且 mtime 不早于本次构建开始时间（参考 fn-os-apps 踩坑记录 1.1）。

set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
APP_DIR="$ROOT/nikondock"
SRC_DIR="$ROOT/src"

VERSION="$(grep -E '^version' "$APP_DIR/manifest" | head -1 | sed 's/.*= *//')"
IMAGE="ghcr.io/arcsearoc/nikondock"

log() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }

build_image() {
    local push="${1:-false}"
    log "构建镜像 $IMAGE:$VERSION (linux/amd64,linux/arm64)"
    local platforms="linux/amd64,linux/arm64"
    local extra=""
    if [ "$push" != "--push" ]; then
        # 本地只构建当前架构便于调试
        platforms="linux/$(docker version --format '{{.Server.Os}}')/$(docker version --format '{{.Server.Arch}}' | sed 's/v//')"
        extra="--load"
    fi
    docker buildx create --name nikondock-builder --use 2>/dev/null || docker buildx use nikondock-builder
    # shellcheck disable=SC2086
    docker buildx build \
        --platform "$platforms" \
        --tag "$IMAGE:$VERSION" \
        --tag "$IMAGE:latest" \
        $extra \
        $([ "$push" = "--push" ] && echo --push) \
        "$SRC_DIR"
}

build_fpz() {
    command -v fnpack >/dev/null || { echo "fnpack 未安装：https://developer.fnnas.com/docs/cli/fnpack/"; exit 1; }
    log "打包 FPK (version=$VERSION)"
    local start_ts
    start_ts="$(date +%s)"
    cd "$APP_DIR"
    fnpack build "${FPK_ARGS:-}" || true
    # fnpack 失败可能仍返回 0：检查产物存在且是新的
    local fpk="$APP_DIR/nikondock.fpk"
    if [ ! -f "$fpk" ]; then
        echo "❌ 打包失败：未生成 $fpk"
        exit 1
    fi
    local mtime
    mtime="$(stat -f %m "$fpk" 2>/dev/null || stat -c %Y "$fpk")"
    if [ "$mtime" -lt "$start_ts" ]; then
        echo "❌ 打包失败：fpk 是旧产物（静默失败）"
        exit 1
    fi
    log "✅ $fpk ($(du -h "$fpk" | cut -f1))"
}

cmd="${1:-all}"
shift || true

case "$cmd" in
    image) build_image "${1:-}" ;;
    fpk)   build_fpz ;;
    all)   build_image "${1:-}"; build_fpz ;;
    *)     echo "用法: $0 {image|fpk|all} [--push]"; exit 1 ;;
esac