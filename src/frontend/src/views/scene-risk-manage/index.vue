<!--
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
  Copyright (C) 2023 THL A29 Limited,
  a Tencent company. All rights reserved.
  Licensed under the MIT License (the "License");
  you may not use this file except in compliance with the License.
  You may obtain a copy of the License at http://opensource.org/licenses/MIT
  Unless required by applicable law or agreed to in writing,
  software distributed under the License is distributed on
  an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
  either express or implied. See the License for the
  specific language governing permissions and limitations under the License.
  We undertake not to change the open source license (MIT license) applicable
  to the current version of the project delivered to anyone in the future.
-->
<template>
  <div class="risk-manage-list-page-wrap">
    <nl-search-box
      :key="fieldConfigKey"
      ref="searchBoxRef"
      :field-config="FieldConfig"
      risk-view-type="scene"
      :scenes="nlSearchBoxScenes"
      with-scene-selector
      @change="handleSearchChange"
      @change-table-height="handleChangeTableHeight"
      @model-value-watch="handleModelValueWatch"
      @parsing="handleParsing"
      @sync="handleSearchSync" />
    <div
      :key="fieldConfigKey"
      class="risk-manage-list bk-theme-card">
      <div class="add-button bk-theme-list-toolbar">
        <bk-button
          v-bk-tooltips="{
            content: t('跨场景不支持新增风险'),
            disabled: getSceneSystemParams().scope_type !== 'cross_scene',
          }"
          :disabled="getSceneSystemParams().scope_type === 'cross_scene'"
          theme="primary"
          @click="handleAddRisk">
          <audit-icon
            class="add-icon"
            type="add" />
          {{ t('新增风险') }}
        </bk-button>
        <batch-handle-entry
          ref="batchHandleRef"
          :list-ref="listRef"
          scope="scene"
          :selection-meta="selectionMeta"
          :username="userInfo.username" />
        <risk-export-button
          :disabled="!isExportEnabled"
          :export-fn="runExport"
          :tooltip="exportTooltip" />
      </div>
      <tdesign-list
        ref="listRef"
        use-skeleton
        :columns="tableColumns"
        :data-source="dataSource"
        enable-cross-page-select
        is-need-scene-params
        need-empty-search-tip
        :row-class-name="getRowClassName"
        row-key="risk_id"
        :search-params="searchModel"
        secondary-sort-field="-event_time"
        :settings="settings"
        @clear-search="handleClearSearch"
        @filter-change="handleTableFilterChange"
        @on-setting-change="handleSettingChange"
        @request-success="handleRequestSuccess"
        @selection-change="handleSelectionChange" />
    </div>
  </div>
  <add-risk
    ref="addRiskRef"
    @add-success="handleAddRiskSuccess" />
  <bksec-dispatch-dialog
    ref="bksecDispatchRef"
    @success="fetchList" />
</template>

<script setup lang='tsx'>
  import {
    computed,
    nextTick,
    onMounted,
    onUnmounted,
    ref,
  } from 'vue';
  import {
    useI18n,
  } from 'vue-i18n';
  import {
    onBeforeRouteLeave,
    useRouter,
  } from 'vue-router';

  import AccountManageService from '@service/account-manage';
  import RiskManageService from '@service/risk-manage';
  import SceneManageService from '@service/scene-manage';

  import AccountModel from '@model/account/account';
  import type RiskManageModel from '@model/risk/risk';

  import useEventBus from '@hooks/use-event-bus';
  import useRequest from '@hooks/use-request';
  import useRiskBatchExport from '@hooks/use-risk-batch-export';
  import useRiskExportLimit from '@hooks/use-risk-export-limit';

  import RiskExportButton from '@components/risk-export-button/index.vue';
  import useUrlSearch from '@hooks/use-url-search';

  import Tooltips from '@components/show-tooltips-text/index.vue';
  import TdesignList from '@components/tdesign-list/index.vue';

  import BatchHandleEntry from '@views/risk-manage/batch-handle/components/batch-handle-entry.vue';
  import {
    bksecEntryTip,
    isBksecEntryEnabled,
    shouldShowBksecEntry,
  } from '@views/risk-manage/bksec-dispatch/availability';
  import BksecDispatchDialog from '@views/risk-manage/bksec-dispatch/dispatch-dialog.vue';
  import addRisk from '@views/risk-manage/list/add-risk/index.vue';
  import MarkRiskLabel from '@views/risk-manage/list/components/mark-risk-label.vue';
  import NlSearchBox from '@views/risk-manage/list/components/nl-search-box/index.vue';
  import { useRiskColumns, touchRiskColumnDeps } from '@views/risk-manage/table-columns/risk/use-columns';
  import { useRefreshRiskListOnActivated } from '@views/risk-manage/hooks/use-refresh-risk-list-on-activated';
  import { useRiskListStrategyList } from '@views/risk-manage/hooks/use-risk-list-strategy-list';

  import FieldConfig from './components/config';

  import { getSceneSystemParams } from '@/utils/assist/scene-system-params';

  interface ISettings {
    checked: Array<string>,
    fields: Record<string, any>[],
    size: string
  }

  const strategyTagMap = ref<Record<string, string>>({});
  const { t } = useI18n();
  const router = useRouter();
  const { getSearchParamsPost } = useUrlSearch();
  const actionColumn = {
    title: t('操作'),
    colKey: 'action',
    width: 180,
    minWidth: 180,
    fixed: 'right',
    cell: (h: any, { row }: { row: RiskManageModel }) => <div class="risk-action-cell">
      {
        ['for_approve', 'auto_process'].includes(row.status)
          ? (
            <bk-button
              v-bk-tooltips={t('当前状态不支持人工处理')}
              text
              theme='primary'
              class='mr16 is-disabled'>
              {t('处理')}
            </bk-button>
          )
          : (
            <auth-button
              text
              theme='primary'
              class='mr16'
              permission={row.permission.process_risk || row.current_operator.includes(userInfo.value.username)}
              action-id='process_risk'
              resource={row.risk_id}
              onClick={() => handleToDetail(row)}>
              {t('处理')}
            </auth-button>
          )
      }
      {
        row.status === 'auto_process'
          ? <bk-button text theme='primary'
            class="is-disabled"
            v-bk-tooltips={{
              content: row.risk_label === 'normal'
                ? t('"套餐处理中"的风险单暂时不支持直接标记误报；请点开风险单详情，终止套餐或等套餐执行完毕后再标记误报。')
                : t('"套餐处理中"的风险单暂时不支持直接解除误报；请点开风险单详情，终止套餐或等套餐执行完毕后再标记误报。'),
            }}>
            <audit-icon
              style="margin-right: 6px;"
              type={row.risk_label === 'normal' ? 'biaojiwubao' : 'jiechuwubao'} />
            {row.risk_label === 'normal' ? t('标记误报') : t('解除误报')}
          </bk-button>
          : <MarkRiskLabel
            detailRouteName="sceneRiskManageDetail"
            onUpdate={() => fetchList()}
            userInfo={userInfo.value}
            data={row} />
      }
      <bk-dropdown
        trigger="click"
        style="margin-left: 8px">
        {{
          default: () => <bk-button text>
            <audit-icon type="more" />
          </bk-button>,
          content: () => (
            <bk-dropdown-menu>
              <bk-dropdown-item>
                <auth-button
                  style="width: 100%;"
                  actionId="edit_risk_v2"
                  permission={row.permission.edit_risk_v2}
                  resource={row.strategy_id}
                  onClick={() => handleGenerateReport(row)}
                  text>
                  {row.has_report ? t('编辑调查报告') : t('创建调查报告')}
                </auth-button>
              </bk-dropdown-item>
              <bk-dropdown-item>
                <bk-button
                  style="width: 100%;"
                  text
                  onClick={() => handleOpenPackageRecords(row)}>
                  {t('套餐执行记录')}
                </bk-button>
              </bk-dropdown-item>
              {
                shouldShowBksecEntry(row)
                  ? (
                    <bk-dropdown-item>
                      <span
                        v-bk-tooltips={{
                          content: t(bksecEntryTip(row)),
                          disabled: isBksecEntryEnabled(row),
                        }}
                        style="display: block; width: 100%;">
                        <auth-button
                          style="width: 100%;"
                          text
                          action-id="process_risk"
                          disabled={!isBksecEntryEnabled(row)}
                          permission={row.permission.process_risk
                            || row.current_operator.includes(userInfo.value.username)}
                          resource={row.risk_id}
                          onClick={() => handleBksecDispatch(row)}>
                          {t('BKSEC发单')}
                        </auth-button>
                      </span>
                    </bk-dropdown-item>
                  )
                  : null
              }
            </bk-dropdown-menu>
          ),
        }}
      </bk-dropdown>
    </div>,
  };

  // 根据 event_filters 动态添加关联事件列，插入到操作列之前
  const tableColumns = computed(() => {
    touchRiskColumnDeps({
      strategyTagMap,
      strategyList,
      riskStatusCommon,
      sceneList,
      handleToDetail,
    });
    const initTableColumns = useRiskColumns({
      t,
      deps: { strategyTagMap, strategyList, riskStatusCommon, sceneList, handleToDetail },
      detailRouteName: 'sceneRiskManageDetail',
      includeBksecColumn: true,
      appendColumns: [actionColumn],
    });
    const eventFilters = searchModel.value?.event_filters;
    if (!eventFilters || !Array.isArray(eventFilters) || eventFilters.length === 0) {
      return initTableColumns;
    }
    const actionIndex = initTableColumns.findIndex((c: any) => c.colKey === 'action');
    const beforeAction = actionIndex >= 0 ? initTableColumns.slice(0, actionIndex) : initTableColumns;
    const afterAction = actionIndex >= 0 ? initTableColumns.slice(actionIndex) : [];
    const eventColumns = eventFilters
      .filter((f: any) => f && typeof f.field === 'string')
      .map((f: any) => ({
        title: f.display_name || f.field,
        colKey: `event_data.${f.field}`,
        minWidth: 120,
        ellipsis: true,
        sortType: 'all' as const,
        sorter: true,
        cell: (h: any, { row }: { row: any }) => <Tooltips data={row.event_data?.[f.field] ?? '--'} />,
      }));
    return [...beforeAction, ...eventColumns, ...afterAction];
  });

  // 默认的可配置列键
  const defaultSettings = ['risk_id', 'title', 'event_content', 'scene_id', 'risk_level', 'tags', 'operator', 'status', 'current_operator', 'notice_users', 'strategy_id', 'event_time', 'last_operate_time', 'has_report', 'risk_label'];

  // 用于在场景切换时强制刷新 settings 计算属性
  const settingsVersion = ref(0);

  // 从 localStorage 读取保存的设置
  const settings = computed(() => {
    // 强制依赖 settingsVersion，场景切换时触发重新计算
    void settingsVersion.value;
    const jsonStr = localStorage.getItem('audit-scene-risk-list-setting');
    let result: string[];
    if (jsonStr) {
      try {
        const savedSettings = JSON.parse(jsonStr);
        // 如果保存的设置中有 checked 字段，使用它；否则使用默认设置
        result = savedSettings.checked && Array.isArray(savedSettings.checked)
          ? savedSettings.checked
          : defaultSettings;
      } catch (e) {
        console.error('本地设置解析失败，使用默认配置', e);
        result = defaultSettings;
      }
    } else {
      result = defaultSettings;
    }
    // 选择具体场景时，默认不展示所属场景(scene_id)列；
    // 选择所有风险(cross_scene/cross_system)时，默认勾选 scene_id（放在风险描述后面）
    const sceneParams = getSceneSystemParams();
    const isAllRisks = !sceneParams.scope_id
      || sceneParams.scope_type === 'cross_scene'
      || sceneParams.scope_type === 'cross_system';
    if (isAllRisks && !result.includes('scene_id')) {
      const idx = result.indexOf('event_content');
      result.splice(idx >= 0 ? idx + 1 : result.length, 0, 'scene_id');
    } else if (!isAllRisks) {
      result = result.filter((key: string) => key !== 'scene_id');
    }
    return result;
  });
  interface BatchHandleExpose {
    sync: () => void;
  }

  const listRef = ref();
  const batchHandleRef = ref<BatchHandleExpose>();
  const addRiskRef = ref();
  const searchBoxRef = ref();
  const searchModel = ref<Record<string, any>>({});
  const fieldConfigKey = ref(0);
  const newAddedRiskIds = ref<string[]>([]);
  const selectionMeta = ref({
    mode: '' as '' | 'page' | 'all',
    count: 0,
    total: 0,
    isSelectAll: false,
  });
  const dataSource = RiskManageService.fetchRiskList;

  const handleSelectionChange = (meta: typeof selectionMeta.value) => {
    selectionMeta.value = meta;
  };

  const {
    isExportEnabled,
    exportTooltip,
  } = useRiskExportLimit(selectionMeta);

  const {
    runExport,
  } = useRiskBatchExport({
    listRef,
    searchBoxRef,
    riskViewType: 'scene',
    selectionMeta,
    isExportEnabled,
  });

  const handleGenerateReport = (data: RiskManageModel) => {
    router.push({
      name: 'sceneRiskManageDetail',
      params: {
        riskId: data.risk_id,
      },
      query: {
        openEditReport: data.has_report ? 'true' : 'false',
      },
    });
  };

  const handleOpenPackageRecords = (row: RiskManageModel) => {
    const sceneId = getSceneSystemParams().scope_id;
    const resolved = router.resolve({
      name: 'applicationManageList',
      query: {
        openRecords: '1',
        riskId: row.risk_id,
        ...(sceneId ? { sceneId } : {}),
      },
    });
    window.open(resolved.href, '_blank');
  };

  const bksecDispatchRef = ref<InstanceType<typeof BksecDispatchDialog>>();
  const handleBksecDispatch = (row: RiskManageModel) => {
    if (!isBksecEntryEnabled(row)) {
      return;
    }
    bksecDispatchRef.value?.open(String(row.risk_id));
  };

  const handleToDetail = (data: RiskManageModel, needToRiskContent = false) => {
    const params: Record<string, any> = {
      name: 'sceneRiskManageDetail',
      params: {
        riskId: data.risk_id,
      },
      query: {
        tab: 'handleRisk',
      },
    };
    if (needToRiskContent) {
      params.query.scrollToContent = 1;
    }
    router.push(params);
  };

  const handleSettingChange = (setting: ISettings) => {
    localStorage.setItem('audit-scene-risk-list-setting', JSON.stringify(setting));
  };

  const handleSearchChange = (value: Record<string, any>, exValue: Record<string, any>, isClear?: boolean) => {
    searchModel.value = {
      ...value,
      event_filters: exValue,
    };
    listRef.value?.initTableHeight?.();
    fetchList(isClear);
  };

  const handleParsing = (isParsing: boolean) => {
    if (listRef.value) {
      listRef.value.loading = isParsing;
    }
  };

  const handleSearchSync = (value: Record<string, any>, exValue: Record<string, any>) => {
    searchModel.value = {
      ...value,
      event_filters: exValue,
    };
  };

  const handleTableFilterChange = (filters: Record<string, any>) => {
    searchBoxRef.value?.syncTableFilterFields(filters);
  };
  const handleChangeTableHeight = () => {
    nextTick(() => {
      listRef.value?.initTableHeight?.();
    });
  };

  const handleClearSearch = () => {
    searchBoxRef.value.clearValue();
  };

  const fetchList = (resetSearch = false) => {
    if (!listRef.value) return;
    const params = {
      risk_id: '',
      tags: '',
      scene_id: '',
      start_time: '',
      end_time: '',
      strategy_id: '',
      operator: '',
      current_operator: '',
      status: '',
      risk_label: '',
      event_content: '',
      risk_level: '',
      title: '',
      notice_users: '',
      has_report: '',
      bksec_push_status: '',
    };
    const dataParams: Record<string, any> = {
      ...params,
      ...searchModel.value,
    };
    // 默认排序：按最后处理时间倒序，其次按风险ID倒序
    if (!dataParams.sort) {
      dataParams.sort = ['-last_operate_time', '-risk_id'];
    }
    listRef.value.fetchData(
      dataParams,
      resetSearch ? { resetSearch: true } : undefined,
    );
  };

  // 新增风险
  const handleAddRisk = () => {
    addRiskRef.value.show();
  };
  // 新增风险成功
  const handleAddRiskSuccess = () => {
    // 记录新增的风险ID，用于高亮显示
    const riskIds = sessionStorage.getItem('addEventRiskIds');
    if (riskIds) {
      newAddedRiskIds.value = JSON.parse(riskIds);
    }
    searchBoxRef.value.clearValue();
    fetchList();
  };

  // 行样式：新增的风险行显示绿色底色
  const getRowClassName = (row: Record<string, any>) => {
    if (newAddedRiskIds.value.includes(String(row.risk_id))) {
      return 'new-row';
    }
    return '';
  };

  const {
    run: getEventFields,
  } = useRequest(RiskManageService.fetchEventFields, {
    defaultValue: [],
    onSuccess: (data) => {
      const eventFields = data.map((item: any) => ({
        ...item,
      }));
      searchBoxRef.value?.initSelectedItems(eventFields);
    },
  });

  const {
    data: userInfo,
  } = useRequest(AccountManageService.fetchUserInfo, {
    defaultValue: new AccountModel(),
    manual: true,
  });

  const {
    data: riskStatusCommon,
  } = useRequest(RiskManageService.fetchRiskStatusCommon, {
    manual: true,
    defaultValue: [],
  });

  const { strategyList } = useRiskListStrategyList('all');

  // 获取标签列表
  const {
    run: getRiskTags,
  } = useRequest(RiskManageService.fetchRiskTags, {
    defaultParams: {},
    defaultValue: [],
    onSuccess: (data) => {
      data.forEach((item) => {
        strategyTagMap.value[item.id] = item.name;
      });
    },
  });

  const {
    data: sceneList,
  } = useRequest(SceneManageService.fetchSceneAll, {
    manual: true,
    defaultValue: [],
  });

  // AI 搜索用的场景列表，与「所属场景」下拉选项保持一致（随顶部场景选择器收窄）
  const {
    data: riskScenesData,
    run: fetchRiskScenes,
  } = useRequest(RiskManageService.fetchRiskScenes, {
    defaultValue: [],
    manual: true,
  });

  const nlSearchBoxScenes = computed(() => riskScenesData.value?.map((item: any) => ({
    scene_id: Number(item.scene_id || item.id),
    name: item.name,
  })) || []);

  const fetchNlSearchScenes = () => {
    fetchRiskScenes(FieldConfig.scene_id.defaultParams || {});
  };

  const handleRequestSuccess = () => {
    nextTick(() => batchHandleRef.value?.sync());
    // 通知搜索框：表格数据加载完成（用于智能搜索成功提示和 input 按钮停止转动）
    searchBoxRef.value?.notifySearchComplete();
  };

  const handleModelValueWatch = (val: any) => {
    if (val?.strategy_id?.length) {
      getEventFields({
        strategy_ids: val.strategy_id,
      });
    } else {
      getEventFields();
    }
  };

  // 监听场景切换事件
  const { on, off } = useEventBus();
  onMounted(() => {
    // 页面刷新后重置新增风险ID高亮状态
    sessionStorage.removeItem('addEventRiskIds');
    newAddedRiskIds.value = [];
    getEventFields();
    getRiskTags({
      scope_id: getSceneSystemParams().scope_id,
      scope_type: getSceneSystemParams().scope_type,
    });
    fetchNlSearchScenes();
    on('scene-change', () => {
      fieldConfigKey.value += 1;
      // 场景切换时刷新表格列设置（所属场景列的显示/隐藏随场景变化）
      settingsVersion.value += 1;
      fetchNlSearchScenes();
      fetchList();
    });
  });

  onUnmounted(() => {
    off('scene-change');
    fieldConfigKey.value = 0;
  });

  useRefreshRiskListOnActivated(() => listRef.value);

  onBeforeRouteLeave((to, from, next) => {
    if (to.name === 'sceneRiskManageDetail') {
      const params = getSearchParamsPost('event_filters');
      const paramsEventFilters = JSON.stringify(params.event_filters);
      const EventFiltersParams = {
        ...params,
        event_filters: paramsEventFilters,
      };
      // 保存当前查询参数到目标路由的 query 中
      // eslint-disable-next-line no-param-reassign
      to.query = {
        ...to.query,
        ...EventFiltersParams,
      };
    }
    next();
  });
</script>
<style lang='postcss'>
.risk-manage-list-page-wrap {
  position: relative;

  .risk-manage-list {
    padding: var(--bk-theme-space-24);
    margin-top: var(--bk-theme-space-16);

    .add-button {
      display: flex;
      align-items: center;

      .add-icon {
        margin-right: var(--bk-theme-space-4);
        font-size: 12px;
      }
    }
  }

}

.risk-label-status {
  padding: 1px var(--bk-theme-space-8);
  font-size: 12px;color: var(--bk-theme-status-success-text);background-color: var(--bk-theme-status-success-bg);
  border: 1px solid rgb(20 165 104 / 30%);
  border-radius: var(--bk-theme-message-radius);
}

.risk-label-status.misreport {
  color: var(--bk-theme-color-danger-2);background: var(--bk-theme-status-danger-bg);border: 1px solid var(--bk-theme-color-danger-4);
}

</style>
