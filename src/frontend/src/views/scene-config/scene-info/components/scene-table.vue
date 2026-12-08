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
    class="scene-table-wrapper"
    :class="[{ 'scene-table-section bk-theme-card': !!title }]">
    <!-- 标题 + 搜索框 -->
    <div
      v-if="title || enableSearch"
      class="scene-table-header">
      <div
        v-if="title"
        class="section-title">
        {{ title }}
        <bk-popover
          v-if="tooltip"
          :max-width="400"
          placement="top"
          theme="dark">
          <span style="display: inline-flex; align-items: center; width: 14px; height: 14px;">
            <audit-icon
              class="info-icon"
              type="info-fill" />
          </span>
          <template #content>
            <div>{{ tooltip }}</div>
          </template>
        </bk-popover>
      </div>
      <div class="scene-table-search-wrapper">
        <!-- 搜索框：loading 时不展示搜索框，改为展示 loading 占位 -->
        <bk-search-select
          v-if="enableSearch && !searchLoading"
          v-model="searchKeyword"
          class="scene-table-search"
          clearable
          :data="searchData"
          :defaut-using-item="{ inputHtml: t('请输入') }"
          :get-menu-list="getMenuList"
          :placeholder="searchPlaceholder || t('请输入关键字搜索')"
          unique-select />
        <audit-skeleton
          v-if="searchLoading"
          class="search-loading-placeholder"
          :height="32"
          :width="600" />
      </div>
    </div>
    <!-- PrimaryTable 表格 -->
    <table-skeleton
      v-if="loading"
      :column-count="Math.max(columns.length, 1)"
      :row-count="6"
      row-size="small" />
    <primary-table
      v-else
      :columns="columns"
      :data="pageData"
      :max-height="maxHeight"
      :resizable="resizable"
      row-key="id"
      :stripe="stripe"
      :style="{ '--row-height': `${rowHeight}px` }" />
    <!-- 分页器：空搜也保留，避免高度骤变导致滚动条跳动 -->
    <div
      v-if="showPaginationBar"
      class="scene-table-pagination">
      <bk-pagination
        v-model="currentPage"
        align="left"
        :count="paginationCount"
        :layout="['total', 'limit', 'list']"
        :limit="currentLimit"
        :limit-list="limitList"
        location="left"
        @change="handlePageChange"
        @limit-change="handleLimitChange" />
    </div>
  </div>
</template>

<script setup lang="ts">
  import {
    computed,
    ref,
    watch,
  } from 'vue';
  import { useI18n } from 'vue-i18n';

  import { PrimaryTable } from '@blueking/tdesign-ui';
  import MetaManageService from '@service/meta-manage';

  import useRequest from '@hooks/use-request';

  interface SearchDataItem {
    id: string;
    name: string;
    placeholder?: string;
    children?: Array<{ id: string; name: string }>;
    /** 过滤时使用的字段 key，默认与 id 同名 */
    field?: string;
    /** 自定义匹配函数（可选） */
    match?: (row: Record<string, any>, keyword: string) => boolean;
  }

  interface Props {
    columns: Array<Record<string, any>>;
    data: Array<Record<string, any>>;
    maxHeight?: number | string;
    showPagination?: boolean;
    limit?: number;
    limitList?: number[];
    title?: string;
    tooltip?: string;
    resizable?: boolean;
    stripe?: boolean;
    rowHeight?: number;
    enableSearch?: boolean;
    searchData?: SearchDataItem[];
    searchPlaceholder?: string;
    searchLoading?: boolean;
    /** 表格数据加载中 */
    loading?: boolean;
    /** 数据总条数（用于分批加载时显示正确分页总数） */
    total?: number;
  }

  const props = withDefaults(defineProps<Props>(), {
    maxHeight: undefined,
    showPagination: false,
    limit: 10,
    limitList: () => [10, 20, 50, 100, 1000],
    title: '',
    tooltip: '',
    resizable: false,
    stripe: true,
    rowHeight: 36,
    enableSearch: false,
    searchData: () => [],
    searchPlaceholder: '',
    searchLoading: false,
    loading: false,
    total: undefined,
  });

  const emit = defineEmits<{(e: 'search-change', value: any[]): void;
  }>();

  const { t } = useI18n();

  // 获取用户列表（用于远程搜索人员字段）
  const {
    run: fetchUserList,
  } = useRequest(MetaManageService.fetchUserList, {
    defaultParams: { page: 1, page_size: 30 },
    defaultValue: { count: 0, results: [] } as { count: number; results: any[] },
  });

  // 需要远程搜索的用户字段 id 列表
  const userSearchFieldIds = computed(() => props.searchData
    .filter(item => item.children !== undefined)
    .map(item => item.id));

  // 远程搜索菜单列表（管理员等人员字段输入时实时搜索）
  const getMenuList = async (item: any, keyword: string) => {
    if (!item) return props.searchData;
    if (userSearchFieldIds.value.includes(item.id) && keyword) {
      const userList = await fetchUserList({ fuzzy_lookups: keyword });
      return userList.results.map((u: any) => ({
        id: u.username,
        name: `${u.username}(${u.display_name})`,
      }));
    }
    return [];
  };

  const currentPage = ref(1);
  const currentLimit = ref(props.limit);
  const searchKeyword = ref<any[]>([]);

  // 监听 limit prop 变化
  watch(() => props.limit, (val) => {
    currentLimit.value = val;
  });

  // 当数据变化时重置页码
  watch(() => props.data, () => {
    currentPage.value = 1;
  });

  // 搜索条件变化时重置页码；高度变化由 scroll-faker ResizeObserver 重算假滚动条
  watch(searchKeyword, (val) => {
    currentPage.value = 1;
    emit('search-change', val);
  }, { deep: true });

  /** 按指定字段做包含匹配（支持字符串 / 人员数组） */
  const matchFieldValue = (row: Record<string, any>, fieldKey: string, keyword: string) => {
    const lower = keyword.toLowerCase();
    const value = row[fieldKey];
    if (value == null) return false;
    if (Array.isArray(value)) {
      return value.some((item) => {
        const text = typeof item === 'string'
          ? item
          : String(item?.username || item?.id || item?.name || '');
        const username = text.split('(')[0];
        return text.toLowerCase().includes(lower) || username.toLowerCase().includes(lower);
      });
    }
    return String(value).toLowerCase().includes(lower);
  };

  /** 自由关键字：在所有可搜索字段中匹配 */
  const matchFreeKeyword = (row: Record<string, any>, keyword: string) => (
    props.searchData.some((item) => {
      if (item.match) return item.match(row, keyword);
      return matchFieldValue(row, item.field || item.id, keyword);
    })
  );

  // 搜索过滤：按所选字段匹配，避免整行 JSON 误伤（如 description 命中「系统名称」）
  const filteredData = computed(() => {
    if (!props.enableSearch || !searchKeyword.value || searchKeyword.value.length === 0) {
      return props.data;
    }
    const searchDataMap = new Map<string, SearchDataItem>();
    props.searchData.forEach((item) => {
      searchDataMap.set(item.id, item);
    });
    return props.data.filter(row => searchKeyword.value.every((cond) => {
      const cfg = searchDataMap.get(cond.id);
      const isRemoteUserField = !!cfg?.children;
      // 远程搜索人员字段用 v.id（纯 username），其他字段用 v.name
      const keywords = (cond.values || []).map((v: any) => {
        if (isRemoteUserField) return v.id || '';
        return v.name || v.id;
      }).filter(Boolean);
      // 自由输入：未选字段时 cond.id 本身就是关键字
      const freeKeyword = (!cond.values || cond.values.length === 0) && !cfg ? cond.id : '';
      const matchKeywords = freeKeyword ? [freeKeyword] : keywords;
      if (matchKeywords.length === 0) return true;

      if (!cfg) {
        return matchKeywords.some((kw: string) => matchFreeKeyword(row, kw));
      }

      if (cfg.match) {
        return matchKeywords.some((kw: string) => cfg.match!(row, kw));
      }

      const fieldKey = cfg.field || cfg.id;
      return matchKeywords.some((kw: string) => matchFieldValue(row, fieldKey, kw));
    }));
  });

  // 计算当前页数据
  const pageData = computed(() => {
    if (!props.showPagination) {
      return filteredData.value;
    }
    const start = (currentPage.value - 1) * currentLimit.value;
    return filteredData.value.slice(start, start + currentLimit.value);
  });

  // 有搜索条件时用过滤后条数；否则优先用外部 total（分批加载）
  const hasActiveSearch = computed(() => (searchKeyword.value?.length || 0) > 0);
  const paginationCount = computed(() => {
    if (hasActiveSearch.value) {
      return filteredData.value.length;
    }
    return props.total !== undefined ? props.total : filteredData.value.length;
  });
  // 空搜也保留分页，避免高度骤变导致滚动条跳动
  const showPaginationBar = computed(() => (
    props.showPagination && (filteredData.value.length > 0 || hasActiveSearch.value)
  ));

  const handlePageChange = (page: number) => {
    currentPage.value = page;
  };

  const handleLimitChange = (limit: number) => {
    currentLimit.value = limit;
    currentPage.value = 1;
  };
</script>

<style lang="postcss" scoped>
  .scene-table-wrapper {
    width: 100%;
  }

  /* 作为独立区块时的样式（带标题） */
  .scene-table-section {
    margin-bottom: var(--bk-theme-page-gap);
  }

  .scene-table-header {
    display: flex;
    flex-wrap: nowrap;
    gap: var(--bk-theme-space-12);
    align-items: center;
    justify-content: space-between;
    margin-bottom: var(--bk-theme-space-16);
  }

  .scene-table-search-wrapper {
    display: flex;
    flex-wrap: nowrap;
    gap: var(--bk-theme-space-8);
    align-items: center;
    margin-left: auto;
  }

  .scene-table-search {
    width: 600px;
  }

  .search-loading-placeholder {
    border-radius: var(--bk-theme-control-radius);
  }

  .section-title {
    display: flex;
    flex-wrap: nowrap;
    gap: var(--bk-theme-space-8);
    align-items: center;
    font-size: 14px;
    font-weight: 700;
    line-height: 22px;
    color: var(--bk-theme-text-strong);
  }

  .info-icon {
    flex-shrink: 0;
    font-size: 14px;
    color: var(--bk-theme-border-strong);
    cursor: pointer;
  }

  /* 时间标签 */
  :deep(.time-label) {
    display: inline-block;
    padding: 0 var(--bk-theme-space-6);
    font-size: 12px;
    line-height: 20px;
    border-radius: var(--bk-theme-tag-radius);
  }

  :deep(.time-label-danger) {
    color: var(--bk-theme-color-danger-2);background-color: var(--bk-theme-fill-danger);
  }

  :deep(.time-label-warning) {
    color: var(--bk-theme-color-warn-2);
    background-color: #fff3e1;
  }

  :deep(.time-label-success) {
    color: var(--bk-theme-color-success-2);background-color: var(--bk-theme-status-success-bg);
  }

  :deep(.domain-cell) {
    display: inline-flex;
    align-items: center;

    .domain-text {
      color: var(--bk-theme-text-strong);
    }

    .domain-jump-icon {
      display: none;
      align-items: center;
      margin-left: var(--bk-theme-space-4);
      font-size: 15px;
      color: var(--bk-theme-color-brand-2);
      cursor: pointer;
    }

    &:hover .domain-jump-icon {
      display: inline-flex;
    }
  }

  :deep(.ml8) {
    margin-left: var(--bk-theme-space-8);
  }

  /* 可用字段下划线链接 */
  :deep(.field-count-link) {
    color: var(--bk-theme-text-strong);
    cursor: pointer;
    border-bottom: 1px dashed var(--bk-theme-border-strong);

    &:hover {
      color: var(--bk-theme-color-brand-2);
      border-bottom-color: var(--bk-theme-color-brand-2);
    }
  }

  /* 可用字段气泡窗内容 */
  :deep(.field-popover-content) {
    max-height: 500px;
  }

  /* PrimaryTable 表格样式。列宽加总小于卡片时表格要铺满，
     空态不要沿用列表页按容器宽度撑开的写法，否则右侧会空出一截并带横向滚动条。 */
  :deep(.t-table) {
    width: 100%;

    table {
      width: 100% !important;
      table-layout: fixed !important;
    }

    /* 空态固定约 6 行高度（对齐 table-skeleton），减轻搜索无结果时高度塌陷 */
    .t-table__empty {
      position: static;
      display: flex;
      align-items: center;
      justify-content: center;
      width: 100% !important;
      min-width: 0;
      max-width: none;
      min-height: calc(var(--row-height, 36px) * 6);
      box-sizing: border-box;
    }

    .t-table__empty-row > td {
      height: auto !important;
    }

    /* TDesign ellipsis 样式（tdesign-vue-next 原生 CSS 未被引入时需要手动补充） */
    .t-text-ellipsis {
      overflow: hidden;
      line-height: 22px;
      text-overflow: ellipsis;
      word-wrap: normal;
      white-space: nowrap;
    }

    th,
    td {
      height: var(--row-height, 36px) !important;
      border-right: none !important;
      border-left: none !important;
    }

    /* 斑马纹表格表头用背景色，覆盖 tdesign 公共主题给 th 的灰底 */
    thead tr {
      background-color: var(--bk-theme-surface-default) !important;
      border-bottom: 1px solid var(--bk-theme-border-default) !important;
    }

    thead th {
      background-color: var(--bk-theme-surface-default) !important;
    }

    /* 内容行 */
    tbody tr:nth-child(even) {
      background-color: var(--bk-theme-table-header-bg) !important;
    }

    tbody tr:nth-child(odd) {
      background-color: var(--bk-theme-surface-default) !important;
    }
  }

  /* 分页器样式（使用 bk-pagination 内置 layout: total/limit/list） */
  .scene-table-pagination {
    padding: var(--bk-theme-space-12) 0 0;

    :deep(.bk-pagination) {
      .is-last {
        margin-left: auto;
      }
    }
  }
</style>
