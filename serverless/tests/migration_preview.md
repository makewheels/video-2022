# 迁移库隔离验收

在 serverless/ 下使用已同步的开发环境和 PATH 中的 mongod。先运行回归，再单独运行宿主验收。

```sh
PYTHONPATH=src uv run --offline --no-sync pytest -q tests/test_migration_preview.py
RUN_MIGRATION_FIXTURE=1 PYTHONPATH=src uv run --offline --no-sync pytest -q tests/test_migration_preview.py
PYTHONPATH=src uv run --offline --no-sync python tests/migration_preview.py
```

第一条使用替身，第二条额外在系统临时目录建独立夹具，验证错误库、缺标记和连续两次重启读取，最后清理临时目录。两者都不需要宿主库。

最后一条要求 ~/.local/share/video-2022/migration-test 是已初始化、无符号链接、已停机的独立 WiredTiger 目录。只使用 video_2022_migration_test，要求 migration_meta 有
`{"_id":"video-2022","purpose":"isolated-migration-test"}`，video 中 fixture-public 和 fixture-private 的 visibility 分别为 PUBLIC 和 PRIVATE。

每次前台启动独立 mongod，绑定随机 IPv4 回环端口，核验子进程 PID 和启动参数。验收不建库、不补数据、不删库。禁用 TTL 清理，正常启停仍会更新存储引擎文件。实例无认证，仅在可信单用户宿主执行。只读限制位于预览适配层，不验证数据库账号权限。

成功需 GET /video/getPublicVideoList 总数为 1 且仅返回 fixture-public，同路径 POST 返回 403 且无查询。退出时等待自启子进程关闭。出现 PASS 才算通过，失败检查目录占用、版本、标记及夹具，不切换到其他 URI。
