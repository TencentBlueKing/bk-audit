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
          :get-menu-list="getMenuList"
          :placeholder="t('ID、用户组名称、说明、组内成员、通知方式、被引用、更新人')"
          unique-select
          :validate-values="validateValues"
          @update:model-value="handleSearch" />
      </div>
      <render-list
        ref="listRef"
        :columns="tableColumn"
        :data-source="dataSource"
        :row-class="getRowClass"
        is-need-scene-id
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
          v-if="noticeChannelIds(groupItem).length"
          class="view-channels">
          <span
            v-for="id in noticeChannelIds(groupItem)"
            :key="id"
            class="view-channel">
            <img
              alt=""
              height="16"
              :src="channelIcon(id)"
              width="16">
            {{ channelLabel(id) }}
          </span>
        </span>
        <span
          v-else
          class="view-value">--</span>
      </div>
      <div
        v-if="noticeChannelIds(groupItem).includes('wecom_group')"
        class="view-row">
        <span class="view-label">{{ t('企微群 ID') }}：</span>
        <span class="view-value">{{ wecomChatIds(groupItem) }}</span>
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
  import { useRouter } from 'vue-router';

  import IamManageService from '@service/iam-manage';
  import MetaManageService from '@service/meta-manage';
  import NoticeManageService from '@service/notice-group';

  import type NoticeGroupsModel from '@model/notice/notice-group';
  import {
    isEmailMember,
    NOTICE_ROLE_VALUES,
    type NoticeGroupReference,
  } from '@model/notice/notice-protocol';

  import useEventBus from '@hooks/use-event-bus';
  import useMessage from '@hooks/use-message';
  import useRequest from '@hooks/use-request';
  import useUrlSearch from '@hooks/use-url-search';

  import Tooltips from '@components/show-tooltips-text/index.vue';

  import NoticeChannelSummary from '@/components/notice-channel-summary/index.vue';

  import CreateGroup from '../notice-group-create/index.vue';

  import { getSceneContextQuery, getSceneSystemParams } from '@/utils/assist/scene-system-params';
  import getAssetsFile from '@/utils/getAssetsFile';
  interface Groups {
    page: number;
    num_pages: number;
    total: number;
    results: Array<NoticeGroupsModel>;
  }
  interface SearchOption {
    id: string;
    name: string;
    disabled?: boolean;
  }
  interface SearchKey {
    id: string;
    name: string;
    type?: string;
    values?: Array<SearchOption>;
  }
  interface SearchData {
    id: string;
    name: string;
    placeholder?: string;
    children?: Array<SearchOption>;
    onlyRecommendChildren?: boolean;
    async?: boolean;
  }
  const {
    getSearchParams,
  } = useUrlSearch();
  const createRef = ref();
  const { messageSuccess } = useMessage();
  const { t } = useI18n();
  const router = useRouter();
  const listRef = ref();
  const searchValue = ref<SearchKey[]>([]);
  const roleOptions: SearchOption[] = NOTICE_ROLE_VALUES.map(role => ({
    id: role,
    name: t(role),
  }));
  const channelOptions = ref<SearchOption[]>([]);
  const strategyOptions = ref<SearchOption[]>([]);
  const strategyOptionsReady = ref(false);
  const EMPTY_REFERENCED_STRATEGY_ID = '__empty_referenced_strategy__';
  const PENDING_REFERENCED_STRATEGY_ID = '__pending_referenced_strategy__';
  const getStrategyMenuOptions = (options: SearchOption[]) => {
    if (options.length) return options;
    if (!strategyOptionsReady.value) {
      return [{
        id: PENDING_REFERENCED_STRATEGY_ID,
        name: t('请选择被引用策略'),
        disabled: true,
      }];
    }
    return [{
      id: EMPTY_REFERENCED_STRATEGY_ID,
      name: t('暂无被引用策略'),
      disabled: true,
    }];
  };
  const buildSearchData = (): SearchData[] => [
    {
      name: 'ID',
      id: 'group_id',
      placeholder: t('请输入ID'),
      async: false,
    },
    {
      name: t('用户组名称'),
      id: 'group_name',
      placeholder: t('请输入用户组名称'),
      async: false,
    },
    {
      name: t('说明'),
      id: 'description',
      placeholder: t('请输入说明'),
      async: false,
    },
    {
      name: t('组内成员'),
      id: 'member',
      placeholder: t('选择内置对象，或输入用户名、邮箱'),
      async: true,
      children: roleOptions,
    },
    {
      name: t('通知方式'),
      id: 'notice_config',
      placeholder: t('请选择通知方式'),
      async: true,
      onlyRecommendChildren: true,
      children: channelOptions.value,
    },
    {
      name: t('被引用'),
      id: 'strategy_id',
      placeholder: t('请选择被引用策略'),
      async: true,
      onlyRecommendChildren: true,
      children: getStrategyMenuOptions(strategyOptions.value),
    },
    {
      name: t('更新人'),
      id: 'updated_by',
      placeholder: t('请输入更新人'),
      async: false,
    },
  ];
  const searchData = ref<SearchData[]>(buildSearchData());
  const showDetail = ref(false);
  const SORTABLE_FIELDS = new Set(['group_id', 'reference_count', 'updated_at']);
  // render-list 产出 sort: ['-field'] / ['field']，用户组接口使用 order_field + order_type
  const dataSource = (params: Record<string, any> = {}) => {
    const {
      sort,
      order_field: orderFieldFromParams,
      order_type: orderTypeFromParams,
      ...rest
    } = params;
    let orderField = orderFieldFromParams;
    let orderType = orderTypeFromParams;
    const primarySort = Array.isArray(sort) ? sort[0] : sort;
    if (primarySort && typeof primarySort === 'string') {
      const isDesc = primarySort.startsWith('-');
      orderField = isDesc ? primarySort.slice(1) : primarySort;
      orderType = isDesc ? 'desc' : 'asc';
    }
    const request = !orderField || !SORTABLE_FIELDS.has(String(orderField))
      ? NoticeManageService.fetchGroupList(rest)
      : NoticeManageService.fetchGroupList({
        ...rest,
        order_field: orderField,
        order_type: orderType || 'asc',
      });
    return request.then(async (data: Groups) => ({
      ...data,
      results: await pinHighlightRow(data.results || []),
    }));
  };
  const groupItem = ref({} as NoticeGroupsModel);
  const isNeedShowDetail = ref(false);
  const { on: onEvent, off } = useEventBus();
  const permissionCheckData = ref<Record<string, boolean>>({
    create_notice_group_v2: false,
  });
  const moreOpenId = ref<number | null>(null);
  const highlightNewId = ref<number | null>(null);
  const pinnedNewRow = ref<NoticeGroupsModel | null>(null);
  const getRowClass = (row: NoticeGroupsModel) => (
    highlightNewId.value != null && String(row?.group_id) === String(highlightNewId.value)
      ? 'new-row'
      : ''
  );
  const pinHighlightRow = async (results: Array<NoticeGroupsModel>) => {
    const highlightId = highlightNewId.value;
    if (highlightId == null) return results;
    const list = [...results];
    const idx = list.findIndex(item => String(item?.group_id) === String(highlightId));
    let pinned = idx >= 0 ? list.splice(idx, 1)[0] : null;
    if (!pinned && pinnedNewRow.value && String(pinnedNewRow.value.group_id) === String(highlightId)) {
      pinned = pinnedNewRow.value;
    }
    if (!pinned) {
      pinned = await NoticeManageService.getGroupDetail({
        group_id: String(highlightId),
      }).catch(() => null);
      if (pinned && !pinned.permission) {
        pinned.permission = {};
      }
      if (pinned) {
        pinnedNewRow.value = pinned;
      }
    } else {
      pinnedNewRow.value = pinned;
    }
    if (!pinned) return results;
    list.unshift(pinned);
    return list;
  };
  const wecomChatIds = (group: NoticeGroupsModel) => {
    const items = (group.wecom_groups || []).filter(item => item.chat_id);
    if (!items.length) {
      return '--';
    }
    return items.map((item) => {
      if (item.use_default_bot_key === true) {
        return `${item.chat_id}（${t('默认机器人')}）`;
      }
      if (item.use_default_bot_key === false) {
        return `${item.chat_id}（${t('自定义机器人')}）`;
      }
      return item.chat_id;
    }).join(', ');
  };
  const noticeChannelIds = (group: NoticeGroupsModel) => {
    const ids = (group.notice_config || []).map(item => item.msg_type);
    if ((group.wecom_groups || []).length && !ids.includes('wecom_group')) {
      ids.push('wecom_group');
    }
    return ids;
  };
  const referenceTypeLabel = (type: string) => (type === 'strategy' ? t('审计策略') : type);
  const hasReferenceId = (id: NoticeGroupReference['resource_id']) => (
    id !== undefined && id !== null && String(id).trim() !== ''
  );
  const formatReferenceName = (item: NoticeGroupReference) => (
    hasReferenceId(item.resource_id)
      ? `${item.resource_name} (${item.resource_id})`
      : item.resource_name
  );
  const handleReferenceStrategyJump = (resourceId: NoticeGroupReference['resource_id']) => {
    if (!hasReferenceId(resourceId)) return;
    const url = router.resolve({
      name: 'strategyList',
      query: {
        strategy_id: String(resourceId),
        ...getSceneContextQuery(),
      },
    }).href;
    window.open(url, '_blank');
  };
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
      minWidth: 220,
      field: () => 'group_name',
      render: ({ data }:{data: NoticeGroupsModel}) => (
        <a
          onClick={() => handleDetail(data)}>
          <Tooltips
            data={data.group_name}
            tooltipContentClass="notice-group-tooltip"
            tooltipMaxHeight="min(240px, 40vh)" />
        </a>
      ),
    },
    {
      label: () => t('说明'),
      minWidth: 160,
      render: ({ data }:{data: NoticeGroupsModel}) => (
        data.description
          ? <Tooltips
            data={data.description}
            tooltipContentClass="notice-group-tooltip"
            tooltipMaxHeight="min(240px, 40vh)" />
          : <span class="cell-empty">--</span>
      ),
    },
    {
      label: () => t('通知方式'),
      minWidth: 180,
      render: ({ data }:{data: NoticeGroupsModel}) => (
        <NoticeChannelSummary channels={noticeChannelIds(data)} />
      ),
    },
    {
      label: () => t('被引用'),
      width: 110,
      sort: 'custom',
      field: () => 'reference_count',
      render: ({ data }:{data: NoticeGroupsModel}) => {
        const references = data.references || [];
        const count = data.reference_count ?? references.length;
        if (!count) {
          return <span class="cell-empty">--</span>;
        }
        return (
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
                  {count}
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
                      {references.map(item => (
                        <tr key={`${item.resource_type}-${item.resource_id ?? item.resource_name}`}>
                          <td>{referenceTypeLabel(item.resource_type)}</td>
                          <td>
                            <span class="reference-name">
                              <Tooltips
                                data={formatReferenceName(item)}
                                tooltipContentClass="notice-group-tooltip"
                                tooltipMaxHeight="min(240px, 40vh)" />
                              {item.resource_type === 'strategy' && hasReferenceId(item.resource_id) ? (
                                <button
                                  aria-label={t('查看策略')}
                                  class="reference-jump"
                                  data-testid="notice-group-reference-jump"
                                  type="button"
                                  onClick={(event: MouseEvent) => {
                                    event.stopPropagation();
                                    handleReferenceStrategyJump(item.resource_id);
                                  }}>
                                  <audit-icon type="jump-link" />
                                </button>
                              ) : null}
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
        );
      },
    },
    {
      label: () => t('更新人'),
      minWidth: 120,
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
                    {data.permission.delete_notice_group_v2 && data.references?.length ? (
                      <span
                        class="referenced-delete"
                        v-bk-tooltips={{
                          content: t('该用户组已被 {count} 个策略引用，不能删除，请先解除引用', {
                            count: data.reference_count || data.references.length,
                          }),
                          placement: 'left',
                        }}>
                        <auth-button
                          action-id="delete_notice_group_v2"
                          resource={data.group_id}
                          permission
                          disabled
                          text>
                          {t('删除')}
                        </auth-button>
                      </span>
                    ) : (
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
                    )}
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
  const filterOptions = (options: SearchOption[], keyword: string) => {
    const text = keyword.trim().toLowerCase();
    if (!text) return options;
    return options.filter(option => option.name.toLowerCase().includes(text)
      || option.id.toLowerCase().includes(text));
  };
  const syncSearchOptions = (id: string, options: SearchOption[]) => {
    searchData.value = buildSearchData();
    searchValue.value = searchValue.value.map((item) => {
      if (item.id !== id || !item.values?.length) return item;
      const option = options.find(entry => entry.id === String(item.values?.[0].id));
      return option ? { ...item, values: [{ ...option }] } : item;
    });
  };

  const {
    run: fetchMsgType,
  } = useRequest(NoticeManageService.fetchMsgType, {
    defaultValue: [],
  });
  let channelOptionsTask: Promise<SearchOption[]> | null = null;
  const loadChannelOptions = () => {
    if (!channelOptionsTask) {
      channelOptionsTask = fetchMsgType()
        .then((data: Array<{ id: string; name: string }>) => {
          channelOptions.value = (data || []).map((item) => {
            const label = channelLabel(item.id);
            return {
              id: item.id,
              name: item.id === 'weixin' || label === item.id ? t(item.name || item.id) : label,
            };
          });
          syncSearchOptions('notice_config', channelOptions.value);
          return channelOptions.value;
        })
        .catch(() => {
          channelOptionsTask = null;
          return [];
        });
    }
    return channelOptionsTask;
  };

  const {
    run: fetchReferencedStrategies,
  } = useRequest(NoticeManageService.fetchReferencedStrategies, {
    defaultValue: [],
  });
  let strategyOptionsTask: Promise<SearchOption[]> | null = null;
  let strategyScopeId: string | null = null;
  const loadStrategyOptions = () => {
    const scopeId = String(getSceneSystemParams().scope_id || '');
    if (strategyOptionsTask && strategyScopeId === scopeId) {
      return strategyOptionsTask;
    }
    strategyScopeId = scopeId;
    strategyOptions.value = [];
    strategyOptionsReady.value = false;
    const task: Promise<SearchOption[]> = fetchReferencedStrategies(
      scopeId ? { scene_id: scopeId } : {},
    )
      .then((list) => {
        const result = (list || []).map((item) => {
          const id = String(item.id);
          return { id, name: `${item.name} (${id})` };
        });
        if (strategyOptionsTask === task) {
          strategyOptions.value = result;
          strategyOptionsReady.value = true;
          syncSearchOptions('strategy_id', result);
        }
        return result;
      })
      .catch(() => {
        if (strategyOptionsTask === task) {
          strategyOptionsTask = null;
          strategyOptionsReady.value = true;
          syncSearchOptions('strategy_id', []);
        }
        return [];
      });
    strategyOptionsTask = task;
    return task;
  };

  const {
    run: fetchUserList,
  } = useRequest(MetaManageService.fetchUserList, {
    defaultValue: { count: 0, results: [] },
  });
  const getMemberOptions = async (keyword: string) => {
    const text = keyword.trim();
    if (!text) return roleOptions;
    const selected = searchValue.value.find(item => item.id === 'member')?.values?.[0];
    if (selected && selected.name === text) {
      return [selected, ...roleOptions.filter(option => option.id !== selected.id)];
    }
    const roles = filterOptions(roleOptions, text);
    if (isEmailMember(text)) {
      return [{ id: text, name: text }, ...roles];
    }
    const userList = await fetchUserList({
      fuzzy_lookups: text,
      page: 1,
      page_size: 30,
    }).catch(() => ({ results: [] }));
    const users = (userList?.results || []).map(user => ({
      id: user.username,
      name: user.display_name ? `${user.username}(${user.display_name})` : user.username,
    }));
    return [...roles, ...users];
  };
  const memberOptionMap = new Map<string, SearchOption>(roleOptions.map(option => [option.name, option]));
  const getMenuList = async (item: SearchData | undefined, keyword: string) => {
    if (!item) return searchData.value;
    if (item.id === 'member') {
      const options = await getMemberOptions(keyword || '');
      options.forEach(option => memberOptionMap.set(option.name, option));
      return options;
    }
    if (item.id === 'notice_config') {
      return filterOptions(await loadChannelOptions(), keyword || '');
    }
    if (item.id === 'strategy_id') {
      const loaded = await loadStrategyOptions();
      const options = filterOptions(loaded, keyword || '');
      if (options.length) return options;
      if (loaded.length) {
        return [{
          id: EMPTY_REFERENCED_STRATEGY_ID,
          name: t('暂无数据'),
          disabled: true,
        }];
      }
      return getStrategyMenuOptions(options);
    }
    return [];
  };
  const findOption = (options: SearchOption[], value: string) => (
    options.find(option => option.id === value || option.name === value)
  );
  const resolveSearchValue = (id: string, value: string) => {
    if (id === 'group_id') return normalizeGroupId(value);
    if (id === 'member') return memberOptionMap.get(value)?.id || value;
    if (id === 'notice_config') return findOption(channelOptions.value, value)?.id || value;
    if (id === 'strategy_id') return findOption(strategyOptions.value, value)?.id || value;
    return value;
  };
  const validateValues = async (item: SearchData | null, values: SearchOption[]) => {
    const value = String(values?.[0]?.id ?? '').trim();
    if (!item || !value) return true;
    if (item.id === 'group_id') {
      return /^\d+$/.test(normalizeGroupId(value)) ? true : t('ID只允许输入整数');
    }
    return true;
  };

  const collectSearchParams = (list: SearchKey[] = searchValue.value) => {
    const params: Record<string, string> = {};
    const knownIds = new Set(searchData.value.map(item => item.id));
    list.forEach((item) => {
      if (item.type === 'text' || !knownIds.has(item.id)) {
        const keyword = String(item.id || item.name || '').trim();
        if (keyword) {
          params.keyword = /^#\d+$/.test(keyword) ? normalizeGroupId(keyword) : keyword;
        }
        return;
      }
      const selected = item.values?.[0];
      const value = String(selected?.id || selected?.name || '').trim();
      if (!value) return;
      params[item.id] = resolveSearchValue(item.id, value);
    });
    return params;
  };
  const restoreSearchValue = (params: Record<string, any>) => {
    const restored: SearchKey[] = [];
    searchData.value.forEach((item) => {
      const value = String(params[item.id] ?? '').trim();
      if (!value) return;
      const option = item.children?.find(child => child.id === value);
      restored.push({
        id: item.id,
        name: item.name,
        values: [{ id: value, name: option?.name || value }],
      });
    });
    const keyword = String(params.keyword || '').trim();
    if (keyword) {
      restored.push({ id: keyword, name: keyword, type: 'text' });
    }
    searchValue.value = restored;
  };
  // 搜索
  const handleSearch = (list: SearchKey[] = searchValue.value) => {
    listRef.value.fetchData(collectSearchParams(list));
  };
  // 新建
  const handleCreate = () => {
    createRef.value.show();
  };
  const handleCreateUpdate = (payload?: { created?: boolean; groupId?: number }) => {
    if (payload?.created) {
      if (payload.groupId) {
        highlightNewId.value = payload.groupId;
        pinnedNewRow.value = null;
      }
      listRef.value.fetchData(collectSearchParams());
      return;
    }
    listRef.value.refreshList();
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
    listRef.value.fetchData({});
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
      wecom_group: '企微群',
    };
    return t(names[id] || id);
  };
  const channelIcon = (id: string) => {
    if (id === 'wecom_group') {
      return getAssetsFile('weixinqun.svg');
    }
    return getAssetsFile(
      ['weixin', 'wechat', 'rtx', 'wecom'].includes(id) ? 'weixin.svg' : `${id}.svg`,
    );
  };
  const handleRequestSuccess = (data: Groups) => {
    const { keyword } = getSearchParams();
    if (keyword && isNeedShowDetail.value) {
      handleDetail(data.results[0]);
      isNeedShowDetail.value = false;
    }
  };
  const handleSceneChange = () => {
    if (strategyScopeId !== String(getSceneSystemParams().scope_id || '')) {
      searchValue.value = [];
      loadStrategyOptions();
    }
    listRef.value.fetchData(collectSearchParams());
  };
  onMounted(() => {
    const params = getSearchParams();
    const { keyword, create } = params;
    restoreSearchValue(params);
    if (keyword) {
      isNeedShowDetail.value = true;
    } else if (create) {
      handleCreate();
    }
    loadChannelOptions();
    loadStrategyOptions();
    listRef.value.fetchData(collectSearchParams());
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

  .notice-group-more-menu .bk-dropdown-item {
    padding: 0 var(--bk-theme-space-16);

    .audit-popconfirm,
    .referenced-delete,
    .audit-popconfirm > span,
    .bk-button {
      display: flex;
      align-items: center;
      justify-content: center;
      width: 100%;
      height: 100%;
    }
  }

  .referenced-delete {
    display: inline-block;
    line-height: 1;
    cursor: not-allowed;

    .bk-button {
      pointer-events: none;
    }
  }

  .notice-group-more-menu :deep(.bk-button-text) {
    justify-content: flex-start;
    width: 100%;
    color: var(--bk-theme-text-default);
  }

  .notice-group-tooltip {
    padding-right: var(--bk-theme-space-4);
    overscroll-behavior: contain;

    &::-webkit-scrollbar {
      width: var(--bk-theme-space-4);
    }

    &::-webkit-scrollbar-track {
      background: transparent;
    }

    &::-webkit-scrollbar-thumb {
      background: color-mix(in srgb, var(--bk-theme-surface-default) 30%, transparent);
      border-radius: var(--bk-theme-radius-full);
    }

    &::-webkit-scrollbar-thumb:hover {
      background: color-mix(in srgb, var(--bk-theme-surface-default) 45%, transparent);
    }

    @supports not selector(::-webkit-scrollbar) {
      scrollbar-color: color-mix(in srgb, var(--bk-theme-surface-default) 30%, transparent) transparent;
      scrollbar-width: thin;
    }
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
    overflow: hidden;
  }

  .reference-table td:last-child {
    max-width: 0;
  }

  .reference-table tbody tr:nth-child(even) td {
    background: var(--bk-theme-surface-subtle);
  }

  .reference-name {
    display: flex;
    gap: var(--bk-theme-space-8);
    align-items: center;
    min-width: 0;
    max-width: 100%;
    color: var(--bk-theme-text-strong);
  }

  .reference-name .show-tooltips-text {
    flex: 0 1 auto;
    min-width: 0;
    overflow: hidden;
  }

  .reference-jump {
    display: inline-flex;
    flex-shrink: 0;
    align-items: center;
    justify-content: center;
    padding: 0;
    color: var(--bk-theme-color-brand-2);
    cursor: pointer;
    background: transparent;
    border: 0;
  }
</style>
