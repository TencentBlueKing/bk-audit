# 权限、用户、流程与通知 API

返回：[API 明细索引](README.md) · [授权总览](../../docs/api_authorization.md)

以下是代码声明的 HTTP 方法与相对路径，未拼接网关环境地址。身份、状态的读法见索引。

模块：[IAM V3 网关封装](#bk_iam) · [IAM V4 网关封装](#bk_iam_v4) · [用户管理](#user_manage) · [PaaS V3](#bk_paas) · [ITSM V3](#bk_itsm) · [ITSM V4](#bk_itsm_v4) · [SOPS 标准运维](#bk_sops) · [CMSI 通知发送](#bk_cmsi)

## bk_iam

**IAM V3 网关封装** · [接口定义](../bk_iam/default.py)

基于 `BKAPP_BK_IAM_APIGW_NAME`，另有 IAM SDK 直接调用，见 [SDK 清单](direct-integrations.md#iam-v3-sdk)
。用户组管理、授权和角色查询根据所用功能分别授权；启 IAM V4 后仍需核对明确保留的 V3 路径。

| Resource                   | 方法     | 相对路径或配置项                                                          | 审计侧身份 | 已见引用                                        |
|----------------------------|----------|---------------------------------------------------------------------------|------------|-------------------------------------------------|
| `GetSystems`               | `GET`    | `/api/v1/open/admin/systems`                                              | SDK 默认   | [代码](../../apps/meta/handlers/system_sync.py) |
| `GetSystemRoles`           | `GET`    | `/api/v1/open/admin/roles/system_managers/systems/{system_id}/members/`   | SDK 默认   | [代码](../../apps/meta/handlers/system_sync.py) |
| `GetSystemInfo`            | `GET`    | `/api/v1/model/share/systems/{system_id}/query`                           | SDK 默认   | [代码](../../apps/meta/handlers/system_sync.py) |
| `CreateGradeManagerGroups` | `POST`   | `/api/v2/open/management/systems/{system_id}/grade_managers/{id}/groups/` | SDK 默认   | [代码](../../apps/meta/handlers/iam_group.py)   |
| `GrantGroupPolicies`       | `POST`   | `/api/v2/open/management/systems/{system_id}/groups/{id}/policies/`       | SDK 默认   | [代码](../../apps/meta/handlers/iam_group.py)   |
| `GetGroupMembers`          | `GET`    | `/api/v2/open/management/systems/{system_id}/groups/{id}/members/`        | SDK 默认   | [代码](../../apps/meta/handlers/iam_group.py)   |
| `AddGroupMembers`          | `POST`   | `/api/v2/open/management/systems/{system_id}/groups/{id}/members/`        | SDK 默认   | [代码](../../apps/meta/handlers/iam_group.py)   |
| `DeleteGroupMembers`       | `DELETE` | `/api/v2/open/management/systems/{system_id}/groups/{id}/members/`        | SDK 默认   | [代码](../../apps/meta/handlers/iam_group.py)   |

## bk_iam_v4

**IAM V4 网关封装** · [接口定义](../bk_iam_v4/default.py)

优先 `BKAPP_BK_IAM_V4_API_URL`，否则 `BKAPP_BKIAM_APIGW_NAME`；多租户缺省 `prod`，单租户生产 `prod`／非生产 `stage`。鉴权请求的
`subject` 与网关认证主体不是一回事。回调读取令牌为应用态，使用 `BKAPP_SYSTEM_TENANT_ID`（默认 `system`
）；普通运行时接口仍按实例租户。模型同步是 [独立管理权限](direct-integrations.md#iam-v4-模型同步)。

系统详情和回调取令牌默认使用下表的 `rbac` 路径。仅旧网关需要设置 `BKAPP_BK_IAM_V4_SYSTEM_DETAIL_ACTION=/api/v1/open/rabc/share/model/systems/{system_id}/`。系统列表始终走 `rbac`。

多租户常规请求只用应用凭据。角色授权、撤销和成员查询另传 `X-Bkiam-Operator` 表示业务操作人；未指定时多租户用租户管理员，单租户用平台账号。

| Resource                           | 方法     | 相对路径或配置项                                                                     | 审计侧身份          | 已见引用                                         |
|------------------------------------|----------|--------------------------------------------------------------------------------------|---------------------|--------------------------------------------------|
| `ListSystemResource`               | `GET`    | `/api/v1/open/rbac/share/model/systems/`                                             | 多：应用；单：SDK 默认            | [代码](../../apps/meta/handlers/system_sync.py)  |
| `RetrieveSystemResource` / `RetrieveCallbackSystemResource` | `GET` | `/api/v1/open/rbac/share/model/systems/{system_id}/` | 系统详情：多租户用应用，单租户用 SDK 默认；回调取 Token：应用（注册租户） | [系统详情](../../apps/meta/handlers/system_sync.py) · [回调取 Token](../../apps/permission/handlers/iam_v4.py) |
| `DirectAuthResource`               | `POST`   | `/api/v1/open/rbac/authorization/systems/{system_id}/auth/`                          | 多：应用；单：SDK 默认            | [代码](../../apps/permission/handlers/iam_v4.py) |
| `DirectAuthByResourcesResource`    | `POST`   | `/api/v1/open/rbac/authorization/systems/{system_id}/auth-by-resources/`             | 多：应用；单：SDK 默认            | [代码](../../apps/permission/handlers/iam_v4.py) |
| `ListAuthorizedResourceResource`   | `POST`   | `/api/v1/open/rbac/authorization/systems/{system_id}/relation/authorized-resources/` | 多：应用；单：SDK 默认            | [代码](../../apps/permission/handlers/iam_v4.py) |
| `GeneratePermApplyUrlResource`     | `POST`   | `/api/v1/open/application/permission-apply-urls/`                                    | 多：应用；单：SDK 默认            | [代码](../../apps/permission/handlers/iam_v4.py) |
| `AddAuthorizationResource`         | `POST`   | `/api/v1/open/rbac/mgmt/systems/{system_id}/authorizations/`                         | 多：应用；单：SDK 默认 | [代码](../../apps/permission/handlers/iam_v4.py) |
| `RevokeAuthorizationResource`      | `DELETE` | `/api/v1/open/rbac/mgmt/systems/{system_id}/authorizations/`                         | 多：应用；单：SDK 默认 | [代码](../../apps/permission/handlers/iam_v4.py) |
| `ListAuthorizationSubjectResource` | `POST`   | `/api/v1/open/rbac/mgmt/systems/{system_id}/authorizations/query-subject/`           | 多：应用；单：SDK 默认 | [代码](../../apps/permission/handlers/iam_v4.py) |

## user_manage

**用户管理** · [接口定义](../user_manage/default.py)

多租户：申请 `BKAPP_BK_USER_APIGW_NAME`（默认 `bk-user`）下 `prod` 环境的 3 个 P0 接口。均为 GET，使用应用凭据和当前实例租户头。仅在启用 BKVision 按组织架构授权时申请 P2。

| 优先级 | 多租户路径 | 用途 |
|---|---|---|
| P0 | `/api/v3/open/tenant/virtual-users/-/lookup/` | [解析本租户虚拟用户 bk_admin](../../core/tenant.py)，供平台调用使用 |
| P0 | `/api/v3/open/tenant/users/{bk_username}/leaders/` | [风险通知解析直属上级](../../apps/user_manage/resources.py)、操作人详情 |
| P0 | `/api/v3/open/tenant/users/{bk_username}/departments/` | [场景权限申请填充申请人部门](../../services/web/scene/resources.py) |
| P2 | `/api/v3/open/tenant/departments/` | BKVision 权限申请：[部门全路径转 ID](../../apps/permission/handlers/resource_types/dept_bk_usermgr.py) |
| P2 | `/api/v3/open/tenant/departments/{department_id}/` | BKVision 授权策略：[部门 ID 转全路径](../../services/web/vision/handlers/convertor.py) |

多租户前端使用登录态调用 `bk-user-web`，审计后端无需申请用户列表和用户详情权限：

- 人员搜索：`GET /api/v3/open-web/tenant/users/-/search/`，无关键词返回空列表。
- 日志操作人无快照时：`GET /api/v3/open-web/tenant/users/-/lookup/`，传 `lookup_fields=bk_username`、`lookups=<操作人 ID>`、`with_organization_paths=true`，展示姓名和组织路径。直属上级仍由审计后端查询。

单租户：保留 ESB 的 GET 接口。SDK 默认身份调用 `/list_users/`、`/retrieve_user/`、`/list_profile_departments/`、`/batch_lookup_virtual_user/`；平台身份调用 `/list_departments/`、`/retrieve_department/`。

[用户快照 Schema](direct-integrations.md) 使用独立配置和 Basic 鉴权。
| `GetSnapshotSchema`              | `POST` | `/`                                                                                        | Basic（额外头）          | [代码](../../services/web/strategy_v2/resources.py)                      |

## bk_paas

**PaaS V3** · [接口定义](../bk_paas/default.py)

`BKAPP_BK_PAAS_APIGW_NAME` 的 `prod`；用于多平台应用信息查询，自行构造网关应用凭据。

| Resource       | 方法  | 相对路径或配置项                        | 审计侧身份 | 已见引用                             |
|----------------|-------|-----------------------------------------|------------|--------------------------------------|
| `UniAppsQuery` | `GET` | `/system/uni_applications/query/by_id/` | 应用       | [代码](../../apps/meta/resources.py) |

## bk_itsm

**ITSM V3** · [接口定义](../bk_itsm/default.py)

`BKAPP_BK_ITSM_APIGW_NAME`；多租户走 APIGW `prod`，单租户按 `BKAPP_USE_APIGW` 在 APIGW 与 ESB 间选路。新单默认版本由
`BKAPP_ENABLE_ITSM_V4` 选择，与多租户独立；历史单据按自身版本处理，不能只凭新单版本撤掉旧授权。

| Resource              | 方法   | 相对路径或配置项                                                         | 审计侧身份               | 已见引用                                           |
|-----------------------|--------|--------------------------------------------------------------------------|--------------------------|----------------------------------------------------|
| `GetServices`         | `GET`  | APIGW `/v2/itsm/get_services/`；ESB `/get_services/`                     | 多：租户管理员；单：平台 | [代码](../../apps/itsm/resources.py)               |
| `GetServiceDetail`    | `GET`  | APIGW `/v2/itsm/get_service_detail/`；ESB `/get_service_detail/`         | 多：租户管理员；单：平台 | [代码](../../apps/itsm/resources.py)               |
| `CreateTicket`        | `POST` | APIGW `/v2/itsm/create_ticket/`；ESB `/create_ticket/`                   | 多：租户管理员；单：平台 | [代码](../../services/web/risk/handlers/ticket.py) |
| `TicketApproveResult` | `POST` | APIGW `/v2/itsm/ticket_approval_result/`；ESB `/ticket_approval_result/` | 多：租户管理员；单：平台 | [代码](../../services/web/risk/handlers/ticket.py) |
| `GetTicketInfo`       | `GET`  | APIGW `/v2/itsm/get_ticket_info/`；ESB `/get_ticket_info/`              | 多：租户管理员；单：平台 | [代码](../../services/web/risk/tasks.py)           |
| `OperateTicket`       | `POST` | APIGW `/v2/itsm/operate_ticket/`；ESB `/operate_ticket/`                 | 多：租户管理员；单：平台 | [代码](../../services/web/risk/resources/risk.py)  |

## bk_itsm_v4

**ITSM V4** · [接口定义](../bk_itsm_v4/default.py)

多租户用 `BKAPP_BK_CW_AITSM_APIGW_NAME`（默认 `cw-aitsm`）的 `prod`，出站身份切换为租户管理员；单租户用 `BKAPP_BK_ITSM_V4_APIGW_NAME`。流程列表额外按配置发送
`SYSTEM-TOKEN`，不替代网关凭据。首装通过 `SystemMigrate` 导入流程包，导入请求异常时通过 `SystemWorkflowList` 复核启用流程，见[初始化导入接口与授权](#初始化导入接口与授权)。

场景和白名单审批回调入口由 APIGW 主动授权与 `APIGWViewSet`/`APIGWPermission` 校验网关应用认证（多租户同时校验目标租户头），业务[回调校验](../../services/web/common/itsm_callback.py)执行常量时间逐单 token 比较，再以 `id` 查询 `TicketDetail`、以 `ticket_id` 查询 `TicketLogs`。验收时核对审批结果和操作人，确认重复回调不会重复授权。在审计页面[通过或驳回白名单](../../services/web/risk/whitelist/service.py)还会调用 `TicketHandle`，提交 `ticket_id`、`action.method`、`operator` 和 `portal_id`。

| Resource               | 方法   | 相对路径或配置项                          | 审计侧身份                                | 已见引用                                           |
|------------------------|--------|-------------------------------------------|-------------------------------------------|----------------------------------------------------|
| `TicketCreate`         | `POST` | `/api/v1/ticket/create/`                  | 多：租户管理员；单：平台                  | [代码](../../services/web/risk/handlers/ticket.py) |
| `TicketLogs`           | `GET`  | `/api/v1/ticket/logs/`                    | 多：租户管理员；单：平台                  | [代码](../../services/web/scene/resources.py)      |
| `SystemWorkflowList`   | `GET`  | `/api/v1/system_workflow/list/`           | 多：租户管理员；单：平台（+ 可选 SYSTEM-TOKEN） | [代码](../../apps/itsm/resources.py)               |
| `Workflows`            | `GET`  | `/api/v1/workflows/`                      | 多：租户管理员；单：平台                  | [代码](../../apps/itsm/resources.py)               |
| `TicketDetail`         | `GET`  | `/api/v1/ticket/detail/`                  | 多：租户管理员；单：平台                  | [代码](../../services/web/risk/handlers/ticket.py) |
| `TicketHandle`         | `POST` | `/api/v1/ticket/handle/`                  | 多：租户管理员；单：平台                  | [代码](../../services/web/risk/resources/risk.py)  |
| `SystemMigrate`        | `POST` | `/api/v1/system/migrate/`（首装初始化）   | 多：租户管理员；单：平台                  | [代码](../../services/web/databus/collector/snapshot/system/base.py) |

### 初始化导入接口与授权

`SystemMigrate` 只在 `BKAPP_ENABLE_ITSM_V4=True` 且 `BKAPP_ENABLE_ITSM_V4_MIGRATE=True` 的首装初始化中调用（[执行时机与重试](../../docs/deploy-init.md#itsm-v4-首装迁移包导入)），运行态建单、审批和处置不调用。按 `网关 + stage + 方法 + 资源名` 单独申请，不与运行态接口合并授权：

| 申请项 | 取值 |
| --- | --- |
| 网关 / stage | 多租户 `BKAPP_BK_CW_AITSM_APIGW_NAME`（默认 `cw-aitsm`）的 `prod`；单租户 `BKAPP_BK_ITSM_V4_APIGW_NAME`（默认 `bk-itsm4`），生产 `prod`／非生产 `stag` |
| 资源名 / 路径 | `system_migrate` / `POST /api/v1/system/migrate/`（网关资源详情以目标环境 APIGW 为准） |
| 认证 | 应用认证：是；校验应用权限：是（允许申请权限）；用户认证：否。`X-Bkapi-Authorization` 带 `bk_app_code`、`bk_app_secret`；多租户另带 `X-Bk-Tenant-Id`，全租户应用必须指定目标租户 |

审计侧身份：该资源继承 `BKITSMV4`（`platform_authorization=True`、`use_admin_username=True`），多租户替换为租户管理员、单租户沿用 SDK 平台态，不带登录用户凭据。请求体是 `multipart/form-data` 的 `file` 字段（[迁移模板](../../support-files/migrate_files/README.md)），上传前在临时副本改写审批人；成功以 `data.message == "ok"` 为准。

调用顺序按实现对齐：两个开关都启用且**命中本地完成标记** `init_itsm_v4_migrate_finished_check` 时才跳过上传；无标记时先调用 `SystemMigrate` 上传临时副本，只有该请求抛 `APIRequestError` 后，才用已列的 `SystemWorkflowList`（`GET /api/v1/system_workflow/list/`，`system_id` 取模板 `system.code`、`is_enable=True`）核对目标系统下已启用流程是否覆盖模板全部流程名，全部命中才写完成标记并放行。正常重试不会用流程列表代替上传，核对接口异常或流程不全都继续阻断本轮初始化。流程核对优先读取本实例 `GlobalMetaConfig` 的 `ITSM_V4_SYSTEM_TOKEN`，缺省用 `BKAPP_BK_ITSM_V4_SYSTEM_TOKEN`，该变量未设置时再用 `SYSTEM_TOKEN`。有值时额外发送 `SYSTEM-TOKEN`，不替代网关凭据。`SYSTEM-TOKEN` 属接入系统级凭据，审批材料不填写明文。

`SystemCreate`、`SystemWorkflowCreate`、`WorkflowImport`、`WorkflowExport` 虽在[接口定义](../bk_itsm_v4/default.py)中声明，当前发布路径没有调用：模板导出由 ITSM 管理页／导出接口完成，不由审计初始化接口发起，因此不列入审计侧授权清单。

## bk_sops

**SOPS 标准运维** · [接口定义](../bk_sops/default.py)

`BKAPP_BK_SOPS_APIGW_NAME` 或单租户显式 `BKAPP_BK_SOPS_API_URL`；多租户用该网关的 `prod`，全部接口路径前统一增加 `/system` 前缀，且出站身份切换为租户管理员。模板读与任务／节点操作分开申请。

| Resource          | 方法   | 相对路径或配置项                                                                                    | 审计侧身份               | 已见引用                                           |
|-------------------|--------|-----------------------------------------------------------------------------------------------------|--------------------------|----------------------------------------------------|
| `GetTemplateList` | `GET`  | 单 `/get_template_list/{bk_biz_id}/`；多 `/system/get_template_list/{bk_biz_id}/`                   | 多：租户管理员；单：平台 | [代码](../../apps/sops/resources.py)               |
| `GetTemplateInfo` | `GET`  | 单 `/get_template_info/{template_id}/{bk_biz_id}/`；多 `/system/get_template_info/{template_id}/{bk_biz_id}/` | 多：租户管理员；单：平台 | [代码](../../apps/sops/resources.py)               |
| `CreateTask`      | `POST` | 单 `/create_task/{template_id}/{bk_biz_id}/`；多 `/system/create_task/{template_id}/{bk_biz_id}/`   | 多：租户管理员；单：平台 | [代码](../../services/web/risk/handlers/ticket.py) |
| `StartTask`       | `POST` | 单 `/start_task/{task_id}/{bk_biz_id}/`；多 `/system/start_task/{task_id}/{bk_biz_id}/`             | 多：租户管理员；单：平台 | [代码](../../services/web/risk/handlers/ticket.py) |
| `GetTaskStatus`   | `GET`  | 单 `/get_task_status/{task_id}/{bk_biz_id}/`；多 `/system/get_task_status/{task_id}/{bk_biz_id}/`   | 多：租户管理员；单：平台 | [代码](../../services/web/risk/handlers/ticket.py) |
| `OperateTask`     | `POST` | 单 `/operate_task/{task_id}/{bk_biz_id}/`；多 `/system/operate_task/{task_id}/{bk_biz_id}/`         | 多：租户管理员；单：平台 | [代码](../../services/web/risk/resources/risk.py)  |
| `GetNodeData`     | `GET`  | 单 `/get_task_node_data/{bk_biz_id}/{task_id}/`；多 `/system/get_task_node_data/{bk_biz_id}/{task_id}/` | 多：租户管理员；单：平台 | [代码](../../services/web/risk/resources/risk.py)  |
| `OperateNode`     | `POST` | 单 `/operate_node/{bk_biz_id}/{task_id}/`；多 `/system/operate_node/{bk_biz_id}/{task_id}/`         | 多：租户管理员；单：平台 | [代码](../../services/web/risk/resources/risk.py)  |

## bk_cmsi

**CMSI 通知发送** · [接口定义](../bk_cmsi/default.py)

单租户使用 `BKAPP_CMSI_URL` 或 ESB。多租户用 `BKAPP_BK_CMSI_APIGW_NAME`（默认 `bk-cmsi`）的 `prod`，按使用的渠道授权。

| Resource     | 方法   | 相对路径或配置项                            | 审计侧身份 | 已见引用                                    |
|--------------|--------|---------------------------------------------|------------|---------------------------------------------|
| `GetMsgType` | `GET`  | 单 `/get_msg_type/`；多 `/v1/channels/`     | 单：SDK 默认；多：应用 | [代码](../../apps/notice/resources.py)      |
| `SendMail`   | `POST` | 单 `/send_mail/`；多 `/v1/send_mail/`       | 单：SDK 默认；多：应用 | [代码](../../apps/notice/senders/mail.py)   |
| `SendRtx`    | `POST` | 单 `/send_rtx/`；多 `/v1/send_rtx/`         | 单：SDK 默认；多：应用 | [代码](../../apps/notice/senders/rtx.py)    |
| `SendVoice`  | `POST` | 单 `/send_voice_msg/`；多 `/v1/send_voice/` | 单：SDK 默认；多：应用 | [代码](../../apps/notice/senders/voice.py)  |
| `SendMsg`    | `POST` | 单 `/send_msg/`；多 `/v1/send_sms/`         | 单：SDK 默认；多：应用 | [代码](../../apps/notice/senders/sms.py)    |
| `SendWeixin` | `POST` | 单 `/send_weixin/`；多 `/v1/send_weixin/`   | 单：SDK 默认；多：应用 | [代码](../../apps/notice/senders/weixin.py) |
