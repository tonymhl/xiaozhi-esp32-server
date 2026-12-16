#!/bin/bash
# 小智ESP32服务器 - 离线一键部署脚本（Ubuntu）
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

echo "=================================================="
echo " 小智离线部署  目录: $DIR"
echo "=================================================="

if [ "$(id -u)" -ne 0 ]; then echo "请用 root 或 sudo 运行"; exit 1; fi

# 选择 compose 命令（优先独立二进制）
COMPOSE=""
if [ -x ./bin/docker-compose ]; then COMPOSE="./bin/docker-compose";
elif command -v docker-compose >/dev/null 2>&1; then COMPOSE="docker-compose";
elif docker compose version >/dev/null 2>&1; then COMPOSE="docker compose";
else echo "未找到 docker compose，请检查 bin/docker-compose"; exit 1; fi
echo "使用 Compose: $COMPOSE"

# 目录准备
mkdir -p mysql/data redis/data uploadfile data
chmod 777 mysql/data redis/data 2>/dev/null || true
mkdir -p docker-config

# 加载镜像
for name in server web mysql redis; do
  f="images/${name}.tar"
  if [ ! -f "$f" ]; then echo "[跳过] 缺失 $f"; continue; fi
  echo ">>> 加载镜像 $name"
  docker load -i "$f"
done

echo ">>> 启动服务"
$COMPOSE -f docker-compose-offline.yml up -d

echo ">>> 等待 MySQL 就绪 ..."
for i in $(seq 1 36); do
  if docker exec xiaozhi-esp32-server-db mysqladmin ping -h localhost --silent >/dev/null 2>&1; then
    echo "MySQL 就绪"; break
  fi
  sleep 5; echo -n "."
done

echo
echo ">>> 容器状态"
$COMPOSE -f docker-compose-offline.yml ps

IP=$(hostname -I | awk '{print $1}')
echo
echo "=================================================="
echo " 部署完成"
echo "   Web控制台 : http://${IP}:8002"
echo "   WebSocket : ws://${IP}:8001/xiaozhi/v1/"
echo "   HTTP/视觉 : http://${IP}:8003"
echo "   查看日志  : $COMPOSE -f docker-compose-offline.yml logs -f"
echo "=================================================="
