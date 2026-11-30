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
    ref="rootRef"
    class="audit-tdesign-list"
    :class="[{ 'is-loading': isLoading && !showSkeleton }]">
    <table-skeleton
      v-if="showSkeleton"
      :columns="skeletonColumns"
      :row-count="skeletonRowCount"
      row-size="medium"
      :style="skeletonBoxStyle" />
    <bk-loading
      v-show="!showSkeleton"
      :loading="useSkeleton ? false : isLoading"
      style="z-index: 1999;">
      <div
        v-if="settings.length > 0"
        class="setings">
        <bk-popover
          ref="popoverRef"
          placement="bottom-end"
          theme="light"
          trigger="click"
          width="500"
          @show="handlePopoverShow">
          <template #content>
            <div class="column-popover">
              <div class="column-popover-header">
                <div class="column-popover-title">
                  {{ t('表格设置') }}
                </div>
                <bk-button
                  class="column-popover-close"
                  text
                  @click="closeColumnPopover">
                  <audit-icon type="close" />
                </bk-button>
              </div>
              <div class="column-popover-section">
                <div class="column-popover-section-header">
                  <div class="column-popover-section-title">
                    {{ t('字段显示设置') }}
                  </div>
                  <bk-checkbox
                    :model-value="isCheckAll"
                    @change="handleCheckAllChange">
                    {{ t('全选') }}
                  </bk-checkbox>
                </div>
                <bk-checkbox-group
                  :model-value="tempVisibleColumnKeys"
                  @change="handleTempKeysChange">
                  <div class="column-popover-grid">
                    <bk-checkbox
                      v-for="col in allColumnKeys"
                      :key="col"
                      class="column-popover-grid-item"
                      :disabled="isLockedColumn(col)"
                      :label="col">
                      {{ columnTitleForKey(col) }}
                    </bk-checkbox>
                  </div>
                </bk-checkbox-group>
              </div>
              <div class="column-popover-footer">
                <bk-button
                  size="small"
                  theme="primary"
                  @click="handleColumnConfirm">
                  {{ t('确认') }}
                </bk-button>
                <bk-button
                  class="column-cancel"
                  size="small"
                  @click="handleColumnCancel">
                  {{ t('取消') }}
                </bk-button>
              </div>
            </div>
          </template>
          <audit-icon
            class="setting-btn-icon"
            type="setting" />
        </bk-popover>
      </div>
      <div
        :ref="enableCrossPageSelect ? bindTableAreaRef : undefined"
        :class="{
          'tdesign-list-table-area': enableCrossPageSelect,
          'has-select-banner': enableCrossPageSelect && showSelectAllBanner,
        }">
        <div
          v-if="enableCrossPageSelect && showSelectAllBanner"
          class="tdesign-list-select-banner-bar"
          :style="{
            top: `${selectBannerTop}px`,
            height: `${selectBannerHeight}px`,
          }"
          @click.stop
          @mousedown.stop>
          <span>{{ selectBannerText }}</span>
          <span
            class="tdesign-list-select-banner-clear"
            @click="clearAllSelection">
            {{ t('清除所有勾选') }}
          </span>
        </div>
        <primary-table
          ref="tableRef"
          v-model:filter-value="tableFilterValue"
          :active-row-keys="[]"
          active-row-type="multiple"
          :bordered="border"
          class="tdesign-list"
          :columns="tableColumns"
          :data="tableData"
          :filter-row="hideFilterResultRow ? null : undefined"
          :first-full-row="enableCrossPageSelect ? selectAllBanner : undefined"
          :height="height"
          hover
          :max-height="effectiveTableMaxHeight"
          reserve-selected-row-on-paginate
          :row-class-name="rowClassName"
          :row-key="rowKey as any"
          :selected-row-keys="selectedRowKeys"
          v-bind="$attrs"
          :multiple-sort="allowMultipleSort"
          :sort="tableSort"
          @filter-change="handleFilterChange"
          @select-change="handleSelectChange"
          @sort-change="handleSortChange"
          @update:selected-row-keys="handleSelectedRowKeysUpdate">
          <template
            v-for="(slotData, name) in $slots"
            #[name]="slotProps">
            <slot
              :name="name"
              v-bind="slotProps" />
          </template>
          <template #filterRow>
            <div class="t-table__filter-result tdesign-list-filter-result">
              <span>{{ tableFilterResultText }}</span>
              <bk-button
                text
                theme="primary"
                @click="handleClearAllTableFilters">
                {{ t('清空筛选') }}
              </bk-button>
            </div>
          </template>
          <template #empty>
            <slot
              v-if="slot.empty"
              name="empty" />
            <bk-exception
              v-else-if="isSearching && needEmptySearchTip"
              scene="part"
              style="height: 280px;padding-top: 40px;"
              type="search-empty">
              <div>
                <div style="color: var(--bk-theme-text-default);">
                  {{ t('搜索结果为空') }}
                </div>
                <div
                  v-if="!isNeedHideClearSearchTip"
                  style="margin-top: 8px; color: var(--bk-theme-text-weak);">
                  {{ t('可以尝试调整关键词') }} {{ t('或') }}
                  <bk-button
                    text
                    theme="primary"
                    @click="handleClearSearch">
                    {{ t('清空搜索条件') }}
                  </bk-button>
                </div>
              </div>
            </bk-exception>
            <bk-exception
              v-else
              scene="part"
              style="height: 280px;padding-top: 40px;color: var(--bk-theme-text-default);"
              type="empty">
              {{ t('暂无数据') }}
            </bk-exception>
          </template>
        </primary-table>
      </div>
      <div
        v-if="pagination.count > 0"
        class="tdesign-list-pagination">
        <bk-pagination
          v-model="pagination.current"
          :align="pagination.align"
          :count="pagination.count"
          :layout="pagination.layout"
          :limit="pagination.limit"
          :limit-list="pagination.limitList"
          location="left"
          @change="handlePageChange"
          @limit-change="handlePageLimitChange" />
      </div>
    </bk-loading>
  </div>
</template>
<script setup lang='tsx'>
  import {
    computed,
    nextTick,
    onBeforeUnmount,
    onMounted,
    reactive,
    type ComponentPublicInstance,
    type Ref,
    ref,
    useAttrs,
    useSlots,
    watch,
  } from 'vue';
  import { useI18n } from 'vue-i18n';

  import useEventBus from '@hooks/use-event-bus';
  import useRecordPage from '@hooks/use-record-page';
  import useRequest from '@hooks/use-request';
  import {
    normalizeRiskListExportFilters,
    type RiskExportFilters,
  } from '@hooks/use-risk-export-types';
  import useUrlSearch from '@hooks/use-url-search';

  import { useCrossPageSelect } from './hooks/use-cross-page-select';

  import { PrimaryTable } from '@blueking/tdesign-ui';

  import TableSkeleton from '@components/table-skeleton/index.vue';

  import {
    getOffset,
    isPageReload,
  } from '@utils/assist';
  import type { IRequestResponsePaginationData } from '@utils/request';

  import { getSceneSystemParams, isSceneSelectorSentinelId } from '@/utils/assist/scene-system-params';

  export interface IPagination {
    count: number;
    current: number;
    limit: number;
    limitList: Array<number>;
    align: string,
    layout: Array<string>;
    location: string;
  }

  interface Props {
    columns: any[],
    reverseSortFields?: Array<string>, // 颠倒排序的字段数组
    secondarySortField?: string, // 次级排序字段
    dataSource: (params: any) => Promise<IRequestResponsePaginationData<any>>,
    paginationValidator?: (pagination: IPagination) => boolean,
    isNeedHideClearSearchTip?: boolean,
    border?: boolean,
    needEmptySearchTip?: boolean,
    /** 列筛选结果为 0 时不展示筛选条，改用搜索空态 */
    hideFilterRowWhenEmpty?: boolean,
    height?: number | string,
    noUseRresults?: boolean;
    settings?: any[];
    rowKey?: string | ((row: any) => string | number);
    rowClassName?: string | ((row: Record<string, any>) => string);
    /** 表格最大高度，传入时优先使用，不传则使用内部计算值 */
    tableMaxHeight?: number | string;
    /** 搜索参数（含 event_filters 等），排序时合并以保留其他参数 */
    searchParams?: Record<string, any>;
    isNeedSceneParams?: boolean;
    // 是否需要场景ID
    isNeedSceneId?: boolean,
    sceneIdKey?: string,
    /** 是否允许多列同时排序（按住 Ctrl/Shift 点击多个列头），默认 false */
    allowMultipleSort?: boolean,
    /** 是否启用跨页全选模式（表头本页全选/跨页全选、选中提示条）；默认 false，使用 TDesign 内置多选 */
    enableCrossPageSelect?: boolean,
    /** 是否持久化表头筛选（离开页面后返回时恢复），默认开启 */
    persistTableFilters?: boolean,
    /** 表头筛选 sessionStorage 键后缀，默认使用 pathname */
    tableFilterPersistKey?: string,
    /** 用表格骨架替代 bk-loading，默认关闭 */
    useSkeleton?: boolean,
    /** 按视口计算最大高度和每页条数。侧滑等固定容器传 false，避免表头被撑出空白 */
    fitViewportHeight?: boolean,
    /** 为 true 时不从 URL 读参数，也不把列表参数写回 URL */
    disableUrlSync?: boolean,
    /** 分页每页条数选项；不传则用组件默认 */
    limitList?: number[],
    /** 每页条数上限，与后端 page_size 校验对齐；会裁剪选项并钳制请求值 */
    maxPageSize?: number,
  }

  interface Emits {
    (e: 'requestSuccess', value: any): void,
    (e: 'clearSearch'): void,
    (e: 'on-setting-change', value: any): void,
    (e: 'filterChange', value: Record<string, any>): void,
    (e: 'selection-change', meta: {
      mode: '' | 'page' | 'all',
      count: number,
      total: number,
      isSelectAll: boolean,
    }): void,
  }
  interface Exposes {
    fetchData: (params: Record<string, any>, options?: { resetSearch?: boolean }) => void,
    getExportFilters: () => RiskExportFilters,
    loading: Ref<boolean>,
    refreshList: () => void,
    silentRefreshList: () => Promise<void>,
    getListData: () => Array<Record<string, any>>,
    getSelection: () => Array<Record<string, any>>,
    getSelectionMeta: () => {
      mode: '' | 'page' | 'all',
      count: number,
      total: number,
      isSelectAll: boolean,
    },
    resolveSelectedRowKeys: (options?: { maxCount?: number }) => Promise<Array<string | number>>,
    resolveSelectAllRows: (options?: { maxCount?: number }) => Promise<Array<Record<string, any>>>,
    getSelectedKeys: () => Array<string | number>,
    clearSelection: () => void,
    resolveExportSelection: () => Promise<{
      keys: Array<string | number>,
      truncated: boolean,
      total: number,
      isSelectAll: boolean,
    }>,
    initTableHeight: () => void,
    listDataUnshift: (data: Record<string, any>) => void,
    initListData: (data: any, key: string) => void
    initData: () => void
  }

  const props = withDefaults(defineProps<Props>(), {
    reverseSortFields: () => [],
    secondarySortField: '',
    needEmptySearchTip: true,
    hideFilterRowWhenEmpty: false,
    paginationValidator: undefined,
    border: false,
    isNeedHideClearSearchTip: false,
    height: 'auto',
    noUseRresults: false,
    settings: () => [],
    rowKey: 'id',
    rowClassName: undefined,
    tableMaxHeight: undefined,
    searchParams: undefined,
    isNeedSceneParams: false,
    isNeedSceneId: false,
    sceneIdKey: 'scope_id',
    allowMultipleSort: false,
    enableCrossPageSelect: false,
    persistTableFilters: true,
    tableFilterPersistKey: undefined,
    useSkeleton: false,
    fitViewportHeight: true,
    disableUrlSync: false,
    limitList: undefined,
    maxPageSize: undefined,
  });
  const emits = defineEmits<Emits>();
  const attrs = useAttrs();

  const DEFAULT_LIMIT_LIST = [10, 20, 50, 100, 200];

  const normalizeLimitList = (list: number[]) => {
    const max = props.maxPageSize;
    const filtered = (max ? list.filter(item => item <= max) : list)
      .filter(item => Number.isFinite(item) && item >= 10);
    const base = filtered.length > 0
      ? filtered
      : DEFAULT_LIMIT_LIST.filter(item => !max || item <= max);
    return Array.from(new Set(base)).sort((a, b) => a - b);
  };

  const clampPageLimit = (value: number) => {
    let next = Number.isFinite(value) ? Math.trunc(value) : 10;
    if (next < 10) next = 10;
    if (props.maxPageSize && next > props.maxPageSize) {
      next = props.maxPageSize;
    }
    return next;
  };

  // 从 $attrs 中获取 row-key（kebab-case），如果没有则使用 props.rowKey
  const rowKey = computed(() => (attrs['row-key'] as string | ((row: any) => string | number)) || props.rowKey);

  // 管理选中的行键（默认模式与跨页全选模式共用）
  const selectedRowKeys = ref<(string | number)[]>([]);

  const getRowKeyValue = (row: Record<string, any>) => {
    const currentRowKey = rowKey.value;
    return typeof currentRowKey === 'function' ? currentRowKey(row) : row[currentRowKey];
  };

  // 列控制相关状态
  // 排除：选择列、操作列（操作列固定显示，不可配置）
  const allColumnKeys = computed(() => props.columns
    .filter(column => column.colKey
      && column.colKey !== 'row-select'
      && column.colKey !== 'action')
    .map(column => column.colKey));

  // 从 localStorage 读取保存的设置
  const getSavedSettings = () => {
    // 如果父组件传入了 settings，使用 settings 作为默认可见列
    if (props.settings && props.settings.length > 0) {
      return [...props.settings];
    }
    // 否则默认显示所有列
    return [...allColumnKeys.value];
  };

  const visibleColumnKeys = ref<string[]>([]);
  // 弹窗中的临时选择
  const tempVisibleColumnKeys = ref<string[]>([]);
  const isLockedColumn = (key: string) => key === 'risk_id' && allColumnKeys.value.includes(key);
  const withLockedColumns = (keys: string[]) => {
    const locked = allColumnKeys.value.filter(key => isLockedColumn(key) && !keys.includes(key));
    return locked.length ? [...locked, ...keys] : keys;
  };

  // 初始化可见列
  const initVisibleColumns = () => {
    const savedSettings = withLockedColumns(getSavedSettings());
    visibleColumnKeys.value = savedSettings;
    tempVisibleColumnKeys.value = [...savedSettings];
  };

  // 监听 settings 变化，更新可见列
  watch(() => props.settings, () => {
    initVisibleColumns();
  }, { immediate: true, deep: true });

  // 监听 allColumnKeys 变化：新增列（如 event_data.xxx）默认勾选
  watch(allColumnKeys, (newKeys) => {
    if (visibleColumnKeys.value.length === 0) {
      initVisibleColumns();
    } else {
      // 仅将新增的动态关联事件列(event_data.xxx)合并进可见列，其他列不自动勾选
      const currentKeys = new Set(visibleColumnKeys.value);
      const addedKeys = newKeys.filter((key: string) => !currentKeys.has(key) && key.startsWith('event_data.'));
      if (addedKeys.length > 0) {
        visibleColumnKeys.value = [...visibleColumnKeys.value, ...addedKeys];
        tempVisibleColumnKeys.value = [...visibleColumnKeys.value];
      }
    }
  }, { immediate: true });
  // 控制popover显示
  const popoverRef = ref();
  const columnTitleForKey = (col: string) => {
    const column = props.columns.find((item: any) => item.colKey === col);
    if (typeof column?.title === 'function') {
      return column.title();
    }
    return column?.title || col;
  };
  const closeColumnPopover = () => {
    popoverRef.value?.hide?.();
  };

  const isCheckAll = computed(() => tempVisibleColumnKeys.value.length === allColumnKeys.value.length);

  // 移除列的 fixed 属性（loading 时使用）
  const removeFixed = (col: any) => {
    // eslint-disable-next-line @typescript-eslint/no-unused-vars
    const { fixed, ...rest } = col;
    return rest;
  };

  // 表头筛选弹层挂到 body，避免无数据或父级 overflow:hidden 时遮挡
  const enhanceFilterPopupColumns = (columns: any[]) => columns.map((column) => {
    if (!column?.filter) {
      return column;
    }
    return {
      ...column,
      filter: {
        ...column.filter,
        popupProps: {
          attach: 'body',
          ...(column.filter.popupProps || {}),
        },
      },
    };
  });

  const buildTableColumns = (columns: any[]) => enhanceFilterPopupColumns(enhanceSelectColumn(columns));

  const handlePopoverShow = () => {
    // 打开 popover 时，初始化临时选择为当前选择
    tempVisibleColumnKeys.value = [...visibleColumnKeys.value];
  };

  const handleColumnConfirm = () => {
    visibleColumnKeys.value = withLockedColumns([...tempVisibleColumnKeys.value]);
    tempVisibleColumnKeys.value = [...visibleColumnKeys.value];
    // 触发设置变更事件，让父组件保存设置
    emits('on-setting-change', {
      checked: visibleColumnKeys.value,
      fields: allColumnKeys.value.map(key => ({
        field: key,
        label: columnTitleForKey(key),
      })),
      size: 'medium',
    });
    popoverRef.value?.hide();
  };

  const handleColumnCancel = () => {
    // 取消时，恢复临时选择为当前选择
    tempVisibleColumnKeys.value = [...visibleColumnKeys.value];
    popoverRef.value?.hide();
  };

  const handleCheckAllChange = (checked: boolean) => {
    tempVisibleColumnKeys.value = checked
      ? [...allColumnKeys.value]
      : withLockedColumns([]);
  };

  const handleTempKeysChange = (keys: string[]) => {
    tempVisibleColumnKeys.value = withLockedColumns(keys);
  };
  const isUnload = ref(true);
  const pageSizeLocked = ref(false);
  const { getRecordPageParams, removePageParams } = useRecordPage;
  const { on, off } = useEventBus();
  const slot = useSlots();
  const tableRef = ref();
  const rootRef = ref();
  const { t } = useI18n();
  const internalTableMaxHeight = ref<number | string>('auto');
  const effectiveTableMaxHeight = computed(() => (
    props.tableMaxHeight !== undefined && props.tableMaxHeight !== null
      ? props.tableMaxHeight
      : internalTableMaxHeight.value
  ));
  const pagination = reactive<IPagination>({
    count: 0,
    current: 1,
    limit: 10,
    limitList: normalizeLimitList(props.limitList?.length ? props.limitList : DEFAULT_LIMIT_LIST),
    align: 'left',
    layout: ['total', 'limit', 'list'],
    location: 'left',
  });

  const mergeLimitIntoList = (limit: number) => {
    const nextLimit = clampPageLimit(limit);
    pagination.limitList = normalizeLimitList([...pagination.limitList, nextLimit]);
    return nextLimit;
  };

  const tableFilterValue = ref<Record<string, any>>({});
  /**
   * 受控排序状态：刷新后根据 URL 恢复表头排序 icon。
   * 空态必须是 [] 而不是 undefined/null：
   * 1) 蓝鲸 PrimaryTable 会 deleteUndefinedProps，首屏缺 sort 会让内层走非受控；
   * 2) 不用 v-model:sort，避免 loading/列重绘时 update:sort 空值把 URL 恢复结果冲掉。
   */
  type TableSortInfo = { sortBy: string; descending: boolean };
  const tableSort = ref<TableSortInfo | TableSortInfo[]>([]);

  let paramsMemo: Record<string, any> = {};
  const isSearching = ref(false);

  let isReady = false;
  let latestFetchSeq = 0;
  /** page 非法（NaN/≤0）时回退为 1，避免添加/编辑返回后出现 page=NaN */
  const normalizePage = (page: unknown, fallback = 1) => {
    const num = Number(page);
    if (!Number.isFinite(num) || num < 1) {
      return fallback;
    }
    return Math.floor(num);
  };
  const {
    getSearchParams,
    replaceSearchParams,
  } = useUrlSearch();

  const {
    run,
    data: listData,
    refresh: refreshList,
    loading: isLoading,
    cancel,
  // eslint-disable-next-line vue/no-setup-props-destructure
  } = useRequest(props.dataSource, {
    defaultValue: {
      results: [],
      page: 1,
      num_pages: 1,
      total: 0,
    },
    onSuccess(data) {
      emits('requestSuccess', data);
      isUnload.value = false;
      isLoading.value = false;
      // 确保分页总数正确更新
      if (data && typeof data.total === 'number') {
        pagination.count = data.total;
      }
    },
  });
  const showSkeleton = ref(props.useSkeleton);
  const lastSkeletonRowCount = ref(3);
  // 淡入 0.3s。请求在首帧前结束时，骨架会停在 opacity: 0，需要至少撑过这段动画
  const SKELETON_MIN_VISIBLE_MS = 300;
  let skeletonShownAt = props.useSkeleton ? Date.now() : 0;
  let skeletonHideToken = 0;
  const waitForPaint = () => new Promise<void>((resolve) => {
    requestAnimationFrame(() => {
      requestAnimationFrame(() => resolve());
    });
  });
  const readColumnSize = (value: unknown) => {
    const num = Number.parseInt(String(value ?? ''), 10);
    return Number.isFinite(num) && num > 0 ? num : 0;
  };
  const skeletonColumns = computed(() => {
    const source = props.settings.length === 0
      ? props.columns
      : props.columns.filter((column) => {
        if (!column.colKey || column.colKey === 'row-select' || column.colKey === 'action') {
          return true;
        }
        if (String(column.colKey).startsWith('event_data.')) {
          return true;
        }
        if (!visibleColumnKeys.value.length) {
          return true;
        }
        return visibleColumnKeys.value.includes(column.colKey);
      });
    const columns = source.map((column) => {
      const width = readColumnSize(column.width);
      const minWidth = readColumnSize(column.minWidth);
      if (column.colKey === 'row-select' && width <= 0) {
        return { width: 50, grow: false };
      }
      if (width > 0) {
        return { width, grow: false };
      }
      return { width: minWidth || 160, grow: true };
    });
    return columns.length ? columns : [{ width: 160, grow: true }];
  });
  const skeletonRowCount = computed(() => Math.max(lastSkeletonRowCount.value, 1));
  const skeletonBoxStyle = computed(() => {
    const raw = props.height !== 'auto' && props.height !== undefined && props.height !== null
      ? props.height
      : effectiveTableMaxHeight.value;
    const num = typeof raw === 'number' ? raw : Number.parseInt(String(raw ?? ''), 10);
    if (!Number.isFinite(num) || num <= 0) {
      // 侧滑不按视口算高度时，骨架跟着列表容器铺满，避免表体 flex 基线为 0 把行裁掉
      return {
        flex: '1 1 auto',
        height: '100%',
        minHeight: '0',
        overflow: 'hidden',
      };
    }
    return {
      height: `${num}px`,
      overflow: 'hidden',
    };
  });
  watch(isLoading, async (loading) => {
    if (!props.useSkeleton) {
      showSkeleton.value = false;
      return;
    }
    if (loading) {
      skeletonHideToken += 1;
      if (!showSkeleton.value) {
        skeletonShownAt = Date.now();
      }
      showSkeleton.value = true;
      return;
    }
    if (!showSkeleton.value) {
      return;
    }
    const token = skeletonHideToken;
    const elapsed = Date.now() - skeletonShownAt;
    const remain = Math.max(0, SKELETON_MIN_VISIBLE_MS - elapsed);
    if (remain > 0) {
      await new Promise<void>((resolve) => {
        setTimeout(resolve, remain);
      });
    }
    await nextTick();
    await waitForPaint();
    if (token !== skeletonHideToken || isLoading.value) {
      return;
    }
    showSkeleton.value = false;
  });

  // 计算表格数据，处理 noUseRresults 的情况
  const tableData = computed(() => {
    if (props.noUseRresults) {
      // 当 noUseRresults 为 true 时，如果 listData 是数组则直接返回，否则返回空数组
      return Array.isArray(listData.value) ? listData.value : [];
    }
    // 当 noUseRresults 为 false 时，返回 listData.results
    return listData.value?.results || [];
  });

  const buildFetchParams = (): Record<string, any> | null => {
    const currentLimit = pagination.limit;
    const { isNeedSceneParams, isNeedSceneId } = props;
    const needSceneParams = isNeedSceneParams || isNeedSceneId;
    const sceneParams: Record<string, string> = needSceneParams ? getSceneSystemParams() : {};

    if (needSceneParams && !sceneParams.scope_id && !sceneParams.scope_type) {
      return null;
    }

    const memoWithoutScene = { ...paramsMemo };
    // 仅在由场景选择器注入范围时覆盖；否则保留页面传入的 scope_type（如待我确认的 cross_scene）
    if (needSceneParams) {
      delete memoWithoutScene.scope_id;
      delete memoWithoutScene.scope_type;
    }
    // 场景选择器注入 scene_id 时才覆盖；否则保留搜索条件里的所属场景
    if (isNeedSceneId) {
      delete memoWithoutScene[props.sceneIdKey || 'scene_id'];
    }

    const rawParams: Record<string, any> = {
      ...memoWithoutScene,
      page: isUnload.value ? 1 : normalizePage(pagination.current),
      page_size: clampPageLimit(currentLimit),
      ...(isNeedSceneParams ? sceneParams : {}),
      ...(isNeedSceneId ? { [props.sceneIdKey]: sceneParams.scope_id } : {}),
    };
    const sceneIdKey = props.sceneIdKey || 'scene_id';
    // 跨场景时不传选择器占位 scene_id（allSecen/allSystem）
    if (isSceneSelectorSentinelId(rawParams[sceneIdKey])) {
      delete rawParams[sceneIdKey];
    }
    Object.keys(rawParams).forEach((key) => {
      const value = rawParams[key];
      if (value === '' || value === undefined || value === null) {
        delete rawParams[key];
        return;
      }
      if (Array.isArray(value) && value.length === 0) {
        delete rawParams[key];
      }
    });
    return rawParams;
  };

  const mergeParamsMemo = (
    params: Record<string, any>,
    urlSortParams: Record<string, any>,
    options?: { resetSearch?: boolean },
  ) => {
    const tableFilterKeys = getTableFilterColumnKeys();

    if (options?.resetSearch) {
      paramsMemo = {
        ...urlSortParams,
        ...params,
      };
      tableFilterKeys.forEach((key) => {
        delete paramsMemo[key];
      });
      Object.keys(paramsMemo).forEach((key) => {
        const value = paramsMemo[key];
        if (value === '' || value === undefined || value === null) {
          delete paramsMemo[key];
        }
      });
      tableFilterValue.value = getColumnsResetValue(tableColumns.value);
      if (props.searchParams) {
        syncTableFilterValueFromParams(props.searchParams);
      }
      saveTableFilterState();
    } else {
      paramsMemo = {
        ...paramsMemo,
        ...urlSortParams,
        ...params,
      };
      // 仅当入参显式带了表头筛选字段时才更新/清空；
      // 场景就绪 refresh / 搜索条件刷新不能误删 URL 已恢复的表头筛选
      tableFilterKeys.forEach((key) => {
        if (!Object.prototype.hasOwnProperty.call(params, key)) {
          return;
        }
        const value = params[key];
        if (value === '' || value === undefined || value === null
          || (Array.isArray(value) && value.length === 0)) {
          delete paramsMemo[key];
        } else if (Array.isArray(value)) {
          paramsMemo[key] = value.length === 1 ? value[0] : value.join(',');
        } else {
          paramsMemo[key] = value;
        }
      });
      syncTableFilterValueFromParams(getTableFilterParamsFromMemo());
    }

    Object.keys(params).forEach((key) => {
      if (tableFilterKeys.includes(key)) {
        return;
      }
      if (params[key] === '' || params[key] === undefined || params[key] === null) {
        delete paramsMemo[key];
      }
    });
  };

  const crossPageSelectEnabled = computed(() => props.enableCrossPageSelect);

  const {
    tableAreaRef,
    selectBannerTop,
    selectBannerHeight,
    isSelectAllLoading,
    showSelectAllBanner,
    selectBannerText,
    selectAllBanner,
    enhanceSelectColumn,
    resetCrossPageSelection,
    clearAllSelection,
    preservePageSelectionForPageSizeChange,
    releasePageSelectionForPageChange,
    handleCrossPageSelectChange,
    updateSelectBannerPosition,
    resolveSelectedRowKeys,
    resolveSelectAllRows,
    resolveExportSelection,
    getSelectionMeta,
  } = useCrossPageSelect({
    enabled: crossPageSelectEnabled,
    selectedRowKeys,
    tableData,
    getRowKeyValue,
    pagination,
    dataSource: props.dataSource,
    buildFetchParams,
    t,
  });

  const bindTableAreaRef = (el: Element | ComponentPublicInstance | null) => {
    if (props.enableCrossPageSelect) {
      tableAreaRef.value = (el instanceof Element ? el : null) as HTMLElement | undefined;
    }
  };

  /** 搜索条件 / 表头筛选 / 排序变更时与选中态互斥，需清空跨页选择 */
  const clearSelectionOnSearchScopeChange = () => {
    if (props.enableCrossPageSelect) {
      resetCrossPageSelection();
    }
  };

  const handleSelectChange = (value: (string | number)[]) => {
    if (props.enableCrossPageSelect) {
      return;
    }
    selectedRowKeys.value = value || [];
    handleCrossPageSelectChange();
  };

  const handleSelectedRowKeysUpdate = (value: (string | number)[]) => {
    if (props.enableCrossPageSelect) {
      return;
    }
    selectedRowKeys.value = value || [];
  };

  const emitSelectionChange = () => {
    emits('selection-change', getSelectionMeta());
  };

  watch(
    [() => getSelectionMeta().count, () => getSelectionMeta().mode, () => pagination.count],
    () => {
      emitSelectionChange();
    },
  );

  // 实际传给表格的列：选择列 + 当前勾选的列 + 固定的操作列
  const tableColumns = computed(() => {
    // 全选 loading / 勾选变化时刷新选择列渲染
    const selectRenderKey = `${isSelectAllLoading.value}-${selectedRowKeys.value.length}`;
    void selectRenderKey;

    if (props.settings.length === 0) {
      if (isLoading.value) {
        return buildTableColumns(props.columns.map(removeFixed));
      }
      return buildTableColumns(props.columns);
    }

    const filteredColumns = props.columns.filter((column) => {
      if (!column.colKey || column.colKey === 'row-select' || column.colKey === 'action') {
        return true;
      }
      if (column.colKey.startsWith('event_data.')) {
        return true;
      }
      return visibleColumnKeys.value.includes(column.colKey);
    });

    if (isLoading.value) {
      return buildTableColumns(filteredColumns.map(removeFixed));
    }
    return buildTableColumns(filteredColumns);
  });

  watch(listData, (newData) => {
    if (newData && typeof newData.total === 'number') {
      pagination.count = newData.total;
    }
    const length = Array.isArray(newData) ? newData.length : newData?.results?.length;
    if (length > 0) {
      lastSkeletonRowCount.value = length;
    }
  }, { deep: true, immediate: true });

  const isListResponseEqual = (oldData: any, newData: any) => {
    if (!oldData || !newData) {
      return false;
    }
    if (oldData.total !== newData.total) {
      return false;
    }
    const oldResults = oldData.results || [];
    const newResults = newData.results || [];
    if (oldResults.length !== newResults.length) {
      return false;
    }
    return JSON.stringify(oldResults) === JSON.stringify(newResults);
  };

  const silentRefreshList = async () => {
    const params = buildFetchParams();
    if (!params) {
      return;
    }
    try {
      const newData = await props.dataSource(params);
      const oldData = listData.value;
      if (isListResponseEqual(oldData, newData)) {
        emits('requestSuccess', oldData);
        return;
      }
      listData.value = newData;
      if (newData && typeof newData.total === 'number') {
        pagination.count = newData.total;
      }
      emits('requestSuccess', newData);
    } catch {
      emits('requestSuccess', listData.value);
    }
  };

  const fetchListData = () => {
    isReady = true;
    isLoading.value = true;
    latestFetchSeq += 1;
    const fetchSeq = latestFetchSeq;
    Promise.resolve()
      .then(() => (props.paginationValidator ? props.paginationValidator(pagination) : true))
      .then((result: boolean) => {
        if (result) {
          const params = buildFetchParams();
          if (!params) {
            console.warn('[tdesign-list] 场景参数为空，跳过本次请求，等待 scene-change 事件');
            isLoading.value = false;
            return;
          }
          isSearching.value = Object.keys(paramsMemo).length > 0;
          cancel();
          isLoading.value = true;
          run(params);
          if (fetchSeq === latestFetchSeq && !props.disableUrlSync) {
            // 所属场景筛选不要写进场景选择器上下文（scene_id/scope_*）
            const urlParams = { ...params };
            delete urlParams.scene_id;
            delete urlParams.scope_id;
            delete urlParams.scope_type;
            replaceSearchParams(urlParams);
          }
        }
      });
  };

  // 处理筛选变更
  const isFilterValueExist = (value: unknown) => {
    if (Array.isArray(value)) {
      return value.length > 0;
    }
    if (value !== null && typeof value === 'object') {
      return Object.keys(value).length > 0;
    }
    return !['null', '', 'undefined'].includes(String(value));
  };

  const TABLE_FILTER_STORAGE_PREFIX = 'audit-table-filter-state';

  const getTableFilterColumnKeys = () => {
    const keys: string[] = [];
    collectAllColumns(tableColumns.value).forEach((col) => {
      if (col.colKey && col.filter) {
        keys.push(col.colKey);
      }
    });
    return keys;
  };

  const getTableFilterStorageKey = () => {
    const suffix = props.tableFilterPersistKey || window.location.pathname;
    return `${TABLE_FILTER_STORAGE_PREFIX}:${suffix}`;
  };

  const getTableFilterParamsFromMemo = () => {
    const result: Record<string, any> = {};
    getTableFilterColumnKeys().forEach((key) => {
      const value = paramsMemo[key];
      if (value !== undefined && value !== null && value !== '') {
        result[key] = value;
      }
    });
    return result;
  };

  const getFilterEmptyValue = (col: any) => {
    if (col.filter?.resetValue !== undefined) {
      return col.filter.resetValue;
    }
    return col.filter?.type === 'multiple' ? [] : '';
  };

  const convertParamToFilterValue = (col: any, paramValue: unknown) => {
    if (paramValue === undefined || paramValue === null || paramValue === ''
      || (Array.isArray(paramValue) && paramValue.length === 0)) {
      return getFilterEmptyValue(col);
    }

    const filterType = col.filter?.type;
    if (filterType === 'multiple') {
      const values = (Array.isArray(paramValue)
        ? paramValue.map(item => String(item))
        : String(paramValue).split(',')).filter(item => item !== '');
      if (col.filter?.list?.length) {
        return values.map((value) => {
          const matched = col.filter.list.find((option: { value: unknown }) => String(option.value) === value);
          return matched ? matched.value : value;
        });
      }
      return values;
    }
    if (filterType === 'single') {
      const urlValue = Array.isArray(paramValue) ? String(paramValue[0]) : String(paramValue);
      if (col.filter?.list?.length) {
        const matched = col.filter.list.find((option: { value: unknown }) => String(option.value) === urlValue);
        if (matched) {
          return matched.value;
        }
      }
      if (urlValue === 'true') {
        return true;
      }
      if (urlValue === 'false') {
        return false;
      }
      return urlValue;
    }
    return paramValue;
  };

  const syncTableFilterValueFromParams = (params: Record<string, any> = {}) => {
    const nextFilterValue = {
      ...getColumnsResetValue(tableColumns.value),
    };
    collectAllColumns(tableColumns.value).forEach((col) => {
      if (!col.colKey || !col.filter) {
        return;
      }
      nextFilterValue[col.colKey] = convertParamToFilterValue(col, params[col.colKey]);
    });
    tableFilterValue.value = nextFilterValue;
  };

  const parseFilterValueFromUrl = (col: any, urlValue: string) => convertParamToFilterValue(col, urlValue);

  const convertFilterValueToParam = (value: unknown) => {
    if (Array.isArray(value)) {
      if (!value.length) {
        return undefined;
      }
      return value.length === 1 ? value[0] : value.join(',');
    }
    if (value === undefined || value === null || value === '') {
      return undefined;
    }
    return value;
  };

  const isEmptyTableFilterValue = (filters: Record<string, any>) => (
    Object.keys(filters).every(key => !isFilterValueExist(filters[key]))
  );

  const saveTableFilterState = () => {
    if (!props.persistTableFilters) {
      return;
    }
    const filterKeys = getTableFilterColumnKeys();
    if (!filterKeys.length) {
      return;
    }
    const filterParams = getTableFilterParamsFromMemo();
    if (!Object.keys(filterParams).length && isEmptyTableFilterValue(tableFilterValue.value)) {
      sessionStorage.removeItem(getTableFilterStorageKey());
      return;
    }
    sessionStorage.setItem(getTableFilterStorageKey(), JSON.stringify({
      tableFilterValue: tableFilterValue.value,
      filterParams,
    }));
  };

  const restoreTableFilterState = (): boolean => {
    if (!props.persistTableFilters) {
      return false;
    }
    const raw = sessionStorage.getItem(getTableFilterStorageKey());
    if (!raw) {
      return false;
    }
    try {
      const state = JSON.parse(raw) as {
        tableFilterValue?: Record<string, any>,
        filterParams?: Record<string, any>,
      };
      if (state.filterParams && Object.keys(state.filterParams).length) {
        paramsMemo = {
          ...paramsMemo,
          ...state.filterParams,
        };
      }
      if (state.tableFilterValue) {
        tableFilterValue.value = {
          ...getColumnsResetValue(tableColumns.value),
          ...state.tableFilterValue,
        };
      }
      return Boolean(state.filterParams && Object.keys(state.filterParams).length);
    } catch {
      return false;
    }
  };

  const restoreTableFiltersFromUrl = () => {
    if (props.disableUrlSync) {
      return;
    }
    const urlParams = getSearchParams();
    const nextFilterValue = {
      ...getColumnsResetValue(tableColumns.value),
    };
    const nextParams: Record<string, any> = {};
    let hasFilter = false;
    const filterCols = collectAllColumns(tableColumns.value).filter(col => col.colKey && col.filter);

    filterCols.forEach((col) => {
      const urlValue = urlParams[col.colKey];
      if (!urlValue) {
        return;
      }
      const parsed = parseFilterValueFromUrl(col, urlValue);
      if (!isFilterValueExist(parsed)) {
        return;
      }
      nextFilterValue[col.colKey] = parsed;
      const paramValue = convertFilterValueToParam(parsed);
      if (paramValue !== undefined) {
        nextParams[col.colKey] = paramValue;
        hasFilter = true;
      }
    });

    if (hasFilter) {
      paramsMemo = {
        ...paramsMemo,
        ...nextParams,
      };
      tableFilterValue.value = nextFilterValue;
    }
  };

  const collectAllColumns = (cols: any[], result: any[] = []) => {
    cols.forEach((col) => {
      if (col.children) {
        collectAllColumns(col.children, result);
      }
      result.push(col);
    });
    return result;
  };

  const getTableFilterResultContent = () => {
    const filters = tableFilterValue.value || {};
    const parts: string[] = [];
    collectAllColumns(tableColumns.value)
      .filter(col => col.filter)
      .forEach((col) => {
        let value = filters[col.colKey];
        if (!isFilterValueExist(value)) {
          return;
        }
        if (col.filter.list && !['null'].includes(String(value))) {
          const formattedValue = Array.isArray(value) ? value : [value];
          const labels: string[] = [];
          col.filter.list.forEach((option: { label: string; value: unknown }) => {
            if (formattedValue.includes(option.value)) {
              labels.push(option.label);
            }
          });
          value = labels.join();
        }
        const label = col.filter?.label
          || (typeof col.title === 'string' ? col.title : col.colKey);
        parts.push(`${label}：${value}`);
      });
    return parts.join('；');
  };

  const tableFilterResultText = computed(() => {
    const result = getTableFilterResultContent();
    if (!result) {
      return '';
    }
    return `搜索"${result}"，找到 ${pagination.count} 条结果`;
  });

  const hideFilterResultRow = computed(() => (
    props.hideFilterRowWhenEmpty
    && tableData.value.length === 0
    && !!tableFilterResultText.value
  ));

  watch([showSelectAllBanner, tableFilterResultText], () => {
    if (showSelectAllBanner.value) {
      updateSelectBannerPosition();
    }
  });

  const getColumnsResetValue = (columns: any[]) => {
    const resetValue: Record<string, any> = {};
    const typeDefaults: Record<string, unknown> = {
      single: '',
      multiple: [],
      input: '',
    };
    collectAllColumns(columns).forEach((col) => {
      if (!col.filter || !col.colKey) {
        return;
      }
      if (col.filter.resetValue !== undefined) {
        resetValue[col.colKey] = col.filter.resetValue;
        return;
      }
      resetValue[col.colKey] = typeDefaults[col.filter.type] ?? '';
    });
    return resetValue;
  };

  const handleClearAllTableFilters = () => {
    pagination.current = 1;
    isUnload.value = false;
    const nextParams = { ...paramsMemo };
    collectAllColumns(tableColumns.value).forEach((col) => {
      if (col.colKey && col.filter) {
        delete nextParams[col.colKey];
      }
    });
    paramsMemo = nextParams;
    tableFilterValue.value = getColumnsResetValue(tableColumns.value);
    saveTableFilterState();
    clearSelectionOnSearchScopeChange();
    emits('filterChange', getColumnsResetValue(tableColumns.value));
    isLoading.value = true;
    fetchListData();
  };

  const handleFilterChange = (filters: Record<string, any>) => {
    const nextParams: Record<string, any> = { ...paramsMemo };

    Object.keys(filters || {}).forEach((key) => {
      const value = filters[key];

      if (Array.isArray(value)) {
        if (!value.length) {
          delete nextParams[key];
        } else {
          nextParams[key] = value.length === 1 ? value[0] : value.join(',');
        }
      } else if (value === undefined || value === null || value === '') {
        delete nextParams[key];
      } else {
        nextParams[key] = value;
      }
    });

    const keys = new Set([...Object.keys(paramsMemo), ...Object.keys(nextParams)]);
    const unchanged = [...keys].every(key => String(paramsMemo[key] ?? '') === String(nextParams[key] ?? ''));
    if (unchanged) return;

    pagination.current = 1;
    isUnload.value = false;
    paramsMemo = nextParams;
    saveTableFilterState();
    clearSelectionOnSearchScopeChange();
    emits('filterChange', filters || {});
    isLoading.value = true;
    fetchListData();
  };
  const parseSortParam = (sort?: string | string[]) => {
    if (!sort) return undefined;
    if (Array.isArray(sort)) return sort.map(String).filter(Boolean);
    try {
      const parsedSort = JSON.parse(sort);
      return Array.isArray(parsedSort) ? parsedSort.map(String).filter(Boolean) : undefined;
    } catch {
      return String(sort).split(',').filter(Boolean);
    }
  };

  /** 将 URL / paramsMemo 中的 sort 转为受控表头高亮状态 */
  const syncTableSortFromParam = (sort?: string | string[] | null) => {
    const sortArray = parseSortParam(sort || undefined);
    if (!sortArray?.length) {
      tableSort.value = [];
      return;
    }
    const infos: TableSortInfo[] = sortArray.map((item) => {
      const raw = String(item);
      const descending = raw.startsWith('-');
      const sortBy = descending ? raw.slice(1) : raw;
      let uiDescending = descending;
      if (props.reverseSortFields?.includes(sortBy)) {
        uiDescending = !uiDescending;
      }
      return { sortBy, descending: uiDescending };
    });
    if (props.allowMultipleSort) {
      tableSort.value = infos;
      return;
    }
    // 单列高亮永远看 URL/params 的第一个 sort；后面的是 secondarySortField 自动追加，不能拿来点亮
    tableSort.value = infos[0];
  };

  // 解析 URL 上面的分页信息
  const parseURL = () => {
    if (props.disableUrlSync) {
      isReady = false;
      return;
    }
    const {
      page,
      page_size: pageSize,
      sort,
    } = getSearchParams();

    const pageValue = isUnload.value ? 1 : page;
    if (pageValue && pageSize) {
      pagination.current = normalizePage(pageValue);
      // URL 已带 page_size 时优先保留用户选择；窗口适配仅作未指定时的默认值
      // 超出 maxPageSize 时钳制，避免与后端 page_size 上限冲突
      pagination.limit = mergeLimitIntoList(Number(pageSize));
      pageSizeLocked.value = true;
    }
    if (sort) {
      paramsMemo = {
        ...paramsMemo,
        sort: [sort],
      };
      syncTableSortFromParam(sort);
    } else if (!paramsMemo.sort) {
      syncTableSortFromParam(null);
    }
    isReady = false;
  };

  const handleSortChange = (sort: any) => {
    let sortInfo: Array<{ sortBy: string; descending: boolean }> = [];

    if (Array.isArray(sort)) {
      sortInfo = sort;
    } else if (sort && typeof sort === 'object') {
      if (sort.sortBy !== undefined) {
        sortInfo = [{
          sortBy: sort.sortBy,
          descending: sort.descending || false,
        }];
      }
    }

    // 只在用户点击排序时更新；避免 loading/列重绘的空 update 冲掉 URL 恢复结果
    tableSort.value = sortInfo.length === 0
      ? []
      : (props.allowMultipleSort ? sortInfo : sortInfo[0]);

    if (sortInfo.length === 0) {
      // 清除排序
      paramsMemo = {
        ...paramsMemo,
        sort: undefined,
      };
    } else {
      // 合并 searchParams 以保留 event_filters 等搜索参数，避免排序时丢失
      const baseParams = { ...(props.searchParams || {}), ...paramsMemo };
      const nextParams = { ...baseParams };

      if (props.allowMultipleSort) {
        // 多列排序：遍历所有排序列，生成完整 sort 数组（如 ["-strategy_count", "risk_count"]）
        nextParams.sort = sortInfo.map((s) => {
          let prefix = s.descending ? '-' : '';
          if (props.reverseSortFields && props.reverseSortFields.includes(s.sortBy)) {
            prefix = s.descending ? '' : '-';
          }
          return `${prefix}${s.sortBy}`;
        });
      } else {
        // 单列排序：只取第一个排序项
        const firstSort = sortInfo[0];
        let orderType = firstSort.descending ? 'desc' : 'asc';
        if (props.reverseSortFields && props.reverseSortFields.includes(firstSort.sortBy)) {
          orderType = orderType === 'asc' ? 'desc' : 'asc';
        }
        const sortPrefix = orderType === 'desc' ? '-' : '';
        const sortArray = [`${sortPrefix}${firstSort.sortBy}`];

        // event_data.xxx 列排序时 sort 只保留该字段，不追加 secondarySortField
        const isEventDataSort = firstSort.sortBy.startsWith('event_data.');
        if (props.secondarySortField && !isEventDataSort) {
          if (firstSort.sortBy !== props.secondarySortField.replace(/^-/, '')) {
            sortArray.push(props.secondarySortField);
          }
        }
        delete nextParams.order_field;
        delete nextParams.order_type;
        nextParams.sort = sortArray;
      }

      paramsMemo = nextParams;
    }
    clearSelectionOnSearchScopeChange();
    isLoading.value = true;
    fetchListData();
  };

  // bk-pagination 在 current 被程序重置时也会触发 change，切换每页条数期间不能当作翻页处理
  let isPageLimitChanging = false;

  // 切换页码
  const handlePageChange = (pageValue: number) => {
    if (props.enableCrossPageSelect && !isPageLimitChanging) {
      releasePageSelectionForPageChange();
    }
    pagination.current = normalizePage(pageValue);
    isUnload.value = false;
    isLoading.value = true;
    fetchListData();
  };

  // 切换每页条数
  const handlePageLimitChange = (pageLimit: number) => {
    pageSizeLocked.value = true;
    if (props.enableCrossPageSelect) {
      preservePageSelectionForPageSizeChange();
      isPageLimitChanging = true;
    }
    pagination.limit = mergeLimitIntoList(pageLimit);
    pagination.current = 1; // 切换每页条数时重置到第一页
    isUnload.value = false;
    isLoading.value = true;
    // 确保响应式更新完成后再调用 fetchListData
    nextTick(() => {
      isPageLimitChanging = false;
      fetchListData();
    });
  };

  // 清空搜索条件
  const handleClearSearch = () => {
    emits('clearSearch');
  };

  // 监听窗口尺寸变化：动态重算表格可显示行数/最大高度
  let resizeTimer: ReturnType<typeof setTimeout> | null = null;
  const handleWindowResize = () => {
    if (resizeTimer) clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      calcTableHeight();
      updateSelectBannerPosition();
    }, 120);
  };

  watch(tableColumns, () => {
    if (showSelectAllBanner.value) {
      updateSelectBannerPosition();
    }
  });

  watch(isLoading, (loading, wasLoading) => {
    if (!loading && wasLoading && showSelectAllBanner.value) {
      updateSelectBannerPosition(6);
    }
  });

  watch(() => pagination.limit, () => {
    if (showSelectAllBanner.value) {
      updateSelectBannerPosition(6);
    }
  });

  watch(effectiveTableMaxHeight, () => {
    if (showSelectAllBanner.value) {
      updateSelectBannerPosition();
    }
  });

  watch(() => props.searchParams, (params) => {
    if (!params) {
      return;
    }
    syncTableFilterValueFromParams(params);
  }, { deep: true });

  onMounted(() => {
    const pageReloaded = isPageReload();
    if (pageReloaded && props.persistTableFilters) {
      // F5：丢弃 session 快照，改以 URL 为准（避免旧筛选覆盖地址栏）
      sessionStorage.removeItem(getTableFilterStorageKey());
    }
    // 分页/排序始终从 URL 恢复；刷新时也要保留用户选的 page_size
    parseURL();
    if (pageReloaded) {
      // 硬刷新：表头筛选也从 URL 恢复，否则 fetchListData 会把 URL 里的筛选清掉
      restoreTableFiltersFromUrl();
    } else {
      const restoredFromStorage = restoreTableFilterState();
      if (!restoredFromStorage) {
        restoreTableFiltersFromUrl();
      }
    }
    calcTableHeight();
    window.addEventListener('resize', handleWindowResize);
    // 初始化时加载数据
    nextTick(() => {
      fetchListData();
    });
  });

  // 监听通知中心状态，重新计算表格高度
  on('show-notice', () => {
    calcTableHeight();
  });

  // 传入的 tableMaxHeight 变化时，重新计算每页条数
  watch(() => props.tableMaxHeight, () => {
    calcTableHeight();
  });

  watch(isLoading, (loading, wasLoading) => {
    if (loading || !wasLoading || typeof props.tableMaxHeight !== 'number') return;
    nextTick(() => calcTableHeight());
  });

  // 销毁组件时去除监听，防止多次绑定触发
  onBeforeUnmount(() => {
    saveTableFilterState();
    off('show-notice');
    window.removeEventListener('resize', handleWindowResize);
    if (resizeTimer) clearTimeout(resizeTimer);
  });

  const TABLE_HEADER_HEIGHT = 42;
  const TABLE_ROW_HEIGHT = 42;
  const TABLE_PADDING = 8;

  /** 根据传入的表格高度计算可显示行数 */
  const getRowNumFromHeight = (height: number | string): number => {
    let pixelHeight: number;
    if (typeof height === 'number') {
      pixelHeight = height;
    } else if (typeof height === 'string' && height !== 'auto') {
      // 支持 calc(100vh - 210px) 等表达式
      const calcMatch = height.match(/calc\s*\(\s*100vh\s*-\s*(\d+)px\s*\)/);
      if (calcMatch) {
        pixelHeight = window.innerHeight - parseInt(calcMatch[1], 10);
      } else {
        const num = parseInt(height, 10);
        pixelHeight = Number.isNaN(num) ? 0 : num;
      }
    } else {
      return 0;
    }
    if (typeof height === 'number') {
      const root = rootRef.value as HTMLElement | undefined;
      const header = root?.querySelector('.t-table thead tr') as HTMLElement | null;
      const row = root?.querySelector('.t-table tbody tr:not(.t-table__empty-row)') as HTMLElement | null;
      const headerHeight = header ? Math.round(header.getBoundingClientRect().height) : 42;
      const rawRow = row ? row.getBoundingClientRect().height : 0;
      const rowHeight = rawRow >= 24 && rawRow <= 64 ? Math.round(rawRow) : 42;
      return Math.max(1, Math.floor((pixelHeight - (headerHeight > 0 ? headerHeight : 42)) / rowHeight));
    }
    return Math.max(0, Math.floor((pixelHeight - TABLE_HEADER_HEIGHT - TABLE_PADDING) / TABLE_ROW_HEIGHT) - 1);
  };

  const applyAutoPageSize = (rowNum: number) => {
    if (rowNum < 1 || pageSizeLocked.value) return;
    const nextLimit = mergeLimitIntoList(rowNum);
    if (pagination.limit === nextLimit) return;
    const shouldFetch = !isUnload.value;
    pagination.limit = nextLimit;
    if (!shouldFetch) return;
    pagination.current = 1;
    isLoading.value = true;
    nextTick(() => {
      fetchListData();
    });
  };

  // 计算表格尺寸信息
  const calculateTableDimensions = () => {
    const { top } = getOffset(rootRef.value);
    const windowInnerHeight = window.innerHeight;
    const paginationHeight = 60;
    const pageOffsetBottom = 20;

    const tableRowTotalHeight = windowInnerHeight - top - TABLE_HEADER_HEIGHT - paginationHeight - pageOffsetBottom;

    const rawRowNum = Math.floor(tableRowTotalHeight / TABLE_ROW_HEIGHT);
    const rowNum = Math.max(0, rawRowNum - 2); // -2 避免多一行导致出现滚动条
    return {
      tableHeaderHeight: TABLE_HEADER_HEIGHT,
      paginationHeight,
      tableRowHeight: TABLE_ROW_HEIGHT,
      rowNum,
    };
  };

  // 初始化表格高度（增高一行避免出现滚动条）
  const initTableHeight = () => {
    nextTick(() => {
      const dimensions = calculateTableDimensions();
      internalTableMaxHeight.value = dimensions.tableHeaderHeight
        + dimensions.rowNum * dimensions.tableRowHeight + TABLE_PADDING + TABLE_ROW_HEIGHT;
    });
  };

  const calcTableHeight = () => {
    if (!props.fitViewportHeight) {
      internalTableMaxHeight.value = 'auto';
      return;
    }
    nextTick(() => {
      const dimensions = calculateTableDimensions();
      // 传入 tableMaxHeight 时，根据传入高度计算行数；默认时也 -1（已在 calculateTableDimensions 中处理）
      const rowNum = (props.tableMaxHeight !== undefined && props.tableMaxHeight !== null)
        ? getRowNumFromHeight(props.tableMaxHeight)
        : dimensions.rowNum;

      // 当计算出的行数大于 10 时，更新 limitList；传入 tableMaxHeight 时无论行数多少都更新
      const shouldUpdateLimit = rowNum > 10
        || (props.tableMaxHeight !== undefined && props.tableMaxHeight !== null && rowNum >= 1);
      if (shouldUpdateLimit) {
        const nextLimit = mergeLimitIntoList(rowNum);
        if (typeof props.tableMaxHeight === 'number') {
          applyAutoPageSize(rowNum);
        } else if (isUnload.value && !pageSizeLocked.value) {
          // 仅当 URL/用户未指定 page_size 时，才用窗口高度推算默认条数
          pagination.limit = nextLimit;
        }
      }

      // 未传入 tableMaxHeight 时，使用内部计算值（增高一行避免出现滚动条）
      if (props.tableMaxHeight === undefined || props.tableMaxHeight === null) {
        internalTableMaxHeight.value = dimensions.tableHeaderHeight
          + dimensions.rowNum * dimensions.tableRowHeight + TABLE_PADDING + TABLE_ROW_HEIGHT;
      }
      updateSelectBannerPosition();
    });
  };

  const getExportFilters = (): RiskExportFilters => {
    const params = buildFetchParams();
    if (!params) {
      return normalizeRiskListExportFilters(props.searchParams || {});
    }
    const rest = { ...params };
    delete rest.page;
    delete rest.page_size;
    return normalizeRiskListExportFilters(rest);
  };

  defineExpose<Exposes>({
    fetchData(params = {} as Record<string, any>, options?: { resetSearch?: boolean }) {
      clearSelectionOnSearchScopeChange();
      const urlSortParams: Record<string, any> = {};
      if (!props.disableUrlSync) {
        const { sort } = getSearchParams();
        if (sort) {
          urlSortParams.sort = [sort];
        }
      }
      mergeParamsMemo(params, urlSortParams, options);
      // 保留 / 恢复 URL 排序时同步表头 icon（params 显式传 sort 时以 params 为准）
      const nextSort = Object.prototype.hasOwnProperty.call(params, 'sort')
        ? params.sort
        : (urlSortParams.sort || paramsMemo.sort);
      syncTableSortFromParam(nextSort);
      if (isReady) {
        pagination.current = 1;
      }
      const recordParams = getRecordPageParams();
      removePageParams();
      if (params.page) {
        pagination.current = normalizePage(params.page);
      }
      if (recordParams) {
        pagination.current = normalizePage(recordParams.page);
        pagination.limit = mergeLimitIntoList(Number(recordParams.page_size));
      }
      isLoading.value = true;
      fetchListData();
    },
    loading: isLoading,
    refreshList() {
      isLoading.value = true;
      refreshList();
    },
    silentRefreshList,
    getListData() {
      return listData.value.results;
    },
    getSelection() {
      if (!selectedRowKeys.value || selectedRowKeys.value.length === 0) {
        return [];
      }
      // 通过 selectedRowKeys 和 tableData 获取选中的行数据
      const data = tableData.value || [];
      const currentRowKey = rowKey.value;
      return data.filter((row: any) => {
        const key = typeof currentRowKey === 'function' ? currentRowKey(row) : row[currentRowKey];
        return selectedRowKeys.value.includes(key);
      });
    },
    getSelectionMeta,
    getSelectedKeys() {
      return [...selectedRowKeys.value];
    },
    clearSelection() {
      clearAllSelection();
    },
    resolveSelectedRowKeys,
    resolveSelectAllRows,
    resolveExportSelection,
    initTableHeight() {
      initTableHeight();
    },
    listDataUnshift(data: Record<string, any>) {
      listData.value.results.unshift(data);
    },
    initListData(data: any, key: string) {
      isLoading.value = false;
      const initData = JSON.parse(JSON.stringify(listData.value));
      listData.value.results = initData.results.map((item: Record<string, any>) => {
        const newItem = data.find((findItem: Record<string, any>) => item[key] === findItem[key]);
        if (newItem) {
          return newItem;
        }
        return item;
      });
      emits('requestSuccess', listData.value);
    },
    initData() {
      fetchListData();
    },
    getExportFilters,
  });
</script>

<style lang="postcss">

.audit-tdesign-list {
  position: relative;
  overflow: hidden;
  border: var(--bk-theme-table-frame-border);
  border-radius: var(--bk-theme-table-frame-radius);

  /* 表格区与分页都贴外层，用外层裁切保证首尾圆角；齿轮浮层挂在 body 不受影响。
     放进 .bk-theme-card 后 table-frame 场景变量被改写为 0 / none，外框自动消失 */
  > .bk-nested-loading > .tdesign-list-table-area {
    border-radius: var(--bk-theme-table-frame-radius) var(--bk-theme-table-frame-radius) 0 0;
  }

  .tdesign-list-pagination {
    border-radius: 0 0 var(--bk-theme-table-frame-radius) var(--bk-theme-table-frame-radius);
  }
}

.setings {
  position: absolute;
  top: 0;
  right: 0;
  z-index: 1000;
  display: flex;
  align-items: center;
  justify-content: center;
  height: var(--bk-theme-table-row-height);
  overflow: hidden;
  background-color: var(--bk-theme-table-header-bg);
  border-bottom: 1px solid var(--bk-theme-table-header-divider);
  border-radius: var(--bk-theme-tag-radius);
  box-sizing: border-box;

  .bk-popover,
  .bk-popover-reference {
    display: flex;
    align-items: center;
    justify-content: center;
    height: 100%;
  }

  .setting-btn-icon {
    display: flex;
    align-items: center;
    height: 16px;
    padding: 0 var(--bk-theme-space-4);
    font-size: 16px;
    line-height: 1;
    color: var(--bk-theme-text-disabled);
    cursor: pointer;

    &:hover {
      color: var(--bk-theme-text-weak);
    }
  }
}

/* 新增行绿色高亮 - 使用多重选择器确保覆盖 TDesign 默认样式 */
.audit-tdesign-list .tdesign-list tr.new-row {
  td,
  th {
    background-color: var(--bk-theme-table-row-new-bg) !important;
  }

  &:hover td,
  &:hover th {
    background-color: var(--bk-theme-table-row-new-hover-bg) !important;
  }
}

/* 表头筛选结果行 */
.tdesign-list-filter-result {
  display: flex;
  align-items: center;
  gap: var(--bk-theme-space-8);
}

.tdesign-list-pagination {
  width: 100%;
  padding: var(--bk-theme-space-12) var(--bk-theme-space-16);
  margin-top: var(--bk-theme-table-pagination-gap);
  background-color: var(--bk-theme-surface-default);

  .bk-pagination {
    .is-last {
      margin-left: auto;
    }
  }
}

.operation-column-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;

  .setting-btn-icon {
    padding: 0;
    margin-left: auto;
    font-size: 16px;
    color: var(--bk-theme-text-disabled);
    cursor: pointer;

    &:hover {
      color: var(--bk-theme-text-weak);
    }
  }
}

.column-popover {
  min-width: 480px;
  padding: 0;
}

.column-popover-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: var(--bk-theme-space-16);

  .column-popover-title {
    font-size: 18px;
    font-weight: 500;
    color: var(--bk-theme-text-strong);
  }

  .column-popover-close {
    display: flex;
    width: 24px;
    height: 24px;
    padding: 0;
    font-size: 16px;
    color: var(--bk-theme-text-weak);
    cursor: pointer;
    align-items: center;
    justify-content: center;

    &:hover {
      color: var(--bk-theme-text-default);
    }
  }
}

.column-popover-section-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: var(--bk-theme-space-12);

  .column-popover-section-title {
    font-size: var(--bk-theme-font-size-sm);
    color: var(--bk-theme-text-strong);
  }
}

.column-popover .bk-checkbox {
  font-size: var(--bk-theme-font-size-sm);
}

.column-popover-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: var(--bk-theme-space-4) 0;
  overflow-y: auto;
  align-items: start;

  .bk-checkbox~.bk-checkbox {
    margin-left: 0 !important;
  }
}


.column-popover-footer {
  display: flex;
  width: 100%;
  padding: var(--bk-theme-space-12) var(--bk-theme-space-16) 0;
  margin-top: var(--bk-theme-space-16);
  border-top: 1px solid var(--bk-theme-border-default);
  justify-content: end;
}

.column-popover-grid-item {
  display: block;
  width: 150px;
  margin: 0;
  justify-content: start;

}

.tdesign-list-table-area {
  position: relative;

  --tdesign-list-select-left: 16px;
}

/* 跨页全选提示行：主表体 + 左右固定列单元格背景，并禁止该行响应点击 */
.tdesign-list-table-area.has-select-banner tr.t-table__first-full-row {
  height: 32px !important;
  pointer-events: none;
}

.tdesign-list-table-area.has-select-banner tr.t-table__first-full-row > td,
.tdesign-list-table-area.has-select-banner tr.t-table__row--full.t-table__first-full-row > td,
.tdesign-list-table-area.has-select-banner .t-table--column-fixed tr.t-table__first-full-row > td,
.tdesign-list-table-area.has-select-banner .t-table__content tr.t-table__first-full-row > td {
  height: 32px !important;
  padding: 0 !important;
  font-size: 0 !important;
  line-height: 0 !important;
  vertical-align: top !important;
  background-color: var(--bk-theme-table-select-banner-bg) !important;
  border-width: 0 !important;
}

.tdesign-list-table-area.has-select-banner tr.t-table__first-full-row .t-table__cell--fixed-left,
.tdesign-list-table-area.has-select-banner tr.t-table__first-full-row .t-table__cell--fixed-right,
.tdesign-list-table-area.has-select-banner tr.t-table__first-full-row .t-table__cell--fixed-left-last,
.tdesign-list-table-area.has-select-banner tr.t-table__first-full-row .t-table__cell--fixed-right-first {
  background-color: var(--bk-theme-table-select-banner-bg) !important;
}

.tdesign-list-table-area.has-select-banner tr.t-table__first-full-row .t-table__row-full-inner,
.tdesign-list-table-area.has-select-banner tr.t-table__first-full-row .t-table__row-full-element {
  position: static;
  display: block;
  height: 32px;
  min-height: 32px;
  max-height: 32px;
  padding: 0;
  margin: 0;
  background-color: var(--bk-theme-table-select-banner-bg);
}

.tdesign-list-select-banner-bar {
  position: absolute;
  right: 0;
  left: 0;
  z-index: 35;
  display: flex;
  padding: 0 var(--bk-theme-space-16);
  font-size: 12px;
  color: var(--bk-theme-text-default);
  pointer-events: auto;
  cursor: default;
  background: var(--bk-theme-table-select-banner-bg);
  align-items: center;
  justify-content: center;
  height: 32px !important;
  box-sizing: border-box;
  gap: var(--bk-theme-space-4);
}

.tdesign-list-select-banner-clear {
  color: var(--bk-theme-color-brand-2);
  cursor: pointer;

  &:hover {
    color: var(--bk-theme-color-brand-3);
  }
}

:deep(.tdesign-list-select-slot) {
  display: inline-flex;
  width: 16px;
  height: 16px;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

/* 勾选列：表头/表体统一左偏移 */
.tdesign-list-table-area :deep(.t-table th.tdesign-list-select-col),
.tdesign-list-table-area :deep(.t-table td.tdesign-list-select-col),
.tdesign-list-table-area :deep(.t-table th.t-table__cell-check),
.tdesign-list-table-area :deep(.t-table td.t-table__cell-check),
.tdesign-list-table-area :deep(.t-table--column-fixed th.tdesign-list-select-col),
.tdesign-list-table-area :deep(.t-table--column-fixed td.tdesign-list-select-col) {
  position: relative !important;
  padding: 0 !important;
  overflow: visible;
  text-align: left !important;
  vertical-align: middle;
}

.tdesign-list-table-area :deep(.t-table th.tdesign-list-select-col .t-table__th-cell-inner),
.tdesign-list-table-area :deep(.t-table td.tdesign-list-select-col > *),
.tdesign-list-table-area :deep(.t-table td.tdesign-list-select-col .t-table__td),
.tdesign-list-table-area :deep(.t-table td.tdesign-list-select-col .t-table__cell),
.tdesign-list-table-area :deep(.t-table td.tdesign-list-select-col .t-table-td--ellipsis) {
  padding: 0 !important;
  margin: 0 !important;
  text-align: left !important;
}

.tdesign-list-table-area :deep(td.tdesign-list-select-col .tdesign-list-select-slot) {
  position: absolute;
  top: 50%;
  left: var(--tdesign-list-select-left);
  z-index: 1;
  transform: translateY(-50%);
}

.tdesign-list-table-area :deep(th.tdesign-list-select-col .cross-page-select-header) {
  position: absolute;
  top: 50%;
  left: var(--tdesign-list-select-left);
  z-index: 1;
  display: inline-flex;
  padding: 0;
  margin: 0;
  transform: translateY(-50%);
  align-items: center;
  gap: var(--bk-theme-space-6);
}

.tdesign-list-select-banner-placeholder {
  height: 32px;
}

:deep(.cross-page-select-header) {
  gap: var(--bk-theme-space-6);

  .pop-menu {
    z-index: 3000;
  }
}
  .column-cancel { margin-left: var(--bk-theme-space-16); }
</style>
