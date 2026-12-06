# Togobot Dockerfile
# 基于 Ubuntu 24.04 LTS 构建
#
# 构建方式：
#   1. docker build -t togospace:0.3.8 .
#   2. docker run -d -p 127.0.0.1:7180:7180 -v togospace-storage:/storage togospace:0.3.8
#
# ⚠️ 对外暴露端口前必须开启鉴权：
#    镜像内的后端监听 0.0.0.0（容器内必须如此，否则宿主侧 `-p` 转发不进来），
#    而镜像**默认不开启鉴权**。因此上面的示例把端口发布到 127.0.0.1 —— 只有宿主本机能访问。
#    如果你要改成 `-p 7180:7180`（或挂反向代理 / 隧道）让同网络的其它机器访问，
#    **必须先开启鉴权**：在 storage 里的 setting.json 设置 `"auth": {"enabled": true, "token": "<一长串随机值>"}`。
#    否则同网段的任何人都能直接操作你的团队、会话和工作区，不需要任何凭证。

# ============================================
# Stage 1: 构建前端
# ============================================
FROM ubuntu:24.04 AS frontend-builder

# 安装 Node.js
RUN apt-get update && apt-get install -y \
    curl \
    ca-certificates \
    && curl -fsSL https://deb.nodesource.com/setup_20.x | bash - \
    && apt-get install -y nodejs \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build/frontend

# 复制前端代码（前端源码已并入主仓库）
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm install

COPY frontend/ ./
RUN npm run build

# ============================================
# Stage 2: 最终镜像
# ============================================
FROM ubuntu:24.04

LABEL maintainer="Togobot Team"
LABEL description="Togobot - Multi-Agent Chat Room Framework"

# 设置环境变量
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TOGOSPACE_HOME=/opt/togospace \
    STORAGE_ROOT=/storage \
    TOGOSPACE_RUN_ENV=docker

# 安装 Python、常用开发工具和运行依赖（含 GitHub CLI）
RUN mkdir -p -m 755 /etc/apt/keyrings \
    && wget -qO- https://cli.github.com/packages/githubcli-archive-keyring.gpg \
       | tee /etc/apt/keyrings/githubcli-archive-keyring.gpg > /dev/null \
    && chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
       | tee /etc/apt/sources.list.d/github-cli.list > /dev/null \
    && apt-get update && apt-get install -y \
    python3 \
    python3-pip \
    python3-venv \
    curl \
    wget \
    ca-certificates \
    git \
    gh \
    openssh-client \
    tesseract-ocr \
    tesseract-ocr-eng \
    tesseract-ocr-chi-sim \
    tesseract-ocr-chi-tra \
    file \
    imagemagick \
    jq \
    tree \
    htop \
    zip \
    unzip \
    rsync \
    sqlite3 \
    net-tools \
    netcat-openbsd \
    dnsutils \
    iproute2 \
    iputils-ping \
    vim \
    nano \
    tini \
    && rm -rf /var/lib/apt/lists/*

# 安装 Python 工具包（markitdown 全格式支持：PDF、Word、PPT、Excel、音频、YouTube 等）
RUN pip3 install --break-system-packages \
    markitdown[all] \
    && rm -rf /root/.cache/pip

# 创建应用目录和数据目录
RUN mkdir -p ${TOGOSPACE_HOME} ${STORAGE_ROOT}

WORKDIR ${TOGOSPACE_HOME}

# 复制后端源代码
COPY src/ ${TOGOSPACE_HOME}/src/

# 复制资源文件
COPY assets/ ${TOGOSPACE_HOME}/assets/

# 容器形态需要在容器外可访问：**在镜像构建期**把模板里的默认监听地址一次性改成 0.0.0.0。
# 为什么必须在构建期做（不能在启动时强改）：用户可能把容器里的 setting.json 改成
# 127.0.0.1 来收紧暴露面，启动期覆盖会把它每次重启打回（#489 明确禁止的写法）。
# 末尾的 grep 是自校验：模板里那行将来若被改名/改值，构建会直接失败，而不是静默不带这层覆盖。
RUN sed -i 's/"bind_host": *"127\.0\.0\.1"/"bind_host": "0.0.0.0"/' \
        ${TOGOSPACE_HOME}/assets/config_template.json \
    && grep -q '"bind_host": "0\.0\.0\.0"' ${TOGOSPACE_HOME}/assets/config_template.json

COPY requirements.txt ${TOGOSPACE_HOME}/requirements.txt

# 复制前端构建产物
COPY --from=frontend-builder /build/frontend/dist ${TOGOSPACE_HOME}/assets/frontend

# 创建 Python 虚拟环境并安装依赖
RUN python3 -m venv .venv \
    && .venv/bin/pip install --upgrade pip \
    && .venv/bin/pip install -r requirements.txt

# 暴露端口
EXPOSE 7180

# 健康检查
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:7180/system/status.json || exit 1

# 启动命令（可通过 TOGO_PORT 环境变量覆盖端口）
# 注意：不要传 --config-dir，由 ENV STORAGE_ROOT=/storage 走默认目录引导自动生成 setting.json 模板
ENV TOGO_PORT=7180
WORKDIR ${TOGOSPACE_HOME}/src
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/bin/sh", "-c", "exec ../.venv/bin/python3 backend_main.py --port ${TOGO_PORT} --ignore-pid"]
