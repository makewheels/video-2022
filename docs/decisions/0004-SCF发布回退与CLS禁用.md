# 0004 SCF 发布回退与 CLS 禁用

- 日期：2026-12-26 起
- 状态：生效

## 决策

腾讯云 SCF 发布由 `deploy-scf.yml` 在 master 手动触发，先确认 CI 门禁，再构建可重现 ZIP，部署前保存 `PublishVersion` 与旧 ZIP，部署后下载 `$LATEST` 核对 SHA256 并冒烟，失败自动恢复旧代码。回退只接受保存目标的成功运行编号。

**禁止开启腾讯云 CLS。** 所有新建函数（含临时验证函数）必须显式设置 `AutoCreateClsTopic="FALSE"`、`AutoDeployClsTopicIndex="FALSE"`；创建后与发布后回读 `ClsLogsetId`、`ClsTopicId` 均为空，并核对未新增日志资源。发布工具在变更前后调用 `require_cls_disabled`，非空即拒绝。

## 依据

- 历史函数曾绑定独占 CLS 日志主题与日志集，已解绑并删除，区域日志主题与日志集归零。
- 发布制品走独立私有中转桶（1 天生命周期、上传后立即删除）避免大包内联限制与长期存储费用。

## 影响

- 详细步骤见 [发布与回滚](../operations/README.md)；配置来源见 [配置与密钥](../operations/配置与密钥.md)。
- 需求记录见 [2026-12-26 腾讯云 SCF 发布回退与只读预览签名](../archive/requirements/2026-12-26-tencent-scf-release/README.md)。
