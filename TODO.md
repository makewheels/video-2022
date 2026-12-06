# video-2022 待办

## 环境隔离遗留（2026-12-06 dev/prod 身份拆分后登记，暂不动）

背景：RAM 长期密钥已按环境拆成 `video-2022-dev` / `video-2022-prod`，各自只授权自己环境的桶，
**长期密钥直连对方桶实测 403**。但隔离还有两条缝没堵（infra 记录见
`infra/aliyun/changelog/2026-12-06-video-2022-identity-consolidation.md`，commit 799d4d1）：

### 1. 共享 STS 上传角色未按环境拆分（主要）

- 角色 `role-oss-video-2022` 挂的是系统策略 **`AliyunOSSFullAccess`（全桶通吃）**。
- dev/prod 两把长期密钥都能 `sts:AssumeRole` 代入这个角色；代入后拿到的临时凭证
  **跨桶 ListObjects 实测 200**——隔离从角色这条缝漏了。
- 修法：把上传角色按环境拆/收窄——dev 上传角色只授 `video-2022-dev` 桶、prod 只授
  `video-2022-prod` 桶（自定义策略替换 `AliyunOSSFullAccess`），应用按环境代入对应角色。
- **代价**：会动客户端上传链路（前端/客户端拿临时凭证的角色 ARN 要按环境改），
  超出「只拆 RAM 长期密钥」的本轮范围，故先登记、待用户拍板再动。

### 2. prod 部署身份能跨环境读函数运行凭据

- `video-2022-prod` 部署身份有 FC 管理权限（`fc:GetFunction`），能读到转码函数 env 里
  的 **dev 运行时凭据**（函数运行时归 dev）。
- 修法：收窄部署身份的 FC 读权限，或把函数运行凭据与部署权限隔离。待评估。

> 这两条是「按每条访问路径实测隔离」时发现的，长期密钥直连已隔离，但 STS 代入路径
> 与管理接口路径未隔离。拆角色前不要对外宣称「dev/prod 完全隔离」。