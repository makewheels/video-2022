# 开发与测试

## Python 后端

从仓库根目录开始，安装 uv。开发默认版本由 [serverless/.python-version](../../serverless/.python-version) 指定，依赖取自 [uv.lock](../../serverless/uv.lock)。下面的 Bash 命令使用独立的临时环境。入口冒烟不需要云端密钥。

```bash
set -e
root="$(cd "${TMPDIR:-/tmp}" && pwd -P)"
task="$(mktemp -d "$root/video-dev.XXXXXXXX")"
cleanup_video_dev() {
  if [[ -d "$task" && "$(cd "$task" && pwd -P)" == "$root"/video-dev.???????? ]]; then
    rm -rf -- "$task"
  fi
}
trap cleanup_video_dev EXIT
export UV_PROJECT_ENVIRONMENT="$task/venv" PYTHONDONTWRITEBYTECODE=1
backend() { uv run --locked --project serverless --extra web --group deployment "$@"; }
backend python -V
backend ruff check serverless --no-cache
backend pytest -p no:cacheprovider -q serverless/tests/test_scf_playback.py serverless/tests/test_route_coverage.py
```

在同一终端运行 `backend uvicorn video_serverless.web:app --host 127.0.0.1 --port 9000` 可启动早期 ASGI 探针，另开终端访问 `curl -fsS http://127.0.0.1:9000/healthCheck`。该探针用于本地连通性测试。腾讯云事件入口和正式站分别见[架构](../architecture/README.md)。

## 完整验证

1. 启动专用 MongoDB 测试实例，设置 MONGODB_URI 和 MONGODB_DATABASE。使用隔离实例，测试会创建、清理临时库。不要复用线上或日常开发连接。
2. 在上面环境中运行 `backend pytest -p no:cacheprovider -q -rs serverless/tests`。按版本分别记录通过、跳过和失败数量。需要副本集或外部服务的测试以实际输出为准。
3. [CI](../../.github/workflows/ci.yml) 的后端矩阵覆盖 3.13.11 与 3.15.3；开发、构建和发布统一对齐 3.13.11，见 [发布与回滚](../operations/README.md)。Mac 若出现 WiredTiger error 24，检查当前终端的 `ulimit -n`，在启动测试实例前为该会话提高文件句柄上限。
4. [正式站构建](../../archive/README.md) 需要 JDK 21、Maven、Node 和 pnpm。运行 `pnpm --dir web dev` 启动 Vite，开发代理指向本机 5022 端口。运行 `mvn -f archive/java/pom.xml -pl video -am -Pspringboot test` 验证 Java，先确认 Spring 的测试库指向隔离实例。

[移动端操作](移动端.md) · [测试目录](testing/README.md) · [贡献指南](../../CONTRIBUTING.md)
