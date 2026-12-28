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
  <div class="system-list-page bk-theme-card">
    <div class="action-header bk-theme-list-toolbar">
        <system-access-dropdown />
        <bk-search-select
          v-model="searchValue"
          class="search-input"
          clearable
          :data="searchSelectData"
          :defaut-using-item="{ inputHtml: t('请选择') }"
          :placeholder="t('搜索系统名称、系统ID')"
          unique-select
          @update:model-value="handleSearch" />
      </div>
      <render-list
        ref="listRef"
        :border="['row']"
        class="audit-highlight-table"
        :columns="tableColumn"
        :data-source="dataSource"
        :reverse-sort-fields="['system_id','status']"
        :settings="settings"
        use-skeleton
        @clear-search="handleClearSearch"
        @column-filter="handleColumnFilter"
        @on-setting-change="handleSettingChange"
        @request-success="handleRequestSuccess" />
  </div>
</template>
<script setup lang="tsx">
  import type { Column } from 'bkui-vue/lib/table/props';
  import {
    computed,
    onMounted,
    ref,
    watch,
  } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRouter } from 'vue-router';

  import MetaManageService from '@service/meta-manage';

  import type SyetemModel from '@model/meta/system';

  import EditTag from '@components/edit-box/tag.vue';

  import systemIconUrl from '@images/system.svg';

  import SystemAccessDropdown from './components/system-access-dropdown.vue';

  import useRequest from '@/hooks/use-request';


  interface Syetem {
    page: number;
    num_pages: number;
    total: number;
    results: Array<SyetemModel>
  }

  interface ISettings{
    checked: Array<string>,
    fields: Record<string, any>[],
    size: string
  }

  enum FullEnum {
    FULL = 'full',
    FUZZY = 'fuzzy'
  }
  enum SortScope {
    CURRENT = 'current',
    ALL = 'all'
  }
  const { t } = useI18n();
  const router = useRouter();

  const tableColumn = [
    {
      label: () => t('系统名称'),
      field: () => 'name',
      minWidth: 240,
      render: ({ data }: {data: SyetemModel}) => (
        <div style="display: flex; align-items: center; gap: var(--bk-theme-space-8); min-width: 0;">
          <img
            src={data.logo_url || systemIconUrl}
            style="width: 16px; height: 16px; flex-shrink: 0;"
            onError={(event: Event) => {
              const img = event.currentTarget as HTMLImageElement;
              if (img.dataset.fallback === '1') {
                return;
              }
              img.dataset.fallback = '1';
              img.src = systemIconUrl;
            }} />
          <span
            class={data.permission.edit_system ? 'system-name-link' : ''}
            style="overflow: hidden; text-overflow: ellipsis; white-space: nowrap;"
            onClick={data.permission.edit_system ? () => handleRowClick(data) : undefined}>
            {data.name}
          </span>
        </div>
      ),
      // render: ({ data }: {data: SyetemModel}) => {
      //   const isNew = isNewData(data);
      //   const to = {
      //     name: 'systemDetail',
      //     params: {
      //       id: data.system_id,
      //     },
      //     query: {
      //       type: data.permission_type,
      //     },
      //   };
      //   return (isNew
      //     ? <div style='display: flex;align-items: center;'>
      //       <auth-router-link
      //         id={`systemDetailLink${data.system_id}`}
      //         permission={data.permission.view_system}
      //         actionId='view_system'
      //         resource={data.system_id}
      //         resourceTypeId="system"
      //         to={to}>
      //         {data.name}
      //       </auth-router-link>
      //       <img
      //         class='table-new-tip'
      //         src={getAssetsFile('new-tip.png')}/>
      //     </div>
      //     : <auth-router-link
      //       id={`systemDetailLink${data.system_id}`}
      //       permission={data.permission.view_system}
      //       actionId='view_system'
      //       resource={data.system_id}
      //       resourceTypeId="system"
      //       to={to}>
      //       {data.name}
      //     </auth-router-link>
      //   );
      // },
    },
    {
      label: () => t('系统 ID'),
      field: () => 'instance_id',
      width: '180px',
    },
    {
      label: () => t('系统负责人'),
      field: () => 'managers',
      minWidth: 180,
      render: ({ data }: {data: SyetemModel}) => <EditTag data={data.managers} isUser key={data.id}/>,
    },
    {
      label: () => t('系统来源'),
      sort: 'custom',
      filter: {
        list: [
          {
            text: t('权限中心V3'),
            value: 'iam_v3',
          },
          {
            text: t('权限中心V4'),
            value: 'iam_v4',
          },
          {
            text: t('审计中心'),
            value: 'bk_audit',
          },
        ],
        filterScope: SortScope.ALL,
        match: FullEnum.FUZZY,
        btnSave: t('确定'),
        btnReset: t('重置'),
      },
      field: () => 'source_type',
      minWidth: 140,
      render: ({ data }: {data: SyetemModel}) => (GlobalChoices.value.meta_system_source_type.find(item => item.id === data.source_type)?.name || '--'),
    },
    {
      label: () => t('权限模型'),
      field: () => 'resource_type_count',
      minWidth: 200,
      render: ({ data }: {data: SyetemModel}) => <>{
        (!data.resource_type_count && !data.action_count)
          ? <span class="permission-model-unset">-</span>
          : <span class="permission-model-configured">
            {t('权限模型统计', {
              resource: data.resource_type_count,
              action: data.action_count,
            })}
          </span>
      }</>,
    },
    {
      label: () => t('系统状态'),
      width: '200px',
      filter: {
        list: [
          {
            text: t('待完善'),
            value: 'incomplete',
          },
          {
            text: t('数据异常'),
            value: 'abnormal',
          },
          {
            text: t('正常'),
            value: 'normal',
          },
        ],
        filterScope: SortScope.ALL,
        match: FullEnum.FUZZY,
        btnSave: t('确定'),
        btnReset: t('重置'),
      },
      field: () => 'system_status',
      render: ({ data }: {data: SyetemModel}) => {
        if (!data.system_status) {
          return '--';
        }
        return (
           <bk-tag
              theme={systemStatusThemeMap(data.system_status)}
             >
             { systemStatusMap(data.system_status)}
            </bk-tag>
        );
      },
    },
    {
      label: () => t('数据上报状态'),
      width: '200px',
      filter: {
        list: [
          {
            text: t('正常'),
            value: 'normal',
          },
          {
            text: t('未配置'),
            value: 'unset',
          },
          {
            text: t('无数据'),
            value: 'nodata',
          },
        ],
        filterScope: SortScope.ALL,
        match: FullEnum.FUZZY,
        btnSave: t('确定'),
        btnReset: t('重置'),
      },
      field: () => 'status',
      render: ({ data }: {data: SyetemModel}) => {
        if (!data.status_msg) {
          return '--';
        }
        return (
          <span class="report-status">
            <audit-icon svg class="report-status-icon" type={reportStatusIconMap[data.status] || 'default'} />
            <span>{ data.status_msg }</span>
          </span>
        );
      },
    },
    {
      label: () => t('最近数据时间'),
      sort: 'custom',
      field: () => 'last_time',
      width: '180px',
      render: ({ data }: {data: SyetemModel}) => data.last_time || '--',
    },
    {
      label: () => t('应用ID'),
      sort: 'custom',
      field: () => 'clients',
      width: '180px',
      render: ({ data }: {data: SyetemModel}) => data.clients.join(',') || '--',
    },
    {
      label: () => t('系统域名'),
      sort: 'custom',
      field: () => 'system_url',
      width: '180px',
    },
    {
      label: () => t('创建时间'),
      field: () => 'created_at',
      width: 170,
      render: ({ data }: {data: SyetemModel}) => data.created_at || '--',
    },
    {
      label: () => t('创建人'),
      field: () => 'created_by',
      width: 140,
      render: ({ data }: {data: SyetemModel}) => <audit-user-display user-id={data.created_by} />,
    },
  ] as Column[];

  const listRef = ref();
  const dataSource = (params: any) => MetaManageService.fetchSystemList({ ...params, audit_status: 'accessed', filter_actions: 'edit_system,view_system' });

  interface SearchKey {
    id: string;
    name: string;
    values: Array<{ id: string; name: string }>;
  }

  // 进出管理页会销毁列表组件，用 sessionStorage 记住搜索条件
  const SEARCH_STORAGE_KEY = 'system_list_search';
  const loadSearchValue = (): SearchKey[] => {
    try {
      const raw = sessionStorage.getItem(SEARCH_STORAGE_KEY);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  };
  const persistSearchValue = (value: SearchKey[]) => {
    if (value?.length) {
      sessionStorage.setItem(SEARCH_STORAGE_KEY, JSON.stringify(value));
      return;
    }
    sessionStorage.removeItem(SEARCH_STORAGE_KEY);
  };
  const buildKeywordFromSearch = (keyword: SearchKey[] = []) => {
    const parts: string[] = [];
    keyword.forEach((item) => {
      if (item.values?.length) {
        parts.push(...item.values.map(v => v.id).filter(Boolean));
      }
    });
    return parts.join(',') || '';
  };

  const searchValue = ref<SearchKey[]>(loadSearchValue());
  watch(searchValue, (val) => {
    persistSearchValue(val);
  }, { deep: true });

  const searchSelectData = [
    {
      name: t('系统名称'),
      id: 'name',
      placeholder: t('请输入系统名称'),
    },
    {
      name: t('系统ID'),
      id: 'system_id',
      placeholder: t('请输入系统ID'),
    },
  ];
  const systemStatusMap = (status: string) => {
    const map: Record<string, string> = {
      incomplete: t('待完善'),
      abnormal: t('数据异常'),
      normal: t('正常'),
    };
    return map[status] || status;
  };
  const systemStatusThemeMap = (status: string) => {
    const map: Record<string, string> = {
      incomplete: 'warning',
      abnormal: 'danger',
      normal: 'success',
    };
    return map[status] || 'default';
  };
  const reportStatusIconMap: Record<string, string> = {
    normal: 'success',
    nodata: 'failed',
    unset: 'default',
  };
  const disabledMap: Record<string, string> = {
    name: 'name',
    instance_id: 'instance_id',
    managers: 'managers',
    resource_type_count: 'resource_type_count',
    status: 'status',
    last_time: 'last_time',
  };
  const initSettings = () => ({
    fields: tableColumn.reduce((
      res: Array<{ label: string; field: string; disabled: boolean }>,
      item: any,
    ) => {
      if (item.field) {
        res.push({
          label: item.label(),
          field: item.field(),
          disabled: !!disabledMap[item.field()],
        });
      }
      return res;
    }, [] as Array<{
      label: string, field: string, disabled: boolean,
    }>),
    checked: ['name', 'instance_id', 'managers', 'resource_type_count', 'status', 'last_time', 'system_status'],
    showLineHeight: false,
    trigger: 'manual' as const,  // 添加 as const 类型断言
  });
  const settings = computed(() => {
    const defaultSettings = initSettings(); // 获取最新的默认配置
    const jsonStr = localStorage.getItem('audit-system-list-setting');

    if (!jsonStr) return defaultSettings;

    try {
      const savedSettings = JSON.parse(jsonStr);

      // 字段合并：以默认配置为基础，合并用户保存的字段状态
      const mergedFields = defaultSettings.fields.map((defaultField) => {
        const savedField = savedSettings.fields?.find((f: any) => f.field === defaultField.field);
        // 保留新字段配置，仅继承用户设置的disabled状态
        return savedField
          ? { ...defaultField, disabled: savedField.disabled }
          : defaultField;
      });

      // 选中的字段合并：保留用户选择 + 新增的默认选中字段
      const savedCheckedSet = new Set(savedSettings.checked || []);
      const newDefaultChecked = defaultSettings.checked
        .filter(field => !savedCheckedSet.has(field)); // 找出新增的默认选中字段
      const mergedChecked = [...(savedSettings.checked || []), ...newDefaultChecked]
        .filter(field => mergedFields.some(f => f.field === field)); // 过滤无效字段

      return {
        ...defaultSettings,       // 保留最新默认配置的其他属性
        fields: mergedFields,     // 合并后的字段配置
        checked: mergedChecked,   // 合并后的选中字段
        showLineHeight: false,    // 强制重置行高设置
        trigger: 'manual' as const,  // 添加 as const 类型断言
      };
    } catch (e) {
      console.error('本地设置解析失败，使用默认配置', e);
      return defaultSettings;
    }
  });

  const {
    data: GlobalChoices,
  } = useRequest(MetaManageService.fetchGlobalChoices, {
    defaultValue: {},
    manual: true,
  });

  const handleSettingChange = (setting: ISettings) => {
    localStorage.setItem('audit-system-list-setting', JSON.stringify(setting));
  };

  // 搜索（接口仍使用 keyword，聚合各条件值）
  const handleSearch = (keyword: SearchKey[] = searchValue.value) => {
    listRef.value.fetchData({
      keyword: buildKeywordFromSearch(keyword),
    });
  };

  // 点击整行
  const handleRowClick = (row: any) => {
    router.push({
      name: 'systemInfo',
      params: {
        id: row.system_id,
      },
      query: {
        type: row.permission_type,
      },
    });
  };
  // 清空搜索
  const handleClearSearch = () => {
    searchValue.value = [];
    persistSearchValue([]);
    listRef.value.fetchData({ keyword: '' });
  };
  // 筛选过滤
  const handleColumnFilter = (checkedObj: Record<string, any>) => {
    const checkField = checkedObj.column.field();
    const value = checkedObj.checked.join(',');
    listRef.value.fetchData({
      [checkField]: value,
    });
  };

  // 判断是否是新建数据
  const isNewData = (data: SyetemModel) => {
    if (!data.created_at) {
      return false;
    }
    const time = new Date(data.created_at).getTime();
    const now = new Date().getTime();
    const diff = Math.abs(now - time);
    const isNew = diff < (5 * 60 * 1000);
    return isNew;
  };

  // 将新建的tr高亮
  const setNewCreateTrHighlight = (index: number, isNew : boolean) => {
    const domList = document.querySelectorAll(`.audit-highlight-table .bk-table-body tbody tr:nth-child(${index + 1}) td`);
    if (domList) {
      domList.forEach((dom) => {
        const el = dom as HTMLElement;
        el.style.background = isNew ? 'var(--bk-theme-table-row-new-bg)' : '';
      });
    }
  };

  const handleRequestSuccess = (data: Syetem) => {
    setTimeout(() => {
      data.results.forEach((item, index) => {
        const isNew = isNewData(item);
        setNewCreateTrHighlight(index, isNew);
      });
    }, 1000);
  };

  onMounted(() => {
    listRef.value.fetchData({
      keyword: buildKeywordFromSearch(searchValue.value),
    });
  });

</script>
<style lang="postcss">
  .system-list-page .permission-model-unset {
    color: var(--bk-theme-text-default);
  }

  .system-list-page .permission-model-configured {
    white-space: nowrap;
  }

  .system-list-page {
    padding: var(--bk-theme-space-24);

    .action-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
    }

    .search-input {
      width: 480px;
    }

    .audit-render-list {
      td {
        cursor: pointer;
      }

      .table-new-tip {
        height: 14px;
        margin-left: var(--bk-theme-space-8);
      }

      .system-name-link {
        color: var(--bk-theme-color-brand-2);
        cursor: pointer;

        &:hover {
          color: var(--bk-theme-color-brand-1);
        }
      }

      .report-status {
        display: inline-flex;
        align-items: center;
        gap: var(--bk-theme-space-8);

        .report-status-icon {
          flex: none;
          width: 12px;
          height: 12px;
          font-size: 12px;
        }
      }
    }
  }
</style>
