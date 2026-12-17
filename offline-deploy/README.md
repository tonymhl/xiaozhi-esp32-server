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

## 2. 本地 Mac 运行（方式 B）

### 2.0 架构矩阵（务必先看）

镜像与 CPU 架构强相关，**本地与线上不通用**：

| 用途 | 机器 | 架构 | 使用的镜像 |
|---|---|---|---|
| 线上内网部署 | `10.100.193.201`（x86_64） | **amd64** | 离线包 `images/*.tar`：`server_custom` / `web_custom` / `mysql:8.0.28` / `redis:6.2.6` |
| 本地 Mac 运行 | Apple Silicon | **arm64** | 主服务/TTS：自建 `server_local`（arm64 原生）；智控台：`web_custom`（amd64，CPU 非瓶颈，仿真即可）；MySQL/Redis：`docker pull` 原生 arm64 |

> 结论：**本地 Mac 优先使用 arm64 原生镜像**。直接用离线包的 amd64 镜像虽能运行（Rosetta/qemu 仿真），但 FunASR/TTS 推理会明显变慢，不建议长期使用。

### 2.1 模式一（推荐 · 开发）：源码热挂载 + arm64 原生

**特点**：改动本地源码后，只需 `restart` 容器即可生效，**无需重建镜像**。

**① 构建 arm64 依赖镜像（一次性）**
```bash
cd /Users/honglima/Desktop/Workspace/xiaozhi-esp32-server
# 1) 预下载 arm64 系统依赖 deb 到 offline-deploy/local/debs-local/（约 126MB，宿主机下载很快）
bash offline-deploy/local/fetch-local-deps.sh
# 2) 只装依赖(系统库+Python包)，不含源码；源码在运行时挂载
docker build -f offline-deploy/Dockerfile-server-local -t xiaozhi-esp32-server:server_local .
# 3) 本机原生 arm64 的 MySQL/Redis（多架构 tag，自动取 arm64）
docker pull mysql:8.0 redis:6.2.6
```
> 说明：`debs-local/` 已被 `.gitignore` 忽略；新克隆仓库首次构建前必须先跑 `fetch-local-deps.sh`，
> 否则 Dockerfile 的 `COPY debs-local` 会失败（Debian 15/trixie 直接 apt 拉 ffmpeg 依赖体积大、跨境易中断）。
> pip 依赖走清华源，实测较快。
> 仅当 `main/xiaozhi-server/requirements.txt` 变化时才需要重新 build。
> 若首次构建受网络影响较慢（`torch` 等大包），耐心等待即可；构建成功后改代码不再需要联网。

**② 准备配置**（写入仓库 `data/`，该文件已被 `.gitignore`）
```bash
cd /Users/honglima/Desktop/Workspace/xiaozhi-esp32-server
cp offline-deploy/local/.config.local.yaml main/xiaozhi-server/data/.config.yaml
# 确认：websocket=ws://10.2.154.103:8000/xiaozhi/v1/ ；工具后端=http://10.3.193.201:9000
```
> 仓库自带 `main/xiaozhi-server/models/SenseVoiceSmall/model.pt`，无需另行下载。

**③ 启动**（在“离线包目录”下执行，包内已有 `tts/`）
```bash
cd /Users/honglima/Desktop/Workspace/xiaozhi-offline-deployment-YYYYMMDD-HHMMSS
cp /Users/honglima/Desktop/Workspace/xiaozhi-esp32-server/offline-deploy/local/docker-compose.local.yml .
chmod +x bin/docker-compose
./bin/docker-compose -f docker-compose.local.yml up -d
# 若 arm64 镜像尚未构建好，可临时回退 amd64（仿真）：
# XIAOZHI_SERVER_IMAGE=xiaozhi-esp32-server:server_custom ./bin/docker-compose -f docker-compose.local.yml up -d
```

**④ 改代码后生效**
```bash
./bin/docker-compose -f docker-compose.local.yml restart xiaozhi-esp32-server
```

**热更新范围（重要）**

| 改动对象 | 需要重建镜像？ | 生效方式 |
|---|---|---|
| 工具函数 `main/xiaozhi-server/plugins_func/**`（含“温度负载率”） | 否 | `restart xiaozhi-esp32-server` |
| 服务端核心 `main/xiaozhi-server/core/**`、`app.py`、`config.yaml` | 否 | `restart xiaozhi-esp32-server` |
| `data/.config.yaml`（LLM/TTS/工具地址/人设提示词） | 否 | `restart xiaozhi-esp32-server` |
| `main/xiaozhi-server/requirements.txt`（依赖变更） | **是** | 重新 `docker build … server_local` |
| 智控台 `main/manager-web`、`main/manager-api`（前端/Java） | **是** | 重新构建 `dist`/`jar` 后重建 `web_custom`（Java 编译型，无源码热挂载） |

> 原理：主服务容器内 `/opt/xiaozhi-esp32-server` **完全 bind-mount** 到仓库 `main/xiaozhi-server`；`app.py` 启动时加载该目录源码，故 `restart` 即载入新代码，**只有依赖（site-packages）来自镜像**。

### 2.2 模式二（最省事 · 仅运行）：复用离线包 amd64 镜像

只想跑起来、不改代码时，可不本地构建，直接用离线包 amd64 镜像（本机仿真运行）：
```bash
cd /Users/honglima/Desktop/Workspace/xiaozhi-offline-deployment-YYYYMMDD-HHMMSS
XIAOZHI_SERVER_IMAGE=xiaozhi-esp32-server:server_custom \
XIAOZHI_WEB_IMAGE=xiaozhi-esp32-server:web_custom \
./bin/docker-compose -f docker-compose.local.yml up -d
```
> 该模式仍会挂载仓库源码（便于顺带调试），只是镜像用 amd64。纯演示足够；追求速度请用 2.1。

### 2.3 为什么不推荐官方 `docs/Deployment_all.md` 的“方式二 本地源码运行全模块”

方式二要求本机自行安装 MySQL+Redis+JDK21+Maven+Node+Python3.10+ffmpeg/libopus 等一整套，组件多、依赖重、易冲突；且本机默认 Python 仅 3.7，跑不动 FunASR 依赖。**用 Docker（2.1/2.2）+ 源码挂载**，可同时获得“环境隔离”与“源码即时生效”，更稳。

### 2.4 本地“边缘→端”链路
- 本机后端 → 远端 hvac：`plugins.get_temperature_load_rate.api_base_url = http://10.3.193.201:9000`（本机经 VPN 可直连，已实测）。
- 本机后端 → 内网大模型：靠 `extra_hosts: models.gds-services.com:10.128.6.50` + 本机 VPN（已实测 200）。
- 指令执行结果体现在前端 `http://10.3.193.201:8091/`。
- **ESP32 必须与本机同一局域网**，OTA/WS 填本机 LAN IP（见 §4）。

---

## 3. 构建镜像（线上 amd64 离线包 / 本地 arm64）

### 3.1 线上 amd64 离线包（x86_64 目标机）

镜像已在包内 `images/*.tar`。如需从源码重建（例如改了 `requirements.txt`）：

```bash
cd /Users/honglima/Desktop/Workspace/xiaozhi-esp32-server

# 1) 宿主机预下载 wheel(x86_64/cp310) 与 deb，规避容器弱网
#    wheel -> wheels/ ，deb -> debs-server/ 与 debs-web/
#    （本仓库工作区已生成；requirements 变更后需重新下载）
# 2) 构建（均显式 --platform linux/amd64）
docker buildx build --platform linux/amd64 -t xiaozhi-esp32-server:server_custom \
    -f Dockerfile-server-offline --load .
docker buildx build --platform linux/amd64 -t xiaozhi-esp32-server:web_custom \
    -f Dockerfile-web-offline --load .
# 3) 导出（MySQL/Redis 必须拉 amd64；本包已固定 8.0.28/6.2.6）
docker pull --platform linux/amd64 mysql:8.0.28 redis:6.2.6
docker save xiaozhi-esp32-server:server_custom -o images/server.tar
docker save xiaozhi-esp32-server:web_custom    -o images/web.tar
docker save mysql:8.0.28 -o images/mysql.tar
docker save redis:6.2.6  -o images/redis.tar
```

> Web 镜像依赖已构建产物 `main/manager-api/target/xiaozhi-esp32-api.jar`（**JDK21**+Maven）与
> `main/manager-web/dist`（Node 构建）。构建 jar 务必用 **JDK 21**（Lombok 与 JDK24 不兼容）。
>
> ⚠️ **`debs-web/` 必须包含 `libharfbuzz0b` / `libgraphite2-3` / `libglib2.0-0t64`**：
> 智控台登录页「验证码」用 AWT 渲染（`com.wf.captcha.SpecCaptcha`），依赖 `libharfbuzz.so.0`。
> 若缺库，`/xiaozhi/user/captcha` 会返回 HTTP 200 但 **Content-Length 为 0**（前端表现为“验证码图裂”），
> 容器日志出现 `java.lang.UnsatisfiedLinkError: libharfbuzz.so.0: cannot open shared object file`。
> 现 `Dockerfile-web-offline` 已在构建期用 `ldd libfontmanager.so` 断言，缺库会 **直接构建失败**，
> 以防再次漏库。重新生成 `debs-web/`：
> ```bash
> # 1) 生成下载清单（在仓库根目录执行）
> docker run --rm --platform linux/amd64 python:3.10-slim bash -c \
>   "sed -i 's|deb.debian.org|mirrors.tuna.tsinghua.edu.cn|g' /etc/apt/sources.list /etc/apt/sources.list.d/*.sources 2>/dev/null; \
>    apt-get update -qq && apt-get install -y --print-uris --no-install-recommends \
>      openjdk-21-jre-headless nginx fontconfig libharfbuzz0b" 2>/dev/null \
>   | grep -oE "http[^']+\\.deb" > /tmp/web-debs.txt
> # 2) 下载到 debs-web/（xargs 并发 + 断点重试；共 37 个 deb）
> mkdir -p debs-web
> (cd debs-web && xargs -P 5 -n 1 curl -sSL --retry 8 --retry-delay 2 --retry-all-errors -O < /tmp/web-debs.txt)
> ls debs-web | wc -l   # 应为 37
> ```

### 3.2 本地 arm64 开发镜像（Apple Silicon）

源码随容器挂载，镜像只需依赖，因此**只构建一次**即可：
```bash
cd /Users/honglima/Desktop/Workspace/xiaozhi-esp32-server
bash offline-deploy/local/fetch-local-deps.sh     # 首次必须：预下载 arm64 系统依赖 deb
docker build -f offline-deploy/Dockerfile-server-local -t xiaozhi-esp32-server:server_local .
```
- 本机 `docker build` 默认产出 **arm64 原生**镜像（Apple Silicon 上报 `linux/arm64/v8.5`）。
- `ffmpeg/libopus` 用预下载 deb 离线安装；`pip` 走清华 PyPI 源。
- 仅在 `requirements.txt` 变化时重建；改业务源码无需重建（见 §2.1）。
- 如确实需要本机原生 arm64 的**智控台**镜像，可参照 `Dockerfile-web-offline` 思路改用 arm64 的
  `openjdk-21-jre-headless`/`nginx` deb 构建（性能非瓶颈，一般无需）。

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
| 本地运行 compose | `docker-compose.local.yml`（在离线包目录执行） |
| 大模型 | `https://models.gds-services.com/v1`，模型 `deepseek-v4.1-flash` |
| 工具后端(内网部署) | `http://host.docker.internal:9000` |
| 工具后端(本地Mac) | `http://10.3.193.201:9000` |
| 本地主服务(arm64) 镜像 | `xiaozhi-esp32-server:server_local`（`Dockerfile-server-local` 构建） |
| 本地主服务(amd64 仿真) 镜像 | `xiaozhi-esp32-server:server_custom` |
| 本地源码挂载点 | 容器 `/opt/xiaozhi-esp32-server` ← 仓库 `main/xiaozhi-server` |
| 源码改动生效 | `./bin/docker-compose -f docker-compose.local.yml restart xiaozhi-esp32-server` |
| 常用命令 | `./bin/docker-compose -f <compose> {ps,logs -f <svc>,restart,down}` |

### 常见操作对照

| 目的 | 命令 |
|---|---|
| 改工具函数后生效 | `restart xiaozhi-esp32-server` |
| 改 `requirements.txt` 后生效 | 重建 `server_local` 后 `up -d` |
| 重载 `.config.yaml` | `restart xiaozhi-esp32-server` |
| 查看主服务日志 | `./bin/docker-compose -f docker-compose.local.yml logs -f xiaozhi-esp32-server` |
| 彻底重来 | `./bin/docker-compose -f docker-compose.local.yml down`（数据保留在 `./mysql ./redis`） |
