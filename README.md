# NikonDock · 尼康相机照片导入飞牛 NAS

把尼康相机里的照片（NEF/NRW 等 RAW、JPEG、视频）导入飞牛 fnOS 照片库的
原生 FPK 应用。三种导入方式，统一按 EXIF 拍摄时间自动归档为 `年/月` 目录。

```
相机 USB 直连 (MTP)  ┐
SD 卡读卡器 (挂载)   ├─→  NikonDock  ─→  照片库 /年/月/文件  （去重、可回溯）
手机/电脑网页上传    ┘
```

## 功能

- **三种来源**：相机 USB 线直连 NAS（MTP/PTP）、SD 卡读卡器、浏览器拖拽上传
- **自动归档**：读取 EXIF `DateTimeOriginal`（回退 `CreateDate` → 文件修改时间），
  整理到 `年/月` 子目录
- **RAW 支持**：NEF / NRW / RW2 / ARW / ORF / RAF / DNG 等，连同 JPEG 一起导入
- **去重**：以「拍摄时间 + 文件字节大小」为指纹，重复导入同一张卡/相机内复制
  过的文件自动跳过；指纹记录持久化在应用数据目录
- **重名保护**：目标已存在同名文件时自动追加 `_01`、`_02` 序号
- **缩略图**：导入时从照片内嵌缩略图生成预览
- **导入记录**：每次任务的可追溯明细（导入/跳过/失败 + 目标路径）
- **多架构**：`linux/amd64` + `linux/arm64`（x86 与 ARM 飞牛设备均可）

## 目录结构

```
飞牛-插件/
├── build.sh                  # 构建脚本（镜像 + FPK）
├── STRUCTURE.md              # 项目结构说明
├── src/
│   ├── Dockerfile            # 多架构镜像
│   ├── make_icons.py         # 图标生成脚本
│   ├── server/
│   │   ├── main.py           # FastAPI 后端（探测/扫描/导入/去重/上传/库浏览）
│   │   └── requirements.txt
│   └── static/               # 前端（index.html / app.js / style.css）
└── nikondock/                # FPK 工程（fnpack create --template docker）
    ├── manifest
    ├── app/docker/docker-compose.yaml
    ├── app/ui/{config,images}
    ├── cmd/                  # 生命周期脚本
    ├── config/{privilege,resource}
    └── wizard/{install,config,uninstall}
```

## 构建

### 1. Docker 镜像（多架构）

```bash
# 需要 docker + buildx（跨架构推送用 --push）
./build.sh image --push        # 构建并推送 ghcr.io/<you>/nikondock:1.0.0
./build.sh image               # 只构建本机架构（调试）
```

或手动：

```bash
cd src
docker buildx build --platform linux/amd64,linux/arm64 \
  --tag ghcr.io/<you>/nikondock:1.0.0 --push .
```

> 推送 GHCR 需要 `write:packages` 权限的 token；
> 本地调试可 `docker tag` 后直接 `docker run`。

### 2. FPK 安装包

```bash
# fnpack: https://developer.fnnas.com/docs/cli/fnpack/
./build.sh fpk                 # 产物 nikondock/nikondock.fpk
./build.sh fpk                 # 正式分发需开发者证书签名（fnpack cert import）
```

本地调试可用 `fnpack build --nosign` 跳过签名。

> **注意**：`fnpack build` 失败时退出码可能仍是 0，`build.sh` 已用
> 「产物存在 + mtime 新于构建开始」双重判定兜底。

### 3. 安装到飞牛

1. 飞牛应用中心 → 手动安装 `nikondock.fpk`（或配置 FnDepot 源）
2. 向导填端口（默认 `40088`）与时区
3. 安装后照片库落在共享目录 `nikondock`，文件管理器可直接浏览

## 运行时数据

| 路径 | 内容 |
| --- | --- |
| `TRIM_DATA_SHARE_PATHS`（共享目录 `nikondock`） | 照片库 `年/月/文件` |
| `TRIM_PKGVAR/data`（应用数据目录） | `nikondock.json`（去重索引 + 导入记录）、`staging/thumbs`（缩略图） |

环境变量（compose 注入）：

| 变量 | 说明 |
| --- | --- |
| `APP_PORT` | Web 访问端口（向导） |
| `TIME_ZONE` | 容器时区（向导） |
| `NIKONDOCK_DEDUPE` | 默认去重开关，`true`/`false` |
| `NIKONDOCK_DATA_DIR` | 数据根目录（默认 `/var/lib/nikondock`） |
| `NIKONDOCK_LIBRARY` | 照片库目录（默认共享目录） |
| `NIKONDOCK_SCAN_ROOTS` | 额外扫描根（冒号分隔，调试/自定义挂载用） |

## API 摘要

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 健康检查 |
| GET | `/api/settings` | 库路径、去重开关、可用来源、支持格式 |
| GET | `/api/sources/scan?source=` | 预览源目录中的媒体文件 |
| POST | `/api/jobs/import` | 从来源导入（body: source/dedupe/files） |
| POST | `/api/upload` | multipart 上传并导入 |
| GET | `/api/jobs` / `/api/jobs/{id}` | 任务列表/详情 |
| POST | `/api/jobs/{id}/cancel` | 取消任务 |
| GET | `/api/library/stats` | 按年月统计 |
| GET | `/api/library/tree` | 浏览库内文件 |
| GET | `/api/library/file?path=` | 下载/预览原图 |
| GET | `/api/thumbs/{name}` | 缩略图 |

## 使用方式

### 方式一：USB 直连（MTP）

相机开机 → USB 线连到 NAS USB 口 → 相机 USB 模式选 **MTP/PTP**（尼康机型默认）。
compose 以 `privileged` + `/dev/bus/usb` 透传，容器内可见相机设备；同时
`/run/media`、`/media`、`/mnt` 只读挂入，fnOS 自动挂载的 MTP 卷也能被探测到。

### 方式二：SD 卡读卡器（推荐）

SD 卡插入读卡器连到 NAS，飞牛自动挂载。应用探测常见挂载点，速度最稳，
RAW 大文件推荐。

### 方式三：手机 / 电脑上传

浏览器打开应用 → 拖入照片 → 自动按 EXIF 归档。尼康相机可用「尼康 Image
Sport」App 经 Wi-Fi 先传到手机再上传。

## 本地开发

```bash
cd src
python3 -m venv .venv && .venv/bin/pip install -r server/requirements.txt
NIKONDOCK_DATA_DIR=/tmp/nk-data NIKONDOCK_LIBRARY=/tmp/nk-lib \
  .venv/bin/python -m uvicorn server.main:app --port 8080
# 打开 http://localhost:8080
```

模拟读卡器挂载点：

```bash
NIKONDOCK_SCAN_ROOTS=/tmp/nk-scan .venv/bin/python -m uvicorn server.main:app --port 8080
# 把照片目录软链进 /tmp/nk-scan 即可被探测为来源
```

## 已知限制

- MTP 直连依赖 fnOS 把 USB 设备挂载进容器（或 gphoto2 在容器内可用）；
  不同 fnOS 版本行为有差异，**SD 卡读卡器是最稳路径**
- 只读挂载源导入时，`move` 退化为 `copy`（保留源文件），避免只读文件系统报错
- 视频/RAW 无内嵌缩略图时不生成预览（仅 JPEG/HEIF/PNG）
- `.fpk` 字节级不可复现（fnpack 注入构建时刻 checksum），哈希不作验收判据