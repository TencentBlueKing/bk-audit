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
  <!-- 定位参照与原先 skeleton-loading 一致，右侧表格 left 才能对齐菜单右缘 -->
  <div class="strategy-manage-anchor">
    <div class="strategy-manage">
      <!-- 左侧标签-->
      <render-label
        ref="renderLabelRef"
        :labels="strategyLabelList"
        :loading="showLabelSkeleton"
        :total="total"
        :upgrade-total="upgradeTotal"
        @change="handleLeftWidth"
        @checked="handleChecked" />

      <!-- 右侧表格 -->
      <div
        class="strategy-manage-list"
        :style="styles">
        <div class="action-header">
          <auth-button
            action-id="create_strategy_v2"
            class="w88"
            :permission="permissionCheckData"
            resource-is-scene
            theme="primary"
            @click="handleCreate">
            {{ t('新建') }}
          </auth-button>
          <bk-search-select
            v-model="searchKey"
            class="search-input"
            clearable
            :condition="[]"
            :data="searchData"
            :defaut-using-item="{ inputHtml: t('请选择') }"
            :get-menu-list="getMenuList"
            :placeholder="searchPlaceholder"
            unique-select
            :validate-values="validateValues"
            value-split-code=","
            @update:model-value="handleSearch" />
        </div>
        <render-list
          ref="listRef"
          class="audit-highlight-table"
          :columns="tableColumn"
          :data-source="dataSource"
          :row-class="() => 'hover-highlight'"
          :settings="settings"
          :use-skeleton="!isPlatformList"
          @clear-search="handleClearSearch"
          @column-filter="handleColumnFilter"
          @mouseleave="handleRiskCountRowLeave"
          @mouseover="handleStrategyTableMouseOver"
          @on-setting-change="handleSettingChange"
          @request-success="handleRequestSuccess"
          @row-mouse-enter="handleRiskCountRowEnter"
          @row-mouse-leave="handleRiskCountRowLeave" />
      </div>
    </div>
  </div>

  <!-- 策略详情 -->
  <audit-sideslider
    ref="strategyDetailSidesliderRef"
    v-model:isShow="showDetail"
    :before-close="handleDetailBeforeClose"
    ext-cls="strategy-detail-sideslider"
    :show-footer="false"
    show-header-slot
    title="策略详情"
    :width="1400">
    <template #header>
      <div
        class="flex"
        style="width: 100%; padding-right: 40px; justify-content: space-between;">
        <div
          class="flex"
          style="align-items: center;">
          {{ t('策略详情') }}
          <bk-button
            v-bk-tooltips="t('复制链接')"
            text
            theme="primary"
            @click="handleCopyLink">
            <audit-icon
              style=" margin-left: 14px;font-size: 14px;"
              type="link" />
          </bk-button>
          <div style="height: 14px; margin: 0 10px; border-left: 1px solid #979ba5;" />
          <div style=" font-size: 14px;color: #979ba5;">
            {{ strategyItem.strategy_name }}
          </div>
        </div>
        <div style="margin-left: auto;">
          <auth-button
            v-bk-tooltips="{
              content: isSceneGlobalStrategy(strategyItem)
                ? globalStrategyDisabledTip()
                : isModelStrategy(strategyItem.strategy_type)
                  ? modelStrategyDisabledTip()
                  : t('处理中，不能编辑'),
              disabled: !(isSceneGlobalStrategy(strategyItem)
                || strategyItem.isPending
                || pendingStatusIdList.includes(strategyItem.strategy_id)
                || isModelStrategy(strategyItem.strategy_type))
            }"
            action-id="edit_strategy"
            class="w88"
            :class="{
              'is-disabled': isSceneGlobalStrategy(strategyItem)
                || strategyItem.isPending
                || pendingStatusIdList.includes(strategyItem.strategy_id)
                || isModelStrategy(strategyItem.strategy_type)
            }"
            :permission="resolveStrategyPermission(strategyItem.permission?.edit_strategy)"
            :resource="strategyItem.strategy_id"
            theme="primary"
            @click="handleEdit(strategyItem, { fromDetail: true })">
            {{ t('编辑') }}
          </auth-button>
          <auth-button
            v-if="!strategyItem.isDraft"
            v-bk-tooltips="{
              content: isSceneGlobalStrategy(strategyItem)
                ? globalStrategyDisabledTip()
                : isModelStrategy(strategyItem.strategy_type)
                  ? modelStrategyDisabledTip()
                  : t('处理中，不能克隆'),
              disabled: !(isSceneGlobalStrategy(strategyItem)
                || strategyItem.isPending
                || pendingStatusIdList.includes(strategyItem.strategy_id)
                || isModelStrategy(strategyItem.strategy_type))
            }"
            action-id="create_strategy_v2"
            class="ml8"
            :class="{
              'is-disabled': isSceneGlobalStrategy(strategyItem)
                || strategyItem.isPending
                || pendingStatusIdList.includes(strategyItem.strategy_id)
                || isModelStrategy(strategyItem.strategy_type)
            }"
            :permission="permissionCheckData"
            resource-is-scene
            style="width: 64px;"
            @click="handleClone(strategyItem)">
            {{ t('克隆') }}
          </auth-button>
          <bk-button
            v-if="isSceneGlobalStrategy(strategyItem)
              || strategyItem.isPending
              || pendingStatusIdList.includes(strategyItem.strategy_id)"
            v-bk-tooltips="{
              content: isSceneGlobalStrategy(strategyItem)
                ? globalStrategyDisabledTip()
                : t('处理中，不能删除'),
            }"
            class="is-disabled ml8">
            {{ t('删除') }}
          </bk-button>
          <auth-component
            v-else
            action-id="delete_strategy"
            :permission="resolveStrategyPermission(strategyItem.permission?.delete_strategy)"
            :resource="strategyItem.strategy_id">
            <bk-button
              class="ml8"
              style="width: 64px;"
              @click="handleDelete(strategyItem)">
              {{ t('删除') }}
            </bk-button>
          </auth-component>
          <span v-if="!strategyItem.isDraft">
            <span
              class="mr8"
              style="margin-left: 24px;font-size: 14px;color: #63656e;">
              {{ t('启/停') }}
            </span>
            <auth-switch
              v-if="isSceneGlobalStrategy(strategyItem)
                || strategyItem.isPending
                || pendingStatusIdList.includes(strategyItem.strategy_id) || strategyItem.isFailed"
              v-bk-tooltips="{
                content: isSceneGlobalStrategy(strategyItem)
                  ? globalStrategyDisabledTip()
                  : strategyItem.isFailed
                    ? t('策略状态异常，不能启停')
                    : t('处理中，不支持启停'),
              }"
              action-id="edit_strategy"
              disabled
              :model-value="strategyItem.status === 'running'"
              :permission="resolveStrategyPermission(strategyItem.permission?.edit_strategy)"
              :resource="strategyItem.strategy_id"
              theme="primary" />
            <auth-component
              v-else
              action-id="edit_strategy"
              :permission="resolveStrategyPermission(strategyItem.permission?.edit_strategy)"
              :resource="strategyItem.strategy_id">
              <audit-popconfirm
                class="ml8"
                :confirm-handler="() => handleChange(strategyItem)"
                :content="t(strategyItem.status === 'running'
                  ? '策略停用后对应风险可能无法及时发现，请确认是否停用'
                  : '策略启动后会开始检测并可能输出审计事件，请确认是否启动')"
                :title="t(strategyItem.status === 'running' ? '停用策略确认' : '启动策略确认')">
                <bk-switcher
                  :model-value="strategyItem.status === 'running'"
                  theme="primary" />
              </audit-popconfirm>
            </auth-component>
          </span>
        </div>
      </div>
    </template>
    <div class="strategy-detail-wrap">
      <strategy-detail
        :key="strategyItem.strategy_id"
        :data="strategyItem"
        :detail-loading="detailLoading"
        :strategy-map="strategyTagMap"
        :tag-editable="isStrategyTagEditable(strategyItem)"
        :tag-list="strategyLabelList"
        :tag-save="handleDetailTagSave"
        :user-group-list="userGroupList"
        @tab-change="handleDetailTabChange" />
    </div>
  </audit-sideslider>

  <audit-sideslider
    ref="strategyRecordsSidesliderRef"
    v-model:isShow="showRecords"
    :show-footer="false"
    :title="t('运行记录')"
    :width="960">
    <strategy-records :data="strategyItem" />
  </audit-sideslider>
  <bk-dialog
    v-model:is-show="isShowDeleteDialog"
    footer-align="center"
    :quick-close="false"
    theme="primary">
    <audit-icon
      class="alert-icon"
      svg
      type="alert" />
    <div class="strategy-delete-title">
      {{ t('确定删除该策略？') }}
    </div>
    <div
      class="strategy-delete-title-tips"
      :class="locale === 'zh-CN' ? 'strategy-delete-title-tips-zh' : ''">
      {{ t('删除的策略将') }}
      <span class="red-text">{{ t('无法找回') }}</span>
      ，{{ t('请谨慎操作') }} !
    </div>
    <div class="strategy-manage-content">
      {{ t('请输入策略名称') }}
      <span
        v-bk-tooltips="{ content: t('点击复制策略名称') }"
        class="strategy-manage-content-text"
        @click="handleCopyName">{{ deleteName }} </span>
      {{ t('以确认删除') }}
    </div>
    <bk-input
      v-model="deleteInputName"
      class="input"
      :placeholder="t('请输入待删除的策略名称')" />
    <template #footer>
      <bk-button
        class="mr8"
        :disabled="deleteInputName !== deleteName"
        theme="danger"
        @click="handleDeleteConfirm">
        {{ t('删除') }}
      </bk-button>
      <bk-button
        @click="handleClose">
        {{ t('取消') }}
      </bk-button>
    </template>
  </bk-dialog>
</template>
<script setup lang="tsx">
  import _ from 'lodash';
  import {
    computed,
    nextTick,
    onMounted,
    onUnmounted,
    ref,
    shallowRef,
    watch,
  } from 'vue';
  import {
    useI18n,
  } from 'vue-i18n';
  import {
    onBeforeRouteLeave,
    useRoute,
    useRouter,
  } from 'vue-router';

  import BksecManageService from '@service/bksec-manage';
  import ControlManageService from '@service/control-manage';
  import IamManageService from '@service/iam-manage';
  import LinkDataManageService from '@service/link-data-manage';
  import MetaManageService from '@service/meta-manage';
  import NoticeGroupManageService from '@service/notice-group';
  import RootManageService from '@service/root-manage';
  import SceneManageService from '@service/scene-manage';
  import StrategyManageService from '@service/strategy-manage';

  import CommonDataModel from '@model/strategy/common-data';
  import StrategyModel from '@model/strategy/strategy';

  import useMessage from '@hooks/use-message';
  import useRecordPage from '@hooks/use-record-page';
  import useRequest from '@hooks/use-request';
  import useUrlSearch from '@hooks/use-url-search';

  import InlineTag from '@components/edit-box/inline-tag.vue';
  import EditTag from '@components/edit-box/tag.vue';
  import Tooltips from '@components/show-tooltips-text/index.vue';

  import {
    execCopy,
  } from '@utils/assist';
  import { isBksecCapabilityVisible } from '@utils/feature-toggle';
  import getAssetsFile from '@utils/getAssetsFile';

  import ReportJumpScopeMenu, {
    type JumpScopeItem,
  } from '../../platform-manage/report-config/components/report-jump-scope-menu.vue';
  import StrategyDetail from './components/detail.vue';
  import StrategyRecords from './components/records.vue';
  import RenderLabel from './components/render-label.vue';

  import useEventBus from '@/hooks/use-event-bus';
  import {
    getQueryFromLocation,
    getSceneContextQuery,
    getSceneSystemParams,
    syncSceneContextToUrl,
  } from '@/utils/assist/scene-system-params';
  import { getStrategyRouteNames, getStrategyListScopeParams, getStrategyResourceSceneParams, isPlatformStrategyRoute } from '../utils/strategy-routes';

  enum FullEnum {
    FULL = 'full',
    FUZZY = 'fuzzy'
  }
  enum SortScope {
    CURRENT = 'current',
    ALL = 'all'
  }
  const {
    getSearchParams,
    replaceSearchParams,
  } = useUrlSearch();
  const { messageSuccess, messageError } = useMessage();


  interface SearchKey {
    id: string,
    name: string,
    values: [
      {
        id: string,
        name: string
      }
    ]
  }
  interface Strategy {
    page: number;
    num_pages: number;
    total: number;
    results: Array<StrategyModel>
  }
  interface Arrays {
    id: number | string,
    name: string
  }
  interface SearchData{
    name: string;
    id: string;
    children?: Array<SearchData>;
    placeholder?: string;
    multiple?: boolean;
    onlyRecommendChildren?: boolean,
    async?: boolean,
  }
  interface ISettings{
    checked: Array<string>,
    fields: Record<string, any>[],
    size: string
  }
  const pendingStatusMap: Record<string, string> = {
    pending: 'pending',
    starting: 'starting',
    updating: 'updating',
    stop_failed: 'stop_failed',
    stopping: 'stopping',
  };
  let timeout: number | undefined = undefined;
  const { on: onEvent, off } = useEventBus();

  const router = useRouter();
  const route = useRoute();
  const strategyRoutes = getStrategyRouteNames(route);
  const isPlatformList = computed(() => isPlatformStrategyRoute(route.name));
  const strategyTagsLoaded = ref(false);
  /** 全局策略：以 my_role_permissions.manage_platform 判定管理员权限 */
  const hasManagePlatform = ref(false);
  const resolveStrategyPermission = (permission?: boolean) => (
    isPlatformList.value ? hasManagePlatform.value : permission
  );
  const sceneNameMap = ref<Record<string, string>>({});
  const DISPATCH_SCENE_COLUMN_FIELD = 'dispatch_scenes';
  const activeRiskJumpStrategyId = ref<number | string | null>(null);
  const hoveredRiskJumpStrategyId = ref<number | string | null>(null);
  let hoveredRiskJumpLeaveTimer: number | undefined;

  const toggleRiskCountCellClass = (
    strategyId: number | string | null | undefined,
    className: string,
    enabled: boolean,
  ) => {
    if (strategyId === null || strategyId === undefined || strategyId === '') {
      return;
    }
    document.querySelectorAll(`.strategy-risk-count-cell[data-strategy-id="${strategyId}"]`).forEach((el) => {
      el.classList.toggle(className, enabled);
    });
  };

  const clearRiskCountRowHover = () => {
    document.querySelectorAll('.strategy-risk-count-cell.is-row-hover').forEach((el) => {
      el.classList.remove('is-row-hover');
    });
    hoveredRiskJumpStrategyId.value = null;
  };

  const handleStrategyTableMouseOver = (e: MouseEvent) => {
    const tr = (e.target as HTMLElement | null)?.closest?.('tbody tr') as HTMLElement | null;
    if (!tr) {
      return;
    }
    const rowIndex = tr.getAttribute('data-row-index');
    if (rowIndex === null) {
      return;
    }
    const row = listRef.value?.getListData?.()?.[Number(rowIndex)] as StrategyModel | undefined;
    if (!row) {
      return;
    }
    handleRiskCountRowEnter(e, row);
  };

  const handleRiskCountRowEnter = (_e: Event, row: StrategyModel) => {
    if (hoveredRiskJumpLeaveTimer !== undefined) {
      window.clearTimeout(hoveredRiskJumpLeaveTimer);
      hoveredRiskJumpLeaveTimer = undefined;
    }
    const strategyId = row?.strategy_id;
    if (hoveredRiskJumpStrategyId.value !== strategyId) {
      clearRiskCountRowHover();
      hoveredRiskJumpStrategyId.value = strategyId ?? null;
      toggleRiskCountCellClass(strategyId, 'is-row-hover', true);
    }
  };

  const handleRiskCountRowLeave = () => {
    hoveredRiskJumpLeaveTimer = window.setTimeout(() => {
      if (activeRiskJumpStrategyId.value !== null) {
        return;
      }
      clearRiskCountRowHover();
      hoveredRiskJumpLeaveTimer = undefined;
    }, 50);
  };

  const isRiskCountRowHover = (data: StrategyModel) => (
    hoveredRiskJumpStrategyId.value === data.strategy_id
  );

  const isGlobalStrategy = (data: StrategyModel) => (
    data.visibility?.binding_type === 'platform_binding'
  );
  /** 审计策略列表中展示的全局策略：仅可查看，不可操作 */
  const isSceneGlobalStrategy = (data: StrategyModel) => (
    !isPlatformList.value && isGlobalStrategy(data)
  );
  const globalStrategyDisabledTip = () => t('全局策略不可操作');

  const collectSceneIdsFromRule = (rule: Record<string, any>, ids: Set<string | number>) => {
    if (rule.target_scene_id !== undefined && rule.target_scene_id !== null && rule.target_scene_id !== '') {
      ids.add(rule.target_scene_id);
    }
    (rule.scene_ids || []).forEach((id: string | number) => {
      if (id !== '' && id !== null && id !== undefined) {
        ids.add(id);
      }
    });
  };

  const getDispatchSceneIds = (data: StrategyModel): Array<string | number> => {
    const sceneIds = data.visibility?.scene_ids;
    if (Array.isArray(sceneIds) && sceneIds.length) {
      return sceneIds;
    }
    const ids = new Set<string | number>();
    (data.dispatch_rules || []).forEach((rule: Record<string, any>) => collectSceneIdsFromRule(rule, ids));
    (data.assign_rules || []).forEach((rule: Record<string, any>) => collectSceneIdsFromRule(rule, ids));
    if (data.default_assign_rule) {
      collectSceneIdsFromRule(data.default_assign_rule, ids);
    }
    return Array.from(ids);
  };

  const getSceneRiskCountMap = (data: StrategyModel) => {
    const map: Record<string, number> = {};
    (data.scene_risk_counts || []).forEach((item) => {
      map[String(item.scene_id)] = item.risk_count ?? 0;
    });
    return map;
  };

  const getDispatchSceneLabel = (id: string | number) => {
    const key = String(id);
    const name = sceneNameMap.value[key];
    return name ? `${name}(${id})` : `${id}`;
  };

  const getRiskCountJumpScenes = (data: StrategyModel): JumpScopeItem[] => {
    const countMap = getSceneRiskCountMap(data);
    return getDispatchSceneIds(data).map(id => ({
      type: 'scene' as const,
      id,
      name: getDispatchSceneLabel(id),
      count: countMap[String(id)] ?? 0,
    }));
  };

  const buildRiskCountLink = (data: StrategyModel, sceneId: string | number) => {
    // 全局策略数字含「待确认」，场景风险列表不含，因此跳「所有风险」+ 所属场景筛选。
    // 这里不能带 scope_type=scene，否则会走场景空间隔离，待确认单会被滤掉。
    if (isPlatformList.value) {
      return {
        name: 'riskManageList',
        query: {
          scene_id: String(sceneId),
          strategy_id: data.strategy_id,
        },
      };
    }
    return {
      name: 'sceneRiskManageList',
      query: {
        scene_id: String(sceneId),
        scope_type: 'scene',
        strategy_id: data.strategy_id,
      },
    };
  };

  const openRiskCountLink = (data: StrategyModel, sceneId: string | number) => {
    const routeData = router.resolve(buildRiskCountLink(data, sceneId));
    window.open(routeData.href, '_blank');
  };

  const getDispatchSceneLabels = (data: StrategyModel) => getDispatchSceneIds(data).map(getDispatchSceneLabel);

  const getRiskCountLinkSceneId = (data: StrategyModel) => {
    if (isPlatformList.value) {
      const [firstSceneId] = getDispatchSceneIds(data);
      return firstSceneId;
    }
    return getSceneSystemParams().scope_id;
  };

  /** 审计策略列表：全局策略按当前场景取 scene_risk_counts；场景列表数字不含待确认 */
  const getDisplayRiskCount = (data: StrategyModel) => {
    if (isPlatformList.value || !isGlobalStrategy(data)) {
      return data.risk_count ?? 0;
    }
    const sceneId = getSceneSystemParams().scope_id;
    const sceneCounts = data.scene_risk_counts;
    if (!sceneId || !Array.isArray(sceneCounts) || !sceneCounts.length) {
      return data.risk_count ?? 0;
    }
    const matched = sceneCounts.find(item => String(item.scene_id) === String(sceneId));
    return matched?.risk_count ?? 0;
  };

  const createDispatchSceneColumn = () => ({
    label: () => t('分派场景'),
    field: () => DISPATCH_SCENE_COLUMN_FIELD,
    minWidth: 180,
    width: 220,
    render: ({ data }: { data: StrategyModel }) => {
      const labels = getDispatchSceneLabels(data);
      return labels.length
        ? <EditTag
            data={labels}
            key={`dispatch-scenes-${data.strategy_id}-${labels.join('|')}`}
            showCopy={false}
          />
        : <span>--</span>;
    },
  });

  const BKSEC_COLUMN_FIELD = 'bksec_enabled';
  const bksecFeatureEnabled = ref(false);
  const bksecFeatureLoaded = ref(false);
  let pendingBksecInitialFetch = false;
  let isListActive = false;
  const showBksecColumn = computed(() => (
    isBksecCapabilityVisible(bksecFeatureLoaded.value, bksecFeatureEnabled.value)
  ));

  const createBksecTableColumn = () => ({
    label: () => t('BKSEC工单'),
    field: () => BKSEC_COLUMN_FIELD,
    width: 120,
    filter: {
      list: initBksecFilterList,
      filterScope: SortScope.CURRENT,
      checked: [] as Array<string>,
      btnSave: t('确定'),
      btnReset: t('重置'),
      filterFn: (checked: Array<string | boolean>, row: StrategyModel) => {
        if (!checked?.length) return true;
        const enabled = row.bksecEnabled ? 'true' : 'false';
        return checked.map(String).includes(enabled);
      },
    },
    render: ({ data }: { data: StrategyModel }) => (
      <bk-tag>{data.bksecEnabled ? t('已启用') : t('未启用')}</bk-tag>
    ),
  });

  const syncBksecTableColumn = () => {
    const columnIndex = tableColumn.value.findIndex(column => column.field?.() === BKSEC_COLUMN_FIELD);
    const reportStatusIndex = tableColumn.value.findIndex(column => column.field?.() === 'report_status');
    if (showBksecColumn.value) {
      if (columnIndex < 0 && reportStatusIndex >= 0) {
        tableColumn.value.splice(reportStatusIndex + 1, 0, createBksecTableColumn());
      }
      return;
    }
    if (columnIndex >= 0) {
      tableColumn.value.splice(columnIndex, 1);
    }
  };

  const syncPlatformTableColumns = () => {
    const columnIndex = tableColumn.value.findIndex(column => column.field?.() === DISPATCH_SCENE_COLUMN_FIELD);
    const riskCountIndex = tableColumn.value.findIndex(column => column.field?.() === 'risk_count');
    if (isPlatformList.value) {
      if (columnIndex < 0 && riskCountIndex >= 0) {
        tableColumn.value.splice(riskCountIndex, 0, createDispatchSceneColumn());
      }
      return;
    }
    if (columnIndex >= 0) {
      tableColumn.value.splice(columnIndex, 1);
    }
  };
  const {
    recordPageParams,
    removePageParams,
    getRecordPageParams,
  } = useRecordPage;
  const isShowDeleteDialog = ref(false);
  const listRef = ref();
  const switchSuccessMap = ref<Record<string, boolean>>({});
  const showDetail = ref(false);
  const showRecords = ref(false);
  const currentDetailTab = ref<
    'riskDetection' | 'riskDiscoveryRules' | 'riskDisplay' | 'eventReport' | 'bksecTicket' | 'riskOther'
  >('riskDetection');
  const styles = shallowRef({ left: '240px' });
  // 标签列表类型（兼容 TagItem 接口和 StrategyTag 模型）
  const strategyLabelList = ref<any[]>([]);
  const showLabelSkeleton = computed(() => (
    !isPlatformList.value
    && !strategyTagsLoaded.value
    && strategyLabelList.value.length === 0
  ));
  const searchKey = ref<Array<SearchKey>>([]);
  const strategyItem = ref({} as StrategyModel);
  const detailLoading = ref(false);
  const permissionCheckData = ref();
  const renderLabelRef = ref();
  const total = ref(0);
  const upgradeTotal = ref(0);
  const { locale, t } = useI18n();
  const switchStrategyParams = ref({ strategy_id: 0, toggle: false });
  const leftLabelFilterCondition = ref('');
  // 记录最近一次请求所用的场景，供 scene:change 比对，避免漏接场景事件导致空列表
  const lastFetchedScopeId = ref<string | null>(null);
  // 列表是否已成功加载过（用于区分「场景相同但首屏请求失败」与「无需重复请求」）
  const hasListLoadedOnce = ref(false);
  const strategyTagMap = ref<Record<string, string>>({});
  const editingTagStrategyId = ref<number | null>(null);
  const savingTagStrategyId = ref<number | null>(null);
  const statusMap = ref<Record<string, string>>({});
  // 挂起的需要轮询的id列表
  const pendingStatusIdList = ref<Array<number>>([]);
  // control最大版本对应的map
  const maxVersionMap = ref<Record<string, number>>({});
  const linkTableMaxVersionMap = ref<Record<string, number>>({});
  // const retryIdMap = ref<Record<number, number>>({});
  const deleteName = ref('');
  const deleteInputName = ref('');
  const deleteId = ref();
  const userGroupList = computed(() => groupList.value.results
    .reduce((result: Array<{ id: number; name: string }>, item) => {
      // eslint-disable-next-line no-param-reassign
      result[result.length] = {
        id: item.group_id,
        name: item.group_name,
      };
      return result;
    }, []));

  const validateValues = async (item: Record<string, any>, value: Array<Arrays>) => {
    if (item && item.id === 'strategy_id') {
      return /^(?:\d+,)*\d+$/.test(`${value[0].id}`) ? true : t('策略ID只允许输入整数或以,分隔的整数列表');
    }
    if (item && item.id === 'tag') {
      const tag = value[0].id;
      return strategyTagMap.value[tag] ? true : t('该标签不存在');
    }
    return true;
  };

  const getScopeKey = () => {
    const { scene_id: sceneId } = getStrategyListScopeParams(route);
    return sceneId !== undefined && sceneId !== null && sceneId !== ''
      ? String(sceneId)
      : '__platform__';
  };

  const dataSource = (params: Record<string, any> = {}) => {
    const scopeParams = getStrategyListScopeParams(route);
    // 记录本次请求实际使用的场景，供 scene:change 判断场景是否真正变化
    lastFetchedScopeId.value = getScopeKey();
    // render-list 统一产出 sort: ['-field'] / ['field']，策略后台接口使用 order_field + order_type
    // Strategy 模型已无 scene_id，需过滤 URL/缓存中残留的非法排序字段
    const STRATEGY_SORTABLE_FIELDS = new Set(['strategy_id', 'risk_count', 'updated_at']);
    const { sort, order_field: orderFieldFromParams, order_type: orderTypeFromParams, ...rest } = params;
    let orderField = orderFieldFromParams;
    let orderType = orderTypeFromParams;
    let primarySort = '';
    if (Array.isArray(sort)) {
      primarySort = sort[0] || '';
    } else if (typeof sort === 'string') {
      primarySort = sort;
    }
    if (primarySort) {
      const isDesc = primarySort.startsWith('-');
      orderField = isDesc ? primarySort.slice(1) : primarySort;
      orderType = isDesc ? 'desc' : 'asc';
    }
    if (orderField && !STRATEGY_SORTABLE_FIELDS.has(String(orderField))) {
      orderField = undefined;
      orderType = undefined;
    }
    return StrategyManageService.fetchStrategyList({
      ...rest,
      ...scopeParams,
      ...(orderField ? { order_field: orderField, order_type: orderType || 'asc' } : {}),
      tag: leftLabelFilterCondition.value,
      // 场景策略列表数字对齐场景风险：不含待确认；全局策略列表保持全量
      ...(!isPlatformList.value ? { exclude_pending_confirm: true } : {}),
    });
  };
  const initStatusFilterList = [
    {
      text: t('已停用', 2),
      value: 'disabled',
    },
    {
      text: t('失败'),
      value: 'failed',
    },
    {
      text: t('启动失败', 2),
      value: 'start_failed',
    },
    {
      text: t('更新失败'),
      value: 'update_failed',
    },
    {
      text: t('停用失败'),
      value: 'stop_failed',
    },
    {
      text: t('删除失败'),
      value: 'delete_failed',
    },
    {
      text: t('编辑中'),
      value: 'draft',
    },
    {
      text: t('启动中'),
      value: 'starting',
    },
    {
      text: t('更新中'),
      value: 'updating',
    },
    {
      text: t('停用中'),
      value: 'stopping',
    },
    {
      text: t('运行中'),
      value: 'running',
    },
  ];
  const strategyTypeTextMap = {
    rule: t('自定义规则审计'),
    model: t('引入模型审计'),
  } as Record<string, string>;
  const isModelStrategy = (strategyType?: string) => (
    strategyType === 'model' || strategyType === 'referenceModel'
  );
  const modelStrategyDisabledTip = () => t('暂不支持此配置方式');
  const initEnableFilterList = [
    {
      text: t('运行中'),
      value: 'running',
    },
    {
      text: t('已停用'),
      value: 'disabled',
    },
  ];
  const initTypeFilterList = [
    {
      text: t('自定义规则审计'),
      value: 'rule',
    },
    {
      text: t('引入模型审计'),
      value: 'model',
    },
  ];
  const initReportStatusFilterList = [
    {
      text: t('手动生成'),
      value: 'manual',
    },
    {
      text: t('自动生成'),
      value: 'auto',
    },
    {
      text: t('未开启'),
      value: 'disabled',
    },
  ];

  const defaultSearchData: SearchData[] = [
    {
      name: t('策略ID'),
      id: 'strategy_id',
      placeholder: t('请输入策略ID (只允许输入整数)'),
    },
    {
      name: t('策略名称'),
      id: 'strategy_name',
      placeholder: t('请输入策略名称'),
    },
    {
      name: t('配置方式'),
      id: 'strategy_type',
      children: initTypeFilterList.map(item => ({
        name: item.text,
        id: item.value,
        placeholder: t('请选择配置方式'),
      })),
      placeholder: t('请选择配置方式'),
      onlyRecommendChildren: true,
    },
  ];

  // 与表头状态枚举顺序保持一致（含「编辑中」）
  const buildStatusSearchChildren = (): SearchData[] => initStatusFilterList.map(item => ({
    name: statusMap.value[item.value] || item.text,
    id: item.value,
    placeholder: t('请选择状态'),
  }));

  const buildReportStatusSearchChildren = (): SearchData[] => initReportStatusFilterList.map(item => ({
    name: item.text,
    id: item.value,
    placeholder: t('请选择事件调查报告'),
  }));

  const initBksecFilterList = [
    {
      text: t('已启用'),
      value: 'true',
    },
    {
      text: t('未启用'),
      value: 'false',
    },
  ];

  const buildBksecSearchChildren = (): SearchData[] => initBksecFilterList.map(item => ({
    name: item.text,
    id: item.value,
    placeholder: t('请选择BKSEC工单'),
  }));

  const buildTagSearchChildren = (): SearchData[] => strategyLabelList.value.map(item => ({
    name: item.tag_name,
    id: item.tag_id,
    placeholder: t('请选择标签'),
  }));

  const buildSceneSearchChildren = (): SearchData[] => Object.entries(sceneNameMap.value).map(([id, name]) => ({
    name: `${name}(${id})`,
    id,
    placeholder: t('请选择分派场景'),
  }));

  /**
   * 搜索字段顺序对齐列表字段：
   * 策略ID → 策略名称 → 配置方式 → 标签 → 状态 → 分派场景(全局) → 事件调查报告 → BKSEC工单 → 最近更新人
   */
  const buildSearchData = (): SearchData[] => {
    const next: SearchData[] = [
      ...defaultSearchData,
      {
        name: t('标签'),
        id: 'tag',
        placeholder: t('请选择标签'),
        children: buildTagSearchChildren(),
        onlyRecommendChildren: true,
      },
      {
        name: t('状态'),
        id: 'status',
        multiple: true,
        placeholder: t('请选择状态'),
        children: buildStatusSearchChildren(),
        onlyRecommendChildren: true,
      },
    ];
    if (isPlatformList.value) {
      next.push({
        name: t('分派场景'),
        id: 'dispatch_scene_id',
        multiple: true,
        placeholder: t('请选择分派场景'),
        children: buildSceneSearchChildren(),
        onlyRecommendChildren: true,
      });
    }
    next.push({
      name: t('事件调查报告'),
      id: 'report_status',
      placeholder: t('请选择事件调查报告'),
      children: buildReportStatusSearchChildren(),
      onlyRecommendChildren: true,
    });
    if (showBksecColumn.value) {
      next.push({
        name: t('BKSEC工单'),
        id: 'bksec_enabled',
        multiple: true,
        placeholder: t('请选择BKSEC工单'),
        children: buildBksecSearchChildren(),
        onlyRecommendChildren: true,
      });
    }
    next.push({
      name: t('最近更新人'),
      id: 'updated_by',
      placeholder: t('请输入最近更新人'),
      async: true,
      children: [],
    });
    return next;
  };

  const searchData = ref<SearchData[]>(buildSearchData());

  // 审计策略（场景）不含分派场景；关闭 BKSEC 时不暴露 BKSEC工单提示
  const searchPlaceholder = computed(() => {
    const fields = [t('策略ID'), t('策略名称'), t('配置方式'), t('标签'), t('状态')];
    if (isPlatformList.value) {
      fields.push(t('分派场景'));
    }
    fields.push(t('事件调查报告'));
    if (showBksecColumn.value) {
      fields.push(t('BKSEC工单'));
    }
    fields.push(t('最近更新人'));
    return fields.join('、');
  });

  const {
    run: fetchUserList,
  } = useRequest(MetaManageService.fetchUserList, {
    defaultParams: { page: 1, page_size: 30 },
    defaultValue: { count: 0, results: [] } as { count: number; results: any[] },
  });

  // 最近更新人：远程人员列表（与工具管理「更新人」一致）
  const getMenuList = async (item: any, keyword: string) => {
    if (!item) return searchData.value;
    const searchItem = searchData.value.find(s => s.id === item?.id);
    if (!searchItem) return [];

    if (item.id === 'updated_by') {
      if (keyword) {
        const userList = await fetchUserList({ fuzzy_lookups: keyword });
        searchItem.children = userList.results.map((u: any) => ({
          id: u.username,
          name: `${u.username}(${u.display_name})`,
        }));
      } else {
        searchItem.children = [];
      }
      return searchItem.children;
    }

    return searchItem.children || [];
  };

  const refreshSearchData = () => {
    searchData.value = buildSearchData();
  };

  const isStrategyTagEditable = (data: StrategyModel) => !isSceneGlobalStrategy(data)
    && Boolean(resolveStrategyPermission(data.permission?.edit_strategy));

  const handleTagEdit = (data: StrategyModel) => {
    editingTagStrategyId.value = data.strategy_id;
  };

  const handleTagEditCancel = () => {
    editingTagStrategyId.value = null;
  };

  const saveStrategyTags = (strategy: StrategyModel, tags: string[]) => MetaManageService.saveTagBindings({
    resource_type: 'strategy',
    resource_id: String(strategy.strategy_id),
    tags,
  }).then((result) => {
    const nameToIdMap: Record<string, string> = {};
    result.forEach((item) => {
      strategyTagMap.value[item.tag_id] = item.tag_name;
      nameToIdMap[item.tag_name] = String(item.tag_id);
    });
    // 接口返回顺序与提交顺序无关，按用户编辑顺序回填，保证新加的标签在最后
    const orderedIds = tags.map(name => nameToIdMap[name]).filter(Boolean);
    const tagIds = [
      ...orderedIds,
      ...result.map(item => String(item.tag_id)).filter(id => !orderedIds.includes(id)),
    ];
    const targetRow = listRef.value?.getListData()
      ?.find((item: StrategyModel) => item.strategy_id === strategy.strategy_id);
    if (targetRow) {
      targetRow.tags = tagIds;
    }
    if (strategyItem.value.strategy_id === strategy.strategy_id) {
      strategyItem.value.tags = tagIds;
    }
    messageSuccess(t('更新成功'));
    fetchStrategyTags(getStrategyListScopeParams(route)).then(() => {
      refreshSearchData();
    });
  });

  const handleTagSave = (data: StrategyModel, tags: string[]) => {
    savingTagStrategyId.value = data.strategy_id;
    saveStrategyTags(data, tags)
      .then(() => {
        editingTagStrategyId.value = null;
      })
      .catch(() => undefined)
      .finally(() => {
        savingTagStrategyId.value = null;
      });
  };

  const handleDetailTagSave = (tags: string[]) => saveStrategyTags(strategyItem.value, tags);

  const tableColumn = ref([
    {
      label: () => t('策略ID'),
      field: () => 'strategy_id',
      fixed: 'left',
      width: 90,
      sort: 'custom',
    },
    {
      label: () => t('策略名称'),
      fixed: 'left',
      field: () => 'strategy_name',
      minWidth: 220,
      render: ({ data }: { data: StrategyModel}) => {
        const isNew = isNewData(data);
        const nameLink = (
          <a
            class="strategy-name-link"
            onClick={() => (data.isDraft ? handleEdit(data) : handleDetail(data))}>
            <Tooltips data={data.strategy_name} />
          </a>
        );
        const draftTag = data.isDraft ? (
          <bk-tag
            size="small"
            theme="warning">
            {t('草稿')}
          </bk-tag>
          ) : null;
        const globalTag = !isPlatformList.value && isGlobalStrategy(data) ? (
          <bk-tag
            class="strategy-name-global-tag"
            radius="2px"
            size="small">
            {t('全局')}
          </bk-tag>
          ) : null;
        const suffixTags = [globalTag, draftTag].filter(Boolean);
        const renderCell = (extraNodes: any[] = []) => (
          <span class="strategy-name-cell">
            {nameLink}
            {extraNodes}
            {suffixTags.length ? (
              <span class="strategy-name-tags">
                {suffixTags}
              </span>
            ) : null}
          </span>
        );
        if (isNew) {
          return renderCell([
            <img
              class='table-new-tip'
              src={getAssetsFile('new-tip.png')} />,
          ]);
        }
        if (suffixTags.length) {
          return renderCell();
        }
        return (
          <span class="strategy-name-cell">
            {nameLink}
          </span>
        );
      },
    },
    {
      label: () => t('配置方式'),
      filter: {
        list: initTypeFilterList,
        filterScope: SortScope.ALL,
        checked: [],
        btnSave: t('确定'),
        btnReset: t('重置'),
      },
      field: () => 'strategy_type',
      minWidth: 180,
      render: ({ data }:{data: StrategyModel}) => (
        <span style={{
          padding: '4px 6px',
          color: data.strategy_type === 'rule' ? '#299E56' : '#E38B02',
          background: data.strategy_type === 'rule' ? '#DAF6E5' : '#FDEED8',
          borderRadius: '2px',
        }}>
          { strategyTypeTextMap[data.strategy_type] }
        </span>
      ),
    },
    {
      label: () => t('标签'),
      field: () => 'tags',
      minWidth: 160,
      width: 220,
      render: ({ data }: { data: StrategyModel }) => {
        const tags = data.tags.map(item => strategyTagMap.value[item] || item);
        return (
          <InlineTag
            editable={isStrategyTagEditable(data)}
            isEditing={editingTagStrategyId.value === data.strategy_id}
            key={`tags-${data.strategy_id}-${tags.join('|')}`}
            saving={savingTagStrategyId.value === data.strategy_id}
            tagList={strategyLabelList.value}
            tags={tags}
            onCancel={handleTagEditCancel}
            onEdit={() => handleTagEdit(data)}
            onSave={(values: string[]) => handleTagSave(data, values)}
          />
        );
      },
    },
    {
      label: () => t('状态'),
      field: () => 'status',
      width: 140,
      filter: {
        list: initStatusFilterList,
        filterScope: SortScope.CURRENT,
        match: FullEnum.FUZZY,
        checked: [],
        btnSave: t('确定'),
        btnReset: t('重置'),
      },
      render: ({ data }: { data: StrategyModel }) => {
        if (data.isDraft) {
          return (
            <p style='display: flex; align-items: center;'>
              <audit-icon
                svg
                class='mr4'
                type={data.statusTag} />
              {t('编辑中')}
            </p>
          );
        }
        if (!data.isFailed) {
          if (data.isPending) {
            return <p
              style='display: flex; align-items: center;'>
              <audit-icon
                class="rotate-loading mr4"
                svg
                type='loading' />
              <span v-bk-tooltips={{
                content: t('创建数据处理链路中，预计10分钟后策略正式运行'),
                disabled: !['pending', 'starting', 'updating'].includes(data.status),
              }}>  {statusMap.value[data.status] || data.status} </span>
              <audit-icon
                v-bk-tooltips={{
                  content: t('运行记录'),
                }}
                class='operation-records'
                style='color: #3a84ff; margin-left: 4px; cursor: pointer;'
                onClick={() => handleRecord(data)}
                type='yunxingjilu' />
            </p>;
          }
          return <p style='display: flex; align-items: center;max-width: 200px;'>
            <audit-icon
              svg
              class='mr4'
              type={data.statusTag} />
            {statusMap.value[data.status] || data.status}
            <audit-icon
              v-bk-tooltips={{
                content: t('运行记录'),
              }}
              class='operation-records'
              style='color: #3a84ff; margin-left: 4px; cursor: pointer;'
              onClick={() => handleRecord(data)}
              type='yunxingjilu' />
            </p>;
        }
        const statusReasonTip = data.status_msg
          ? {
            content: <div class="strategy-status-tip-body">{data.status_msg}</div>,
            extCls: 'strategy-status-tip',
            delay: 80,
          }
          : undefined;
        const retryNode = isSceneGlobalStrategy(data)
          ? (
            <span
              class="strategy-status-retry is-disabled"
              v-bk-tooltips={globalStrategyDisabledTip()}>
              <audit-icon type="redo" />
            </span>
          )
          : (
            <button
              class="strategy-status-retry"
              data-testid="strategy-status-retry"
              type="button"
              v-bk-tooltips={{ content: t('重试') }}
              onClick={() => retryRequest(data.strategy_id)}>
              <audit-icon type="redo" />
            </button>
          );
        return <span class="strategy-status">
          <audit-icon
            class="strategy-status-dot"
            svg
            type={data.statusTag || 'abnormal'} />
          <span
            class={data.status_msg ? 'strategy-status-text is-dashed' : 'strategy-status-text'}
            v-bk-tooltips={statusReasonTip}>
            {statusMap.value[data.status] || data.status}
          </span>
          {retryNode}
          <audit-icon
            v-bk-tooltips={{
              content: t('运行记录'),
            }}
            class="operation-records"
            onClick={() => handleRecord(data)}
            type="yunxingjilu" />
        </span>;
      },
    },
    {
      label: () => t('产生风险单'),
      field: () => 'risk_count',
      sort: 'custom',
      width: 120,
      render: ({ data }: { data: StrategyModel }) => {
        const riskCount = getDisplayRiskCount(data);
        if (!riskCount || data.isDraft) {
          return <span>{riskCount}</span>;
        }

        // 审计策略列表：不显示跳转图标，点击数字跳转
        if (!isPlatformList.value) {
          const sceneId = getRiskCountLinkSceneId(data);
          if (!sceneId) {
            return <span>{riskCount}</span>;
          }
          return (
            <router-link
              class="strategy-risk-count-link"
              to={buildRiskCountLink(data, sceneId)}
              target="_blank"
              v-bk-tooltips={{
                content: t('近6个月此策略产生风险单总数，点击查看'),
              }}>
              {riskCount}
            </router-link>
          );
        }

        const scenes = getRiskCountJumpScenes(data);
        const fallbackSceneId = scenes[0]?.id ?? getRiskCountLinkSceneId(data);
        const isPopoverActive = activeRiskJumpStrategyId.value === data.strategy_id;
        const jumpIcon = (
          <audit-icon
            class="strategy-risk-count-jump-icon"
            type="jump-link"
            v-bk-tooltips={{
              content: t('近6个月此策略产生风险单总数，点击查看'),
              disabled: scenes.length > 1,
            }}
          />
        );

        if (scenes.length > 1) {
          return (
            <span
              class={[
                'strategy-risk-count-cell',
                {
                  'is-popover-active': isPopoverActive,
                  'is-row-hover': isRiskCountRowHover(data),
                },
              ]}
              data-strategy-id={data.strategy_id}>
              <bk-popover
                extCls="strategy-risk-jump-scope-popover"
                placement="bottom-start"
                theme="light"
                trigger="click"
                width="240"
                onAfterShow={() => {
                  activeRiskJumpStrategyId.value = data.strategy_id;
                }}
                onAfterHidden={() => {
                  if (activeRiskJumpStrategyId.value === data.strategy_id) {
                    activeRiskJumpStrategyId.value = null;
                  }
                }}>
                {{
                  default: () => (
                    <span
                      class="strategy-risk-count-jump-trigger"
                      onClick={(e: Event) => e.stopPropagation()}>
                      <span class="strategy-risk-count-text is-clickable">{riskCount}</span>
                      <span class="strategy-risk-count-jump">{jumpIcon}</span>
                    </span>
                  ),
                  content: () => (
                    <ReportJumpScopeMenu
                      scenes={getRiskCountJumpScenes(data)}
                      systems={[]}
                      onSelect={(scope: JumpScopeItem) => openRiskCountLink(data, scope.id)} />
                  ),
                }}
              </bk-popover>
            </span>
          );
        }

        if (fallbackSceneId) {
          const handleDirectJump = (e: Event) => {
            e.stopPropagation();
            openRiskCountLink(data, fallbackSceneId);
          };
          return (
            <span
              class={[
                'strategy-risk-count-cell',
                { 'is-row-hover': isRiskCountRowHover(data) },
              ]}
              data-strategy-id={data.strategy_id}>
              <span
                class="strategy-risk-count-text is-clickable"
                onClick={handleDirectJump}
                v-bk-tooltips={{
                  content: t('近6个月此策略产生风险单总数，点击查看'),
                }}>
                {riskCount}
              </span>
              <span
                class="strategy-risk-count-jump"
                onClick={handleDirectJump}>
                {jumpIcon}
              </span>
            </span>
          );
        }

        return <span>{riskCount}</span>;
      },
    },
    {
      label: () => t('事件调查报告'),
      field: () => 'report_status',
      width: 140,
      filter: {
        list: initReportStatusFilterList,
        filterScope: SortScope.CURRENT,
        // match: FullEnum.FUZZY,
        checked: [],
        btnSave: t('确定'),
        btnReset: t('重置'),
      },
      render: ({ data }: { data: StrategyModel }) => <bk-tag
        >{reportStatusText(data.report_status) }</bk-tag>,
    },
    {
      label: () => t('启停'),
      field: () => 'status',
      width: 90,
      filter: {
        list: initEnableFilterList,
        filterScope: SortScope.ALL,
        // match: FullEnum.FULL,
        checked: [],
        btnSave: t('确定'),
        btnReset: t('重置'),
      },
      render: ({ data }: { data: StrategyModel }) => {
        if (isSceneGlobalStrategy(data)) {
          return (
            <span v-bk-tooltips={globalStrategyDisabledTip()}>
              <bk-switcher
                disabled
                size="small"
                model-value={data.status === 'running'}
                theme="primary"
              />
            </span>
          );
        }
        if (data.isDraft) {
          return (
            <auth-switch
              action-id="edit_strategy"
              disabled
              permission={resolveStrategyPermission(data.permission.edit_strategy)}
              size="small"
              resource={data.strategy_id}
              theme="primary"
              v-bk-tooltips={{
                content: t('草稿策略不支持启停'),
              }}
            />
          );
        }
        if (data.isPending || data.isFailed) {
          return <auth-switch
          action-id="edit_strategy"
          permission={resolveStrategyPermission(data.permission.edit_strategy)}
          size="small"
          resource={data.strategy_id}
          theme="primary"
          v-bk-tooltips={{
            content: data.isFailed
              ? t('策略状态异常，不能启停')
              : t('处理中，不支持启停'),
          }}
          disabled
        />;
        }
        return <audit-popconfirm
        title={t(data.status === 'running' ? '停用策略确认' : '启动策略确认')}
        content={t(data.status === 'running' ? '策略停用后对应风险可能无法及时发现，请确认是否停用' : '策略启动后会开始检测并可能输出审计事件，请确认是否启动')}
        confirmHandler={() => handleChange(data)}>
        <auth-switch
          action-id="edit_strategy"
          permission={resolveStrategyPermission(data.permission.edit_strategy)}
          size="small"
          model-value={data.status === 'running'}
          resource={data.strategy_id}
          theme="primary"
        />
      </audit-popconfirm>;
      },
    },
    {
      label: () => t('最近更新人'),
      field: () => 'updated_by',
      width: 120,
      render: ({ data }: { data: StrategyModel }) => (
        <audit-user-display user-id={data.updated_by} />
      ),
    },
    {
      label: () => t('最近更新时间'),
      field: () => 'updated_at',
      sort: 'custom',
      width: 170,
    },
    {
      label: () => t('创建人'),
      field: () => 'created_by',
      width: 140,
      render: ({ data }: { data: StrategyModel }) => (
        <audit-user-display user-id={data.created_by} />
      ),
    },
    {
      label: () => t('创建时间'),
      field: () => 'created_at',
      width: 170,
    },
    {
      fixed: 'right',
      label: () => t('操作'),
      width: '120px',
      render: ({ data }: { data: StrategyModel }) => {
        if (isSceneGlobalStrategy(data)) {
          return <>
            <bk-button
              text
              class="is-disabled"
              v-bk-tooltips={globalStrategyDisabledTip()}>
              {t('编辑')}
            </bk-button>
            {data.isDraft ? (
              <bk-button
                text
                class="is-disabled ml8"
                v-bk-tooltips={globalStrategyDisabledTip()}>
                {t('删除')}
              </bk-button>
            ) : (
              <>
                <bk-button
                  text
                  class="is-disabled ml8"
                  v-bk-tooltips={globalStrategyDisabledTip()}>
                  {t('克隆')}
                </bk-button>
                <span
                  class="ml8"
                  style="display: inline-flex;"
                  v-bk-tooltips={globalStrategyDisabledTip()}>
                  <bk-button
                    text
                    class="is-disabled">
                    <audit-icon type="more" />
                  </bk-button>
                </span>
              </>
            )}
          </>;
        }
        if (data.isDraft) {
          if (isModelStrategy(data.strategy_type)) {
            return <>
              <bk-button
                text
                class="is-disabled"
                v-bk-tooltips={modelStrategyDisabledTip()}>
                {t('编辑')}
              </bk-button>
              <auth-button
                actionId="delete_strategy"
                class="ml8"
                permission={resolveStrategyPermission(data.permission.delete_strategy)}
                resource={data.strategy_id}
                theme="primary"
                text
                onClick={() => handleDelete(data)}>
                {t('删除')}
              </auth-button>
            </>;
          }
          return <>
            <auth-button
              actionId="edit_strategy"
              permission={resolveStrategyPermission(data.permission.edit_strategy)}
              resource={data.strategy_id}
              theme="primary"
              text
              onClick={() => handleEdit(data)}>
              {t('编辑')}
            </auth-button>
            <auth-button
              actionId="delete_strategy"
              class="ml8"
              permission={resolveStrategyPermission(data.permission.delete_strategy)}
              resource={data.strategy_id}
              theme="primary"
              text
              onClick={() => handleDelete(data)}>
              {t('删除')}
            </auth-button>
          </>;
        }
        return <>
      {
        (() => {
          if (data.isPending) {
            return <bk-button
              text
              class="is-disabled"
              v-bk-tooltips={t('处理中，不能编辑')}>
              {t('编辑')}
            </bk-button>;
          }
          if (isModelStrategy(data.strategy_type)) {
            return <bk-button
              text
              class="is-disabled"
              v-bk-tooltips={modelStrategyDisabledTip()}>
              {t('编辑')}
            </bk-button>;
          }
          return <bk-badge
            class='edit-badge'
            position="top-right"
            theme="danger"
            visible={ data.strategy_type === 'rule'
              ? (data.link_table_version || 999) >= (linkTableMaxVersionMap.value[data.link_table_uid] || 1)
              : data.control_version >= (maxVersionMap.value[data.control_id] || 1)
            }
            dot
          >
            <auth-button
              actionId="edit_strategy"
              permission={resolveStrategyPermission(data.permission.edit_strategy)}
              resource={data.strategy_id}
              v-bk-tooltips={{
                content: data.strategy_type === 'rule' ? t('策略使用的联表，有新版本待升级') : t('策略使用的方案，有新版本待升级'),
                disabled: data.strategy_type === 'rule'
                  ? (data.link_table_version || 999) >= (linkTableMaxVersionMap.value[data.link_table_uid] || 1)
                  : data.control_version >= (maxVersionMap.value[data.control_id] || 1),
              }}
              theme="primary"
              text
              onClick={() => handleEdit(data)}>
              {t('编辑')} {data.link_table_version >= (linkTableMaxVersionMap.value[data.link_table_uid] || 1)}
            </auth-button>
          </bk-badge>;
        })()
      }
      {
        (() => {
          if (data.isPending) {
            return <bk-button
              text
              class="is-disabled ml8"
              v-bk-tooltips={t('处理中，不能克隆')}>
              {t('克隆')}
            </bk-button>;
          }
          if (isModelStrategy(data.strategy_type)) {
            return <bk-button
              text
              class="is-disabled ml8"
              v-bk-tooltips={modelStrategyDisabledTip()}>
              {t('克隆')}
            </bk-button>;
          }
          return <auth-button
            actionId="create_strategy_v2"
            permission={permissionCheckData.value}
            resource-is-scene
            class="ml8"
            theme="primary"
            onClick={() => handleClone(data)}
            text>
            {t('克隆')}
          </auth-button>;
        })()
      }

      <bk-dropdown
        popover-options={{
          extCls: showRecords.value ? 'strategy-operation-dropdown-pop' : '',
        }}
        trigger="click"
        style="margin-left: 8px">
        {{
          default: () => <bk-button text>
            <audit-icon type="more" />
          </bk-button>,
          content: () => (
            <bk-dropdown-menu>
              <bk-dropdown-item onClick={() => handleRecord(data)}>
                <bk-button
                  text
                  class="strategy-operation-item">
                  {t('运行记录')}
                </bk-button>
              </bk-dropdown-item>
              <bk-dropdown-item>
                {data.isPending ? (
                  <bk-button
                    text
                    class="is-disabled ml8"
                    v-bk-tooltips={t('处理中，不能删除')}>
                    {t('删除')}
                  </bk-button>
                ) : (
                    <auth-button
                      style="width: 100%;"
                      actionId="delete_strategy"
                      permission={resolveStrategyPermission(data.permission.delete_strategy)}
                      resource={data.strategy_id}
                      onClick={() => handleDelete(data)}
                      text>
                      {t('删除')}
                    </auth-button>
                )}
              </bk-dropdown-item>
            </bk-dropdown-menu>
          ),
        }}
      </bk-dropdown>
    </>;
      },
    },
  ] as any[]);

  const reportStatusText = (data: string) => {
    if (data === 'manual') {
      return t('手动生成');
    }
    if (data === 'auto') {
      return t('自动生成');
    }
    return t('未开启');
  };
  const handleDelete = (data: StrategyModel) => {
    if (isSceneGlobalStrategy(data)) return;
    isShowDeleteDialog.value = true;
    deleteName.value = data.strategy_name;
    deleteId.value = Number(data.strategy_id);
  };
  const handleCopyName = () => {
    execCopy(deleteName.value, t('复制成功'));
  };
  const handleDeleteConfirm = () => {
    handleRemove(deleteId.value);
    isShowDeleteDialog.value = false;
    deleteName.value = '';
    deleteInputName.value = '';
  };
  const handleClose = () => {
    isShowDeleteDialog.value = false;
    deleteName.value = '';
    deleteInputName.value = '';
    deleteId.value = null;
  };
  const disabledMap: Record<string, string> = {
    strategy_id: 'strategy_id',
    strategy_name: 'strategy_name',
    risk_count: 'risk_count',
    tags: 'tags',
    status: 'status',
  };
  type StrategyColumnSettingField = {
    label: string;
    field: string;
    disabled: boolean;
  };
  const initSettings = () => ({
    fields: tableColumn.value.reduce((res: StrategyColumnSettingField[], item) => {
      if (item.field) {
        res.push({
          label: item.label(),
          field: item.field(),
          disabled: !!disabledMap[item.field()],
        });
      }
      return res;
    }, [] as StrategyColumnSettingField[]),
    checked: isPlatformList.value
      ? ['strategy_id', 'strategy_name', 'dispatch_scenes', 'risk_count', 'tags', 'status', 'updated_by', 'updated_at', 'report_status']
      : ['strategy_id', 'strategy_name', 'risk_count', 'tags', 'status', 'updated_by', 'updated_at', 'report_status'],
    showLineHeight: false,
  });
  const settings = computed(() => {
    const fresh = initSettings();
    const jsonStr = localStorage.getItem('audit-strategy-manage-list-setting');
    if (!jsonStr) {
      return fresh;
    }
    try {
      const jsonSetting = JSON.parse(jsonStr);
      const validFieldSet = new Set(fresh.fields.map((field: StrategyColumnSettingField) => field.field));
      const savedFields = (Array.isArray(jsonSetting.fields) ? jsonSetting.fields : [])
        .filter((item: { field: string }) => validFieldSet.has(item.field));
      const fieldSet = new Set(savedFields.map((item: { field: string }) => item.field));
      fresh.fields.forEach((field: StrategyColumnSettingField) => {
        if (!fieldSet.has(field.field)) {
          savedFields.push(field);
        }
      });
      const savedChecked = Array.isArray(jsonSetting.checked)
        ? jsonSetting.checked.filter((field: string) => validFieldSet.has(field))
        : fresh.checked;
      return {
        ...jsonSetting,
        fields: savedFields,
        checked: savedChecked,
        showLineHeight: false,
      };
    } catch (error) {
      console.error(error);
      return fresh;
    }
  });


  const {
    run: fetchGroupList,
    data: groupList,
  } = useRequest(NoticeGroupManageService.fetchGroupList, {
    defaultValue: {
      page: 1,
      num_pages: 1,
      results: [],
      total: 0,
    },
  });

  const {
    run: fetchSceneAll,
  } = useRequest(SceneManageService.fetchSceneAll, {
    defaultValue: [],
    manual: true,
    onSuccess: (data: Array<{ scene_id: number; name: string }>) => {
      const map: Record<string, string> = {};
      (data || []).forEach((item) => {
        map[String(item.scene_id)] = item.name;
      });
      sceneNameMap.value = map;
      refreshSearchData();
    },
  });

  const {
    run: retryStrategy,
  } = useRequest(StrategyManageService.retryStrategy, {
    defaultValue: null,
    onSuccess() {
      fetchData();
    },
  });


  // 获取策略新建权限：审计策略走 IAM check；全局策略走 my_role_permissions.manage_platform
  useRequest(async (): Promise<{
    fromRolePermission: boolean;
    manage_platform: boolean;
    create_strategy_v2: boolean;
  }> => {
    if (isPlatformStrategyRoute(route.name)) {
      const data = await RootManageService.getUserPermission();
      return {
        fromRolePermission: true,
        manage_platform: Boolean(data.manage_platform),
        create_strategy_v2: false,
      };
    }
    const data = await IamManageService.check({
      action_ids: 'create_strategy_v2',
      resources: getSceneSystemParams().scope_id,
    });
    return {
      fromRolePermission: false,
      manage_platform: false,
      create_strategy_v2: Boolean(data.create_strategy_v2),
    };
  }, {
    defaultValue: {
      fromRolePermission: false,
      create_strategy_v2: false,
      manage_platform: false,
    },
    manual: true,
    onSuccess: (data) => {
      if (data.fromRolePermission) {
        hasManagePlatform.value = Boolean(data.manage_platform);
        permissionCheckData.value = Boolean(data.manage_platform);
        return;
      }
      permissionCheckData.value = data.create_strategy_v2;
    },
  });
  // 获取标签列表
  const {
    run: fetchStrategyTags,
    data: labelList,
    error: strategyTagError,
  } = useRequest(StrategyManageService.fetchStrategyTags, {
    defaultParams: {
      page: 1,
      page_size: 1,
      ...getStrategyListScopeParams(route),
    },
    defaultValue: [],
    // manual: true,
    onSuccess: (data) => {
      data.forEach((item) => {
        strategyTagMap.value[item.tag_id] = item.tag_name;
      });
      strategyLabelList.value = data;
      strategyTagsLoaded.value = true;
    },
  });
  watch(strategyTagError, (failed) => {
    if (failed) {
      strategyTagsLoaded.value = true;
    }
  });
  // 获取版本信息
  useRequest(ControlManageService.fetchControlTypes, {
    defaultValue: [],
    defaultParams: {
      control_type_id: 'AIOps',
    },
    manual: true,
    onSuccess(data) {
      maxVersionMap.value = data.reduce((res, item) => {
        res[item.control_id] = item.versions[0].control_version;
        return res;
      }, {} as Record<string, number>);
    },
  });
  // 获取全部联表版本信息
  useRequest(LinkDataManageService.fetchLinkTableAll, {
    defaultValue: [],
    manual: true,
    defaultParams: getStrategyResourceSceneParams(route),
    onSuccess(data) {
      linkTableMaxVersionMap.value = data.reduce((res, item) => {
        res[item.uid] = item.version;
        return res;
      }, {} as Record<string, number>);
    },
  });
  const {
    run: fetchStrategyCommon,
  } = useRequest(StrategyManageService.fetchStrategyCommon, {
    defaultValue: new CommonDataModel(),
    onSuccess(data) {
      statusMap.value = data.strategy_status.reduce((res: Record<string, string>, item: {
        label: string;
        value: string
      }) => {
        res[item.value] = item.label;
        return res;
      }, {});
      refreshSearchData();
    },
  });

  // 启停
  const {
    run: fetchSwitchStrategy,
  } = useRequest(StrategyManageService.fetchSwitchStrategy, {
    defaultValue: {},
    onSuccess() {
      const { toggle, strategy_id: id } = switchStrategyParams.value;
      messageSuccess(toggle ? t('策略启用中，预计最长10分钟后开始正式运行') : t('策略停用中，预计最长2分钟后停用成功'));
      fetchData();
      switchSuccessMap.value[id] = true;
      strategyItem.value.status = toggle ? 'running' : 'disabled';
    },
  });

  // 删除
  const {
    run: remove,
  } = useRequest(StrategyManageService.remove, {
    defaultValue: {},
    onSuccess: () => {
      showDetail.value = false;
      listRef.value.refreshList();
      messageSuccess(t('删除成功'));
    },
  });
  // 获取状态
  const {
    run: fetchStrategyStatus,
  } = useRequest(StrategyManageService.fetchStrategyStatus, {
    defaultValue: {},
    onSuccess: (data) => {
      pendingStatusIdList.value = [];
      const listData = listRef.value.getListData();
      Object.keys(data).forEach((id) => {
        if (pendingStatusMap[data[id].status]) {
          pendingStatusIdList.value.push(Number(id));
        }
        const item = listData.find((item: StrategyModel) => `${item.strategy_id}` === `${id}`);
        if (item) {
          item.status = data[id].status;
          item.status_msg = data[id].status_msg;
        }
      });
      timeout = undefined;
      startPollingStatus();
    },
  });

  // 发起重试请求
  const retryRequest = (strategyId: number) => {
    recordPageParams();
    // retryIdMap.value[strategyId] = strategyId;
    retryStrategy({
      strategy_id: strategyId,
    });
  };
  // 搜索
  const handleSearch = (keyword: Array<any>) => {
    const search = {
      strategy_id: undefined,
      strategy_name: '',
      strategy_type: '',
      tag: '',
      status: '',
      report_status: '',
      bksec_enabled: '',
      dispatch_scene_id: '',
      updated_by: '',
    } as Record<string, any>;

    keyword.forEach((item: SearchKey, index) => {
      if (item.values) {
        const value = item.values.map(item => item.id).join(',');
        search[item.id] = value;
      } else {
        // 默认输入字段后匹配策略名称
        const list = search.strategy_name.split(',').filter((item: string) => !!item);
        list.push(item.id);
        _.uniq(list);
        search.strategy_name = list.join(',');
        searchKey.value[index] = ({ id: 'strategy_name', name: t('策略名称'), values: [{ id: item.id, name: item.id }] });
      }
    });
    // 对列表的filter重新赋值；BKSEC 工单与搜索条件保持同一组勾选
    const bksecChecked = String(search.bksec_enabled || '')
      .split(',')
      .map(item => item.trim())
      .filter(item => item === 'true' || item === 'false');
    tableColumn.value.forEach((column) => {
      if (column.filter && Array.isArray(column.filter.checked)) {
        const field = column.field?.();
        if (field === 'bksec_enabled') {
          column.filter.checked.splice(0, column.filter.checked.length, ...bksecChecked);
          return;
        }
        // eslint-disable-next-line no-param-reassign
        column.filter.checked.length = 0;
      }
    });

    if (search.tag) {
      renderLabelRef.value.setLabel(search.tag);
      leftLabelFilterCondition.value = search.tag;
    } else {
      renderLabelRef.value.resetAllLabel();
      leftLabelFilterCondition.value = '';
    }
    listRef.value.fetchData(search);
  };

  const handleSettingChange = (setting: ISettings) => {
    localStorage.setItem('audit-strategy-manage-list-setting', JSON.stringify(setting));
  };
  // 判断是否是新建数据
  const isNewData = (data: StrategyModel) => {
    const time = new Date(data.created_at).getTime();
    const now = new Date().getTime();
    const diff = Math.abs(now - time);
    const isNew = diff < (5 * 60 * 1000);
    return isNew;
  };
  // 将新建的tr高亮（仅在首次加载时生效，刷新/切换场景后不再高亮）
  const setNewCreateTrHighlight = (index: number, isNew : boolean) => {
    const domList = document.querySelectorAll(`.audit-highlight-table .bk-table-body tbody tr:nth-child(${index + 1}) td`);
    if (domList) {
      domList.forEach((dom) => {
        const el = dom as HTMLElement;
        el.style.background = isNew ? '#f2fff4' : '';
      });
    }
  };
  // 是否应该高亮新建行（首次进入页面时为true，场景切换后设为false）
  const shouldHighlightNewRow = ref(true);
  // 复制分享链接
  const handleCopyLink = () => {
    replaceSearchParams({ strategy_id: strategyItem.value.strategy_id });
    const route = window.location.href;
    execCopy(route, t('复制成功'));
  };

  // 获取策略详情（仅点击策略名称时调用）
  let detailRequestSeq = 0;
  const loadStrategyDetail = (strategyId: number) => {
    const id = Number(strategyId);
    if (!id) return;
    detailRequestSeq += 1;
    const currentSeq = detailRequestSeq;
    detailLoading.value = true;
    StrategyManageService.fetchStrategyInfo({ strategy_id: id })
      .then((data) => {
        if (currentSeq !== detailRequestSeq) return;
        const preservedPermission = strategyItem.value?.permission;
        const model = data instanceof StrategyModel ? data : new StrategyModel(data);
        if (!model.permission && preservedPermission) {
          model.permission = preservedPermission;
        }
        strategyItem.value = model;
      })
      .catch(() => undefined)
      .finally(() => {
        if (currentSeq === detailRequestSeq) {
          detailLoading.value = false;
        }
      });
  };

  watch(showDetail, (visible) => {
    if (!visible) {
      detailRequestSeq += 1;
      detailLoading.value = false;
      currentDetailTab.value = 'riskDetection';
    }
  });

  const handleDetailBeforeClose = () => Promise.resolve(true);

  // 详情
  const handleDetail = (data: StrategyModel) => {
    if (data.isDraft) {
      handleEdit(data);
      return;
    }
    const strategyId = Number(data?.strategy_id);
    if (!strategyId) return;
    recordPageParams();
    strategyItem.value = data;
    showDetail.value = true;
    loadStrategyDetail(strategyId);
  };

  // 运行记录
  const handleRecord = (data: StrategyModel) => {
    if (data.isDraft) return;
    strategyItem.value = data;
    showRecords.value = true;
  };

  // 新建
  const handleCreate = () => {
    removePageParams();
    router.push({
      name: strategyRoutes.create,
    });
  };

  const tabToStepMap: Record<
    'riskDetection' | 'riskDiscoveryRules' | 'riskDisplay' | 'eventReport' | 'bksecTicket' | 'riskOther',
    number
  > = {
    riskDetection: 1,
    riskDiscoveryRules: 2,
    riskDisplay: 3,
    eventReport: 4,
    bksecTicket: 5,
    riskOther: 5,
  };

  const handleDetailTabChange = (tab: string) => {
    if (tabToStepMap[tab as keyof typeof tabToStepMap]) {
      currentDetailTab.value = tab as keyof typeof tabToStepMap;
    }
  };

  // 编辑
  const handleEdit = (data: StrategyModel, options?: { fromDetail?: boolean }) => {
    if (isSceneGlobalStrategy(data) || data.isPending || isModelStrategy(data.strategy_type)) return;
    recordPageParams();
    // 列表入口始终从第 1 步进入；详情侧栏编辑才跟随当前查看的 tab
    const step = options?.fromDetail
      ? (tabToStepMap[currentDetailTab.value] || 1)
      : 1;
    router.push({
      name: strategyRoutes.edit,
      params: {
        id: data.strategy_id,
      },
      query: {
        step,
      },
    });
  };

  // 克隆
  const handleClone = (data: StrategyModel) => {
    if (isSceneGlobalStrategy(data)
      || data.isDraft
      || data.isPending
      || pendingStatusIdList.value.includes(data.strategy_id)
      || isModelStrategy(data.strategy_type)) return;
    recordPageParams();
    router.push({
      name: strategyRoutes.clone,
      params: {
        id: data.strategy_id,
      },
    });
  };

  const handleLeftWidth = (showLabel: boolean) => {
    styles.value = showLabel ? { left: '240px' } : { left: '0' };
  };


  // 筛选过滤
  const handleColumnFilter = (checkedObj: Record<string, any>) => {
    const checkField = checkedObj.column.field();
    // const { index } = checkedObj;
    const value = checkedObj.checked.join(',');
    // tableColumn.value.forEach((column, colIndex) => {
    //   if (column.filter && Array.isArray(column.filter.checked) && index !== colIndex) {
    //     // eslint-disable-next-line no-param-reassign
    //     column.filter.checked.length = 0;
    //   }
    // });
    listRef.value.fetchData({
      [checkField]: value,
    });
    const findObj = searchKey.value.find(item => item.id === checkField);
    const nameList = value.split(',') as string[];
    if (value && checkField === 'status') {
      if (findObj) {
        findObj.values = [{
          id: value,
          name:
            nameList.map(nameItem => initStatusFilterList?.find(cItem => cItem.value === nameItem)?.text || nameItem).join(','),
        }];
      } else {
        searchKey.value.push({
          id: 'status',
          name: t('状态'),
          values: [{
            id: value,
            name:
              nameList.map(nameItem => initStatusFilterList?.find(cItem => cItem.value === nameItem)?.text || nameItem).join(','),
          }],
        });
      }
    } else if (value && checkField === 'bksec_enabled') {
      if (findObj) {
        findObj.values = [{
          id: value,
          name: nameList.map(nameItem => initBksecFilterList
            .find(cItem => cItem.value === nameItem)?.text || nameItem).join(','),
        }];
      } else {
        searchKey.value.push({
          id: 'bksec_enabled',
          name: t('BKSEC工单'),
          values: [{
            id: value,
            name: nameList.map(nameItem => initBksecFilterList
              .find(cItem => cItem.value === nameItem)?.text || nameItem).join(','),
          }],
        });
      }
    } else if (value && checkField === 'report_status') {
      if (findObj) {
        findObj.values = [{
          id: value,
          name:
            nameList.map(nameItem => initReportStatusFilterList?.find(cItem => cItem.value === nameItem)?.text || nameItem).join(','),
        }];
      } else {
        searchKey.value.push({
          id: 'report_status',
          name: t('事件调查报告'),
          values: [{
            id: value,
            name:
              nameList.map(nameItem => initReportStatusFilterList?.find(cItem => cItem.value === nameItem)?.text || nameItem).join(','),
          }],
        });
      }
    } else {
      searchKey.value = [];
    }
  };
  // 清空搜索
  const handleClearSearch = () => {
    const search = {
      strategy_id: undefined,
      strategy_name: '',
      strategy_type: '',
      tag: '',
      status: '',
      report_status: '',
      bksec_enabled: '',
      dispatch_scene_id: '',
      updated_by: '',
    } as Record<string, any>;
    searchKey.value = [];
    renderLabelRef.value.resetAllLabel();
    leftLabelFilterCondition.value = '';

    tableColumn.value.forEach((column) => {
      if (column.filter && Array.isArray(column.filter.checked)) {
        // eslint-disable-next-line no-param-reassign
        column.filter.checked.length = 0;
      }
    });

    listRef.value.fetchData({
      ...search,
    });
  };
  // 启停
  const handleChange = (data: StrategyModel) => {
    if (data.isDraft || isSceneGlobalStrategy(data)) {
      return Promise.resolve();
    }
    const { status } = data;
    switchSuccessMap.value[data.strategy_id] = false;
    switchStrategyParams.value = {
      strategy_id: data.strategy_id,
      toggle: status !== 'running',
    };
    recordPageParams();
    return fetchSwitchStrategy(switchStrategyParams.value)
      .then(() => {
        if (switchSuccessMap.value[data.strategy_id]) return;
        messageError(status !== 'running' ? t('策略启用失败') : t('策略停用失败'));
      });
  };
  // 删除
  const handleRemove = (id: number) => remove({
    id,
  });
  // 选中左侧label 过滤表格
  const handleChecked = (name: string) => {
    searchKey.value = [];
    leftLabelFilterCondition.value = name;
    if (name) {
      searchKey.value.push({
        id: 'tag',
        name,
        values: [{
          id: name,
          name: strategyLabelList.value.find(cItem => cItem.tag_id === name)?.tag_name || name,
        }],
      });
    }
    listRef.value.fetchData({ tag: name });
  };
  let isRequest = false;
  let initialListFetchScheduled = false;
  const handleRequestSuccess = (data: Strategy) => {
    hasListLoadedOnce.value = true;
    // 先检验策略列表权限再获取通知组；全局策略不传场景 id
    if (!groupList.value.results.length) {
      fetchGroupList(isPlatformList.value
        ? { scene_id: null, page: 1, page_size: 1000 }
        : { page: 1, page_size: 1000 });
    }
    if (!isRequest) {
      Promise.all([fetchStrategyTags(getStrategyListScopeParams(route)), fetchStrategyCommon()]).then(() => {
        refreshSearchData();
        setSearchKey();
      });
      isRequest = true;
    }

    pendingStatusIdList.value = data.results
      .filter(item => item.isPending)
      .map(item => item.strategy_id);

    // 如果有pending状态就开始轮询
    startPollingStatus();

    total.value = data.total > total.value ? data.total : total.value;

    if (!strategyLabelList.value.length) {
      strategyLabelList.value = labelList.value;
    }

    // 仅在首次加载时高亮新建行，刷新/场景切换后不再高亮
    if (shouldHighlightNewRow.value) {
      setTimeout(() => {
        data.results.forEach((item, index) => {
          const isNew = isNewData(item);
          setNewCreateTrHighlight(index, isNew);
        });
      }, 1000);
      shouldHighlightNewRow.value = false;
    }
  };

  const startPollingStatus = () => {
    clearTimeout(timeout);
    if (pendingStatusIdList.value.length) {
      timeout = setTimeout(() => {
        fetchStrategyStatus({
          strategy_ids: pendingStatusIdList.value.join(','),
        });
      }, 5000);
    }
  };
  const setSearchKey = () => {
    let hasKey = false;
    searchKey.value = [];
    const params = getSearchParams();
    const recordParams = getRecordPageParams();
    searchData.value.forEach((item) => {
      const { id, name } = item;
      if (!params[id] && (!recordParams || !recordParams[id])) return;
      const content = params[id] || recordParams[id];
      const nameList = content.split(',') as string[];

      searchKey.value.push({
        id,
        name,
        values: [{
          id: content,
          name: nameList.map(nameItem => item.children?.find(cItem => cItem.id === nameItem)?.name || nameItem).join(','),
        }],
      });
      if (id === 'tag') {
        renderLabelRef.value.setLabel(content);
        leftLabelFilterCondition.value = content;
      }
      hasKey = true;
    });
    return hasKey;
  };
  const fetchData = () => {
    // 预先记录作用域，避免 scene:change 与首屏 fetch 并发触发双请求
    lastFetchedScopeId.value = getScopeKey();
    initialListFetchScheduled = true;
    // 清理 URL/缓存中残留的非法排序（如已移除的 scene_id 字段）
    const urlParams = getSearchParams();
    const sortableFields = new Set(['strategy_id', 'risk_count', 'updated_at']);
    if (urlParams.order_field && !sortableFields.has(String(urlParams.order_field))) {
      const nextParams = { ...urlParams };
      delete nextParams.order_field;
      delete nextParams.order_type;
      delete nextParams.sort;
      replaceSearchParams(nextParams);
    }

    const hasKey = setSearchKey();
    // 标签与列表并行加载：列表不再依赖标签接口成功，避免标签失败时列表不渲染
    void fetchStrategyTags(getStrategyListScopeParams(route));
    const tryFetch = (retry = 0) => {
      if (!listRef.value) {
        if (retry < 5) {
          nextTick(() => tryFetch(retry + 1));
        }
        return;
      }
      if (hasKey) {
        handleSearch(searchKey.value);
      } else {
        listRef.value.fetchData();
      }
    };
    nextTick(() => tryFetch());
  };
  const handlFetchData = () => {
    if (pendingBksecInitialFetch && !bksecFeatureLoaded.value) {
      return;
    }
    const currentScopeKey = getScopeKey();
    // 深链场景：URL 已携带 strategy_id 等筛选条件时，首屏的 fetchData() 会立刻触发筛选请求；
    // 若此刻收到 scene:change 事件，handlFetchData 里调用无筛选的 listRef.fetchData() 会把筛选冲掉。
    // 因此在“尚未首次加载成功”阶段，若存在 URL 筛选参数则直接跳过。
    const urlSearch = getSearchParams();
    const hasUrlStrategyFilter = Boolean(urlSearch.strategy_id
      || urlSearch.strategy_name
      || urlSearch.strategy_type
      || urlSearch.tag
      || urlSearch.status
      || urlSearch.report_status
      || urlSearch.bksec_enabled
      || urlSearch.dispatch_scene_id
      || urlSearch.updated_by);
    if (hasUrlStrategyFilter && !hasListLoadedOnce.value) {
      return;
    }
    const isSceneChanged = lastFetchedScopeId.value !== null
      && currentScopeKey !== lastFetchedScopeId.value;
    if (
      !isSceneChanged
      && initialListFetchScheduled
      && lastFetchedScopeId.value !== null
      && currentScopeKey === lastFetchedScopeId.value
    ) {
      return;
    }

    total.value = 0;
    hasListLoadedOnce.value = false;
    groupList.value.results = [];
    isRequest = false;
    shouldHighlightNewRow.value = false; // 场景切换后不再高亮新建行

    // 真正切换场景：清空搜索/筛选/排序，避免旧场景参数带到新场景
    if (isSceneChanged) {
      initialListFetchScheduled = false;
      syncSceneContextToUrl(getSceneContextQuery());
      router.replace({ query: getQueryFromLocation() }).catch(() => {});
      searchKey.value = [];
      renderLabelRef.value?.resetAllLabel();
      leftLabelFilterCondition.value = '';
      tableColumn.value.forEach((column) => {
        if (column.filter && Array.isArray(column.filter.checked)) {
          // eslint-disable-next-line no-param-reassign
          column.filter.checked.length = 0;
        }
        if (column.sort) {
          // eslint-disable-next-line no-param-reassign
          column.sort = 'custom';
        }
      });
      listRef.value?.resetFetchData();
      return;
    }

    listRef.value?.fetchData();
  };
  // 页面刷新前标记，刷新后不再高亮
  const handleBeforeUnload = () => {
    sessionStorage.setItem('audit-strategy-page-reloaded', '1');
  };
  window.addEventListener('beforeunload', handleBeforeUnload);

  watch(
    () => route.name,
    () => {
      syncPlatformTableColumns();
      refreshSearchData();
      if (isPlatformList.value) {
        fetchSceneAll({ status: 'enabled' });
      }
    },
  );

  watch(showBksecColumn, () => {
    syncBksecTableColumn();
    refreshSearchData();
  });

  onMounted(() => {
    isListActive = true;
    const mountedRouteName = route.name;
    const mountedScopeKey = getScopeKey();
    // 如果是页面刷新，则不高亮新建行
    if (sessionStorage.getItem('audit-strategy-page-reloaded')) {
      sessionStorage.removeItem('audit-strategy-page-reloaded');
      shouldHighlightNewRow.value = false;
    }
    syncPlatformTableColumns();
    syncBksecTableColumn();
    const initialSearch = getSearchParams();
    const initialRecord = getRecordPageParams();
    const waitForBksecFeature = Boolean(initialSearch.bksec_enabled || initialRecord?.bksec_enabled);
    pendingBksecInitialFetch = waitForBksecFeature;

    if (isPlatformList.value) {
      fetchSceneAll({ status: 'enabled' });
    }
    // 立即注册监听，避免场景选择器在首屏解析场景时漏接事件导致空列表
    onEvent('scene:change', handlFetchData);

    BksecManageService.fetchFeature()
      .then((data) => {
        if (!isListActive) return;
        bksecFeatureEnabled.value = !!data?.enabled;
      })
      .catch(() => {
        if (!isListActive) return;
        bksecFeatureEnabled.value = false;
      })
      .finally(() => {
        pendingBksecInitialFetch = false;
        if (!isListActive || route.name !== mountedRouteName) {
          return;
        }
        bksecFeatureLoaded.value = true;
        syncBksecTableColumn();
        refreshSearchData();
        if (!showBksecColumn.value && getSearchParams().bksec_enabled) {
          const nextParams = { ...getSearchParams() };
          delete nextParams.bksec_enabled;
          replaceSearchParams(nextParams);
        }
        if (waitForBksecFeature && getScopeKey() === mountedScopeKey) {
          fetchData();
        }
      });

    if (!waitForBksecFeature) {
      fetchData();
    }
  });
  onUnmounted(() => {
    isListActive = false;
    pendingBksecInitialFetch = false;
    off('scene:change', handlFetchData);
    window.removeEventListener('beforeunload', handleBeforeUnload);
    if (hoveredRiskJumpLeaveTimer !== undefined) {
      window.clearTimeout(hoveredRiskJumpLeaveTimer);
    }
  });
  onBeforeRouteLeave(() => {
    isListActive = false;
    pendingBksecInitialFetch = false;
    clearTimeout(timeout);
  });


</script>
<style lang="postcss">
.table-new-tip {
  height: 14px;
  flex-shrink: 0;
  margin-left: 0;
}

.strategy-name-cell {
  display: inline-flex;
  flex-wrap: nowrap;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  min-width: 0;
  vertical-align: top;
}

.strategy-name-link {
  flex: 0 1 auto;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;

  :deep(.show-tooltips-text) {
    display: block;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
}

.strategy-name-tags {
  display: inline-flex;
  flex-wrap: nowrap;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

:deep(.strategy-name-global-tag.bk-tag) {
  flex-shrink: 0;
  margin: 0;
  color: #63656e;
  background-color: #f0f1f5;
  border: none;

  &:hover {
    color: #63656e;
    background-color: #f0f1f5;
  }
}

.mr4 {
  margin-right: 4px;
}

.bk-popper {
  max-width: 1000px;
}

.strategy-manage-anchor {
  /* 铺满导航内容区（含被抵消的内边距），不再用 100vh 硬算，避免高出滚动容器 */
  position: absolute;
  inset: 0;
  overflow: hidden;
}

.strategy-manage {
  display: flex;
  height: 100%;

    :deep(.audit-highlight-table .bk-table-body td .cell:has(.strategy-name-cell)) {
      overflow: hidden;
      white-space: nowrap;
    }

  .audit-highlight-table .bk-table thead th {
    border-right-color: transparent;
  }

  .audit-highlight-table .bk-table .bk-table-body table tbody tr td {
    border-right-color: transparent;
  }

  /* 悬停只消掉上边和右边的白线，下边 #dcdee5 分隔线保留 */
  .audit-highlight-table .bk-table .bk-table-body table tbody tr.hover-highlight:hover td:not(.empty-cell) {
    border-top-color: transparent;
    border-right-color: transparent;
    background-clip: border-box;
  }

  .audit-highlight-table .bk-table colgroup col {
    background: transparent;
  }

  .audit-highlight-table .bk-table-head table,
  .audit-highlight-table .bk-table-body table {
    width: 100%;
    min-width: 100%;
  }

  .audit-highlight-table .bk-table-head .table-head-settings {
    right: 0;
    z-index: 4;
    border-radius: 0;
    background-color: #fafbfd;
    box-shadow: -6px 0 0 0 #fafbfd;
  }

  .edit-badge {
    .bk-badge.pinned.top-right {
      top: 13px;
    }
  }

  .strategy-enable-switch {
    margin-left: 5px;
  }

  .strategy-manage-list {
    position: absolute;
    top: 0;
    right: 0;
    bottom: 0;
    display: flex;
    flex-direction: column;
    padding: 24px;
    overflow: hidden;
    background-color: white;
    box-shadow: 0 1px 2px 0 rgb(0 0 0 / 16%);

    .action-header {
      display: flex;
      flex-shrink: 0;
      margin-bottom: 20px;

      .search-input {
        width: 720px;
        margin-left: auto;
      }
    }

    :deep(.audit-render-list) {
      flex: 1;
      min-height: 0;
      overflow: hidden;
    }

    .bk-button.is-disabled {
      color: #c4c6cc;
      cursor: not-allowed;
    }

    .label-box {
      display: inline-block;
      height: 23px;
      padding: 0 10px;
      margin-right: 4px;
      line-height: 22px;
      text-align: center;
      background-color: #f0f1f5;
      border-radius: 2px;
    }

    .notice-box .bk-tag {
      height: 23px;
      max-width: 220px;
      padding: 0 10px;
      margin-right: 4px;
      overflow: hidden;
      line-height: 22px;
      text-align: center;
      text-overflow: ellipsis;
      white-space: nowrap;
      background: #fafbfd;
      border: 1px solid rgb(151 155 165 / 30%);
      border-radius: 2px;
    }
  }
}

.operation-records {
  display: none;
  flex: none;
  margin-left: 4px;
  color: #3a84ff;
  cursor: pointer;
}

.strategy-status {
  display: inline-flex;
  align-items: center;
  max-width: 100%;
  gap: 4px;
  font-size: var(--audit-font-size-sm);
  line-height: var(--audit-line-height-sm);
  white-space: nowrap;
}

.strategy-status-dot {
  flex: none;
  width: 12px;
  height: 12px;
  font-size: 12px;
}

.strategy-status-text.is-dashed {
  line-height: var(--audit-line-height-sm);
  border-bottom: 1px dashed var(--audit-neutral-text-02);
  cursor: pointer;
}

.strategy-status-retry {
  display: inline-flex;
  flex: none;
  padding: 0;
  font-size: 16px;
  line-height: 1;
  color: #3a84ff;
  cursor: pointer;
  background: transparent;
  border: 0;
}

.strategy-status-retry.is-disabled {
  color: #c4c6cc;
  cursor: not-allowed;
}

.strategy-status-tip {
  max-width: 320px;
  line-height: 20px;
  word-break: break-all;
  white-space: normal;
}

.strategy-status-tip-body {
  max-height: 240px;
  margin-right: -10px;
  padding-right: 8px;
  overflow-x: hidden;
  overflow-y: auto;
  word-break: break-all;
  white-space: normal;
  scrollbar-width: thin;
  scrollbar-color: rgba(255, 255, 255, 0.45) transparent;
}

.strategy-status-tip-body::-webkit-scrollbar {
  width: 6px;
}

.strategy-status-tip-body::-webkit-scrollbar-thumb {
  background: rgba(255, 255, 255, 0.45);
  border-radius: 3px;
}

.strategy-status-tip-body::-webkit-scrollbar-track {
  background: transparent;
}

:deep(.hover-highlight:hover) .operation-records {
  display: inline-block;
}

.strategy-operation-dropdown-pop {
  z-index: 2000 !important;
}

.strategy-operation-item.bk-button.is-text {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 100%;
  height: 32px;
  margin: 0;
  line-height: 32px;
  pointer-events: none;
}

.strategy-operation-item.bk-button .bk-button-text {
  line-height: 32px;
}

.strategy-risk-count-link {
  display: inline-flex;
  align-items: center;
  color: #3a84ff;
  cursor: pointer;
}

.strategy-risk-count-cell {
  display: inline-flex;
  align-items: center;
  color: #313238;
  cursor: default;
}

.strategy-risk-count-text {
  color: #313238;
}

.strategy-risk-count-text.is-clickable {
  cursor: pointer;
}

.strategy-risk-count-jump-trigger {
  display: inline-flex;
  align-items: center;
}

.strategy-risk-count-jump {
  display: inline-flex;
  align-items: center;
  width: 18px;
  margin-left: 4px;
  cursor: pointer;
  visibility: hidden;
}

.strategy-risk-count-jump-icon {
  font-size: 14px;
  color: #3a84ff;
}

.strategy-risk-count-cell:hover .strategy-risk-count-jump,
.strategy-risk-count-cell.is-row-hover .strategy-risk-count-jump,
.strategy-risk-count-cell.is-popover-active .strategy-risk-count-jump {
  visibility: visible;
}

.strategy-risk-jump-scope-popover.bk-popover.bk-pop2-content {
  width: 240px !important;
  max-width: 240px !important;
  min-width: 240px !important;
  height: auto !important;
  padding: 0;
  overflow: hidden;
}

.strategy-risk-jump-scope-popover.bk-popover.bk-pop2-content .bk-popover-content {
  height: auto !important;
  max-height: none !important;
  overflow: hidden !important;
}

.strategy-risk-jump-scope-popover .jump-scope-loading,
.strategy-risk-jump-scope-popover .jump-scope-loading .bk-loading-wrapper {
  min-height: 0 !important;
  height: auto !important;
}

.alert-icon {
  position: absolute;
  top: 0;
  left: 50%;
  font-size: 42px;
  transform: translate(-50%, -50%)
}

.strategy-delete-title {
  margin-top: 20px;
  font-size: 20px;
  line-height: 32px;
  letter-spacing: 0;
  color: #313238;
  text-align: center;
}

.strategy-delete-title-tips {
  width: 416px;
  height: 46px;
  margin: 0 auto;
  margin-top: 20px;
  margin-bottom: 20px;
  font-size: 12px;
  color: #63656e;
  text-align: center;
  overflow-wrap: break-word;
  background: #f5f6fa;
  border-radius: 2px;

  .red-text {
    color: #ea3636;
  }
}

.strategy-delete-title-tips-zh {
  line-height: 46px;

}

.strategy-manage-content {
  width: 416px;
  padding-bottom: 10px;
  font-size: 14px;
  color: #333;
  text-align: center;

  .strategy-manage-content-text {
    font-weight: 700;
    cursor: pointer;
  }
}

.strategy-detail-wrap {
  display: flex;
  height: 100%;
  min-height: 0;
  overflow: hidden;
  flex: 1;
  flex-direction: column;
  background: #fff;

  .strategy-detail {
    flex: 1;
    min-height: 0;
  }
}

.strategy-detail-sideslider .bk-modal-content {
  display: flex;
  overflow: hidden !important;
  flex-direction: column;
}

.strategy-detail-sideslider .bk-modal-content > div {
  display: flex !important;
  height: 100%;
  min-height: 0;
  overflow: hidden;
  flex: 1;
  flex-direction: column;
}

.strategy-detail-sideslider .bk-sideslider-content,
.strategy-detail-sideslider .audit-sideslider-content {
  display: flex;
  height: 100%;
  min-height: 0;
  overflow: hidden;
  flex: 1;
  flex-direction: column;
}

</style>

