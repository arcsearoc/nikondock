nikondock/
├── manifest                  # FPK 应用清单
├── ICON.PNG                  # 64x64 图标
├── ICON_256.PNG              # 256x256 图标
├── app/
│   ├── docker/
│   │   └── docker-compose.yaml
│   └── ui/
│       ├── config            # 桌面入口
│       └── images/
│           ├── icon_64.png
│           └── icon_256.png
├── cmd/                      # 生命周期脚本
│   ├── main
│   ├── install_init / install_callback
│   ├── config_init / config_callback
│   ├── upgrade_init / upgrade_callback
│   └── uninstall_init / uninstall_callback
├── config/
│   ├── privilege             # 运行权限
│   └── resource              # docker-project + data-share
└── wizard/
    ├── install               # 安装向导(端口)
    ├── config                # 应用设置(端口)
    └── uninstall             # 卸载向导(数据保留)

src/
├── Dockerfile                # 多架构镜像构建
├── server/main.py            # FastAPI 后端
├── server/requirements.txt
└── static/                   # 前端(index.html / app.js / style.css)

build.sh                      # 构建镜像 + fnpack 打包脚本