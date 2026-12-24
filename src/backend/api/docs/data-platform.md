# 数据平台与日志 API

返回：[API 明细索引](README.md) · [授权总览](../../docs/api_authorization.md)

以下列出 HTTP 方法和网关路径，不含网关环境地址。身份和状态的读法见索引。

模块：[BKBase V3](#bk_base) · [BKBase V4](#bk_base_v4) · [BKLog 日志平台](#bk_log)

## bk_base

**BKBase V3** · [接口定义](../bk_base/default.py)

单租户使用 `BKAPP_BASE_API_URL` 或 `BKAPP_BK_BASE_APIGW_NAME` 生成的地址；多租户 `bk-base`（默认网关名）走 `prod`。
`BKAPP_BKBASE_API_VERSION` 默认 `v3`；选 V4 不代表所有 V3 路径都能撤权。查询同时供 V3／V4 使用，三种 Query 封装共用
`BKAPP_BKBASE_QUERY_SYNC_ACTION`（默认 `/v3/queryengine/query_sync/`）；单租户 Debug 可用独立地址。一起核对数据源、清洗／入库、Flow、结果表及
SQL 查询的授权边界。

V3 平台 Resource 仍可能在业务参数中附带平台用户名，即使多租户网关头已经改用租户管理员。联调时分别核对网关身份与接口参数。

| Resource                       | 方法     | 相对路径或配置项                                                   | 审计侧身份               | 已见引用                                         |
|--------------------------------|----------|--------------------------------------------------------------------|--------------------------|--------------------------------------------------|
| `DatabusStoragesPost`          | `POST`   | `/v3/databus/data_storages/`                                       | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/storage.py)     |
| `DatabusStoragesPut`           | `PUT`    | `/v3/databus/data_storages/{result_table_id}/`                     | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/storage.py)     |
| `DatabusCleansPost`            | `POST`   | `/v3/databus/cleans/`                                              | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/clean.py)       |
| `DatabusCleansPut`             | `PUT`    | `/v3/databus/cleans/{processing_id}/`                              | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/clean.py)       |
| `DatabusCleansDelete`          | `DELETE` | `/v3/databus/cleans/{processing_id}/`                              | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/clean.py)       |
| `DatabusTasksPost`             | `POST`   | `/v3/databus/tasks/`                                               | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/clean.py)       |
| `DatabusTasksDelete`           | `DELETE` | `/v3/databus/tasks/{processing_id}/`                               | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/clean.py)       |
| `CreateResourceSet`            | `POST`   | `/v3/resourcecenter/resource_sets/`                                | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/storage.py)     |
| `UpdateResourceSet`            | `PATCH`  | `/v3/resourcecenter/resource_sets/{resource_set_id}/`              | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/storage.py)     |
| `CleanPreview`                 | `POST`   | `/v3/databus/cleans/verify/`                                       | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/clean.py)       |
| `CreateDeployPlan`             | `POST`   | `/v3/access/deploy_plan/`                                          | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/source.py)      |
| `UpdateDeployPlan`             | `PUT`    | `/v3/access/deploy_plan/{bkbase_data_id}/`                         | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/source.py)      |
| `StopCollector`                | `POST`   | `/v3/access/collectorhub/{bkbase_data_id}/stop/`                   | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/source.py)      |
| `GetScenePlans` / `CheckAiops` | `GET` | `/v3/aiops/scene_service/plans/` | 多：租户管理员；单：平台 | [方案列表／能力探测](../../services/web/bkbase/deprecated.py) |
| `GetPlanDetail`                | `GET`    | `/v3/aiops/scene_service/plans/{plan_id}/`                         | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/deprecated.py)  |
| `AuthTickets` | `POST` | `/v3/auth/tickets/` | 多：租户管理员；单：平台 | [仅 V3，AIOps 结果表授权](../../services/web/analyze/controls/auth.py#L54) |
| `CreateFlow`                   | `POST`   | `/v3/dataflow/flow/flows/`                                         | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/flow.py)        |
| `StartFlow`                    | `POST`   | `/v3/dataflow/flow/flows/{flow_id}/start/`                         | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/flow.py)        |
| `RestartFlow`                  | `POST`   | `/v3/dataflow/flow/flows/{flow_id}/restart/`                       | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/flow.py)        |
| `StopFlow`                     | `POST`   | `/v3/dataflow/flow/flows/{flow_id}/stop/`                          | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/flow.py)        |
| `GetFlowGraph`                 | `GET`    | `/v3/dataflow/flow/flows/{flow_id}/graph/`                         | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/flow.py)        |
| `CreateFlowNode`               | `POST`   | `/v3/dataflow/flow/flows/{flow_id}/nodes/`                         | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/flow.py)        |
| `UpdateFlowNode`               | `PUT`    | `/v3/dataflow/flow/flows/{flow_id}/nodes/{node_id}/`               | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/flow.py)        |
| `DeleteFlowNode`               | `DELETE` | `/v3/dataflow/flow/flows/{flow_id}/nodes/{node_id}/`               | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/flow.py)        |
| `GetRtFields`                  | `GET`    | `/v3/meta/result_tables/{result_table_id}/fields/`                 | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/metadata.py)    |
| `GetFlowDeployData`            | `GET`    | `/v3/dataflow/flow/flows/{flow_id}/latest_deploy_data/`            | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/flow.py)        |
| `GetRawdataList`               | `GET`    | `/v3/access/rawdata/`                                              | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/source.py)      |
| `GetMyRawdataList`             | `GET`    | `/v3/access/rawdata/mine/`                                         | 个人                     | [代码](../../services/web/bkbase/source.py)      |
| `GetRawdataDetail`             | `GET`    | `/v3/access/rawdata/{bk_data_id}/`                                 | 个人                     | [代码](../../services/web/bkbase/source.py)      |
| `GetRawdataTail`               | `GET`    | `/v3/databus/rawdatas/{bk_data_id}/tail/`                          | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/source.py)      |
| `GetResultTables`              | `GET`    | `/v3/meta/result_tables/`                                          | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/metadata.py)    |
| `GetMineResultTables`          | `GET`    | `/v3/meta/result_tables/mine/`                                     | 个人                     | [代码](../../services/web/bkbase/permissions.py) |
| `GetResultTable`               | `GET`    | `/v3/meta/result_tables/{result_table_id}/`                        | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/metadata.py)    |
| `GetProjectData`               | `GET`    | `/v3/auth/projects/{project_id}/data/`                             | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/permissions.py) |
| `ProjectDataBatchCheck` | `POST` | `/v3/auth/projects/{project_id}/data/batch_check/` | 多：租户管理员；单：平台 | [仅 V3，检查结果表项目授权](../../services/web/bkbase/permissions.py#L285) |
| `ProjectDataBatchAdd` | `POST` | `/v3/auth/projects/{project_id}/data/batch_add/` | 多：租户管理员；单：平台 | [仅 V3，将结果表授权给策略项目](../../services/web/bkbase/permissions.py#L290) |
| `GetAlertConfigs`              | `GET`    | `/v3/datamanage/dmonitor/alert_configs/{object_type}/{object_id}/` | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/flow.py)        |
| `EditAlertConfigs`             | `PATCH`  | `/v3/datamanage/dmonitor/alert_configs/{alert_config_id}/`         | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/flow.py)        |
| `GetRoleUsersList`             | `GET`    | `/v3/auth/roles/{role_id}/users/`                                  | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/permissions.py) |
| `GetSensitivityInfoViaDataset` | `GET`    | `/v3/auth/sensitivity/retrieve_dataset/`                           | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/metadata.py)    |
| `QuerySyncResource` / `SafeQuerySyncResource` | `POST` | `BKAPP_BKBASE_QUERY_SYNC_ACTION` | 多：租户管理员；单：平台 | [普通／受控查询](../../services/web/bkbase/query.py) |
| `DebugQuerySyncResource` | `POST` | `BKAPP_BKBASE_QUERY_SYNC_ACTION` | 多：租户管理员；单：平台 | [调试查询](../../services/web/bkbase/query.py)；单租户配置独立 Debug 地址时，按实际网关单独核对 |
| `DataflowBatchStatusList`      | `GET`    | `/v3/dataflow/batch/data_makeup/status_list/`                      | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/flow.py)        |
| `UserAuthCheck`                | `POST`   | `/v3/auth/users/{user_id}/check/`                                  | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/permissions.py) |
| `UserAuthBatchCheck`           | `POST`   | `/v3/auth/users/batch_check/`                                      | 多：租户管理员；单：平台 | [代码](../../services/web/bkbase/permissions.py) |
| `GetBizsList`                  | `GET`    | `/v3/auth/users/scope_dimensions/`                                 | 个人                     | [代码](../../services/web/bkbase/permissions.py) |

## bk_base_v4

**BKBase V4** · [接口定义](../bk_base_v4/default.py)

多租户走 `BKAPP_BK_BASE_APIGW_NAME`（默认 `bk-base`）的 `prod`。BKBase 发布后，运维按表中多租户的应用态路径和方法给审计应用申请权限，不用改环境变量。

表中路径从网关阶段之后开始。`{tenant}` 是当前租户，`{namespace}` 是 BKBase 项目名。标为「用户态」的用当前登录用户，其余为应用态。

| 用途 | 方法 | 单租户完整路径 | 多租户完整路径 | 审计 Resource |
| --- | --- | --- | --- | --- |
| 查看项目 | `GET` | `/v4/tenants/{tenant}/namespaces` | `/system/v4/tenants/{tenant}/namespaces/` | [`NamespacesList`](../../services/web/bkbase/permissions.py#L45) |
| 列出数据集 | `GET` | `/v4/databus/dataset/{namespace}/dataset_list/` | `/system/v4/databus/dataset/{namespace}/dataset_list/` | [`DatasetList`](../../services/web/bkbase/metadata.py#L424) |
| 项目结果表（平台只读） | `POST` | `/v4/databus/dataset/{namespace}/dataset_list_raw/` | `/system/v4/databus/dataset/{namespace}/dataset_list_raw/` | [`DatasetListRaw`](../../services/web/bkbase/metadata.py#L505) |
| 查看数据集 | `GET` | `/v4/databus/dataset/{namespace}/detail/{dataset_name}/` | `/system/v4/databus/dataset/{namespace}/detail/{dataset_name}/` | [`DatasetDetail`](../../services/web/bkbase/metadata.py) |
| 核验用户的数据权限 | `POST` | `/v4/auth/users/direct_auth_by_resources/` | `/v4/auth/users/direct_auth_by_resources/` | [`DirectAuthByResources`](../../services/web/bkbase/permissions.py) |
| 按逻辑表 ID 查结果表 | `GET` | `/v4/result_tables/{result_table_id}/` | `/system/v4/result_tables/{result_table_id}/` | [`ResultTableInfo`](../../services/web/bkbase/metadata.py) |
| 按资源名查结果表 | `GET` | `/v4/namespaces/{namespace}/resulttables/{name}/` | `/v4/tenants/{tenant}/namespaces/{namespace}/resulttables/{name}/` | [`ResultTableResourceGet`](../../services/web/bkbase/asset_etl_maintenance.py) |
| 列出、新建数据源 | `GET`、`POST` | `/v4/tenants/{tenant}/namespaces/{namespace}/datasources/` | `/system/v4/tenants/{tenant}/namespaces/{namespace}/datasources/` | [`DataSourceList` / `DataSourceCreate`](../../services/web/bkbase/source.py) |
| 查看、更新数据源 | `GET`、`PUT` | `/v4/tenants/{tenant}/namespaces/{namespace}/datasources/{name}/` | `/system/v4/tenants/{tenant}/namespaces/{namespace}/datasources/{name}/` | [`DataSourceGet`](../../services/web/bkbase/source.py) / [`DataSourceUpdate`](../../services/web/bkbase/snapshot_restore.py) |
| 新建数据连接 | `POST` | `/v4/tenants/{tenant}/namespaces/{namespace}/dataconns/` | `/system/v4/tenants/{tenant}/namespaces/{namespace}/dataconns/` | [`DataConnCreate`](../../services/web/bkbase/source.py) |
| 查看、更新数据连接 | `GET`、`PUT` | `/v4/tenants/{tenant}/namespaces/{namespace}/dataconns/{name}/` | `/system/v4/tenants/{tenant}/namespaces/{namespace}/dataconns/{name}/` | [`DataConnGet` / `DataConnUpdate`](../../services/web/bkbase/snapshot_restore.py) |
| 查看 DataID | `GET` | `/v4/namespaces/{namespace}/dataids/{name}/` | `/v4/tenants/{tenant}/namespaces/{namespace}/dataids/{name}/` | [`DataIdGet`](../../services/web/bkbase/asset_etl_maintenance.py) |
| 查看 DataID 最新数据 | `GET` | `/v4/namespaces/{namespace}/dataids/{name}/tail_kafka/` | `/v4/tenants/{tenant}/namespaces/{namespace}/dataids/{name}/tail_kafka/` | [`DataIdTail`](../../services/web/bkbase/source.py) |
| 预览清洗结果 | `POST` | `/v4/databus/clean/debug/` | `/system/v4/databus/clean/debug/` | [`CleanDebug`](../../services/web/bkbase/clean.py) |
| 列出、新建清洗 | `GET`、`POST` | `/v4/tenants/{tenant}/namespaces/{namespace}/cleans/` | `/system/v4/tenants/{tenant}/namespaces/{namespace}/cleans/` | [`CleanList`](../../services/web/bkbase/source.py) / [`CleanCreate`](../../services/web/bkbase/clean.py) |
| 查看、更新、删除清洗 | `GET`、`PUT`、`DELETE` | `/v4/tenants/{tenant}/namespaces/{namespace}/cleans/{name}/` | `/system/v4/tenants/{tenant}/namespaces/{namespace}/cleans/{name}/` | [`CleanGet` / `CleanUpdate`](../../services/web/bkbase/asset_etl_maintenance.py) / [`CleanDelete`](../../services/web/bkbase/clean.py) |
| 列出、新建入库 | `GET`、`POST` | `/v4/tenants/{tenant}/namespaces/{namespace}/datastorages/` | `/system/v4/tenants/{tenant}/namespaces/{namespace}/datastorages/` | [`DataStorageList`](../../services/web/bkbase/source.py) / [`DataStorageCreate`](../../services/web/bkbase/storage.py) |
| 查看、更新入库 | `GET`、`PUT` | `/v4/tenants/{tenant}/namespaces/{namespace}/datastorages/{name}/` | `/system/v4/tenants/{tenant}/namespaces/{namespace}/datastorages/{name}/` | [`DataStorageGet` / `DataStorageUpdate`](../../services/web/bkbase/asset_etl_maintenance.py) |
| 列出存储资源 | `GET` | `/v4/res_manage/assets/` | `/system/v4/res_manage/assets/` | [`StorageAssetList`](../../services/web/bkbase/storage.py) |
| 查看存储资源 | `GET` | `/v4/res_manage/assets/{project_name}/{sub_type}/{asset_name}/` | `/system/v4/res_manage/assets/{project_name}/{sub_type}/{asset_name}/` | [`StorageAssetGet`](../../services/web/bkbase/storage.py) |
| 注册存储资源 | `POST` | `/v4/res_manage/assets/storage/` | `/system/v4/res_manage/assets/storage/` | [`StorageAssetCreate`](../../services/web/bkbase/storage.py) |
| 新建 Flow | `POST` | `/v4/tenants/{tenant}/namespaces/{namespace}/flows/` | `/system/v4/tenants/{tenant}/namespaces/{namespace}/flows/` | [`FlowCreate`](../../services/web/bkbase/flow.py) |
| 查看、更新 Flow | `GET`、`PUT` | `/v4/tenants/{tenant}/namespaces/{namespace}/flows/{name}/` | `/system/v4/tenants/{tenant}/namespaces/{namespace}/flows/{name}/` | [`FlowGet` / `FlowUpdate`](../../services/web/bkbase/flow.py) |
| 查看离线任务状态 | `GET` | `/v4/dataflow/batch/jobs/{job_id}/status_list/` | `/system/v4/dataflow/batch/jobs/{job_id}/status_list/` | [`BatchStatusList`](../../services/web/bkbase/flow.py) |
| 查看、更新通知配置 | `GET`、`PUT` | `/v4/databus/data_source/notifies/` | `/system/v4/databus/data_source/notifies/` | [`DataSourceNotifies` / `DataSourceNotifiesUpdate`](../../services/web/bkbase/flow.py) |
| 可见项目（用户态） | `GET` | `/v4/tenants/{tenant}/namespaces` | `/v4/tenants/{tenant}/namespaces` | [`UserNamespacesList`](../../services/web/bkbase/permissions.py#L45) |
| 可见数据集（用户态） | `GET` | `/v4/databus/dataset/{namespace}/dataset_list/` | `/v4/databus/dataset/{namespace}/dataset_list/` | [`UserDatasetList`](../../services/web/bkbase/metadata.py#L424) |
| 可见结果表（用户态） | `POST` | `/v4/databus/dataset/{namespace}/dataset_list_raw/` | `/v4/databus/dataset/{namespace}/dataset_list_raw/` | [`UserDatasetListRaw`](../../services/web/bkbase/metadata.py#L504) |
| 可见数据源（用户态） | `GET` | `/v4/tenants/{tenant}/namespaces/{namespace}/datasources/` | `/v4/tenants/{tenant}/namespaces/{namespace}/datasources/` | [`UserDataSourceList`](../../services/web/bkbase/source.py) |
| 数据源详情（用户态） | `GET` | `/v4/tenants/{tenant}/namespaces/{namespace}/datasources/{name}/` | `/v4/tenants/{tenant}/namespaces/{namespace}/datasources/{name}/` | [`UserDataSourceGet`](../../services/web/bkbase/source.py) |

多租户下，权限核验只用审计应用身份，其余应用态接口使用审计应用 + 当前租户 `bk_admin`。项目列表申请 `system_namespaces_list_get`，查看 DataID 最新数据申请 `v4_dataid_tail_kafka_withe_tenant`。

## bk_log

**BKLog 日志平台** · [接口定义](../bk_log/default.py)

多租户用 `BKAPP_LOG_APIGW_NAME`（默认 `log-search`）的 `prod`，单租户可能走 APIGW、自定义地址或 ESB。获取 APIPush
上报 token 和上报地址在多租户下均使用审计应用 + 当前租户的 `bk_admin`，依赖 BKLog 对两个接口开放应用态调用；单租户均沿用 SDK 平台账号。
获取 token 前，审计先校验当前用户的系统管理权限，再查同一系统绑定的采集项。

| Resource                      | 方法     | 相对路径或配置项                                                                                   | 审计侧身份                   | 已见引用                                                         |
|-------------------------------|----------|----------------------------------------------------------------------------------------------------|------------------------------|------------------------------------------------------------------|
| `CreateStorage`               | `POST`   | `/databus_storage/`                                                                                | 多：租户管理员；单：平台     | [代码](../../services/web/databus/storage/resources.py)          |
| `UpdateStorage`               | `PUT`    | `/databus_storage/{cluster_id}/`                                                                   | 多：租户管理员；单：平台     | [代码](../../services/web/databus/storage/resources.py)          |
| `DeleteStorage`               | `DELETE` | `/databus_storage/{cluster_id}/`                                                                   | 多：租户管理员；单：平台     | [代码](../../services/web/databus/storage/resources.py)          |
| `GetStorages`                 | `GET`    | `/databus_storage/?bk_biz_id={bk_biz_id}`                                                          | 多：租户管理员；单：平台     | [代码](../../services/web/databus/storage/handler/es.py)         |
| `ConnectivityDetect`          | `POST`   | `/databus_storage/connectivity_detect/?bk_biz_id={bk_biz_id}`                                      | 多：租户管理员；单：平台     | [代码](../../services/web/databus/storage/views.py)              |
| `BatchConnectivityDetect`     | `POST`   | `/databus_storage/batch_connectivity_detect/?bk_biz_id={bk_biz_id}`                                | 多：租户管理员；单：平台     | [代码](../../services/web/databus/storage/handler/es.py)         |
| `NodeAttrs`                   | `POST`   | `/databus_storage/node_attrs/`                                                                     | 多：租户管理员；单：平台     | [代码](../../services/web/databus/storage/views.py)              |
| `BizsList`                    | `GET`    | `/meta/projects/mine/`                                                                             | 个人                         | [代码](../../apps/meta/resources.py)                             |
| `BizTopos`                    | `GET`    | `/bizs/{bk_biz_id}/topo/`                                                                          | SDK 默认（Web 当前用户） | [代码](../../apps/meta/views/biz_views.py)                       |
| `GetHostInstanceByNode`       | `POST`   | `/bizs/{bk_biz_id}/host_instance_by_node/`                                                         | SDK 默认（Web 当前用户） | [代码](../../apps/meta/views/biz_views.py)                       |
| `GetHostInstanceByIP`         | `POST`   | `/bizs/{bk_biz_id}/host_instance_by_ip/`                                                           | SDK 默认（Web 当前用户） | [代码](../../apps/meta/views/biz_views.py)                       |
| `ListAgentStatus`             | `POST`   | `/bizs/{bk_biz_id}/list_agent_status/`                                                             | SDK 默认（Web 当前用户） | [代码](../../apps/meta/views/biz_views.py)                       |
| `GetTemplateTopos`            | `GET`    | `/bizs/{bk_biz_id}/template_topo/`                                                                 | SDK 默认（Web 当前用户） | [代码](../../apps/meta/views/biz_views.py)                       |
| `GetNodesByTemplate`          | `GET`    | `/bizs/{bk_biz_id}/get_nodes_by_template/`                                                         | SDK 默认（Web 当前用户） | [代码](../../apps/meta/views/biz_views.py)                       |
| `CreateCollector`             | `POST`   | `/databus_collector_plugins/{collector_plugin_id}/instances/`                                      | SDK 默认（Web 当前用户） | [代码](../../services/web/databus/collector/resources.py)        |
| `UpdateCollector`             | `PUT`    | 单 `/databus_collector_plugins/update_instance/`；多 `/databus/collector_plugins/update_instance/` | SDK 默认（Web 当前用户） | [代码](../../services/web/databus/collector/resources.py)        |
| `ListBcsClusters`             | `GET`    | `/databus_collectors/list_bcs_clusters/?bk_biz_id={bk_biz_id}`                                     | SDK 默认（Web 当前用户） | [代码](../../apps/meta/views/biz_views.py)                       |
| `ValidateContainerConfigYaml` | `POST`   | `/databus_collectors/validate_container_config_yaml/`                                              | SDK 默认（Web 当前用户） | [代码](../../services/web/databus/collector/views.py)            |
| `CreateCollectorNormal`       | `POST`   | `/databus_collectors/`                                                                             | SDK 默认（Web 当前用户） | [代码](../../services/web/databus/collector/resources.py)        |
| `UpdateCollectorNormal`       | `PUT`    | `/databus_collectors/{collector_config_id}/`                                                       | SDK 默认（Web 当前用户） | [代码](../../services/web/databus/collector/resources.py)        |
| `GetCollector`                | `GET`    | `/databus_collectors/{collector_config_id}/`                                                       | SDK 默认（Web 当前用户） | [代码](../../services/web/databus/collector/resources.py)        |
| `GetSubscriptTaskStatus`      | `GET`    | `/databus_collectors/{collector_config_id}/task_status/?task_id_list={task_id_list}`               | SDK 默认（Web 当前用户） | [代码](../../services/web/databus/collector/views.py)            |
| `GetSubscriptTaskDetail`      | `GET`    | `/databus_collectors/{collector_config_id}/task_detail/?instance_id={instance_id}`                 | SDK 默认（Web 当前用户） | [代码](../../services/web/databus/collector/views.py)            |
| `RetrySubscriptTask`          | `POST`   | `/databus_collectors/{collector_config_id}/retry/`                                                 | SDK 默认（Web 当前用户） | [代码](../../services/web/databus/collector/views.py)            |
| `GetSubscriptionStatus`       | `GET`    | `/databus_collectors/{collector_config_id}/subscription_status/`                                   | SDK 默认（Web 当前用户） | [代码](../../services/web/databus/collector/views.py)            |
| `BatchSubscriptionStatus`     | `GET`    | `/databus_collectors/batch_subscription_status/`                                                   | SDK 默认（Web 当前用户） | [代码](../../services/web/databus/collector/views.py)            |
| `GetCollectorTailLog` / `GetApiPushTailLog` | `GET` | `/databus_collectors/{collector_config_id}/tail/` | 定时同步：多租户管理员，单租户 SDK 默认；页面查询：普通采集用当前用户，直报用多租户管理员或单租户平台账号 | [定时同步](../../services/web/databus/collector/handlers.py) · [普通采集](../../services/web/databus/collector/views.py) · [直报](../../services/web/databus/collector/resources.py) |
| `StopSubscription`            | `POST`   | `/databus_collectors/{collector_config_id}/stop/`                                                  | SDK 默认（Web 当前用户） | [代码](../../services/web/databus/collector/resources.py)        |
| `GetGlobals`                  | `GET`    | `/meta/globals/`                                                                                   | SDK 默认（Web 当前用户） | [代码](../../apps/meta/utils/globals.py)                         |
| `CreateCollectorPlugin`       | `POST`   | `/databus_collector_plugins/`                                                                      | 多：租户管理员；单：平台     | [代码](../../services/web/databus/collector_plugin/resources.py) |
| `UpdateCollectorPlugin`       | `PUT`    | `/databus_collector_plugins/{collector_plugin_id}/`                                                | 多：租户管理员；单：平台     | [代码](../../services/web/databus/collector_plugin/resources.py) |
| `PreCheckCollectorEnName`     | `GET`    | `/databus_collectors/pre_check/`                                                                   | 多：租户管理员；单：平台     | [代码](../../services/web/databus/collector/views.py)            |
| `EsQuerySearchResource`       | `POST`   | `/esquery_search/`                                                                                 | 多：租户管理员；单：平台     | [代码](../../services/web/query/resources/es.py)                 |
| `EsQueryScroll`               | `POST`   | `/esquery_scroll/`                                                                                 | 多：租户管理员；单：平台     | [代码](../../services/web/risk/handlers/event.py)                |
| `IndexSetReplace`             | `POST`   | `/index_set/replace/`                                                                              | 多：租户管理员；单：平台     | [代码](../../services/web/databus/collector_plugin/resources.py) |
| `IndexSetOperators` | `GET` | `/search_index_set/operators/` | SDK 默认（Web 当前用户） | [检索操作符](../../services/web/query/views.py#L28) |
| `CheckAllowed`                | `POST`   | `/iam/meta/check_allowed/`                                                                         | 个人                         | [代码](../../apps/permission/resources.py)                       |
| `GetApplyData`                | `POST`   | `/iam/meta/get_apply_data/`                                                                        | 个人                         | [代码](../../apps/permission/resources.py)                       |
| `GetSpacesMine`               | `GET`    | `/meta/spaces/mine/`                                                                               | 个人                         | [代码](../../apps/meta/resources.py)                             |
| `CreateApiPush` | `POST` | `/databus_custom_create/` | 多：租户管理员；单：平台 | [创建 API Push](../../services/web/databus/collector/resources.py#L844)；继承 `CreateCustomCollector`，同一路径只申请一次 |
| `GetReportToken`              | `GET`    | `/databus_collectors/{collector_config_id}/report_token/`                                          | 多：租户管理员；单：平台     | [代码](../../services/web/databus/collector/resources.py)        |
| `GetReportHost`               | `GET`    | `/databus_collectors/report_host/`                                                                 | 多：租户管理员；单：平台     | [代码](../../apps/feature/plugins.py)                            |
