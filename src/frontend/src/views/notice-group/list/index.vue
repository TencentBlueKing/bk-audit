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
  <div class="notice-group-list bk-theme-card">
    <div class="action-header bk-theme-list-toolbar">
        <auth-button
          action-id="create_notice_group_v2"
          :permission="permissionCheckData.create_notice_group_v2"
          resource-is-scene
          style="width: 88px;"
          theme="primary"
          @click="handleCreate">
          {{ t('新建') }}
        </auth-button>
        <bk-search-select
          v-model="searchValue"
          class="search-input"
          clearable
          :condition="[]"
          :data="searchData"
          :defaut-using-item="{ inputHtml: t('请选择') }"
          :placeholder="t('ID、用户组名称、说明、组内成员、通知方式、被引用、更新人')"
          unique-select
          @update:model-value="handleSearch" />
      </div>
      <render-list
        ref="listRef"
        :columns="tableColumn"
        :data-source="dataSource"
        is-need-scene-id
        :reverse-sort-fields="['name']"
        scene-id-key="scene_id"
        use-skeleton
        @clear-search="handleClearSearch"
        @request-success="handleRequestSuccess" />
  </div>
  <create-group
    ref="createRef"
    @update="handleCreateUpdate" />
  <bk-dialog
    v-model:is-show="showDetail"
    quick-close
    :title="t('用户组详情')"
    width="720">
    <div class="notice-group-view">
      <div class="view-row">
        <span class="view-label">{{ t('用户组名称') }}：</span>
        <span class="view-value">{{ groupItem.group_name || '--' }}</span>
      </div>
      <div class="view-row">
        <span class="view-label">{{ t('组内成员') }}：</span>
        <span
          v-if="groupItem.group_member?.length"
          class="member-tags">
          <span
            v-for="item in groupItem.group_member"
            :key="item"
            class="member-tag">{{ item }}</span>
        </span>
        <span
          v-else
          class="view-value">--</span>
      </div>
      <div class="view-row">
        <span class="view-label">{{ t('通知方式') }}：</span>
        <span
          v-if="groupItem.notice_config?.length"
          class="view-channels">
          <span
            v-for="item in groupItem.notice_config"
            :key="item.msg_type"
            class="view-channel">
            <img
              alt=""
              height="16"
              :src="channelIcon(item.msg_type)"
              width="16">
            {{ channelLabel(item.msg_type) }}
          </span>
        </span>
        <span
          v-else
          class="view-value">--</span>
      </div>
      <div class="view-row">
        <span class="view-label">{{ t('企微群 ID') }}：</span>
        <span class="view-value">--</span>
      </div>
      <div class="view-row">
        <span class="view-label">{{ t('说明') }}：</span>
        <span class="view-value view-description">{{ groupItem.description || '--' }}</span>
      </div>
    </div>
    <template #footer>
      <auth-button
        action-id="edit_notice_group_v2"
        :permission="!!groupItem.permission?.edit_notice_group_v2"
        :resource="groupItem.group_id"
        theme="primary"
        @click="handleEditFromDetail">
        {{ t('编辑') }}
      </auth-button>
    </template>
  </bk-dialog>
</template>
<script setup lang="tsx">
  import type { Column } from 'bkui-vue/lib/table/props';
  import {
    computed,
    onMounted,
    onUnmounted,
    ref,
  } from 'vue';
  import { useI18n } from 'vue-i18n';

  import IamManageService from '@service/iam-manage';
  import NoticeManageService from '@service/notice-group';

  import type NoticeGroupsModel from '@model/notice/notice-group';

  import useEventBus from '@hooks/use-event-bus';
  import useMessage from '@hooks/use-message';
  import useRequest from '@hooks/use-request';
  import useUrlSearch from '@hooks/use-url-search';

  import Tooltips from '@components/show-tooltips-text/index.vue';

  import NoticeChannelSummary from '@/components/notice-channel-summary/index.vue';

  import CreateGroup from '../notice-group-create/index.vue';

  import { getSceneSystemParams } from '@/utils/assist/scene-system-params';
  import getAssetsFile from '@/utils/getAssetsFile';
  interface Groups {
    page: number;
    num_pages: number;
    total: number;
    results: Array<NoticeGroupsModel>;
  }
  interface SearchKey {
    id: string;
    name: string;
    values?: Array<{ id: string; name: string }>;
  }
  const {
    getSearchParams,
  } = useUrlSearch();
  const createRef = ref();
  const { messageSuccess } = useMessage();
  const { t } = useI18n();
  const listRef = ref();
  const searchValue = ref<SearchKey[]>([]);
  const searchData = [
    {
      name: 'ID',
      id: 'group_id',
      placeholder: t('请输入ID'),
    },
    {
      name: t('用户组名称'),
      id: 'group_name',
      placeholder: t('请输入用户组名称'),
    },
    {
      name: t('说明'),
      id: 'description',
      placeholder: t('请输入说明'),
    },
    {
      name: t('组内成员'),
      id: 'group_member',
      placeholder: t('请输入组内成员'),
    },
    {
      name: t('通知方式'),
      id: 'notice_config',
      placeholder: t('请输入通知方式'),
    },
    {
      name: t('被引用'),
      id: 'referenced',
      placeholder: t('请输入被引用'),
    },
    {
      name: t('更新人'),
      id: 'updated_by',
      placeholder: t('请输入更新人'),
    },
  ];
  const showDetail = ref(false);
  const dataSource = NoticeManageService.fetchGroupList;
  const groupItem = ref({} as NoticeGroupsModel);
  const isNeedShowDetail = ref(false);
  const { on: onEvent, off } = useEventBus();
  const permissionCheckData = ref<Record<string, boolean>>({
    create_notice_group_v2: false,
  });
  const moreOpenId = ref<number | null>(null);
  const referenceSamples = [
    { name: '账号密码登录失败监控 (146)' },
    { name: '跨场景高危登录分派审计 (303)' },
  ];
  const closeMoreMenu = () => {
    moreOpenId.value = null;
  };
  const handleDocumentClick = (event: MouseEvent) => {
    if (moreOpenId.value === null) return;
    const target = event.target as HTMLElement | null;
    if (target?.closest?.('.notice-group-more, .bk-dropdown-menu, .tippy-box')) return;
    closeMoreMenu();
  };
  const tableColumn = computed(() => {
    void moreOpenId.value;
    return [
    {
      label: () => 'ID',
      width: 120,
      sort: 'custom',
      field: () => 'group_id',
      render: ({ data }:{data: NoticeGroupsModel}) =>  `#${data.group_id}`,
    },
    {
      label: () => t('用户组名称'),
      sort: 'custom',
      minWidth: 220,
      field: () => 'group_name',
      render: ({ data }:{data: NoticeGroupsModel}) => (
        <a
          onClick={() => handleDetail(data)}>
          <Tooltips data={data.group_name} />
        </a>
      ),
    },
    {
      label: () => t('说明'),
      minWidth: 160,
      render: ({ data }:{data: NoticeGroupsModel}) => (
        data.description
          ? <Tooltips data={data.description} />
          : <span class="cell-empty">--</span>
      ),
    },
    {
      label: () => t('通知方式'),
      minWidth: 180,
      render: ({ data }:{data: NoticeGroupsModel}) => (
        <NoticeChannelSummary channels={(data.notice_config || []).map(item => item.msg_type)} />
      ),
    },
    {
      label: () => t('被引用'),
      width: 96,
      render: () => (
        <bk-popover
          arrow
          placement="top"
          theme="light"
          trigger="click"
          width={408}>
          {{
            default: () => (
              <bk-button
                text
                theme="primary">
                --
              </bk-button>
            ),
            content: () => (
              <div class="reference-preview">
                <bk-alert theme="info">
                  <p>{t('用户组成员变化只影响以后创建的风险；')}</p>
                  <p>{t('用户组被策略引用期间不能删除，请先解除引用。')}</p>
                </bk-alert>
                <table class="reference-table">
                  <thead>
                    <tr>
                      <th>{t('类型')}</th>
                      <th>{t('名称')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {referenceSamples.map(item => (
                      <tr key={item.name}>
                        <td>{t('审计策略')}</td>
                        <td>
                          <span class="reference-name">
                            <span>{item.name}</span>
                            <audit-icon type="jump-link" />
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ),
          }}
        </bk-popover>
      ),
    },
    {
      label: () => t('更新人'),
      minWidth: 120,
      sort: 'custom',
      field: () => 'updated_by',
    },
    {
      label: () => t('更新时间'),
      width: 180,
      sort: 'custom',
      field: () => 'updated_at',
    },
    {
      label: () => t('操作'),
      width: 128,
      fixed: 'right',
      render: ({ data }: {data: NoticeGroupsModel}) => (
        <div class="row-actions">
          <auth-button
            action-id="edit_notice_group_v2"
            theme="primary"
            resource={data.group_id}
            text
            permission={!!data.permission.edit_notice_group_v2}
            onClick={() => handleEdit(data.group_id)}>
            {t('编辑')}
          </auth-button>
          <auth-button
            action-id="create_notice_group_v2"
            permission={permissionCheckData.value.create_notice_group_v2}
            resource-is-scene
            text
            theme="primary"
            onClick={() => handleClone(data.group_id)}>
            {t('克隆')}
          </auth-button>
          <bk-dropdown
            class="notice-group-more"
            isShow={moreOpenId.value === data.group_id}
            placement="bottom-end"
            trigger="manual"
            onShowChange={(show: boolean) => {
              if (!show && moreOpenId.value === data.group_id) {
                moreOpenId.value = null;
              }
            }}>
            {{
              default: () => (
                <button
                  class="more-trigger"
                  type="button"
                  aria-label={t('更多')}
                  onClick={(event: MouseEvent) => {
                    event.stopPropagation();
                    moreOpenId.value = moreOpenId.value === data.group_id ? null : data.group_id;
                  }}>
                  <audit-icon type="more" />
                </button>
              ),
              content: () => (
                <bk-dropdown-menu
                  class="notice-group-more-menu"
                  onClick={(event: MouseEvent) => event.stopPropagation()}>
                  <bk-dropdown-item>
                    <audit-popconfirm
                      content={t('删除后将不可找回')}
                      title={t('确认删除用户组？')}
                      confirmHandler={() => handleRemove(data.group_id)}>
                      <auth-button
                        action-id="delete_notice_group_v2"
                        resource={data.group_id}
                        permission={!!data.permission.delete_notice_group_v2}
                        text>
                        {t('删除')}
                      </auth-button>
                    </audit-popconfirm>
                  </bk-dropdown-item>
                </bk-dropdown-menu>
              ),
            }}
          </bk-dropdown>
        </div>
      ),
    },
  ] as Column[];
  });

  // 获取权限
  useRequest(IamManageService.check, {
    defaultParams: {
      action_ids: 'create_notice_group_v2',
      resources: getSceneSystemParams().scope_id,
    },
    defaultValue: {},
    manual: true,
    onSuccess: (data) => {
      permissionCheckData.value = data;
    },
  });
  // 删除
  const {
    run: remove,
  } = useRequest(NoticeManageService.deleteGroup, {
    defaultValue: {},
    onSuccess: () => {
      listRef.value.refreshList();
      messageSuccess(t('删除成功'));
    },
  });
  const normalizeGroupId = (value: string) => value.replace(/^#/, '').trim();
  const collectSearchKeyword = (list: SearchKey[] = searchValue.value) => {
    let groupId = '';
    let keyword = '';
    list.forEach((item, index) => {
      if (item.values?.length) {
        const value = String(item.values[0].id || item.values[0].name || '').trim();
        if (item.id === 'group_id') {
          groupId = normalizeGroupId(value);
        } else if (!keyword) {
          keyword = value;
        }
        return;
      }
      if (!item.id) {
        return;
      }
      keyword = String(item.id).trim();
      searchValue.value[index] = {
        id: 'group_name',
        name: t('用户组名称'),
        values: [{ id: keyword, name: keyword }],
      };
    });
    if (/^\d+$/.test(groupId)) {
      return groupId;
    }
    return keyword || groupId;
  };
  const restoreSearchValue = (keyword: string) => {
    const text = String(keyword || '').trim();
    if (!text) {
      searchValue.value = [];
      return;
    }
    if (/^\d+$/.test(normalizeGroupId(text))) {
      const id = normalizeGroupId(text);
      searchValue.value = [{
        id: 'group_id',
        name: 'ID',
        values: [{ id, name: id }],
      }];
      return;
    }
    searchValue.value = [{
      id: 'group_name',
      name: t('用户组名称'),
      values: [{ id: text, name: text }],
    }];
  };
  // 搜索
  const handleSearch = (list: SearchKey[] = searchValue.value) => {
    listRef.value.fetchData({
      keyword: collectSearchKeyword(list),
    });
  };
  // 新建
  const handleCreate = () => {
    createRef.value.show();
  };
  const handleCreateUpdate = () => {
    listRef.value.fetchData({ keyword: collectSearchKeyword() });
  };
  // 编辑
  const handleEdit = (id: number) => {
    createRef.value.show(id);
  };
  const handleClone = (id: number) => {
    createRef.value.showClone(id);
  };
  // 清空搜索
  const handleClearSearch = () => {
    searchValue.value = [];
    listRef.value.fetchData({ keyword: '' });
  };
  // 删除
  const handleRemove = (id: number) => {
    remove({
      group_id: id,
    });
  };
  const handleDetail = (data: NoticeGroupsModel) => {
    groupItem.value = data;
    showDetail.value = true;
  };
  const handleEditFromDetail = () => {
    const id = groupItem.value.group_id;
    showDetail.value = false;
    handleEdit(id);
  };
  const channelLabel = (id: string) => {
    const names: Record<string, string> = {
      weixin: '企业微信',
      wechat: '企业微信',
      rtx: '企业微信',
      mail: '邮件',
      email: '邮件',
      sms: '短信',
      voice: '电话',
      phone: '电话',
    };
    return t(names[id] || id);
  };
  const channelIcon = (id: string) => getAssetsFile(
    ['weixin', 'wechat', 'rtx', 'wecom'].includes(id) ? 'weixin.svg' : `${id}.svg`,
  );
  const handleRequestSuccess = (data: Groups) => {
    const { keyword } = getSearchParams();
    if (keyword && isNeedShowDetail.value) {
      handleDetail(data.results[0]);
      isNeedShowDetail.value = false;
    }
  };
  const handleSceneChange = () => {
    listRef.value.fetchData();
  };
  onMounted(() => {
    const { keyword, create } = getSearchParams();
    if (keyword) {
      restoreSearchValue(keyword);
      isNeedShowDetail.value = true;
    } else if (create) {
      handleCreate();
    }
    listRef.value.fetchData({ keyword });
    document.addEventListener('click', handleDocumentClick);
    setTimeout(() => {
      onEvent('scene:change', handleSceneChange);
    }, 1000);
  });

  onUnmounted(() => {
    document.removeEventListener('click', handleDocumentClick);
    off('scene:change', handleSceneChange);
  });
</script>
<style lang="postcss">
  .notice-group-list {
    padding: var(--bk-theme-space-24);

    /* 解决表格悬停超出 */
    .bk-table-fixed .column_fixed {
      bottom: 80px !important;
    }

    .bk-table {
      font-size: var(--bk-theme-font-size-sm);
      color: var(--bk-theme-text-default);
    }

    .cell-empty {
      color: var(--bk-theme-text-weak);
    }

    .action-header {
      display: flex;

      .search-input {
        width: 600px;
        margin-left: auto;
      }
    }
  }

  .notice-group-view {
    display: flex;
    flex-direction: column;
    max-height: 60vh;
    overflow: auto;
  }

  .view-row {
    display: flex;
    gap: var(--bk-theme-space-8);
    align-items: flex-start;
    padding: var(--bk-theme-space-6) 0;
    font-size: var(--bk-theme-font-size-sm);
    line-height: 20px;
  }

  .view-label {
    flex: 0 0 84px;
    color: var(--bk-theme-text-default);
    text-align: right;
  }

  .view-value {
    flex: 1;
    min-width: 0;
    color: var(--bk-theme-text-strong);
  }

  .view-description {
    overflow-wrap: anywhere;
    white-space: pre-wrap;
  }

  .member-tags {
    display: flex;
    flex: 1;
    flex-wrap: wrap;
    gap: var(--bk-theme-space-8);
  }

  .member-tag {
    display: inline-flex;
    align-items: center;
    height: var(--bk-theme-tag-height);
    padding: 0 var(--bk-theme-space-8);
    color: var(--bk-theme-text-default);
    background: var(--bk-theme-surface-soft);
    border-radius: var(--bk-theme-tag-radius);
  }

  .view-channels {
    display: flex;
    flex: 1;
    flex-wrap: wrap;
    gap: var(--bk-theme-space-16);
    color: var(--bk-theme-text-strong);
  }

  .view-channel {
    display: inline-flex;
    gap: var(--bk-theme-space-4);
    align-items: center;
  }

  .row-actions {
    display: flex;
    gap: var(--bk-theme-space-12);
    align-items: center;
  }

  .more-trigger {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 24px;
    height: 24px;
    padding: 0;
    color: var(--bk-theme-text-weak);
    cursor: pointer;
    background: transparent;
    border: 0;
  }

  ul.bk-dropdown-menu.notice-group-more-menu {
    min-width: 96px;
  }

  .notice-group-more-menu .bk-dropdown-item {
    padding: 0 var(--bk-theme-space-12);
  }

  .notice-group-more-menu :deep(.bk-button-text) {
    justify-content: flex-start;
    width: 100%;
    color: var(--bk-theme-text-default);
  }

  .reference-preview {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-12);
  }

  .reference-preview p {
    margin: 0;
    font-size: var(--bk-theme-font-size-sm);
    line-height: 20px;
  }

  .reference-table {
    width: 100%;
    font-size: var(--bk-theme-font-size-sm);
    line-height: 20px;
    border-collapse: collapse;
  }

  .reference-table th {
    height: 32px;
    padding: 0 var(--bk-theme-space-12);
    font-weight: 400;
    color: var(--bk-theme-text-weak);
    text-align: left;
    background: var(--bk-theme-surface-muted);
    border-bottom: 1px solid var(--bk-theme-border-weak);
  }

  .reference-table th:first-child,
  .reference-table td:first-child {
    width: 108px;
  }

  .reference-table td {
    height: 32px;
    padding: 0 var(--bk-theme-space-12);
    color: var(--bk-theme-text-default);
  }

  .reference-table tbody tr:nth-child(even) td {
    background: var(--bk-theme-surface-subtle);
  }

  .reference-name {
    display: inline-flex;
    gap: var(--bk-theme-space-8);
    align-items: center;
    color: var(--bk-theme-text-strong);
  }
</style>
