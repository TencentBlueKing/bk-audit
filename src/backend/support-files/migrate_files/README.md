# ITSM V4 内置流程迁移模板

本目录存放 ITSM V4 **新环境首装**导入的初始化模板，`deploy_init` / `init_system` 通过 `system_migrate` 接口以 multipart `file` 上传。开关、默认值、执行时机、重复部署和失败重试见 [deploy-init.md](../../docs/deploy-init.md#itsm-v4-首装迁移包导入)，接口及授权见 [identity-and-workflow.md](../../api/docs/identity-and-workflow.md#初始化导入接口与授权)；网关资源详情以目标环境 APIGW 的 `system_migrate` 为准。

## 目录与模板内容

- `system_SJZX.json` 是唯一内置的初始化模板。`ITSM_V4_MIGRATE_FILE_PATH` 默认指向本目录，初始化按 `BASE_DIR` 解析该相对路径，只取目录下的 `*.json`；README 等非 JSON 文件不参与导入。**只允许一份 JSON**：多份时 `get_file_path` 报「迁移目录下 JSON 文件数量不为 1」并阻断发布，不调用网关。
- 顶层字段：`system`（`code=bk-audit-itsm`、`name=审计中心`）、`form_models`、`workflow_categories`、`workflows`、`key_mapping`（`$` 占位键与真实 ID 的映射）。三条流程 `处理套餐默认审批流`、`审计中心场景自动化审批授权`、`白名单` 的 `portal_id` 均为 `DEFAULT`。
- 审批人不写死在文件里：上传前 `patch_migrate_data` 复制一份临时 JSON，把 `workflows[].version.activities[].meta.processors` 中的固定审批节点改为 `ITSM_V4_APPROVER`（默认 `admin`；环境变量填英文逗号分隔字符串，例如 `alice,bob`，不加空格、不填 JSON 列表）；对表单 `jsonschema.properties.approver.type == "array"` 的流程改为 `DATA_TABLE[approver]` 取值规则，审批人由建单时 `form_data["approver"]` 提供。仓库内文件不被改写，`portal_id` 也不随 `BKAPP_ITSM_V4_WORKFLOW_PORTAL_ID` 变化。

## 导出

1. 打开 `https://<域名>/cw--aitsm/admin/core/systemmodel/`，在 SystemModel 列表找到目标系统标识（内置模板为 `bk-audit-itsm`；其他系统如 `system_omg`）。
2. 点击该标识进入导出界面，点击右上角 **导出初始化模板**，得到顶层含 `system` / `form_models` / `workflow_categories` / `workflows` / `key_mapping` 的 JSON（导出入口以目标环境的 ITSM 管理页为准）。
3. 把文件放到本目录。如需按标识导出流程数据做对照，可用网关 `GET /api/v1/workflow/export/`（`ids` 或 `system_id` 二选一，[接口定义](../../api/bk_itsm_v4/default.py)）；该接口返回 `tag_mapping` + `instance` 结构，是 `POST /api/v1/workflow/import/` 的输入，与本目录初始化模板格式不同，不能直接替换本目录 JSON。

## 更新

- 用新导出的初始化模板替换目录内那一份 JSON，保持目录下只有一份 `*.json`。改用其他路径时同步调整 `ITSM_V4_MIGRATE_FILE_PATH`：可指向单个 JSON 文件，或仅含一份 JSON 的目录，绝对路径按配置原值使用。
- 保持 `system.code`、三条流程名称、`portal_id=DEFAULT`、`key_mapping`，以及两个动态审批流程的 `approver` 数组字段。审批节点的 `processors` 保留占位值（当前为 `[""]`），上传时会被覆盖；不要填真实人名。表单和节点改动需与审计侧建单字段（如 `form_data["approver"]`、`process_application_name`）一致。
- 模板变更只影响**下一次首装导入**：已有实例命中 `init_itsm_v4_migrate_finished_check` 完成标记后不再上传，修改 `ITSM_V4_APPROVER` 也不会回写远端已导入流程。存量环境的流程更新走 ITSM 侧导出/导入或页面维护，不要用清除标记强制重导。
- 内置文件随镜像发布；先完成下述验证再纳入版本，避免各环境导入不一致的模板。

审批人只改环境变量，不改模板。示例（英文逗号分隔、不加空格、不填 JSON 列表）：

```dotenv
ITSM_V4_APPROVER=alice,bob
```

`alice, bob` 的空格会被带到第二个人名，JSON 列表也不会被 `os.getenv` 解析成列表。

## 验证

本地结构检查（在 `src/backend` 执行）：

```bash
python -c "
import json
from pathlib import Path
d = json.loads(Path('support-files/migrate_files/system_SJZX.json').read_text(encoding='utf-8'))
print('json 文件数:', len(list(Path('support-files/migrate_files').glob('*.json'))))
print('system:', d['system']['code'])
for w in d['workflows']:
    props = w['version']['form_canvas_data']['jsonschema']['properties']
    nodes = [a['meta']['processors'] for a in w['version']['activities'].values() if 'processors' in a['meta']]
    print(w['workflow']['name'], w['workflow']['portal_id'], 'approver=', props.get('approver', {}).get('type'), 'processors=', nodes)
"
```

当前模板的期望输出：

```text
json 文件数: 1
system: bk-audit-itsm
处理套餐默认审批流 DEFAULT approver= None processors= [['']]
审计中心场景自动化审批授权 DEFAULT approver= array processors= [['']]
白名单 DEFAULT approver= array processors= [['']]
```

回归用例：`tests/test_bkbase/test_system_snapshot_v4.py` 的 `ItsmV4MigrateInitTests`、`ItsmV4InitEntrypointTests` 覆盖审批人改写（不改原文件）、目录/文件路径解析、多 JSON 与缺文件失败、`message=ok` 成功判定、接口报错后按远端已启用流程复用并写完成标记，以及完成标记命中后跳过上传。用 `make test TEST_ARGS="tests/test_bkbase/test_system_snapshot_v4.py --reuse-db"` 按[测试指南](../../docs/testing.md)运行。

首装环境导入后：

重试顺序与实现一致：两个开关都启用时，命中本地完成标记 `init_itsm_v4_migrate_finished_check` 才跳过上传；无标记时先上传临时副本，只有 `system_migrate` 抛 `APIRequestError` 后才用 `system_workflow_list` 核对远端流程，不用流程列表代替上传。

1. 初始化日志出现 `[PostInit] init_itsm_v4_migrate_finished_check Finished`；出现 `导入失败:` 或 `[InitItsmV4] Unfinished` 时按 [deploy-init.md](../../docs/deploy-init.md#itsm-v4-首装迁移包导入) 排查后重试。
2. 用 `system_workflow_list(system_id=bk-audit-itsm, is_enable=True)` 核对三条流程在该系统下均已启用；这正是导入报错时的幂等兜底查询，需先申请该接口权限并按配置提供 `SYSTEM-TOKEN`。
3. 在隔离环境按实际审批场景建一张测试单：固定审批节点落到 `ITSM_V4_APPROVER`，`白名单` / `审计中心场景自动化审批授权` 落到 `form_data["approver"]` 指定人员，并确认审批回写。`deploy_check --scope local` 只核对本地审批配置，不验证远端流程是否已导入。
