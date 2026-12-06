# Docker 部署指南

## 快速启动

```bash
# 1. 拉取镜像
docker pull ghcr.io/alexazhou/togospace:latest

# 2. 创建数据目录
mkdir -p ~/togospace-data

# 3. 启动容器
docker run -d \
  --name togospace \
  -p 127.0.0.1:7180:7180 \
  -v ~/togospace-data:/storage \
  ghcr.io/alexazhou/togospace:latest
```

启动后访问：http://localhost:7180

## ⚠️ 对外暴露端口前必须开启鉴权

镜像内的后端监听 `0.0.0.0`（容器内必须如此，否则宿主侧的 `-p` 转发不进来），而镜像**默认不开启鉴权**。所以上面的示例把端口发布到 `127.0.0.1`：只有宿主本机能访问。

**如果改成 `-p 7180:7180`**（或在前端挂反向代理 / 内网穿透）让同网络的其它机器访问，**必须先开启鉴权**：

```bash
# ~/togospace-data/setting.json
{
  "auth": {
    "enabled": true,
    "token": "换成一长串随机值"
  }
}
```

改完重启容器生效。不开启鉴权就对外发布端口，等于把团队、会话、工作区（含所有 API Key）交给同网段的任何人，不需要任何凭证。

> 注意层级区别：容器内的 `bind_host` 是 `0.0.0.0`，那是**容器内监听层**（镜像构建期已写入，见仓库 `Dockerfile`）；宿主机上的 `-p 127.0.0.1:7180:7180` 是**端口发布层**。不要为了「安全」把容器内的 `bind_host` 改成 `127.0.0.1` —— 那样宿主 `-p` 就转发不进来了。

## 数据目录

容器内使用 `/storage` 存储所有运行数据。Docker 容器的文件系统是临时的，`-v ~/togospace-data:/storage` 将本地目录挂载到容器内，保证数据在容器删除后不丢失。

目录结构：

```
~/togospace-data/
├── setting.json        # 运行配置
├── data/               # SQLite 数据库
├── logs/               # 日志文件
└── workspace/          # Agent 工作目录
```

首次启动时，容器会自动生成默认配置。如需自定义，可在启动前将 `setting.json` 放入目录：

```bash
cp /path/to/your/setting.json ~/togospace-data/setting.json
```

配置文件格式参考 `assets/docs/setting.README.md`。

## 环境变量

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `TOGO_PORT` | 监听端口 | `7180` |
| `TZ` | 时区 | `Asia/Shanghai` |

## 常用操作

```bash
# 查看日志
docker logs -f togospace

# 查看健康状态
docker inspect --format='{{.State.Health.Status}}' togospace

# 停止并删除容器
docker stop togospace && docker rm togospace
```

## 更新镜像

```bash
# 1. 拉取最新镜像
docker pull ghcr.io/alexazhou/togospace:latest

# 2. 停止并删除旧容器
docker stop togospace && docker rm togospace

# 3. 用相同参数重新启动（数据目录不变，数据不会丢失）
docker run -d \
  --name togospace \
  -p 127.0.0.1:7180:7180 \
  -v ~/togospace-data:/storage \
  ghcr.io/alexazhou/togospace:latest
```

> 更新是**沿用既有发布方式**，不是重新决定暴露面：如果你的旧容器当初就是 `-p 7180:7180` 对外暴露的，把这里的 `-p` 换成你原来用的参数即可（本次文档改动**不会**自动收紧你已经开出去的端口）。
> 反过来，想借这次更新收紧暴露面，就把参数改成 `-p 127.0.0.1:7180:7180` 再重启容器 —— 若原本没有鉴权，收紧前请先按上一节的说明开启鉴权。

## 从源码构建

如果需要从源码构建镜像：

```bash
# 1. 构建镜像
docker build -t togospace:latest .

# 2. 启动容器（本地试跑，端口只发布到回环）
docker run -d \
  --name togospace \
  -p 127.0.0.1:7180:7180 \
  -v ~/togospace-data:/storage \
  togospace:latest
```

自定义构建参数：

```bash
docker build \
  --build-arg PYTHON_VERSION=3.12 \
  --build-arg NODE_VERSION=20 \
  -t togospace:custom .
```
