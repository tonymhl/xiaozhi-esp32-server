# 小智 ESP32 服务器 · 离线迁移部署 / 本地运行 / ESP32 接入 指南

本指南覆盖三件事：

1. **方式 A**：把离线部署包手动上传到内网离线服务器 `10.3.193.201`（真实内网地址 `10.100.193.201`）并完成完整部署；
2. **方式 B**：在**本地 Mac** 运行同一套后端（推荐，用于打通"云-边-端"演示）；
3. **ESP32 固件**如何配置 OTA / WebSocket 指向本套后端。

---

## 0. 架构与端口

```
ESP32 设备 ──OTA/WebSocket──► xiaozhi-esp32-server ──► 内网大模型 (models.gds-services.com / 10.128.6.50)
                                       │
                                       └── tools ──► 温度负载率后端 (hvac :9000) ──► 前端 http://10.3.193.201:8091/
```

| 服务 | 容器 | 端口(内网部署) | 端口(本地Mac) | 说明 |
|------|------|-----|-----|------|
| 主服务 WS/OTA | xiaozhi-esp32-server | 8001→8000 / 8003 | **8000→8000** / 8003 | ESP32 接入 |
| 智控台 | xiaozhi-esp32-server-web | 8002 | 8002 | Vue+SpringBoot |
| 离线TTS | xiaozhi-esp32-server-tts | 内部 8880 | 内部 8880 | sherpa-onnx |
| MySQL / Redis | xiaozhi-esp32-server-db/redis | 内部 | 内部 | 仅智控台用 |

> 内网服务器 8000/9000 已被 hvac 原生服务占用，故主服务 WS 映射到 **8001**；本地 Mac 无冲突，直接用 **8000**（与 ESP32 固件默认端口一致）。

---

## 1. 方式 A：内网离线服务器部署（10.3.193.201）

### 1.1 前置条件
- 目标机：Ubuntu 24.04 x86_64，已装 Docker 27.x（**无需** docker-compose，包内自带 `bin/docker-compose`）。
- 端口 8001/8002/8003 空闲；`/data` 有 ≥10G 空间。
- 该环境**离线**：所有镜像/模型/依赖均已打进部署包。

### 1.2 上传部署包
离线包形如 `xiaozhi-offline-deployment-YYYYMMDD-HHMMSS/`。
在本机（能访问目标机时，VPN 用 `10.3.193.201`）执行：

```bash
# 方式一：rsync（可断点续传，推荐；约 3.2G，~3~4MB/s）
rsync -a --partial --progress ./xiaozhi-offline-deployment-YYYYMMDD-HHMMSS/ \
      root@10.3.193.201:/data/xiaozhi/

# 方式二：打包后 scp
tar czf pkg.tar.gz xiaozhi-offline-deployment-YYYYMMDD-HHMMSS
scp pkg.tar.gz root@10.3.193.201:/data/ && \
ssh root@10.3.193.201 'cd /data && tar xzf pkg.tar.gz && mv xiaozhi-offline-deployment-* xiaozhi'
```

### 1.3 一键部署
```bash
ssh root@10.3.193.201
cd /data/xiaozhi
chmod +x deploy.sh bin/docker-compose
./deploy.sh            # 加载镜像→启动→等待MySQL就绪
```

### 1.4 验证
```bash
cd /data/xiaozhi
./bin/docker-compose -f docker-compose-offline.yml ps
# 6 个容器均 Up；db/redis 显示 healthy

# 主服务日志应出现：llm/intent/memory/vad/asr 全部“初始化成功”
docker logs xiaozhi-esp32-server | tail -30

# OTA（应返回配置里的 ws 地址）
curl -s -X POST http://127.0.0.1:8003/xiaozhi/ota/ \
     -H "Device-Id: 00:11:22:33:44:55" -H "Client-Id: t" -d '{}'
# → {"websocket":{"url":"ws://10.100.193.201:8001/xiaozhi/v1/", ...}}

# 智控台
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8002/         # 200
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8002/xiaozhi/ # 200（manager-api）

# 离线TTS
docker exec xiaozhi-esp32-server python -c "import urllib.request,json;d=json.dumps({'input':'温度22度负载90%'}).encode();print(urllib.request.urlopen(urllib.request.Request('http://xiaozhi-tts:8880/v1/audio/speech',data=d,headers={'Content-Type':'application/json'}),timeout=30).status)"
```

访问地址（VPN / 内网）：
- 智控台：`http://10.3.193.201:8002` 或 `http://10.100.193.201:8002`
- OTA：`http://10.100.193.201:8003/xiaozhi/ota/`
- WebSocket：`ws://10.100.193.201:8001/xiaozhi/v1/`

### 1.5 大模型 TLS 证书问题（重要）
内网大模型证书是 GlobalSign 通配符 `*.gds-services.com`。**用 IP 访问**会报
`SSL: no alternative certificate subject name matches target host name '10.128.6.50'`。
修复：**用域名访问 + 把域名解析到该 IP**。`docker-compose-offline.yml` 已内置：

```yaml
extra_hosts:
  - "models.gds-services.com:10.128.6.50"
```

对应配置项（`data/.config.yaml`）：
```yaml
LLM:
  LocalLLM:
    base_url: https://models.gds-services.com/v1   # 不要写 https://10.128.6.50/v1
```

### 1.6 常见问题
| 现象 | 处理 |
|------|------|
| `platform does not match` (arm64/amd64) | 镜像架构不符。**本包已全部为 amd64**（含 `mysql:8.0.28`/`redis:6.2.6`），x86 目标机可直接加载；若自建须 `docker pull --platform linux/amd64 …`。 |
| 目标机已有 `mysql:8.0.28`/`redis:6.2.6` | 与本包镜像同版本，可直接复用；若版本不同再按需 `docker load`。 |
| `dependency … redis is unhealthy` | Redis 镜像架构错误（同上）。 |
| OTA 返回 `ws://172.x`（容器内网IP） | 说明 `data/.config.yaml` 的 `server.websocket` 未设置，改为 `ws://10.100.193.201:8001/xiaozhi/v1/`。 |
| 主服务日志 `ASR模块初始化未完成（可用内存不足）` | FunASR 需 ≥3GB 可用内存，给容器/宿主机放内存。 |
| 工具调用失败 | 确认宿主机 9000 端口 hvac 正常：`curl -s http://127.0.0.1:9000/api/ai/status` |

---

## 2. 方式 B：本地 Mac 运行（推荐用于云边端演示）

### 2.1 为什么**不推荐** `docs/Deployment_all.md` 的"方式二 本地源码运行全模块"
方式二需要在本机分别跑 **MySQL + Redis + manager-api(JDK21+Maven) + manager-web(Node) + Python(conda/3.10+ffmpeg+libopus)**，
组件多、依赖重、环境易冲突；且本机默认只有 Python 3.7，跑不起来 FunASR 那套 3.10 依赖。

**更稳定、更省事的做法：直接复用我们已经验证过的 Docker 镜像**（同一份 `server_custom` / `web_custom`），
用 Docker Compose 在本地起同名服务。开箱即用，且与线上环境完全一致。

### 2.2 步骤
前提：本机已装 Docker Desktop（建议内存 ≥ 8G：Settings → Resources → Memory）。

1）把离线包放到本机某目录（本仓库就有一份已构建好的包）：
```bash
cd /Users/honglima/Desktop/Workspace/xiaozhi-offline-deployment-YYYYMMDD-HHMMSS
```

2）用本仓库提供的**本地版**编排与配置覆盖（关键差异已改好）：
```bash
# 本地编排：主服务端口改为 8000:8000
cp /Users/honglima/Desktop/Workspace/xiaozhi-esp32-server/offline-deploy/local/docker-compose.local.yml ./docker-compose.local.yml
# 本地配置：websocket/视觉地址=本机LAN IP；工具后端=远端 hvac(10.3.193.201:9000)
cp /Users/honglima/Desktop/Workspace/xiaozhi-esp32-server/offline-deploy/local/.config.local.yaml ./data/.config.yaml
```

> 用你本机 `ipconfig getifaddr en0` 得到的地址（本机当前为 `10.2.154.103`）替换 `.config.local.yaml` 中的 `10.2.154.103`。

3）启动（用包内自带的 compose 二进制，或本机 `docker compose`）：
```bash
chmod +x ./bin/docker-compose
./bin/docker-compose -f docker-compose.local.yml up -d
# 或： docker compose -f docker-compose.local.yml up -d
```

> 说明：本地 Mac(Apple Silicon) 上 amd64 镜像会经 Rosetta/qemu 仿真运行，功能正常、启动稍慢。
> 若希望 MySQL/Redis 更快，可拉取原生架构：
> `docker rmi mysql:8.0.28 redis:6.2.6 && docker pull mysql:8.0.28 redis:6.2.6`
> （server/web 仍为 amd64，保持不变即可）。

4）验证：
```bash
./bin/docker-compose -f docker-compose.local.yml ps
curl -s -X POST http://127.0.0.1:8003/xiaozhi/ota/ -H "Device-Id: 00:11:22:33:44:55" -d '{}'
# → websocket.url 应为 ws://10.2.154.103:8000/xiaozhi/v1/
```

### 2.3 本地运行时"边缘→端"链路
- 本机后端 → 调远端 hvac：`plugins.get_temperature_load_rate.api_base_url = http://10.3.193.201:9000`
  （**本机可经 VPN 直连 10.3.193.201:9000**，已实测）。
- 本机后端 → 内网大模型：靠 `extra_hosts: models.gds-services.com:10.128.6.50` + 本机 VPN（已实测 200）。
- 结果体现在前端：指令经 hvac 后端执行后，可在 `http://10.3.193.201:8091/` 看到。
- **ESP32 必须与本机在同一局域网**，OTA/WS 填本机 LAN IP（见下节）。

---

## 3. 重新构建离线镜像（可选，便于溯源）

镜像已在包内 `images/*.tar`。如需从源码重建：

```bash
cd /Users/honglima/Desktop/Workspace/xiaozhi-esp32-server

# 1) 宿主机预下载 wheel（x86_64/cp310）与 deb（规避容器弱网）
#    wheel 目录 wheels/，deb 目录 debs-server/ 与 debs-web/
#    （本仓库工作区已生成；重跑 requirements 变更后需重新下载）
# 2) 构建
docker buildx build --platform linux/amd64 -t xiaozhi-esp32-server:server_custom \
    -f Dockerfile-server-offline --load .
docker buildx build --platform linux/amd64 -t xiaozhi-esp32-server:web_custom \
    -f Dockerfile-web-offline --load .
# 3) 导出（注意 MySQL/Redis 必须拉 amd64）
docker pull --platform linux/amd64 mysql:8.0.28 redis:6.2.6
docker save xiaozhi-esp32-server:server_custom -o images/server.tar
docker save xiaozhi-esp32-server:web_custom    -o images/web.tar
docker save mysql:8.0.28 -o images/mysql.tar
docker save redis:6.2.6 -o images/redis.tar
```

> Web 镜像依赖已构建产物 `main/manager-api/target/xiaozhi-esp32-api.jar`（JDK21 + Maven）与
> `main/manager-web/dist`（Node 构建）。构建 jar 时务必用 **JDK 21**（Lombok 与 JDK24 不兼容）。

---

## 4. ESP32 固件接入（仓库：xiaozhi-esp32-main）

固件里**只配置 OTA 地址**，WebSocket 地址由 OTA 响应下发，无需改固件。

### 4.1 配置 OTA 地址（三选一）
- **menuconfig**：`idf.py menuconfig` → `Xiaozhi Assistant` → `Default OTA URL`
  填 `http://<后端IP>:8003/xiaozhi/ota/`（本地演示填本机 LAN IP，如 `http://10.2.154.103:8003/xiaozhi/ota/`）。
- **sdkconfig.defaults / 你所用板子的 sdkconfig.\*** 追加：
  ```
  CONFIG_OTA_URL="http://10.2.154.103:8003/xiaozhi/ota/"
  CONFIG_OTA_ALLOW_HTTP=y
  ```
- **运行时不改固件**：设备端设置项 `wifi/ota_url`（NVS）非空时优先生效
  （见 `main/ota.cc: GetCheckVersionUrl()`）。

### 4.2 关键开关
- 用 **http**（非 https）OTA 必须开启 `CONFIG_OTA_ALLOW_HTTP=y`，否则连接被拒。
- ESP32 与后端要在**同一网段**（本地演示时后端=Mac；内网演示时后端=10.100.193.201）。

### 4.3 流程
1. 设备上电 → 配网（连上 WiFi）。
2. 请求 `CONFIG_OTA_URL` → 收到 `{"websocket":{"url":"ws://<后端>:<端口>/xiaozhi/v1/","token":""}}`。
3. 固件据此连接 WebSocket，开始语音对话。
4. 说"温度22度，负载率90%"→ 本地后端调用工具 → hvac 执行 → 前端 8091 可见。

### 4.4 快速自检
```bash
# 模拟设备请求 OTA，确认返回的 ws 地址是设备可达的地址
curl -s -X POST http://<后端IP>:8003/xiaozhi/ota/ \
     -H "Device-Id: 00:11:22:33:44:55" -H "Client-Id: t" -d '{}'
```

---

## 5. 速查

| 项 | 值 |
|----|----|
| 内网部署目录 | `/data/xiaozhi` |
| 本地运行 compose | `docker-compose.local.yml` |
| 大模型 | `https://models.gds-services.com/v1`，模型 `deepseek-v4.1-flash` |
| 工具后端(内网部署) | `http://host.docker.internal:9000` |
| 工具后端(本地Mac) | `http://10.3.193.201:9000` |
| 常用命令 | `./bin/docker-compose -f <compose> {ps,logs -f <svc>,restart,down}` |
