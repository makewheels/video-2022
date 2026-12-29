# 发布与回滚

先核对域名、路径、函数名、区域、运行时和数据库身份。记录发布前的提交、镜像、函数字节摘要、旧配置、操作时间和原因，移除凭证与签名参数。配置缺失时停止，避免误用生产资源。

## 腾讯云北京 SCF

**禁止自动开通 CLS 日志服务。** 新建函数包括临时验证函数都必须显式设置 `AutoCreateClsTopic="FALSE"`、`AutoDeployClsTopicIndex="FALSE"`，不配置日志集或主题。创建后回读 ClsLogsetId 和 ClsTopicId 并确认均为空。删除临时函数后还要核对日志资源。发现意外绑定时停止，先确认归属。

[deploy-scf.yml](../../.github/workflows/deploy-scf.yml) 由 master 手动触发，仅操作 video-2022-backend。先确认当前提交的 CI 已通过。构建固定 Linux x86_64、CPython 3.13.11 和 uv 0.12.2；开发、CI 与 Dockerfile 统一对齐 Python 3.13.11。发布前发布工具会核对函数 `Runtime` 与制品 `target.python` 主版本一致，不一致（例如仍为 Python3.12）直接拒绝，避免把 3.13 原生依赖部署到旧解释器。

1. 先运行 [scf-package.yml](../../.github/workflows/scf-package.yml) 验证两次构建一致、摘要及隔离冒烟。按批准范围在发布流程选择 deploy，保存运行编号和回退包。
2. 检查 /healthz、公开视频列表和应被拒绝的写请求。单独复核 [观看页](https://serverless.oneclick.video/watch/?v=30JCPF) 的播放与跳转，确认原站健康。观看页属于独立函数，主后端的发布不会刷新它；其页面与入口源码在 `serverless/watch/`，可用 `check_reproducible.py --flavor watch` 构建并冒烟。
3. 需要回退主后端时选择 rollback，rollback_run_id 填入保存目标备份的成功运行编号。比对回读摘要，重复冒烟。独立观看入口的回退见[路径及资源清单](../plans/环境隔离与验收.md)。

2026-12-29 北京区临时运行验证中，Python3.13 返回 3.13.11，Python3.14 和 Python3.15 均返回 InvalidParameterValue.Runtime。云端函数当前 Runtime 为 `Python3.12`；升级运行时需要 `UpdateFunctionConfiguration` 权限（现有 CI 子用户策略未包含），应与新制品一起由有权限的账号执行并复验原生依赖、上传与播放。不可将 3.15 的本地依赖目录或未匹配运行时的 3.13 制品直接发布。

## 正式站 Java

[deploy.yml](../../.github/workflows/deploy.yml) 可由 master 的路径变更或手动操作触发；已对文档、根 Markdown、CLI、AI Agent、测试、媒体函数、脚本与其它工作流设置 `paths-ignore`，避免非 Java 改动误发正式站。涉及 Dockerfile、`web/`、`archive/java/`、`docker-compose.yml` 等路径的变更仍会触发正式站部署，合并前核对发布影响。当前整理未切换正式站。

[构建说明](../../archive/README.md) · [镜像构建](../../Dockerfile) · [编排配置](../../docker-compose.yml)。回退线上服务时使用已核对的上一版镜像和对应配置，检查网页、健康接口和视频播放。恢复源码路径是独立操作。
