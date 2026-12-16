#!/usr/bin/env bash
# 下载本地 arm64 开发镜像所需的系统依赖 deb（ffmpeg/libopus 等）到 debs-local/
# 用途：Dockerfile-server-local 会 COPY 该目录做离线安装，规避容器拉大包易中断的问题。
# 用法：在仓库根目录执行  bash offline-deploy/local/fetch-local-deps.sh
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="$DIR/debs-local"
mkdir -p "$OUT"

echo ">>> 解析 arm64 依赖 URL 列表 ..."
docker run --rm --platform linux/arm64 python:3.10-slim bash -c \
  "sed -i 's|deb.debian.org|mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list /etc/apt/sources.list.d/*.sources 2>/dev/null; \
   apt-get update -qq && apt-get install -y --print-uris --no-install-recommends libopus0 ffmpeg ca-certificates" \
  2>/dev/null | grep -oE "'http[^']+\.deb'" | tr -d "'" > "$OUT/urls.txt"

echo ">>> 下载 $(wc -l < "$OUT/urls.txt") 个 deb 到 $OUT ..."
(cd "$OUT" && xargs -P 5 -n 1 curl -sSL --retry 6 --retry-delay 2 --retry-all-errors -O < urls.txt)
echo ">>> 完成：$(ls -1 "$OUT"/*.deb | wc -l) 个 deb, $(du -sh "$OUT" | cut -f1)"
