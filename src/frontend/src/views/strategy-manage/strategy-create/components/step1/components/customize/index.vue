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
  <div
    class="strategy-customize bk-theme-form--inline"
    :class="{ 'customize-basic-mode': stepMode === 'basic' }">
    <!-- rules 模式：带 collapse-panel 和 form-item 包裹（旧）-->
    <auth-collapse-panel
      v-if="stepMode === 'rules'"
      is-active
      :label="t('风险发现规则')"
      style="margin-bottom: 14px">
      <div class="customize-rule">
        <bk-form-item
          label=""
          label-width="160"
          required>
          <template #label>
            <span
              v-bk-tooltips="{
                content: t(
                  '配置对应的字段与规则，筛选出我们期望的数据；可能是风险数据。'
                ),
                extCls: 'strategy-config-type-tooltips',
                placement: 'top-start'
              }"
              style="
                color: #63656e;
                cursor: pointer;
                border-bottom: 1px dashed #979ba5;
              ">
              {{ t('风险发现规则') }}
            </span>
          </template>
          <rules-component
            ref="rulesComponentRef"
            :aggregate-list="aggregateList"
            :config-type="formData.configs.config_type"
            :configs-data="formData.configs"
            :expected-result="formData.configs.select"
            :table-fields="tableFields"
            :table-fields-loading="tableFieldsLoading"
            @update-where="handleUpdateWhere" />
        </bk-form-item>
      </div>
    </auth-collapse-panel>
    <!-- rules-only 模式：仅渲染命中条件，不带 collapse-panel 和 label 包裹 -->
    <div
      v-if="stepMode === 'rules-only'"
      class="customize-rule-only">
      <rules-component
        ref="rulesComponentRef"
        :aggregate-list="aggregateList"
        :config-type="formData.configs.config_type"
        :configs-data="formData.configs"
        :expected-result="formData.configs.select"
        :table-fields="tableFields"
        :table-fields-loading="tableFieldsLoading"
        @update-where="handleUpdateWhere" />
    </div>
    <div
      v-if="stepMode === 'basic'"
      class="customize-rule customize-rule-basic">
      <bk-form-item
        class="is-required data-source-form-item"
        property="configs.config_type">
        <template #label>
          <span
            v-bk-tooltips="{
              content: t(
                '审计规则的数据来源，联动后续步骤字段结构。如需组合数据，请提前创建并选择联表数据'
              ),
              extCls: 'strategy-config-type-tooltips',
              placement: 'top-start'
            }"
            class="form-label-tip">
            {{ t('数据源') }}
          </span>
        </template>
        <div
          v-if="typeTableLoading"
          class="data-source-skeleton" />
        <div
          v-else
          v-bk-tooltips="{
            content: t('审计策略不支持编辑数据源'),
            disabled: !isDataSourceLocked,
            placement: 'top',
          }"
          class="select-group">
          <data-source-picker
            ref="dataSourcePickerRef"
            :key="projectLazyEnabled ? JSON.stringify(strategySceneParams) : 'legacy'"
            v-model="tableId"
            :decode-type-biz-id="decodeTypeBizId"
            :disabled="isDataSourceLocked"
            :list="allConfigTypeTable"
            :load-children="handlePickerLoadChildren"
            :load-directory="handlePickerLoadDirectory"
            :project-mode="projectLazyEnabled"
            :cancel-loading="projectTables.cancel"
            :rt-labels="selectedRtLabels"
            :mine-biz-rt-type="MINE_BIZ_RT_TYPE"
            :system-ids="formData.configs.data_source.system_ids"
            @change="handleChangeTable"
            @event-log-commit="handleEventLogCommit"
            @update:system-ids="handleSystemIdsUpdate" />
        </div>
      </bk-form-item>
      <!-- 联表详情 -->
      <link-data-detail-component
        v-if="formData.configs.data_source.link_table
          && formData.configs.data_source.link_table.uid
        "
        :join-type-list="joinTypeList"
        :link-data-detail="linkDataDetail"
        @refresh-link-data="handleRefreshLinkData" />
      <!-- 其他数据表详情 -->
      <other-table-detail-component
        v-if="formData.configs.data_source.rt_id?.length"
        :rt-id="formData.configs.data_source.rt_id"
        @show-structure-preview="handleShowStructureView" />
      <!-- 查看表字段详情 -->
      <structure-preview-component
        v-model:show-structure="showStructure"
        :current-view-field="currentViewField"
        :preview-params="rtPreviewParams"
        :rt-id="currentViewRtId" />
      <bk-form-item
        class="expected-result-form-item"
        label=""
        label-width="160">
        <template #label>
          <span
            v-bk-tooltips="{
              content: t(
                '需要哪些字段作为结果，每行记录可生成一个风险事件，展示在风险单内；也可用于第2步”单据展示“的字段映射；点击下方”预览“可提前预览风险单展示内容；'
              ),
              extCls: 'strategy-config-type-tooltips',
              placement: 'top-start'
            }"
            class="expected-result-label">
            {{ t('预期结果') }}
          </span>
        </template>
        <expected-results
          ref="expectedResultsRef"
          :aggregate-list="aggregateList"
          :config-type="formData.configs.config_type"
          :table-fields="tableFields"
          @update-expected-result="handleUpdateExpectedResult" />
      </bk-form-item>
    </div>
    <div
      v-if="stepMode === 'basic'"
      class="dispatch-section">
      <bk-form-item
        class="dispatch-type-item"
        :label="t('调度方式')"
        property="configs.data_source.source_type">
        <bk-radio-group
          v-model="formData.configs.data_source.source_type"
          class="source-type-radio-group"
          :disabled="isStrategyConfigLocked"
          @change="handleSourceTypeChange">
          <span class="source-type-option">
            <bk-radio
              v-bk-tooltips="{
                content: getSourceTypeStatus('batch_join_source').tips,
                placement: 'top-start',
                disabled: !getSourceTypeStatus('batch_join_source').disabled
              }"
              :disabled="getSourceTypeStatus('batch_join_source').disabled"
              label="batch_join_source" />
            <span
              v-bk-tooltips="{
                content: t(
                  '按天则下一调度时间为当天0点；按小时则为下一调度时间为下个小时整点；并作为固定发起时间；'
                ),
                extCls: 'strategy-config-type-tooltips',
                placement: 'top-start',
              }"
              class="source-type-label"
              :class="{
                'is-disabled': isStrategyConfigLocked
                  || getSourceTypeStatus('batch_join_source').disabled,
              }">
              {{ t('固定周期调度') }}
            </span>
          </span>
          <span class="source-type-option">
            <bk-radio
              v-bk-tooltips="{
                content: getSourceTypeStatus('stream_source').tips,
                placement: 'top-start',
                disabled: !getSourceTypeStatus('stream_source').disabled
              }"
              :disabled="getSourceTypeStatus('stream_source').disabled"
              label="stream_source" />
            <span
              v-bk-tooltips="{
                content: t('策略实时运行'),
                placement: 'top-start',
              }"
              class="source-type-label"
              :class="{
                'is-disabled': isStrategyConfigLocked
                  || getSourceTypeStatus('stream_source').disabled,
              }">
              {{ t('实时调度') }}
            </span>
          </span>
        </bk-radio-group>
      </bk-form-item>
      <div
        v-if="formData.configs.data_source.source_type === 'batch_join_source'"
        class="schedule-period">
        <div
          v-bk-tooltips="t('策略运行的周期')"
          class="schedule-period-label">
          <span class="schedule-period-text">{{ t('调度周期') }}</span>
          <span class="schedule-period-required">*</span>
        </div>
        <bk-form-item
          class="is-required no-label schedule-period-item"
          label-width="0"
          property="configs.schedule_config.count_freq">
          <div class="schedule-period-row bk-compose-form-item">
            <bk-input
              v-model="formData.configs.schedule_config.count_freq"
              class="schedule-input"
              :min="1"
              onkeypress="return( /[\d]/.test(String.fromCharCode(event.keyCode) ) )"
              :placeholder="t('请输入')"
              type="number" />
            <bk-select
              v-model="formData.configs.schedule_config.schedule_period"
              class="schedule-select"
              :clearable="false">
              <bk-option
                v-for="(item, index) in schedulePeriodOptions"
                :key="index"
                :label="item.label"
                :value="item.value" />
            </bk-select>
          </div>
        </bk-form-item>
      </div>
    </div>
  </div>
</template>
<script setup lang="ts">
  import { InfoBox } from 'bkui-vue';
  import _ from 'lodash';
  import {
    computed,
    h,
    nextTick,
    onActivated,
    onDeactivated,
    onMounted,
    ref,
    watch,
    watchEffect } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute } from 'vue-router';

  import LinkDataManageService from '@service/link-data-manage';
  import CollectorManageService from '@service/collector-manage';
  import MetaManageService from '@service/meta-manage';
  import StrategyManageService, { type RtPreviewParams } from '@service/strategy-manage';

  import LinkDataDetailModel from '@model/link-data/link-data-detail';
  import CommonDataModel from '@model/strategy/common-data';
  import DatabaseTableFieldModel from '@model/strategy/database-table-field';

  import ExpectedResults from './components/expected-results/index.vue';
  import DataSourcePicker from './components/data-source-picker.vue';
  import LinkDataDetailComponent from './components/link-table-detail/index.vue';
  import OtherTableDetailComponent from './components/other-table-detail/index.vue';
  import RulesComponent from './components/rules/index.vue';
  import StructurePreviewComponent from './components/structure-preview/index.vue';

  import useRequest from '@/hooks/use-request';
  import useProjectTable, { encodeProjectNamespace, isProjectTableLazyEnabled, isProjectTableType } from '@/hooks/use-project-table';
  import { useStrategyConfigLock } from '@/views/strategy-manage/strategy-create/composables/use-strategy-config-lock';
  import { normalizeWhereForDisplay } from '@/utils/assist/normalize-condition-filter';
  import {
    getStrategyResourceSceneParams,
    getStrategySystemScopeParams,
    isPlatformStrategyRoute,
    isStrategyCloneRoute,
    isStrategyEditRoute,
  } from '../../../../../utils/strategy-routes';
  import {
    applyScheduleConfigForSubmit,
    enrichFieldDisplayNames,
    excludeHavingFromWhere,
    formatFieldDisplayLabel,
    hasFilledWhereConditions,
    normalizeWhereHaving,
    splitWhereAndHaving,
    useRawNameAsFieldAlias,
  } from '../../../../utils/strategy-protocol';

  interface Where {
    connector: 'and' | 'or'
    conditions: Array<{
      connector: 'and' | 'or',
      index: number,
      conditions: Array<{
        condition: {
          field: DatabaseTableFieldModel | ''
          filter: string
          filters: string[]
          operator: string
        }
      }>
    }>
  }
  interface IFormData {
    configs: {
      data_source: {
        display_name?: string
        system_ids: string[]
        source_type: string
        rt_id: string | string[]
        link_table: {
          uid: string
          version: number
        }
      }
      config_type: string
      select: Array<DatabaseTableFieldModel>
      // 前端临时字段：预期结果为空时用于兜底，提交前会剔除
      table_fields?: Array<DatabaseTableFieldModel>
      where: Where
      having?: Where | null
      schedule_config: {
        count_freq: string
        schedule_period: string
      }
    }
  }
  interface ConfigTypeTableItem {
    label: string
    value: string
    lazyDirectory?: boolean
    directoryLoaded?: boolean
    children: Array<{
      label: string
      value: string
      node_type?: string
      namespace?: string
      loaded?: boolean
      version?: number
      leaf?: boolean
      disabled?: boolean
      children?: Array<{
        label: string
        value: string
        leaf?: boolean
      }>
    }>
  }
  interface Emits {
    (e: 'updateFormData', value: IFormData): void
    (e: 'resetHitConditions'): void
  }
  interface Expose {
    getFields: (options?: { forValidate?: boolean }) => IFormData;
    typeTableLoading: boolean;
    isInitializing: boolean;
    resetFormData: () => void;
  }
  interface Props {
    editData: any,
    stepMode?: 'basic' | 'rules' | 'rules-only',
    parentConfigs?: Record<string, any>,
  }
  const props = withDefaults(defineProps<Props>(), {
    stepMode: 'basic',
    parentConfigs: () => ({}),
  });
  const emits = defineEmits<Emits>();

  const { t } = useI18n();
  const route = useRoute();
  const rulesComponentRef = ref();
  const expectedResultsRef = ref();
  const dataSourcePickerRef = ref<{ flushEventLogSelection?:() => void } | null>(null);

  const isEditMode = isStrategyEditRoute(route.name);
  const isCloneMode = isStrategyCloneRoute(route.name);
  const isPlatformMode = isPlatformStrategyRoute(route.name);
  const projectLazyEnabled = isProjectTableLazyEnabled();
  const projectTables = useProjectTable();
  const strategyStatus = computed(() => props.editData?.status);
  const { isStrategyConfigLocked, isDraftStrategyEdit } = useStrategyConfigLock(strategyStatus);
  const isDataSourceLocked = computed(() => isEditMode && !isDraftStrategyEdit.value);
  const strategySceneParams = computed(() => getStrategyResourceSceneParams(route));
  const strategySystemScopeParams = computed(() => getStrategySystemScopeParams(route));

  const fetchStrategyTableList = (params: {
    table_type: string;
    scene_id?: string | number | null;
    bk_biz_id?: string | number;
  }) => {
    const { scene_id: sceneId, ...rest } = params;
    const requestParams = {
      ...rest,
      ...(sceneId !== undefined && sceneId !== null && sceneId !== ''
        ? { scene_id: String(sceneId) }
        : {}),
    };
    return isPlatformMode
      ? StrategyManageService.fetchTable(requestParams)
      : StrategyManageService.fetchScenePermissionTable(requestParams);
  };

  const tableId = ref<Array<string>>([]);
  const previousTableId = ref<Array<string>>([]);
  const selectedRtLabels = ref<Record<string, string>>({});
  let isInit = false;
  let isInitFromParent = false;
  const isInitializing = ref(isEditMode || isCloneMode);
  // 编辑回显（尤其 MineBizRt 懒加载）可能较慢，用序号作废过期回写，避免覆盖用户新选择
  let tableIdEchoSeq = 0;
  // 回显写 tableId 期间忽略 change，避免把 system_ids 等已回填字段清空
  let isEchoingTableId = false;

  const formData = ref<IFormData>({
    configs: {
      data_source: {
        system_ids: [],
        source_type: '',
        rt_id: [],
        link_table: {
          uid: '',
          version: 0,
        },
      },
      config_type: '',
      select: [],
      where: {
        connector: 'and',
        conditions: [],
      },
      having: {
        connector: 'and',
        conditions: [],
      },
      schedule_config: {
        count_freq: '',
        schedule_period: 'hour',
      },
    },
  });
  const ruleAuditConfigType = ref<Array<{
    label: string,
    value: string
  }>>([]);
  const aggregateList = ref<Array<Record<string, any>>>([]);
  const tableFields = ref<Array<DatabaseTableFieldModel>>([]);
  const tableFieldsLoading = ref(false);
  const joinTypeList = ref<Array<Record<string, any>>>([]);
  const allConfigTypeTable = ref<Array<ConfigTypeTableItem>>([]);
  const typeTableLoading = ref(false);
  // 编辑模式下保存原始风险发现规则，用于未改动时原样提交
  const originalEditWhere = ref<Where | null>(null);
  const originalEditHaving = ref<Where | undefined>(undefined);
  const isWhereModified = ref(false);
  const isWhereSettingUp = ref(false);
  // keep-alive 停用后不再向外抛重置，避免第一步预期结果回写把第二步已填条件清空
  const isStepActive = ref(true);
  onActivated(() => {
    isStepActive.value = true;
  });
  onDeactivated(() => {
    isStepActive.value = false;
  });

  // 仅 MineBizRt：点击第二列业务项后再带 bk_biz_id 懒加载第三列
  // cascader 按单层 id 展开（getNodeById），跨类型重复的 bizId/rtId 会串选到「其他数据」
  // 因此二级、三级 value 都绑上 tableType，选择/提交时再还原真实 id
  const MINE_BIZ_RT_TYPE = 'MineBizRt';
  const BIZ_ID_SEP = '__';
  type BizChildNode = { label: string, value: string, leaf: boolean };
  const bizChildrenCache = ref<Record<string, BizChildNode[]>>({});
  const bizChildrenPending = new Map<string, Promise<BizChildNode[]>>();

  const encodeTypeBizId = (tableType: string, bizId: string | number) => (
    `${tableType}${BIZ_ID_SEP}${bizId}`
  );
  const decodeTypeBizId = (tableType: string, value: string | number) => {
    const raw = String(value);
    const prefix = `${tableType}${BIZ_ID_SEP}`;
    return raw.startsWith(prefix) ? raw.slice(prefix.length) : raw;
  };

  const replaceMineBizRtTree = (
    bizId: string | number,
    children: BizChildNode[],
  ) => {
    const encodedBizId = encodeTypeBizId(MINE_BIZ_RT_TYPE, bizId);
    allConfigTypeTable.value = allConfigTypeTable.value.map((typeItem) => {
      if (typeItem.value !== MINE_BIZ_RT_TYPE) {
        return typeItem;
      }
      return {
        ...typeItem,
        children: (typeItem.children || []).map(bizItem => (
          decodeTypeBizId(MINE_BIZ_RT_TYPE, bizItem.value) === String(bizId)
            ? {
              label: bizItem.label,
              value: encodedBizId,
              leaf: false,
              children: children.map(child => ({
                label: child.label,
                value: encodeTypeBizId(
                  MINE_BIZ_RT_TYPE,
                  decodeTypeBizId(MINE_BIZ_RT_TYPE, child.value),
                ),
                leaf: true,
              })),
            }
            : {
              label: bizItem.label,
              value: encodeTypeBizId(
                MINE_BIZ_RT_TYPE,
                decodeTypeBizId(MINE_BIZ_RT_TYPE, bizItem.value),
              ),
              leaf: false,
              children: undefined,
            }
        )),
      };
    });
  };

  const showStructure = ref(false);
  const currentViewRtId = ref<string | Array<string>>([]);
  const currentViewField = ref<string>('');

  const hasData = computed(() => Boolean(formData.value.configs.select.length
    || (formData.value.configs.where.conditions.length
      && formData.value.configs.where.conditions[0].conditions.length
      && formData.value.configs.where.conditions[0].conditions[0].condition.field
      && formData.value.configs.where.conditions[0].conditions[0].condition.field.raw_name)));

  const getSourceTypeStatus = computed(() => (type: 'batch_join_source' | 'stream_source') => {
    // 检查该类型是否在支持列表中，或者对于stream_source类型是否存在聚合字段有不为null的aggregate，或者是编辑模式
    if (isStrategyConfigLocked.value
      || !sourceType.value.support_source_types.includes(type)
      || (type === 'stream_source' && formData.value.configs.select.some(item => item.aggregate))) {
      return {
        disabled: true,
        // eslint-disable-next-line no-nested-ternary
        tips: isStrategyConfigLocked.value
          ? t('编辑状态下不能编辑调度方式')
          : !sourceType.value.support_source_types.includes(type)
            ? t('不可选择，如仍需使用此数据，请联系系统管理员')
            : t('当前"预期结果"中包含"聚合算法"，不支持使用当前调度方式'),
      };
    }

    return {
      disabled: false,
      tips: '',
    };
  });

  // 获取公共数据(字典)
  const {
    data: commonData,
  } = useRequest(StrategyManageService.fetchStrategyCommon, {
    defaultValue: new CommonDataModel(),
    manual: true,
    onSuccess() {
      ruleAuditConfigType.value = commonData.value.rule_audit_config_type;
      joinTypeList.value = commonData.value.link_table_join_type;
      aggregateList.value = [
        {
          label: t('不聚合'),
          value: null,
        },
        ...commonData.value.rule_audit_aggregate_type,
      ];
      // 获取到数据源类别后，获取所有tableid
      getAllConfigTypeTable();
    },
  });

  const schedulePeriodOptions = computed(() => {
    const list = (commonData.value.offset_unit || []).filter(item => (
      item.value === 'hour' || item.value === 'day'
    ));
    if (list.length) return list;
    return [
      { label: t('小时'), value: 'hour' },
      { label: t('天'), value: 'day' },
    ];
  });

  // 获取tableid
  const {
    run: fetchTable,
  } = useRequest(fetchStrategyTableList, {
    defaultValue: [],
  });

  const mapLazyLoadBizChildren = (data: Array<Record<string, any>>): ConfigTypeTableItem['children'] => data.map(bizItem => ({
    label: String(bizItem.label ?? ''),
    value: encodeTypeBizId(MINE_BIZ_RT_TYPE, bizItem.value),
    leaf: false,
  }));

  const mapTableChildren = (
    data: Array<Record<string, any>>,
    tableType: string,
  ): ConfigTypeTableItem['children'] => data
    // 无可用子项的系统视为禁用：与审计策略一致，不进入列表（不展示灰置项）
    .filter(tableItem => (
      tableType === 'EventLog'
      || (Array.isArray(tableItem.children) && tableItem.children.length > 0)
    ))
    .map(tableItem => ({
      label: String(tableItem.label ?? ''),
      // 第二/三列 value 加 tableType 前缀，避免 getNodeById 跨类型串选
      value: tableType === 'EventLog'
        ? String(tableItem.value)
        : encodeTypeBizId(tableType, tableItem.value),
      // 操作日志：点插件后再懒加载系统列表，与我的授权结果表一致
      leaf: tableType === 'EventLog'
        ? false
        : !(tableItem.children && tableItem.children.length),
      children: tableItem.children?.map((child: Record<string, any>) => ({
        label: String(child.label ?? ''),
        value: encodeTypeBizId(tableType, child.value),
        leaf: !(child.children && child.children.length),
      })),
    }));

  const getBizChildrenCacheKey = (tableType: string, bizId: string | number) => (
    `${tableType}_${bizId}`
  );

  const loadBizTableChildren = (
    tableType: string,
    bizId: string | number,
  ): Promise<BizChildNode[]> => {
    const cacheKey = getBizChildrenCacheKey(tableType, bizId);
    const cached = bizChildrenCache.value[cacheKey];
    if (cached) {
      return Promise.resolve(cached);
    }
    const pending = bizChildrenPending.get(cacheKey);
    if (pending) {
      return pending;
    }
    const request = projectLazyEnabled
      ? projectTables.loadMineTables(String(bizId), strategySceneParams.value.scene_id)
      : fetchStrategyTableList({
        table_type: tableType,
        bk_biz_id: bizId,
        ...strategySceneParams.value,
      });
    const promise = request.then((data) => {
      // 兼容：带 bk_biz_id 时可能直接返回子表，也可能仍返回业务树
      let tableList = data as Array<Record<string, any>>;
      if (tableList?.[0]?.children) {
        const bizNode = tableList.find(item => String(item.value) === String(bizId));
        tableList = bizNode?.children || [];
      }
      const children = tableList.map(item => ({
        label: item.label,
        value: encodeTypeBizId(tableType, item.value),
        leaf: true,
      }));
      bizChildrenCache.value[cacheKey] = children;
      bizChildrenPending.delete(cacheKey);
      return children;
    })
      .catch((err) => {
        bizChildrenPending.delete(cacheKey);
        throw err;
      });
    bizChildrenPending.set(cacheKey, promise);
    return promise;
  };

  const patchBizChildren = (
    tableType: string,
    bizId: string | number,
    children: Array<{ label: string, value: string, leaf: boolean }>,
  ) => {
    const typeItem = allConfigTypeTable.value.find(item => item.value === tableType);
    const encodedBizId = encodeTypeBizId(tableType, bizId);
    const bizItem = typeItem?.children?.find(item => (
      item.namespace === String(bizId)
      || String(item.value) === encodedBizId
      || decodeTypeBizId(tableType, item.value) === String(bizId)
    ));
    if (!bizItem) return;
    if (!isProjectTableType(tableType)) bizItem.value = encodedBizId;
    bizItem.children = children;
    bizItem.leaf = false;
    bizItem.disabled = false;
  };

  const syncBizChildrenCacheToList = () => {
    Object.entries(bizChildrenCache.value).forEach(([cacheKey, children]) => {
      // cacheKey: MineBizRt_47
      const [tableType, ...bizIdParts] = cacheKey.split('_');
      const bizId = bizIdParts.join('_');
      if (!tableType || !bizId) return;
      patchBizChildren(tableType, bizId, children);
    });
  };

  /** 只在进入分类后获取目录；定位生成的临时项目节点不代表项目完整数据。 */
  const handlePickerLoadDirectory = async (tableType: string) => {
    const item = allConfigTypeTable.value.find(item => item.value === tableType);
    if (!item?.lazyDirectory || item.directoryLoaded) return;
    const data = isProjectTableType(tableType)
      ? await projectTables.loadDirectory(tableType, strategySceneParams.value.scene_id)
      : await projectTables.loadMineDirectory(strategySceneParams.value.scene_id);
    const children = isProjectTableType(tableType)
      ? data.map(node => ({
        ...node, value: encodeProjectNamespace(tableType, node.namespace || node.value), leaf: false,
      }))
      : mapLazyLoadBizChildren(data);
    const echoNodes = item.children;
    children.forEach((node) => {
      const previous = echoNodes.find(previous => previous.value === node.value);
      if (previous?.children) Object.assign(node, { children: previous.children, loaded: previous.loaded });
    });
    item.children = children;
    item.directoryLoaded = true;
  };

  const handlePickerLoadChildren = async (tableType: string, bizId: string) => {
    if (isProjectTableType(tableType)) {
      const data = await projectTables.loadProject(tableType, bizId, strategySceneParams.value.scene_id);
      const children = data.map(node => ({ ...node, value: encodeTypeBizId(tableType, node.table_id || node.value), leaf: true }));
      patchBizChildren(tableType, bizId, children);
      const project = allConfigTypeTable.value.find(item => item.value === tableType)?.children
        .find(item => item.namespace === bizId);
      if (project) project.loaded = true;
      return children;
    }
    if (tableType === 'EventLog') {
      return loadEventLogSystems();
    }
    const children = await loadBizTableChildren(tableType, bizId);
    patchBizChildren(tableType, bizId, children);
    return children;
  };

  // 操作日志：点插件后懒加载系统列表（与 event-log 原逻辑一致）
  const eventLogSystemCache = ref<BizChildNode[] | null>(null);
  let eventLogSystemPending: Promise<BizChildNode[]> | null = null;

  const loadEventLogSystems = async (): Promise<BizChildNode[]> => {
    if (eventLogSystemCache.value?.length) {
      return eventLogSystemCache.value;
    }
    if (eventLogSystemPending) {
      return eventLogSystemPending;
    }
    eventLogSystemPending = (async () => {
      const systems = await MetaManageService.fetchSystemWithAction({
        action_ids: 'view_system',
        ...strategySystemScopeParams.value,
      });
      const systemIds = (systems || []).map((item: { id: string }) => item.id).join(',');
      if (!systemIds) {
        eventLogSystemCache.value = [];
        return [];
      }
      const statusMap = await CollectorManageService.fetchBatchSystemCollectorStatusList({
        system_ids: systemIds,
      });
      const children = (systems || [])
        .map((item: { id: string; name: string }) => ({
          id: item.id,
          name: item.name,
          status: statusMap?.[item.id]?.status,
        }))
        .filter((item: { status?: string }) => item.status !== 'unset')
        .map((item: { id: string; name: string }) => ({
          label: item.name,
          value: item.id,
          leaf: true,
        }));
      eventLogSystemCache.value = children;
      return children;
    })()
      .finally(() => {
        eventLogSystemPending = null;
      });
    return eventLogSystemPending;
  };

  // 获取联表tableid
  const {
    run: fetchLinkTableAll,
  } = useRequest(LinkDataManageService.fetchLinkTableAll, {
    defaultValue: [],
  });

  // 获取全部tableid
  const getAllConfigTypeTable = () => {
    typeTableLoading.value = true;
    const requests = ruleAuditConfigType.value.map((item) => {
      if (projectLazyEnabled && (isProjectTableType(item.value) || item.value === MINE_BIZ_RT_TYPE)) {
        return async () => [{ ...item, children: [], lazyDirectory: true, directoryLoaded: false }];
      }
      if (item.value === 'LinkTable') {
        return async () => {
          const LinkTableData = await fetchLinkTableAll(strategySceneParams.value);
          return [{
            ...item,
            children: LinkTableData.map(tableItem => ({
              label: tableItem.name,
              value: tableItem.uid,
              version: tableItem.version,
              leaf: true,
            })),
          }];
        };
      }
      return async () => {
        const data = await fetchTable({
          table_type: item.value,
          ...strategySceneParams.value,
        });
        return [{
          ...item,
          children: item.value === MINE_BIZ_RT_TYPE
            ? mapLazyLoadBizChildren(data)
            : mapTableChildren(data, item.value),
        }];
      };
    });
    // 获取全部table
    Promise.all(requests.map(fn => fn()))
      .then((results) => {
        const flattenedResults = results.reduce((acc, curr) => acc.concat(curr), [] as Array<ConfigTypeTableItem>);
        allConfigTypeTable.value = flattenedResults;
        syncBizChildrenCacheToList();
      }).finally(() => {
        typeTableLoading.value = false;
      });
  };

  const hasAggregateInSelect = (select = formData.value.configs.select) => (
    (select || []).some(item => item.aggregate)
  );

  const createDefaultScheduleConfig = () => ({
    count_freq: '',
    schedule_period: 'hour',
  });

  const lastScheduleConfig = ref(createDefaultScheduleConfig());

  const snapshotScheduleConfig = (config?: { count_freq?: string | number; schedule_period?: string } | null) => {
    if (!config?.count_freq) {
      return;
    }
    lastScheduleConfig.value = {
      count_freq: String(config.count_freq),
      schedule_period: config.schedule_period || 'hour',
    };
  };

  const ensureScheduleConfig = () => {
    const current = formData.value.configs.schedule_config;
    if (current?.count_freq) {
      snapshotScheduleConfig(current);
      return;
    }
    formData.value.configs.schedule_config = lastScheduleConfig.value.count_freq
      ? { ...lastScheduleConfig.value }
      : (current || createDefaultScheduleConfig());
  };

  // 预期结果变更只禁用「实时调度」，已选的「固定周期调度」和调度周期必须保留
  const preserveSourceTypeAfterSelectChange = (prevSourceType?: string) => {
    const supported = sourceType.value.support_source_types || [];
    const current = formData.value.configs.data_source.source_type || prevSourceType || '';
    if (current === 'stream_source' && hasAggregateInSelect() && supported.includes('batch_join_source')) {
      formData.value.configs.data_source.source_type = 'batch_join_source';
      ensureScheduleConfig();
      return;
    }
    if (current && (supported.includes(current) || !supported.length)) {
      formData.value.configs.data_source.source_type = current as 'batch_join_source' | 'stream_source';
      if (current === 'batch_join_source') {
        ensureScheduleConfig();
      }
    }
  };

  // 选择tableid后，获取该table的可用调度方式
  const {
    run: fetchSourceType,
    data: sourceType,
  } = useRequest(StrategyManageService.fetchSourceType, {
    defaultValue: {
      support_source_types: ['batch_join_source', 'stream_source'],
    },
    onSuccess: () => {
      preserveSourceTypeAfterSelectChange();
    },
  });

  const setTableFields = (
    data: Array<{
      field_type: string
      label: string
      value: string
      spec_field_type: string
      property?: Record<string, any>
    }>,
    displayOrRtId: string,
  ) => data.map(item => ({
    table: displayOrRtId, // 别名，单表时为rt_id
    raw_name: item.value,
    display_name: item.label,
    field_type: item.field_type,
    aggregate: null,
    spec_field_type: item.spec_field_type,
    remark: '',
    property: item.property || {},
  }));

  const enrichWhereFieldDisplayNames = (where?: Where | null) => {
    if (!where?.conditions?.length) {
      return;
    }
    const select = formData.value.configs.select || [];
    where.conditions.forEach((group) => {
      group.conditions.forEach((item) => {
        const field = item.condition?.field;
        if (!field || typeof field === 'string' || !(field.raw_name || field.display_name)) {
          return;
        }
        const matchedSelect = select.find((selectItem: {
          raw_name?: string;
          aggregate?: unknown;
          display_name?: string;
        }) => (
          selectItem.raw_name === field.raw_name
          && (selectItem.aggregate || null) === (field.aggregate || null)
        ));
        if (matchedSelect?.display_name) {
          field.display_name = matchedSelect.display_name;
          return;
        }
        if (!tableFields.value.length) {
          field.display_name = formatFieldDisplayLabel(field.display_name, field.raw_name);
          return;
        }
        const [enriched] = enrichFieldDisplayNames([field], tableFields.value);
        field.display_name = formatFieldDisplayLabel(enriched.display_name, field.raw_name);
      });
    });
  };

  const syncExpectedResultDisplayNames = () => {
    if (!formData.value.configs.select?.length || !tableFields.value.length) {
      return;
    }
    const enriched = enrichFieldDisplayNames(formData.value.configs.select, tableFields.value);
    formData.value.configs.select = enriched;
    expectedResultsRef.value?.setSelect?.(enriched);
  };

  // 选择tableid后，获取表字段
  const resolveRtId = (rtId: string | string[] | undefined) => {
    if (Array.isArray(rtId)) {
      return rtId.length ? String(_.last(rtId)) : '';
    }
    return rtId ? String(rtId) : '';
  };

  const fetDatabaseTableFields = (rtId: string) => {
    if (!rtId) {
      return;
    }
    tableFieldsLoading.value = true;
    StrategyManageService.fetchTableRtFields({
      table_id: rtId,
    }).then((data) => {
      tableFields.value = setTableFields(data, rtId);
      formData.value.configs.table_fields = _.cloneDeep(tableFields.value);
      syncExpectedResultDisplayNames();
    })
      .finally(() => {
        tableFieldsLoading.value = false;
      });
  };

  // 选择tableid后，获取联表表字段
  const fetchLinkTableFields = async (
    rtIdArr: string[][],
    rtIdArrDisplay: string[][],
  ) => {
    // rt_id
    const idArr = Array.from(new Set(rtIdArr.reduce((acc, curr) => acc.concat(curr), [])));
    // 别名
    const displayArr = Array.from(new Set(rtIdArrDisplay.reduce((acc, curr) => acc.concat(curr), [])));
    if (!idArr.length) {
      return;
    }
    tableFieldsLoading.value = true;
    StrategyManageService.fetchBatchTableRtFields({
      table_ids: idArr.join(','),
    }).then((data) => {
      tableFields.value = [];
      data.forEach((item: Record<string, any>, index) => {
        tableFields.value.push(...setTableFields(item.fields, displayArr[index]));
      });
      formData.value.configs.table_fields = _.cloneDeep(tableFields.value);
      syncExpectedResultDisplayNames();
    })
      .finally(() => {
        tableFieldsLoading.value = false;
      });
  };

  // 获取关联表详情
  const {
    data: linkDataDetail,
    run: fetchLinkDataSheetDetail,
  } = useRequest(LinkDataManageService.fetchLinkDataDetail, {
    defaultValue: new LinkDataDetailModel(),
    onSuccess: () => {
      // 设置联表version
      formData.value.configs.data_source.link_table.version = linkDataDetail.value.version;
      const rtIdArr = linkDataDetail.value.config.links.map(item => [
        item.left_table.rt_id,
        item.right_table.rt_id,
      ]) as string[][];
      // 表别名
      const rtIdArrDisplay = linkDataDetail.value.config.links.map(item => [
        item.left_table.display_name,
        item.right_table.display_name,
      ]) as string[][];
      if (rtIdArr.length) {
        // 联表获取表字段
        fetchLinkTableFields(rtIdArr, rtIdArrDisplay);
        // 获取表可用调度方式
        fetchSourceType({
          config_type: formData.value.configs.config_type,
          link_table: {
            uid: linkDataDetail.value.uid,
            version: linkDataDetail.value.version,
          },
        });
      }
    },
  });

  // 刷新联表详情
  const handleRefreshLinkData = () => {
    fetchLinkDataSheetDetail({
      uid: linkDataDetail.value.uid,
    });
    // 重置数据
    formData.value.configs.select = [];
    formData.value.configs.where = {
      connector: 'and',
      conditions: [],
    };
    rulesComponentRef.value.resetFormData();
    expectedResultsRef.value.resetFormData();
  };

  const rtPreviewParams = ref<RtPreviewParams>();

  const handleShowStructureView = (rtId: string | Array<string>, presentViewField: string) => {
    if (presentViewField) {
      currentViewField.value = presentViewField;
    }
    const { config_type: configType, data_source: dataSource } = formData.value.configs;
    const linked = configType === 'LinkTable';
    const linkSource = linked
      ? linkDataDetail.value.config.links
        .flatMap(link => [link.left_table, link.right_table])
        .find(table => table.display_name === rtId)
      : undefined;
    const tableId = resolveRtId(linked ? linkSource?.rt_id : rtId);
    const tableType = linked ? linkSource?.table_type : configType;
    const linkVersion = dataSource.link_table.version;
    const linkUid = dataSource.link_table.uid;
    const sceneId = strategySceneParams.value.scene_id;
    currentViewRtId.value = tableId;
    rtPreviewParams.value = tableId && tableType && (!linked || (linkUid && linkVersion)) ? {
      table_id: tableId,
      table_type: tableType,
      preview_context: 'strategy',
      binding_type: isPlatformMode ? 'platform_binding' : 'scene_binding',
      scene_id: !isEditMode ? sceneId ?? undefined : undefined,
      strategy_id: isEditMode ? String(route.params.id) : undefined,
      link_table_uid: linked ? linkUid : undefined,
      link_table_version: linked ? linkVersion : undefined,
      system_ids: (linked ? linkSource?.system_ids : dataSource.system_ids)?.join(',') || undefined,
    } : undefined;
    showStructure.value = Boolean(tableId);
  };

  const getFirstAndLast = (arr: Array<string>) => {
    if (!arr || arr.length === 0) {
      return { config_type: undefined,  rt_id_or_uid: undefined };
    }
    return {
      config_type: arr[0],
      rt_id_or_uid: arr[arr.length - 1],
    };
  };
  const removeTreeData = () => {
    sessionStorage.removeItem('storage-tree-data');
    sessionStorage.removeItem('rule-tree-data');
  };
  const createInfoBoxConfig = (overrides: {
    onConfirm: () => void
    onClose: () => void
  }): any => ({
    type: 'warning',
    title: t('切换数据源请注意'),
    subTitle: () => h(
      'div',
      {
        style: {
          color: '#4D4F56',
          backgroundColor: '#f5f6fa',
          padding: '12px 16px',
          borderRadius: '2px',
          fontSize: '14px',
          textAlign: 'left',
        },
      },
      t('切换后，已配置的数据将被清空。是否继续？'),
    ),
    confirmText: t('继续切换'),
    cancelText: t('取消'),
    headerAlign: 'center',
    contentAlign: 'center',
    footerAlign: 'center',
    ...overrides,
    onConfirm: () => {
      removeTreeData(); // 无论外部是否传入 onConfirm，都先执行 removeTreeData
      overrides.onConfirm?.(); // 如果外部传入了 onConfirm，再执行它
    },
    onClose: () => {
      removeTreeData(); // 无论外部是否传入 onClose，都先执行 removeTreeData
      overrides.onClose?.(); // 如果外部传入了 onClose，再执行它
    },
  });

  // 重置数据源和表单
  const resetDataSource = () => {
    formData.value.configs.data_source = {
      ...formData.value.configs.data_source,
      ...{
        rt_id: '',
        link_table: { uid: '', version: 0 },
        system_ids: [],
      },
    };
    formData.value.configs.select = [];
    formData.value.configs.where = {
      connector: 'and',
      conditions: [],
    };
    formData.value.configs.having = {
      connector: 'and',
      conditions: [],
    };
    formData.value.configs.table_fields = [];
    tableFields.value = [];
    removeTreeData();
    [rulesComponentRef, expectedResultsRef].forEach(ref => ref.value?.resetFormData?.());
    if (!isEditMode && isStepActive.value) {
      emits('resetHitConditions');
    }
  };

  // 选择tableid和数据源类型
  const handleChangeTable = (
    value: Array<string>,
    options?: { systemIds?: string[] },
  ) => {
    // 回显写值触发的 change 不处理，否则会把已回填的 system_ids 等清掉
    if (isEchoingTableId) {
      return;
    }
    // 用户主动选择时作废进行中的编辑回显，防止异步回写覆盖
    tableIdEchoSeq += 1;
    const systemIdsBackup = [...(formData.value.configs.data_source.system_ids || [])];

    const handleTableChangeCore = (nextValue: Array<string>) => {
      const typeAndId = getFirstAndLast(nextValue);
      const { config_type: configType, rt_id_or_uid: encodedRtIdOrUid  } = typeAndId;
      // 级联内部 value 带类型前缀，落库/拉字段需还原真实 id
      const rtIdOrUid = configType && encodedRtIdOrUid
        ? decodeTypeBizId(configType, encodedRtIdOrUid)
        : encodedRtIdOrUid;

      // 更新数据源类型
      formData.value.configs.config_type = configType || '';

      // 无有效类型时重置数据
      if (!configType) {
        resetDataSource();
        tableFields.value = [];
        // 更新前次记录
        previousTableId.value = nextValue;
        return;
      }

      // 操作日志无 systemIds 时禁止变更（由 eventLogCommit 提交），避免只写 rt_id 或误 reset
      if (configType === 'EventLog' && !options?.systemIds?.length) {
        return;
      }

      // 有填写预期结果、风险发现规则，或从已有数据源切换，重置下游字段与命中条件
      if (hasData.value || previousTableId.value.length) {
        resetDataSource();
      }

      // 统一处理数据源设置
      if (configType === 'EventLog') {
        // 路径：[EventLog, pluginId]；系统多选随 options.systemIds 提交
        const pluginId = nextValue[1] || '';
        formData.value.configs.data_source.rt_id = pluginId;
        if (!formData.value.configs.data_source.link_table) {
          formData.value.configs.data_source.link_table = { uid: '', version: 0 };
        } else {
          formData.value.configs.data_source.link_table.uid = '';
          formData.value.configs.data_source.link_table.version = 0;
        }
        formData.value.configs.data_source.system_ids = [...(options?.systemIds || [])];
        if (pluginId) {
          fetDatabaseTableFields(pluginId);
          fetchSourceType({ config_type: configType, rt_id: pluginId });
        }
      } else if (configType === 'LinkTable') {
        formData.value.configs.data_source.link_table.uid = rtIdOrUid || '';
        formData.value.configs.data_source.rt_id = '';
        formData.value.configs.data_source.system_ids = [];
        rtIdOrUid && fetchLinkDataSheetDetail({ uid: rtIdOrUid });
      } else {
        formData.value.configs.data_source.rt_id = rtIdOrUid || '';
        formData.value.configs.data_source.link_table.uid = '';
        formData.value.configs.data_source.link_table.version = 0;
        formData.value.configs.data_source.system_ids = [];
        if (rtIdOrUid) {
          fetDatabaseTableFields(rtIdOrUid);
          fetchSourceType({ config_type: configType, rt_id: rtIdOrUid });
        }
      }

      // 更新前次记录
      previousTableId.value = nextValue;
    };

    const samePath = previousTableId.value.join(',') === value.join(',');
    if (samePath) {
      // 操作日志仅变更系统多选
      if (value[0] === 'EventLog' && options?.systemIds) {
        formData.value.configs.data_source.system_ids = [...options.systemIds];
      }
      return;
    }

    const applyChange = () => {
      tableId.value = [...value];
      handleTableChangeCore(value);
    };

    // 首次选择数据源直接处理；已有数据源时弹窗确认
    if (!previousTableId.value.length) {
      applyChange();
      return;
    }
    // 已有配置时弹窗确认；确认后 onClose 也会触发，需跳过回退
    let switchConfirmed = false;
    InfoBox(createInfoBoxConfig({
      onConfirm: () => {
        switchConfirmed = true;
        applyChange();
      },
      onClose: () => {
        if (switchConfirmed) return;
        tableId.value = [...previousTableId.value];
        formData.value.configs.data_source.system_ids = systemIdsBackup;
      },
    }));
  };

  // 操作日志系统多选即时回写（防止只靠关面板提交时被空值冲掉）
  const handleSystemIdsUpdate = (systemIds: string[]) => {
    if (!formData.value.configs.data_source) {
      formData.value.configs.data_source = {
        system_ids: [],
        source_type: '',
        rt_id: '',
        link_table: { uid: '', version: 0 },
      };
    }
    formData.value.configs.data_source.system_ids = [...(systemIds || [])];
  };

  // 操作日志：关闭面板时提交插件 + 系统多选
  const handleEventLogCommit = (payload: { path: string[]; systemIds: string[] }) => {
    const { path, systemIds } = payload;
    if (path[0] !== 'EventLog' || !path[1] || !systemIds?.length) {
      return;
    }
    // 用户确认选择：作废进行中的回显锁，强制写入（否则选中的 system_ids 会被静默丢掉）
    tableIdEchoSeq += 1;
    isEchoingTableId = false;

    const pathChanged = previousTableId.value.join(',') !== path.join(',');
    if (pathChanged && previousTableId.value.length) {
      resetDataSource();
    }

    if (!formData.value.configs.data_source) {
      formData.value.configs.data_source = {
        system_ids: [],
        source_type: '',
        rt_id: '',
        link_table: { uid: '', version: 0 },
      };
    }
    // 先写 system_ids，避免后续字段赋值触发的中间态把展示冲成「仅插件」
    formData.value.configs.data_source.system_ids = [...systemIds];
    formData.value.configs.config_type = 'EventLog';
    const [, pluginId] = path;
    formData.value.configs.data_source.rt_id = pluginId;
    formData.value.configs.data_source.link_table = {
      uid: '',
      version: 0,
    };
    previousTableId.value = [...path];
    tableId.value = [...path];
    fetDatabaseTableFields(pluginId);
    fetchSourceType({ config_type: 'EventLog', rt_id: pluginId });
  };

  const lastSourceType = ref('');

  // 更新预期数据
  const handleUpdateExpectedResult = (expectedResult: Array<DatabaseTableFieldModel>) => {
    const prevSelect = JSON.stringify(formData.value.configs.select || []);
    const prevSourceType = formData.value.configs.data_source.source_type;
    formData.value.configs.select = expectedResult;
    sessionStorage.removeItem('rule-tree-data');
    preserveSourceTypeAfterSelectChange(prevSourceType);
    // 实时调度 radio 被禁用时，bk-radio-group 可能把 v-model 打空，下一拍恢复
    nextTick(() => {
      preserveSourceTypeAfterSelectChange(prevSourceType);
      const kept = formData.value.configs.data_source.source_type;
      if (kept) {
        lastSourceType.value = kept;
      }
    });
    if (props.stepMode !== 'basic' || !isStepActive.value
      || prevSelect === JSON.stringify(expectedResult || [])) {
      return;
    }
    emits('resetHitConditions');
  };

  // 更新风险规则
  const handleUpdateWhere = (where: Where) => {
    formData.value.configs.where = where;
    if (!isWhereSettingUp.value) {
      isWhereModified.value = true;
      // UI 维护 where+having 合并树；旧 having 不能再参与提交合并，否则删掉的聚合条件会被加回去
      formData.value.configs.having = {
        connector: 'and',
        conditions: [],
      };
    }
  };

  const handleSourceTypeChange = (value: string) => {
    // 预期结果变更导致 radio disabled 时可能误触发空值，不能清空已选调度方式
    if (!value || value === lastSourceType.value) {
      return;
    }
    lastSourceType.value = value;
    if (value === 'batch_join_source') {
      ensureScheduleConfig();
      return;
    }
    formData.value.configs.schedule_config = createDefaultScheduleConfig();
  };

  const extractBizIdFromRtId = (rtId: string) => {
    if (!rtId) return '';
    const first = rtId.split('_')[0];
    return /^\d+$/.test(first) ? first : '';
  };

  const isMatchedRtNode = (
    tableType: string,
    node: { label?: string; value: string },
    rtId: string,
  ) => {
    if (!rtId) return false;
    const realValue = decodeTypeBizId(tableType, node.value);
    if (
      realValue === rtId
      || String(node.value) === rtId
      || String(node.label || '') === rtId
    ) {
      return true;
    }
    const bizId = extractBizIdFromRtId(realValue) || extractBizIdFromRtId(rtId);
    return Boolean(bizId && (
      realValue === `${bizId}_${rtId}`
      || rtId === `${bizId}_${realValue}`
    ));
  };

  const applyEchoPath = (path: string[]) => {
    if (!path.length) return;
    previousTableId.value = [...path];
    tableId.value = [...path];
  };

  const findEchoPathInTableItem = (
    tableItem: ConfigTypeTableItem,
    rtId: string,
  ): string[] | null => {
    const tableType = tableItem.value;
    for (const item of tableItem.children || []) {
      const matchedChild = (item.children || []).find(child => (
        isMatchedRtNode(tableType, child, rtId)
      ));
      if (matchedChild) {
        return [tableType, item.value, matchedChild.value];
      }
      if (item.leaf !== false && isMatchedRtNode(tableType, item, rtId)) {
        return [tableType, item.value];
      }
    }
    return null;
  };

  const findLeftNodeByBizId = (bizId: string) => {
    for (const typeItem of allConfigTypeTable.value) {
      const left = (typeItem.children || []).find(item => (
        decodeTypeBizId(typeItem.value, item.value) === bizId
      ));
      if (left) {
        return { typeItem, left };
      }
    }
    return null;
  };

  const findEchoPathInAnyType = (
    rtId: string,
    preferred?: ConfigTypeTableItem,
  ) => {
    const others = allConfigTypeTable.value.filter(item => (
      item.value !== preferred?.value
      && item.value !== 'EventLog'
      && item.value !== 'LinkTable'
    ));
    const ordered = [preferred, ...others].filter(Boolean) as ConfigTypeTableItem[];
    for (const item of ordered) {
      const path = findEchoPathInTableItem(item, rtId);
      if (path) return path;
    }
    return null;
  };

  const buildFallbackEchoPath = (
    tableItem: ConfigTypeTableItem,
    rtId: string,
  ) => {
    const bizId = extractBizIdFromRtId(rtId);
    if (!bizId) {
      return [tableItem.value, encodeTypeBizId(tableItem.value, rtId)];
    }
    const found = findLeftNodeByBizId(bizId);
    const typeItem = found?.typeItem || tableItem;
    const left = found?.left;
    const matchedChild = (left?.children || []).find(child => (
      isMatchedRtNode(typeItem.value, child, rtId)
    ));
    return [
      typeItem.value,
      left?.value || encodeTypeBizId(typeItem.value, bizId),
      matchedChild?.value || encodeTypeBizId(typeItem.value, rtId),
    ];
  };

  const changeTableId = async () => {
    tableIdEchoSeq += 1;
    const echoSeq = tableIdEchoSeq;
    const isEchoValid = () => echoSeq === tableIdEchoSeq;
    isEchoingTableId = true;

    try {
      const configType = formData.value.configs.config_type;
      const tableItem = allConfigTypeTable.value.find(item => item.value === configType)
        || allConfigTypeTable.value.find((item) => {
          const rtId = resolveRtId(formData.value.configs.data_source?.rt_id);
          return Boolean(rtId && findEchoPathInTableItem(item, rtId));
        });
      if (!tableItem) return;
      if (projectLazyEnabled && !['EventLog', 'LinkTable'].includes(tableItem.value)) {
        const rtId = resolveRtId(formData.value.configs.data_source.rt_id);
        if (!rtId) return;
        // 立即保留原 RT；仅精确元数据用于导航，不预加载个人表或项目全部 RT。
        applyEchoPath([tableItem.value, encodeTypeBizId(tableItem.value, rtId)]);
        isEchoingTableId = false;
        try {
          const meta = await StrategyManageService.fetchTableRtMeta({ table_id: rtId }, { silent: true, catchError: true });
          if (!isEchoValid()) return;
          selectedRtLabels.value[rtId] = meta.result_table_name_alias || meta.result_table_name || rtId;
          if (!isProjectTableType(tableItem.value) || !meta.bkbase_namespace) return;
          const namespace = meta.bkbase_namespace;
          const projectValue = encodeProjectNamespace(tableItem.value, namespace);
          let project = tableItem.children.find(node => node.value === projectValue);
          if (!project) {
            project = { label: namespace, value: projectValue, namespace, node_type: 'project', leaf: false };
            tableItem.children.push(project);
          }
          if (!project.loaded) project.children = [{ label: selectedRtLabels.value[rtId],
            value: encodeTypeBizId(tableItem.value, rtId), leaf: true }];
          applyEchoPath([tableItem.value, projectValue, encodeTypeBizId(tableItem.value, rtId)]);
        } catch {
          // 元数据失败保留原始 ID 与全部配置。
        }
        return;
      }
      // 操作日志：插件路径回显，系统多选走 system_ids
      if (tableItem.value === 'EventLog') {
        if (!isEchoValid()) return;
        const pluginId = resolveRtId(formData.value.configs.data_source.rt_id);
        await loadEventLogSystems();
        if (!isEchoValid()) return;
        // 先记 previous，再写 tableId，避免误判为「路径变更」清空 system_ids
        applyEchoPath([tableItem.value, pluginId]);
      } else if (tableItem.value === 'LinkTable') {
        if (!isEchoValid()) return;
        applyEchoPath([
          tableItem.value,
          formData.value.configs.data_source.link_table.uid,
        ]);
      } else if (tableItem.value === MINE_BIZ_RT_TYPE) {
        const rtId = resolveRtId(formData.value.configs.data_source.rt_id);
        const bizId = extractBizIdFromRtId(rtId);
        if (!bizId) {
          applyEchoPath(buildFallbackEchoPath(tableItem, rtId));
          return;
        }
        // 编辑回显：先请求 bk_biz_id 对应子表，拼进完整三级树后再设值
        const children = await loadBizTableChildren(tableItem.value, bizId);
        if (!isEchoValid()) return;
        const matchedChild = children.find(item => isMatchedRtNode(MINE_BIZ_RT_TYPE, item, rtId));
        const selectedRtId = matchedChild?.value
          || encodeTypeBizId(MINE_BIZ_RT_TYPE, rtId);
        // 用接口返回的子表替换进树，确保展开时是「我的授权结果表」完整三级路径
        replaceMineBizRtTree(bizId, children);
        const echoPath = [
          tableItem.value,
          encodeTypeBizId(MINE_BIZ_RT_TYPE, bizId),
          selectedRtId,
        ];
        previousTableId.value = [...echoPath];
        // 先清空再设值，避免旧路径干扰
        tableId.value = [];
        await nextTick();
        if (!isEchoValid()) return;
        tableId.value = echoPath;
        await nextTick();
      } else {
        // 资产 / 其他数据：优先用树里真实路径（业务名/系统名），避免回退成纯数字业务 ID
        const rtId = resolveRtId(formData.value.configs.data_source.rt_id);
        if (!rtId || !isEchoValid()) return;
        const echoPath = findEchoPathInAnyType(rtId, tableItem)
          || buildFallbackEchoPath(tableItem, rtId);
        applyEchoPath(echoPath);
      }
      await nextTick();
    } finally {
      // 无论回显是否被用户操作作废，都必须释放锁，否则后续选系统会全部被忽略
      isEchoingTableId = false;
    }
  };

  // 编辑
  const pendingWhereEditData = ref<any>(null);

  const applyRulesWhere = (editData: any) => {
    if (!editData?.configs || !rulesComponentRef.value) {
      return false;
    }
    const rawWhere = editData.configs.where;
    const rawHaving = editData.configs.having;
    const having = rawHaving
      ? normalizeWhereForDisplay(_.cloneDeep(rawHaving)) as Where
      : undefined;
    const where = rawWhere
      ? excludeHavingFromWhere(
        normalizeWhereForDisplay(_.cloneDeep(rawWhere)) as Where,
        having,
      ) as Where
      : undefined;
    const hasWhere = hasFilledWhereConditions(where);
    const hasHaving = hasFilledWhereConditions(having);
    if (!hasWhere && !hasHaving) {
      // 空「请选择」占位不能 setWhere，否则会把用户已填条件冲掉
      if (rulesComponentRef.value) {
        pendingWhereEditData.value = null;
      }
      return Boolean(rulesComponentRef.value);
    }
    if (isEditMode) {
      originalEditWhere.value = _.cloneDeep(rawWhere);
      originalEditHaving.value = rawHaving ? _.cloneDeep(rawHaving) : undefined;
      isWhereModified.value = false;
    }
    isWhereSettingUp.value = true;
    if (where) {
      formData.value.configs.where = where;
    }
    if (having) {
      formData.value.configs.having = having;
    }
    rulesComponentRef.value.setWhere(where, having);
    nextTick(() => {
      isWhereSettingUp.value = false;
    });
    pendingWhereEditData.value = null;
    return true;
  };

  const scheduleApplyRulesWhere = async (editData: any) => {
    pendingWhereEditData.value = editData;
    if (applyRulesWhere(editData)) {
      return;
    }
    await nextTick();
    if (applyRulesWhere(editData)) {
      return;
    }
    await nextTick();
    applyRulesWhere(editData);
  };

  const setFormData = async (editData: any) => {
    formData.value.configs.config_type = editData.configs.config_type || '';
    formData.value.configs.schedule_config = editData.configs.schedule_config
      || createDefaultScheduleConfig();
    snapshotScheduleConfig(formData.value.configs.schedule_config);
    formData.value.configs.select = editData.configs.select;
    if (expectedResultsRef.value?.setSelect) {
      expectedResultsRef.value.setSelect(editData.configs.select);
    }
    if (isEditMode) {
      originalEditWhere.value = _.cloneDeep(editData.configs.where);
      originalEditHaving.value = editData.configs.having
        ? _.cloneDeep(editData.configs.having)
        : undefined;
      isWhereModified.value = false;
    }
    // 命中条件子组件可能尚未挂载，需延迟重试 setWhere，否则编辑回显会一直为空
    await scheduleApplyRulesWhere(editData);
    if (editData.configs.data_source) {
      // 深拷贝，避免后续切换数据源时改到 editData / 详情原始对象
      const dataSource = _.cloneDeep(editData.configs.data_source);
      formData.value.configs.data_source = {
        source_type: '',
        rt_id: '',
        link_table: { uid: '', version: 0 },
        ...dataSource,
        system_ids: [...(dataSource.system_ids || [])],
      };
      lastSourceType.value = dataSource.source_type || '';
    }
    // 转换tableid,反显
    // 回显期间提前进入 loading，避免命中条件下拉先闪空态
    const willLoadFields = formData.value.configs.config_type === 'LinkTable'
      || !!resolveRtId(formData.value.configs.data_source?.rt_id);
    if (willLoadFields) {
      tableFieldsLoading.value = true;
    }
    await changeTableId();
    if (formData.value.configs.config_type === 'LinkTable') {
      const linkTable = formData.value.configs.data_source.link_table;
      if (linkTable?.uid) {
        fetchLinkDataSheetDetail({
          uid: linkTable.uid,
          version: linkTable.version,
        });
      } else {
        tableFieldsLoading.value = false;
      }
    } else {
      const rtId = resolveRtId(formData.value.configs.data_source.rt_id);
      if (rtId) {
        fetDatabaseTableFields(rtId);
        fetchSourceType({
          config_type: formData.value.configs.config_type,
          rt_id: rtId,
        });
      } else {
        tableFieldsLoading.value = false;
      }
    }
  };

  watch(() => JSON.stringify(strategySceneParams.value), () => {
    if (!projectLazyEnabled) return;
    projectTables.cancel();
    bizChildrenCache.value = {};
    bizChildrenPending.clear();
    allConfigTypeTable.value.forEach((item) => {
      if (item.lazyDirectory) {
        item.children = [];
        item.directoryLoaded = false;
      }
    });
  });

  // 监听formData变化，更新数据
  watch(
    () => formData.value,
    (data) => {
      emits('updateFormData', data);
    },
    {
      deep: true,
    },
  );

  watch(
    () => formData.value.configs.schedule_config,
    (config) => {
      snapshotScheduleConfig(config);
    },
    { deep: true },
  );

  watch(() => props.editData?.strategy_id, (id, prevId) => {
    if (id !== prevId) {
      isInit = false;
      isInitFromParent = false;
    }
  });

  watchEffect(() => {
    if ((isEditMode || isCloneMode) && (props.editData.strategy_id && allConfigTypeTable.value.length > 0)) {
      if (isInit || isInitFromParent) {
        return;
      }
      isInit = true;
      isInitializing.value = true;
      setFormData(props.editData)
        .catch(() => {
          isInit = false;
        })
        .finally(() => {
          isInitializing.value = false;
        });
    }
  });

  watch(
    [() => props.parentConfigs, () => allConfigTypeTable.value.length],
    ([configs, tableLen]) => {
      if ((props.stepMode === 'rules' || props.stepMode === 'rules-only')
        && configs?.config_type
        && tableLen > 0
        && !isInit
        && !isInitFromParent) {
        setFormData({
          configs: {
            ...configs,
            where: props.editData?.configs?.where ?? configs.where,
            having: props.editData?.configs?.having ?? configs.having,
          },
        });
        isInitFromParent = true;
        isInit = true;
      }
    },
    { immediate: true, deep: true },
  );

  // rules-only：父级稍后才带上 where 时补一次回显（仅当前为空且用户未改过）
  watch(
    () => [
      props.editData?.configs?.where,
      props.editData?.configs?.having,
    ],
    async ([where, having]) => {
      if (props.stepMode !== 'rules' && props.stepMode !== 'rules-only') {
        return;
      }
      if (Number(props.editData?.hit_conditions_reset_seq) > 0) {
        return;
      }
      const hasIncoming = hasFilledWhereConditions(where as Where | undefined)
        || hasFilledWhereConditions(having as Where | undefined);
      if (!hasIncoming || isWhereModified.value) {
        return;
      }
      const currentEmpty = !hasFilledWhereConditions(formData.value.configs.where)
        && !hasFilledWhereConditions(formData.value.configs.having);
      if (!currentEmpty) {
        return;
      }
      await scheduleApplyRulesWhere(props.editData);
    },
    { deep: true },
  );

  watch(
    () => props.parentConfigs,
    (configs) => {
      if (props.stepMode !== 'rules-only' || !configs) return;
      formData.value.configs.select = _.cloneDeep(configs.select || []);
      if (Array.isArray(configs.table_fields)) {
        tableFields.value = _.cloneDeep(configs.table_fields);
        formData.value.configs.table_fields = _.cloneDeep(configs.table_fields);
      }
      if (configs.config_type) {
        formData.value.configs.config_type = configs.config_type;
      }
      if (configs.data_source) {
        formData.value.configs.data_source = {
          ...formData.value.configs.data_source,
          ..._.cloneDeep(configs.data_source),
        };
      }
      if (configs.schedule_config) {
        formData.value.configs.schedule_config = _.cloneDeep(configs.schedule_config);
      }
      syncExpectedResultDisplayNames();
    },
    { immediate: true, deep: true },
  );

  let schemaSourceWatchReady = false;
  watch(
    () => [
      formData.value.configs.config_type,
      resolveRtId(formData.value.configs.data_source?.rt_id),
      formData.value.configs.data_source?.link_table?.uid || '',
    ].join('|'),
    (next, prev) => {
      if (props.stepMode === 'basic' || !prev || next === prev) return;
      if (!schemaSourceWatchReady) {
        schemaSourceWatchReady = true;
        return;
      }
      removeTreeData();
      tableFields.value = [];
      formData.value.configs.table_fields = [];
      if (formData.value.configs.config_type === 'LinkTable') {
        const linkTable = formData.value.configs.data_source.link_table;
        if (linkTable?.uid) {
          fetchLinkDataSheetDetail({
            uid: linkTable.uid,
            version: linkTable.version ?? 0,
          });
        }
        return;
      }
      const rtId = resolveRtId(formData.value.configs.data_source?.rt_id);
      if (rtId) {
        fetDatabaseTableFields(rtId);
      }
    },
  );

  defineExpose<Expose>({
    // 获取提交参数
    getFields(options?: { forValidate?: boolean }) {
      // 下一步/保存前先把操作日志面板里未落盘的系统选择写入表单
      dataSourcePickerRef.value?.flushEventLogSelection?.();
      const params = _.cloneDeep(formData.value);
      if (
        params.configs.data_source?.source_type === 'batch_join_source'
        && !params.configs.schedule_config?.count_freq
        && lastScheduleConfig.value.count_freq
      ) {
        params.configs.schedule_config = { ...lastScheduleConfig.value };
      }
      if (!options?.forValidate) {
        params.configs = applyScheduleConfigForSubmit(params.configs) ?? params.configs;
      }
      params.configs.table_fields = _.cloneDeep(tableFields.value);
      if (!params.configs.select?.length && tableFields.value.length) {
        params.configs.select = useRawNameAsFieldAlias(enrichFieldDisplayNames(
          _.cloneDeep(tableFields.value),
          tableFields.value,
        ));
      }
      const tableIdList = params.configs.data_source.rt_id;
      if (params.configs.config_type !== 'EventLog') {
        params.configs.data_source = {
          ...params.configs.data_source,
          rt_id: (_.isArray(tableIdList)
            ? (_.last(tableIdList) || '')
            : tableIdList) as string,
        };
      }
      // 同步display_name
      params.configs.data_source.display_name = (params.configs.data_source.rt_id?.length > 1
        ? params.configs.data_source.rt_id
        : '') as string;
      if (props.stepMode === 'rules-only' && props.parentConfigs?.select?.length && !params.configs.select?.length) {
        params.configs.select = _.cloneDeep(props.parentConfigs.select);
      }
      if (params.configs.select?.length && tableFields.value.length) {
        params.configs.select = enrichFieldDisplayNames(
          params.configs.select,
          tableFields.value,
        );
      }
      // 编辑且风险发现规则未改动：提交时沿用原始 where/having，避免 filter/filters 转换影响老数据
      // 校验场景（forValidate）保持当前展示结构，避免误报「条件值不能为空」
      // 基础信息步骤不做 where/having 转换
      if ((props.stepMode === 'rules' || props.stepMode === 'rules-only') && !options?.forValidate) {
        if (isEditMode && !isWhereModified.value) {
          params.configs.where = _.cloneDeep(originalEditWhere.value as Where);
          params.configs.having = originalEditHaving.value
            ? _.cloneDeep(originalEditHaving.value)
            : {
              connector: 'and',
              conditions: [],
            };
        }
        // 用户改过命中条件后，以当前合并树拆 where/having，不能再把旧 having 合回来
        const { where, having } = isEditMode && !isWhereModified.value
          ? normalizeWhereHaving(params.configs.where, params.configs.having)
          : splitWhereAndHaving(params.configs.where);
        params.configs.where = where ?? {
          connector: params.configs.where?.connector || 'and',
          conditions: [],
        };
        params.configs.having = having ?? {
          connector: 'and',
          conditions: [],
        };
        // 处理 filter/filters 字段：eq 操作符值放 filter，其他操作符值放 filters
        const transferFilter = (whereData: Where) => {
          whereData.conditions.forEach((group) => {
            group.conditions.forEach((_condItem, condIndex) => {
              const { condition } = group.conditions[condIndex];
              if (condition.operator === 'eq') {
                // 等于操作符：将 filters 转移到 filter
                if (condition.filters?.length) {
                  condition.filter = Array.isArray(condition.filters)
                    ? condition.filters.join(',')
                    : condition.filters;
                  condition.filters = [];
                }
              } else {
                // 非等于操作符：将 filter 转移到 filters
                if (condition.filter && !condition.filters?.length) {
                  condition.filters = [condition.filter];
                  condition.filter = '';
                }
              }
            });
          });
        };
        if (!(isEditMode && !isWhereModified.value)) {
          if (params.configs.where) {
            transferFilter(params.configs.where);
          }
          if (params.configs.having) {
            transferFilter(params.configs.having);
          }
        }
      } else if ((props.stepMode === 'rules' || props.stepMode === 'rules-only') && params.configs.where) {
        params.configs.where = normalizeWhereForDisplay(params.configs.where) as Where;
        if (params.configs.having) {
          params.configs.having = normalizeWhereForDisplay(params.configs.having) as Where;
        }
      }
      enrichWhereFieldDisplayNames(params.configs.where);
      enrichWhereFieldDisplayNames(params.configs.having);
      return params;
    },
    // 暴露 typeTableLoading 状态
    get typeTableLoading() {
      return typeTableLoading.value;
    },
    get isInitializing() {
      return isInitializing.value;
    },
    resetFormData: () => {
      formData.value.configs.where = {
        connector: 'and',
        conditions: [],
      };
      formData.value.configs.having = {
        connector: 'and',
        conditions: [],
      };
      originalEditWhere.value = {
        connector: 'and',
        conditions: [],
      };
      originalEditHaving.value = undefined;
      isWhereModified.value = true;
      pendingWhereEditData.value = null;
      rulesComponentRef.value?.resetFormData?.();
    },
  });
  onMounted(() => {
    sessionStorage.removeItem('storage-tree-data');
    sessionStorage.removeItem('rule-tree-data');
    if (pendingWhereEditData.value) {
      nextTick(() => {
        applyRulesWhere(pendingWhereEditData.value);
      });
    }
  });
</script>
<style scoped lang="postcss">
.strategy-customize {
  .no-label .bk-form-label::after {
    content: '';
  }

  .no-label .bk-form-label {
    padding-right: 0;
  }

  &.customize-basic-mode {
    width: 100%;
    max-width: none;
    overflow: visible;

    :deep(.bk-form-item) {
      overflow: visible;
    }

    .select-group,
    :deep(.data-source-picker) {
      width: 100%;
      overflow: visible;
    }

    :deep(.data-source-picker),
    :deep(.data-source-picker .dsp-trigger),
    :deep(.other-table-detail),
    :deep(.panel-edit) {
      width: 624px;
      max-width: 100%;
    }

    :deep(.link-data-detail) {
      width: 100%;
      max-width: none;
    }
  }

  .customize-rule-only {
    padding: 0;
    overflow: visible;

    :deep(.bk-form-item) {
      overflow: visible;
    }
  }

  .customize-rule {
    padding: var(--bk-theme-space-16) var(--bk-theme-space-32) var(--bk-theme-space-24);

    &.customize-rule-basic {
      padding: 0;
      overflow: visible;

      > :deep(.data-source-form-item),
      > :deep(.expected-result-form-item) {
        width: 624px;
        max-width: 100%;
        margin-bottom: var(--bk-theme-space-24);
      }

      > :deep(.data-source-form-item:has(+ .other-table-detail)),
      > :deep(.data-source-form-item:has(+ .link-data-detail)) {
        margin-bottom: 0;
      }

      > :deep(.other-table-detail),
      > :deep(.link-data-detail) {
        margin-top: var(--bk-theme-space-8);
        margin-bottom: var(--bk-theme-space-24);
      }

      > :deep(.expected-result-form-item) {
        margin-top: 0;
      }

      :deep(.data-source-form-item .bk-form-content) {
        min-height: 0;
        line-height: normal;
        padding-bottom: 0;
      }

      :deep(.data-source-form-item .bk-form-error) {
        position: static;
        margin-top: var(--bk-theme-space-4);
        line-height: 16px;
      }

      .data-source-skeleton {
        width: 100%;
        height: 32px;background: var(--bk-theme-border-weak);
        border-radius: var(--bk-theme-control-radius);
        animation: data-source-skeleton-shimmer 1.6s ease-in-out infinite;
      }
    }

    .form-label-tip,
    .expected-result-label {
      color: var(--bk-theme-text-default);
      cursor: pointer;
    }

    .expected-result-label {
      border-bottom: 1px dashed var(--bk-theme-text-weak);
    }

    .select-group {
      width: 100%;
      overflow: visible;
    }

    :deep(.bk-infobox-title) {
      margin-top: 0;
    }
  }

  .dispatch-section {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-24);

    .dispatch-type-item {
      margin-bottom: 0;

      :deep(.bk-form-content) {
        display: flex;
        align-items: center;
        min-height: 0;
        line-height: 16px;
      }
    }

    :deep(.source-type-radio-group) {
      display: inline-flex;
      align-items: center;
      gap: var(--bk-theme-space-24);

      .bk-radio {
        margin-right: 0;
      }

      .bk-radio-label {
        display: none;
      }
    }

    .source-type-option {
      display: inline-flex;
      align-items: center;
      gap: var(--bk-theme-space-6);
    }

    .source-type-label {
      font-size: var(--bk-theme-font-size-sm);
      line-height: 16px;
      color: var(--bk-theme-text-default);
      cursor: pointer;
      border-bottom: 1px dashed var(--bk-theme-text-weak);

      &.is-disabled {
        color: var(--bk-theme-text-disabled);
        cursor: not-allowed;
        border-bottom-color: var(--bk-theme-text-disabled);
      }
    }

    .schedule-period-label {
      display: flex;
      width: max-content;
      align-items: center;
      gap: var(--bk-theme-space-2);
      margin-bottom: var(--bk-theme-space-6);
      font-size: var(--bk-theme-font-size-sm);
      line-height: var(--bk-theme-line-height-sm);
      color: var(--bk-theme-text-default);
      cursor: pointer;
    }

    .schedule-period-text {
      line-height: 16px;
      border-bottom: 1px dashed var(--bk-theme-text-weak);
    }

    .schedule-period-required {
      color: var(--bk-theme-color-danger-2);
    }

    :deep(.bk-form-item.no-label.schedule-period-item) {
      display: flex;
      flex: 0 0 auto;
      width: max-content;
      max-width: 100%;
      height: auto;
      margin-bottom: 0;
      line-height: 0;

      &::before,
      &::after {
        display: none;
      }

      .bk-form-content {
        display: flex;
        flex: 1 1 auto;
        width: 100%;
        max-width: none;
      }

      .bk-form-error {
        top: 100%;
        line-height: 1;
      }
    }

    /* 组合控件任一处聚焦时，数字框与单位下拉统一显示聚焦边框；错误态红框优先 */
    :deep(.bk-form-item.schedule-period-item:not(.is-error):focus-within) .schedule-input.bk-input {
      border-color: var(--bk-theme-color-brand-2);
    }

    :deep(.bk-form-item.schedule-period-item:not(.is-error):focus-within) .schedule-select .bk-input {
      border-color: var(--bk-theme-color-brand-2);
      box-shadow: 0 0 3px 0 var(--bk-theme-color-brand-4);
    }

    /* 校验错误时去掉聚焦光晕，保持纯红框 */
    :deep(.bk-form-item.schedule-period-item.is-error) .schedule-select .bk-input {
      box-shadow: none;
    }

    .schedule-period-row {
      display: flex;
      width: max-content;
      max-width: 100%;
      align-items: stretch;
      gap: 0;

      .schedule-input {
        display: flex;
        flex: none;
        width: 360px;
        height: 32px;
        max-width: 100%;

        &.bk-input,
        :deep(.bk-input) {
          border-radius: var(--bk-theme-control-radius) 0 0 var(--bk-theme-control-radius);
        }
      }

      .schedule-select {
        display: flex;
        width: 68px;
        height: 32px;
        flex: none;
        margin-left: -1px;

        :deep(.bk-select-trigger),
        :deep(.bk-input) {
          display: flex;
          width: 68px;
          height: 32px;
          border-radius: 0 var(--bk-theme-control-radius) var(--bk-theme-control-radius) 0;
        }
      }

      .schedule-input:focus-within,
      .schedule-select:focus-within {
        position: relative;
        z-index: 1;
      }
    }
  }
}

@keyframes data-source-skeleton-shimmer {
  0%,
  100% {background: var(--bk-theme-border-weak);
  }

  50% {background: var(--bk-theme-surface-muted);
  }
}
</style>
<style>
.strategy-config-type-tooltips {
  width: 380px;
  word-wrap: break-word;
}
</style>
