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
  <div class="tool-info-panel">
    <div class="panel-tab">
      <div
        v-bk-tooltips="{ content: '返回工具广场', delay: [300, 0] }"
        class="tab-icon"
        role="button"
        tabindex="0"
        @click="handleGoHome"
        @keydown.enter.prevent="handleGoHome"
        @keydown.space.prevent="handleGoHome">
        <img
          alt="home"
          class="home-icon"
          src="@images/home-tool.svg">
      </div>
      <div class="tab-box">
        <div
          v-for="(item, index) in toolList"
          :key="`${item.uid}-${index}`"
          v-bk-tooltips="{
            content: getToolTabName(item),
            disabled: !isTabTextOverflow[`${item.uid}-${index}`],
            delay: [300, 0],
          }"
          class="panel-tab-item"
          :class="{ active: activeUid === item.uid }"
          @click="handleTabClick(item.uid)"
          @contextmenu.prevent="handleTabContextMenu($event, item, index)">
          <img
            v-if="item.tool_type === 'smart_page'"
            alt="smart_page"
            class="tab-tool-icon"
            :src="userProfileIcon">
          <img
            v-else-if="item.tool_type === 'bk_vision'"
            alt="bk_vision"
            class="tab-tool-icon"
            :src="toolTypeBkvision">
          <audit-icon
            v-else
            class="tab-tool-icon"
            svg
            :type="itemIcon(item)" />
          <span
            :ref="(el) => setTabTextRef(`${item.uid}-${index}`, el as HTMLElement)"
            class="tab-text">{{ getToolTabName(item) }}</span>
          <audit-icon
            class="delete-fill"
            type="close"
            @click.stop="handleTabClose(item.uid)" />
        </div>
        <add-tool-popover
          v-if="toolList.length > 0"
          :scene-name-map="props.sceneNameMap"
          :scope-params="props.scopeParams"
          :system-name-map="props.systemNameMap"
          :tags-enums="props.tagsEnums"
          :tool-list="toolList"
          @add-tool="(tool, ctx) => emit('addTool', tool, ctx)"
          @switch-tool="(tool) => emit('switchTab', tool.uid)" />
      </div>
    </div>
    <!-- 右键菜单 -->
    <teleport to="body">
      <div
        v-show="contextMenu.visible"
        ref="contextMenuRef"
        class="tab-context-menu"
        :style="{ left: contextMenu.x + 'px', top: contextMenu.y + 'px' }">
        <div
          class="context-menu-item"
          @click="handleContextCopy">
          复制工具
        </div>
        <div
          class="context-menu-item"
          @click="handleContextRename">
          重命名标签
        </div>
        <div class="context-menu-divider" />
        <div
          class="context-menu-item"
          @click="handleContextCloseCurrent">
          关闭当前
        </div>
        <div
          class="context-menu-item"
          @click="handleContextCloseAll">
          关闭所有
        </div>
      </div>
    </teleport>
    <!-- 重命名弹窗 -->
    <bk-dialog
      v-model:is-show="renameDialog.visible"
      title="重命名"
      width="480"
      @confirm="handleRenameConfirm">
      <div class="rename-form">
        <div class="rename-label">
          标签名称 <span class="rename-required">*</span>
        </div>
        <bk-input
          v-model="renameDialog.value"
          placeholder="请输入标签名称" />
      </div>
    </bk-dialog>
    <div class="panel-content">
      <template
        v-for="tool in toolList"
        :key="tool.uid">
        <!-- smart_page 类型工具（如审计用户画像） -->
        <audit-user-profile
          v-if="tool.tool_type === 'smart_page'"
          v-show="activeUid === tool.uid"
          :key="`${tool.uid}:${props.scopeParams?.scope_type || ''}:${props.scopeParams?.scope_id || ''}`"
          :allowed-account-types="toolDetailMap[tool.uid]?.allowed_account_types"
          :query-cache-key="getSearchValuesCacheKey(tool.uid)"
          :tool-config="toolDetailMap[tool.uid]?.config"
          :tool-uid="tool.uid"
          @open-game-detail="handleOpenGameDetail"
          @url-params-sync="(params) => handleSmartPageUrlParamsSync(tool.uid, params)" />
        <!-- 游戏数据详情 -->
        <game-detail
          v-else-if="tool.uid.startsWith('game_detail_')"
          v-show="activeUid === tool.uid"
          :key="`${tool.uid}:${props.scopeParams?.scope_type || ''}:${props.scopeParams?.scope_id || ''}`"
          :game-data="gameDetailDataMap[tool.uid]"
          :game-name-resolving="!!gameDetailNameResolvingMap[tool.uid]"
          :initial-tab="gameDetailInitialTabMap[tool.uid]"
          :tool-config="toolDetailMap[gameDetailToolUidMap[tool.uid]]?.config"
          :tool-uid="gameDetailToolUidMap[tool.uid]"
          @tab-change="(tab) => handleGameDetailTabChange(tool.uid, tab)" />
        <!-- 普通工具 -->
        <tool-content
          v-else-if="toolDetailMap[tool.uid]"
          v-show="activeUid === tool.uid"
          :ref="(el: any) => setToolContentRef(tool.uid, el)"
          :content-style="{ height: '100%' }"
          :get-tool-name-and-type="getToolNameAndType"

          :search-list="getSearchList(tool.uid)"
          :tool-details="toolDetailMap[tool.uid]"
          :uid="tool.uid"
          @open-field-down="handleOpenFieldDown"
          @query="() => syncToolParamsToRoute(tool.uid)"
          @update:search-list="(val) => setSearchList(tool.uid, val)" />
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
  import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
  import { useRoute, useRouter } from 'vue-router';

  import { InfoBox } from 'bkui-vue';

  import ToolManageService from '@service/tool-manage';

  import type { OutputFields } from '@model/tool/tool-detail';
  import ToolDetailModel from '@model/tool/tool-detail';
  import ToolInfo from '@model/tool/tool-info';

  import AuditUserProfile from '../components/audit-profile/audit-user-profile.vue';
  import GameDetail from '../components/game/game-detail.vue';
  import ToolContent from '../components/tool-content.vue';

  import AddToolPopover from './add-tool-popover.vue';

  import {
    fetchGameDetailNameByOpenid,
    needsResolveGameDetailName,
  } from '../components/game/game-data-fetcher';

  import useRequest from '@/hooks/use-request';
  import useToolTabs from '@/hooks/use-tool-tabs';
  import toolTypeBkvision from '@/images/tools-square/tool-type-bkvision.svg';
  import userProfileIcon from '@/images/user.svg';
  import {
    getToolDetailScopeQuery,
    isToolDetailScopeReady,
    resolveToolDetailScopeParams,
    resolveToolOverrideContextFromTool,
    type ToolDetailOverrideContext,
  } from '@/utils/assist/scene-system-params';
  import {
    buildSearchValuesCacheKey,
    clearSearchValuesCacheByUid,
    getSearchItemDefaultValue,
  } from '@/views/tools/tools-square/utils/search-item-default';
  import {
    applyUrlParamsToSearchList,
    buildGameDetailTabLabel,
    buildGameDetailUid,
    getFlatToolParamsFromRoute,
    getRouteQueryValue,
    hasSearchListValueChange,
    mergeGameDetailRouteQuery,
    mergeToolRouteQuery,
    parseGameDetailFromRoute,
    shouldApplyToolUrlParams,
    shouldAutoExecuteToolOnLoad,
  } from '@/views/tools/tools-square/utils/tool-url-params';

  interface SearchItem {
    value: any;
    raw_name: string;
    required: boolean;
    description: string;
    display_name: string;
    field_category: string;
    choices: Array<{
      key: string;
      name: string;
    }>;
    disabled: boolean;
    is_show?: boolean;
  }

  interface TagItem {
    tag_id: string;
    tag_name: string;
    tool_count: number;
    icon?: string;
  }

  interface Props {
    toolList: ToolInfo[];
    activeUid: string;
    // eslint-disable-next-line vue/no-unused-properties
    tagsEnums: TagItem[];
    // eslint-disable-next-line vue/no-unused-properties
    scopeParams?: {
      scope_type?: string;
      scope_id?: string;
    };
    // eslint-disable-next-line vue/no-unused-properties
    sceneNameMap?: Record<number, string>;
    // eslint-disable-next-line vue/no-unused-properties
    systemNameMap?: Record<string, string>;
    // eslint-disable-next-line vue/no-unused-properties
    accessibleSceneIds?: number[] | null;
  }

  const props = defineProps<Props>();
  const emit = defineEmits<{
    close: [];
    goHome: [];
    closeTab: [uid: string];
    switchTab: [uid: string];
    addTool: [tool: ToolInfo, overrideContext?: ToolDetailOverrideContext];
  }>();

  const router = useRouter();
  const route = useRoute();

  const {
    getDrillDownParams,
    clearDrillDownParams,
    getToolOverrideContext,
  } = useToolTabs();


  const tabTextRefs = ref<Record<string, HTMLElement | null>>({});
  const isTabTextOverflow = ref<Record<string, boolean>>({});

  const setTabTextRef = (key: string, el: HTMLElement | null) => {
    if (el) {
      tabTextRefs.value[key] = el;
    }
  };

  const checkTabTextOverflow = () => {
    const result: Record<string, boolean> = {};
    Object.entries(tabTextRefs.value).forEach(([key, el]) => {
      if (el) {
        result[key] = el.scrollWidth > el.clientWidth;
      }
    });
    isTabTextOverflow.value = result;
  };
  let resizeObserver: ResizeObserver | null = null;

  onMounted(() => {
    resizeObserver = new ResizeObserver(() => {
      checkTabTextOverflow();
    });
    const tabBox = document.querySelector('.tab-box');
    if (tabBox) {
      resizeObserver.observe(tabBox);
    }
    document.addEventListener('click', handleDocumentClick);
  });

  onBeforeUnmount(() => {
    resizeObserver?.disconnect();
    document.removeEventListener('click', handleDocumentClick);
  });

  watch(
    () => props.toolList,
    () => {
      nextTick(() => {
        checkTabTextOverflow();
      });
    },
    { deep: true },
  );

  const handleGoHome = () => emit('goHome');
  const handleTabClick = (uid: string) => emit('switchTab', uid);
  const handleTabClose = (uid: string) => emit('closeTab', uid);

  // 右键菜单相关
  const contextMenuRef = ref<HTMLElement | null>(null);
  const contextMenu = ref({
    visible: false,
    x: 0,
    y: 0,
    tool: null as ToolInfo | null,
    index: 0,
  });

  // 重命名弹窗
  const renameDialog = ref({
    visible: false,
    value: '',
    tool: null as ToolInfo | null,
  });

  // 关闭所有确认弹窗（使用 InfoBox）
  const handleContextCloseAll = () => {
    hideContextMenu();
    InfoBox({
      title: '确认关闭所有工具？',
      subTitle: '关闭后将返回工具广场',
      confirmText: '关闭',
      cancelText: '取消',
      headerAlign: 'center' as any,
      contentAlign: 'center' as any,
      confirmButtonTheme: 'danger' as any,
      onConfirm: () => {
        emit('close');
      },
    });
  };

  const hideContextMenu = () => {
    contextMenu.value.visible = false;
  };

  const handleTabContextMenu = (e: MouseEvent, tool: ToolInfo, index: number) => {
    contextMenu.value = {
      visible: true,
      x: e.clientX,
      y: e.clientY,
      tool,
      index,
    };
  };

  // 复制工具 - 在右侧新增一个tab展示该工具副本
  // 存储复制工具的原始uid映射：copyUid -> originalUid
  const copyUidMap = ref<Record<string, string>>({});

  const handleContextCopy = () => {
    const { tool } = contextMenu.value;
    if (!tool) return;
    // 计算副本编号
    const baseName = tool.name.replace(/\(\d+\)$/, '').trim();
    let maxNum = 1;
    props.toolList.forEach((t) => {
      const match = t.name.match(new RegExp(`^${baseName.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\((\\d+)\\)$`));
      if (match) {
        const num = parseInt(match[1], 10);
        if (num >= maxNum) maxNum = num + 1;
      }
    });
    const newName = `${baseName}(${maxNum})`;
    const copyUid = `${tool.uid}_copy_${Date.now()}`;
    // 记录映射：获取原始 uid（如果本身也是 copy，追溯到源头）
    const originalUid = copyUidMap.value[tool.uid] || tool.uid;
    copyUidMap.value[copyUid] = originalUid;
    const dupTool = new ToolInfo({
      ...tool,
      uid: copyUid,
      name: newName,
    } as any);
    emit('addTool', dupTool);
    hideContextMenu();
  };

  // 重命名标签
  const handleContextRename = () => {
    const { tool } = contextMenu.value;
    if (!tool) return;
    renameDialog.value = {
      visible: true,
      value: tool.name,
      tool,
    };
    hideContextMenu();
  };

  const handleRenameConfirm = () => {
    const { tool } = renameDialog.value;
    if (!tool || !renameDialog.value.value.trim()) return;
    // 直接修改 toolList 中对应的 name
    const target = props.toolList.find(t => t.uid === tool.uid);
    if (target) {
      target.name = renameDialog.value.value.trim();
    }
    renameDialog.value.visible = false;
  };

  // 关闭当前
  const handleContextCloseCurrent = () => {
    const { tool } = contextMenu.value;
    if (!tool) return;
    emit('closeTab', tool.uid);
    hideContextMenu();
  };

  // 点击其他区域关闭右键菜单
  const handleDocumentClick = (e: MouseEvent) => {
    if (contextMenuRef.value && !contextMenuRef.value.contains(e.target as Node)) {
      hideContextMenu();
    }
  };

  const itemIcon = (item: { tool_type?: string }) => {
    switch (item.tool_type) {
    case 'data_search':
      return 'sqlxiao';
    case 'bk_vision':
      return 'bkvisonxiao';
    case 'api':
      return 'apixiao';
    case 'smart_page':
      return 'user';
    case 'game_detail':
      return 'apixiao';
    default:
      return 'apixiao';
    }
  };

  const toolContentRefs = ref<Record<string, any>>({});
  // 从 sessionStorage 恢复用户输入值映射（精简存储：只存 raw_name → value）
  const STORAGE_KEY_SEARCH_VALUES = 'tool_tabs_search_values_map';
  const loadSearchValuesMap = (): Record<string, Record<string, any>> => {
    try {
      const raw = sessionStorage.getItem(STORAGE_KEY_SEARCH_VALUES);
      if (raw) return JSON.parse(raw);
      // 兼容迁移：从旧的完整存储格式中提取 value
      const oldRaw = sessionStorage.getItem('tool_tabs_search_list_map');
      if (oldRaw) {
        const oldMap = JSON.parse(oldRaw) as Record<string, Array<{ raw_name: string; value: any }>>;
        const migrated: Record<string, Record<string, any>> = {};
        Object.entries(oldMap).forEach(([uid, list]) => {
          const valuesObj: Record<string, any> = {};
          list.forEach((item) => {
            valuesObj[item.raw_name] = item.value;
          });
          migrated[uid] = valuesObj;
        });
        // 存储迁移后的精简数据并清理旧 key
        sessionStorage.setItem(STORAGE_KEY_SEARCH_VALUES, JSON.stringify(migrated));
        sessionStorage.removeItem('tool_tabs_search_list_map');
        return migrated;
      }
      return {};
    } catch {
      return {};
    }
  };
  // 精简存储：{ [uid]: { [raw_name]: value } }
  const searchValuesMap = ref<Record<string, Record<string, any>>>(loadSearchValuesMap());
  // 运行时完整 searchList（不持久化，由工具详情 + 存储的 value 合并生成）
  const searchListMap = ref<Record<string, SearchItem[]>>({});

  const syncSearchValuesToStorage = () => {
    try {
      sessionStorage.setItem(STORAGE_KEY_SEARCH_VALUES, JSON.stringify(searchValuesMap.value));
    } catch {
      // 静默处理
    }
  };
  // 从完整 searchList 提取用户输入值并同步到 sessionStorage
  const syncSearchListToStorage = () => {
    Object.entries(searchListMap.value).forEach(([uid, list]) => {
      const valuesObj: Record<string, any> = {};
      list.forEach((item) => {
        valuesObj[item.raw_name] = item.value;
      });
      searchValuesMap.value[getSearchValuesCacheKey(uid)] = valuesObj;
    });
    syncSearchValuesToStorage();
  };
  const toolDetailMap = ref<Record<string, ToolDetailModel>>({});
  const {
    data: allToolsData,
    run: fetchAllToolsList,
  } = useRequest(ToolManageService.fetchAllTools, {
    defaultValue: [],
  });

  // 记录当前正在请求详情的激活 uid（用于复制工具时区分原始uid和副本uid）
  const pendingActiveUid = ref<string>('');
  const lastToolDetailFetchKey = ref('');
  const pendingToolDetailFetchKey = ref('');

  const resolveOverrideContextForUid = (tabUid: string): ToolDetailOverrideContext | undefined => {
    const stored = getToolOverrideContext(tabUid);
    if (stored && (stored.scene_id !== undefined || stored.system_id)) {
      return stored;
    }
    const realUid = copyUidMap.value[tabUid] || tabUid;
    const storedByReal = realUid !== tabUid ? getToolOverrideContext(realUid) : undefined;
    if (storedByReal && (storedByReal.scene_id !== undefined || storedByReal.system_id)) {
      return storedByReal;
    }
    const scope = resolveToolDetailScopeParams(props.scopeParams);
    if (scope.scope_type !== 'cross_scene' && scope.scope_type !== 'cross_system') {
      return undefined;
    }
    const tool = props.toolList.find(t => t.uid === tabUid || t.uid === realUid);
    if (!tool) return undefined;
    const fallback = resolveToolOverrideContextFromTool(tool, scope.scope_type);
    return fallback.scene_id !== undefined || fallback.system_id ? fallback : undefined;
  };

  const buildFetchToolDetailParams = (realUid: string, tabUid: string) => ({
    uid: realUid,
    ...getToolDetailScopeQuery(
      resolveToolDetailScopeParams(props.scopeParams),
      resolveOverrideContextForUid(tabUid),
    ),
  });

  const buildToolDetailFetchKey = (realUid: string, tabUid: string) => {
    const scopeQuery = getToolDetailScopeQuery(
      resolveToolDetailScopeParams(props.scopeParams),
      resolveOverrideContextForUid(tabUid),
    );
    return `${realUid}:${scopeQuery.scene_id ?? ''}:${scopeQuery.system_id ?? ''}`;
  };

  const getSearchValuesCacheKey = (uid: string) => buildSearchValuesCacheKey(
    uid,
    getToolDetailScopeQuery(
      resolveToolDetailScopeParams(props.scopeParams),
      resolveOverrideContextForUid(uid),
    ),
  );

  const tryFetchActiveToolDetail = () => {
    const newUid = props.activeUid;
    if (!newUid || newUid.startsWith('game_detail_')) return;
    if (!isToolDetailScopeReady(props.scopeParams)) return;

    const realUid = copyUidMap.value[newUid] || newUid;
    const fetchKey = buildToolDetailFetchKey(realUid, newUid);
    const drillParams = getDrillDownParams(newUid);
    const fetchKeyChanged = lastToolDetailFetchKey.value !== fetchKey;

    if (!fetchKeyChanged && toolDetailMap.value[newUid] && !drillParams) return;
    if (pendingToolDetailFetchKey.value === fetchKey) return;

    if (fetchKeyChanged && toolDetailMap.value[newUid]) {
      delete toolDetailMap.value[newUid];
      delete searchListMap.value[newUid];
    }

    lastToolDetailFetchKey.value = fetchKey;
    pendingActiveUid.value = newUid;
    pendingToolDetailFetchKey.value = fetchKey;
    fetchToolDetail(buildFetchToolDetailParams(realUid, newUid));
  };

  // 获取工具详情
  const {
    run: fetchToolDetail,
  } = useRequest(ToolManageService.fetchToolsDetail, {
    defaultValue: new ToolDetailModel(),
    onFinally: () => {
      pendingToolDetailFetchKey.value = '';
    },
    onSuccess: (data) => {
      const currentActiveUid = pendingActiveUid.value;
      toolDetailMap.value[data.uid] = data;
      // 复制工具场景：先写入 tab uid 映射，避免 toolList 变更触发 watch 时重复拉取详情
      if (currentActiveUid && copyUidMap.value[currentActiveUid]) {
        toolDetailMap.value[currentActiveUid] = data;
      }
      // 对于复制的工具，也将详情映射到 copy uid 下
      Object.entries(copyUidMap.value).forEach(([copyUid, originalUid]) => {
        if (originalUid === data.uid && !toolDetailMap.value[copyUid]) {
          toolDetailMap.value[copyUid] = data;
        }
      });
      const toolInList = props.toolList.find(t => t.uid === data.uid);
      if (toolInList && toolInList.name === data.uid && data.name) {
        toolInList.name = data.name;
        toolInList.tool_type = data.tool_type;
        toolInList.description = data.description;
        toolInList.tags = data.tags || [];
        toolInList.strategies = data.strategies || [];
      }
      // 如果是复制工具触发的请求，用 copyUid 作为 key 来初始化
      if (currentActiveUid && copyUidMap.value[currentActiveUid]) {
        applyToolDetail(data, currentActiveUid);
      } else {
        applyToolDetail(data);
      }
    },
  });

  // 监听可见范围变化，拉取全量工具列表；与 activeUid 合并触发详情请求，避免重复调用
  watch(
    () => ({
      uid: props.activeUid,
      scope: props.scopeParams,
      toolList: props.toolList,
    }),
    (val) => {
      if (val.scope?.scope_type) {
        fetchAllToolsList({ ...val.scope, status: 'published' });
      }
      tryFetchActiveToolDetail();
    },
    { immediate: true, deep: true },
  );

  const setToolContentRef = (uid: string, el: any) => {
    if (el) {
      toolContentRefs.value[uid] = el;
    }
  };

  const getSearchList = (uid: string): SearchItem[] => searchListMap.value[uid] || [];
  const setSearchList = (uid: string, val: SearchItem[]) => {
    searchListMap.value[uid] = val;
    syncSearchListToStorage();
  };

  const smartPageUrlParamsMap = ref<Record<string, { accountType: string; accountId: string }>>({});
  const isSyncingToolRoute = ref(false);
  const toolRouteQuerySnapshot = ref<Record<string, string>>({});
  /**
   * 当前 URL 业务参数（扁平 raw_name）的写出方 tab uid。
   * 打开另一工具时禁止套用；深链首次进入为空，允许回填到路由 uid。
   */
  const urlParamsOwnerUid = ref('');

  const getRouteToolUid = () => (typeof route.params.uid === 'string' ? route.params.uid : '');

  const canApplyUrlParamsToUid = (uid: string) => shouldApplyToolUrlParams(
    uid,
    getRouteToolUid(),
    urlParamsOwnerUid.value || null,
  );

  const markUrlParamsOwner = (uid: string) => {
    if (uid) urlParamsOwnerUid.value = uid;
  };

  const markRouteQueryApplied = (uid: string) => {
    toolRouteQuerySnapshot.value[uid] = JSON.stringify(route.query);
  };

  const shouldReapplyRouteQuery = (uid: string) => (
    toolRouteQuerySnapshot.value[uid] !== JSON.stringify(route.query)
  );

  const syncGameDetailToRoute = (uid: string) => {
    if (isSyncingToolRoute.value || !uid.startsWith('game_detail_')) return;
    const gameData = gameDetailDataMap.value[uid];
    if (!gameData) return;

    const query = mergeGameDetailRouteQuery(
      route.query as Record<string, unknown>,
      gameData,
      {
        toolUid: gameDetailToolUidMap.value[uid],
        initialTab: gameDetailInitialTabMap.value[uid] || 'overview',
      },
    );

    isSyncingToolRoute.value = true;
    router.replace({
      name: 'toolDetail',
      params: { uid },
      query,
    }).finally(() => {
      nextTick(() => {
        isSyncingToolRoute.value = false;
        markRouteQueryApplied(uid);
      });
    });
  };

  const handleGameDetailTabChange = (uid: string, tab: string) => {
    gameDetailInitialTabMap.value[uid] = tab;
    if (props.activeUid === uid) {
      syncGameDetailToRoute(uid);
    }
  };

  const syncToolParamsToRoute = (uid: string) => {
    if (isSyncingToolRoute.value || uid.startsWith('game_detail_')) return;
    const detail = toolDetailMap.value[uid];
    if (!detail) return;

    const smartPageParams = smartPageUrlParamsMap.value[getSearchValuesCacheKey(uid)];
    const query = mergeToolRouteQuery(route.query as Record<string, unknown>, detail.tool_type, {
      searchList: searchListMap.value[uid],
      accountType: smartPageParams?.accountType,
      accountId: smartPageParams?.accountId,
    });

    // 记录写出方：后续仅该 uid 可回填这些扁平业务参数
    markUrlParamsOwner(uid);
    isSyncingToolRoute.value = true;
    router.replace({
      name: 'toolDetail',
      params: { uid },
      query,
    }).finally(() => {
      nextTick(() => {
        isSyncingToolRoute.value = false;
        markRouteQueryApplied(uid);
      });
    });
  };

  const handleSmartPageUrlParamsSync = (
    uid: string,
    params: { accountType: string; accountId: string },
  ) => {
    const cacheKey = getSearchValuesCacheKey(uid);
    if (params.accountId) {
      smartPageUrlParamsMap.value[cacheKey] = params;
    } else {
      delete smartPageUrlParamsMap.value[cacheKey];
    }
    if (props.activeUid === uid) {
      syncToolParamsToRoute(uid);
    }
  };

  watch(
    () => props.activeUid,
    (uid) => {
      if (!uid) return;
      if (uid.startsWith('game_detail_')) {
        void resolveGameDetailNameIfNeeded(uid);
        if (gameDetailDataMap.value[uid]) {
          syncGameDetailToRoute(uid);
        }
        return;
      }
      const detail = toolDetailMap.value[uid];
      if (!detail) return;
      if (detail.tool_type === 'smart_page') {
        // 始终同步路由，避免从游戏详情切回时残留 game_id / openid 等导致再次自动打开游戏详情
        syncToolParamsToRoute(uid);
        return;
      }
      if (searchListMap.value[uid]?.length) {
        syncToolParamsToRoute(uid);
      }
    },
  );

  // 切换工具 uid 时：若尚未记录写出方，将现有 URL 业务参数归属旧工具，禁止套到新工具
  watch(
    () => getRouteToolUid(),
    (newUid, oldUid) => {
      if (oldUid && newUid && oldUid !== newUid && !urlParamsOwnerUid.value) {
        urlParamsOwnerUid.value = oldUid;
      }
    },
  );

  const extractDataByPath = (data: any, path: string): any => {
    if (!path || !data) return null;
    const cleanPath = path.replace(/\[\d+\]/g, '');
    const pathParts = cleanPath.split('.').filter(part => part.length > 0);
    let result = data;
    for (const part of pathParts) {
      if (result === null || result === undefined) return null;
      result = result[part];
    }
    if (typeof result === 'string') {
      result = result.replace(/^["']|["']$/g, '');
    }
    return result;
  };

  const getToolInputRawNames = (data: ToolDetailModel) => (
    (data.config?.input_variable || []).map((item: { raw_name: string }) => item.raw_name)
  );

  const runToolAutoExecute = (uid: string, detail: ToolDetailModel) => {
    const shouldAutoExecute = shouldAutoExecuteToolOnLoad(detail.tool_type, {
      searchList: searchListMap.value[uid],
    });
    if (!shouldAutoExecute) return;

    nextTick(() => {
      const ref = toolContentRefs.value[uid];
      if (!ref) return;
      if (detail.tool_type === 'bk_vision') {
        ref.executeBkVision();
      } else {
        ref.submit();
      }
    });
  };

  const reapplyUrlParamsForUid = (uid: string) => {
    const detail = toolDetailMap.value[uid];
    if (!detail || detail.tool_type === 'smart_page') return;
    if (!searchListMap.value[uid]?.length) return;
    // URL 格式不变；仅当前工具自己写出的参数才允许回填
    if (!canApplyUrlParamsToUid(uid)) {
      markRouteQueryApplied(uid);
      return;
    }

    const inputRawNames = getToolInputRawNames(detail);
    const urlParams = getFlatToolParamsFromRoute(route.query as Record<string, unknown>, {
      inputRawNames,
    });
    if (!Object.keys(urlParams).length) {
      markRouteQueryApplied(uid);
      return;
    }

    const previousList = searchListMap.value[uid];
    const urlApplied = applyUrlParamsToSearchList(previousList, urlParams);
    if (!urlApplied.hasApplied) {
      markRouteQueryApplied(uid);
      return;
    }
    const valuesChanged = urlApplied.list.some((item, index) => (
      JSON.stringify(item.value) !== JSON.stringify(previousList[index]?.value)
    ));

    // 场景补参、tool_id 回写等只改了 query、没改查询值时，不再自动执行
    if (!hasSearchListValueChange(searchListMap.value[uid], urlApplied.list)) {
      markRouteQueryApplied(uid);
      return;
    }

    searchListMap.value[uid] = urlApplied.list;
    syncSearchListToStorage();
    markUrlParamsOwner(uid);
    markRouteQueryApplied(uid);
    if (!valuesChanged) return;

    nextTick(() => {
      const ref = toolContentRefs.value[uid];
      if (!ref) return;
      ref.setFormItemData(searchListMap.value[uid]);
      syncToolParamsToRoute(uid);
      // 等表单 setData 完成后再自动查询，避免 UI 与请求参数不一致
      nextTick(() => {
        runToolAutoExecute(uid, detail);
      });
    });
  };

  /**
   * 将当前工具业务参数同步到 URL。
   * 详情 / searchList 未就绪时绝不改写 query，避免把深链参数（如 operator）清成仅 scope。
   */
  const syncRouteForTool = (uid: string) => {
    if (!uid) return;
    if (uid.startsWith('game_detail_')) {
      if (gameDetailDataMap.value[uid]) {
        syncGameDetailToRoute(uid);
      } else {
        restoreGameDetailFromRoute();
      }
      return;
    }

    const detail = toolDetailMap.value[uid];
    // 详情未就绪：保留现有 URL（含深链业务参数），等 applyToolDetail 完成后再同步
    if (!detail) return;

    if (detail.tool_type === 'smart_page') {
      if (smartPageUrlParamsMap.value[getSearchValuesCacheKey(uid)]?.accountId) {
        syncToolParamsToRoute(uid);
      }
      // 尚无账号参数时保留 URL 中的 openid 等深链参数
      return;
    }

    if (searchListMap.value[uid]?.length) {
      syncToolParamsToRoute(uid);
    }
  };

  const applyToolDetail = (data: ToolDetailModel, overrideUid?: string) => {
    const uid = overrideUid || data.uid;
    // 检查是否有下钻参数
    const drillParams = getDrillDownParams(uid);
    const inputRawNames = getToolInputRawNames(data);

    if (data.tool_type !== 'bk_vision') {
      const createSearchItem = (item: any) => ({
        ...item,
        value: getSearchItemDefaultValue(item),
        required: item.required,
        disabled: false,
      });

      if (drillParams) {
        // 下钻模式：根据 drill_config 自动填充参数
        const configMap = new Map<string, any>();
        drillParams.drillConfig.forEach((configItem) => {
          configMap.set(configItem.source_field, configItem);
        });

        searchListMap.value[uid] = (data.config?.input_variable || []).map((item: any) => {
          const searchItem = createSearchItem(item);
          const configItem = configMap.get(searchItem.raw_name);
          if (!configItem) return searchItem;

          let dynamicValue: any = '';
          if (configItem.target_value_type !== 'fixed_value') {
            if (configItem.target_value.includes('.')) {
              dynamicValue = extractDataByPath(drillParams.rowData, configItem.target_value);
            } else if (configItem.target_field_type === 'basic' || !configItem.target_field_type) {
              dynamicValue = drillParams.rowData?.[configItem.target_value] ?? searchItem.value;
            } else {
              dynamicValue = drillParams.rowData?.event_data?.[configItem.target_value] ?? searchItem.value;
            }
          }

          return {
            ...searchItem,
            value: configItem.target_value_type === 'fixed_value'
              ? configItem.target_value
              : dynamicValue,
          };
        });
        syncSearchListToStorage();

        // 清除下钻参数，避免重复使用
        clearDrillDownParams(uid);
      } else if (!searchListMap.value[uid]) {
        // 非下钻：从工具配置构建完整 searchList，并尝试恢复缓存的用户输入值
        const cachedValues = searchValuesMap.value[getSearchValuesCacheKey(uid)];
        searchListMap.value[uid] = (data.config?.input_variable || []).map((item: any) => {
          const searchItem = createSearchItem(item);
          // 如果有缓存的用户输入值，优先使用缓存值
          if (cachedValues && cachedValues[searchItem.raw_name] !== undefined) {
            searchItem.value = cachedValues[searchItem.raw_name];
          }
          return searchItem;
        });
        syncSearchListToStorage();
      }

      if (!drillParams && canApplyUrlParamsToUid(uid)) {
        const urlParams = getFlatToolParamsFromRoute(route.query as Record<string, unknown>, {
          inputRawNames,
        });
        const urlApplied = applyUrlParamsToSearchList(searchListMap.value[uid], urlParams);
        if (urlApplied.hasApplied) {
          searchListMap.value[uid] = urlApplied.list;
          syncSearchListToStorage();
          markUrlParamsOwner(uid);
        }
      }

      const shouldAutoExecute = shouldAutoExecuteToolOnLoad(data.tool_type, {
        searchList: searchListMap.value[uid],
        hasDrillParams: !!drillParams,
      });

      nextTick(() => {
        const ref = toolContentRefs.value[uid];
        if (ref) {
          ref.setFormItemData(searchListMap.value[uid]);
          if (shouldAutoExecute) {
            nextTick(() => {
              ref.submit();
            });
          }
        }
        // 始终用当前工具自身参数重写 URL，清掉上一工具残留的扁平业务参数
        if (props.activeUid === uid) {
          syncToolParamsToRoute(uid);
        }
        markRouteQueryApplied(uid);
      });
    } else {
      const createBkVisionSearchItem = (item: any) => ({
        ...item,
        value: getSearchItemDefaultValue(item),
        required: item.required,
        disabled: false,
      });

      if (drillParams) {
        const configMap = new Map<string, any>();
        drillParams.drillConfig.forEach((configItem) => {
          configMap.set(configItem.source_field, configItem);
        });

        searchListMap.value[uid] = (data.config?.input_variable || []).map((item: any) => {
          const searchItem = createBkVisionSearchItem(item);
          const configItem = configMap.get(searchItem.raw_name);
          if (!configItem) return searchItem;

          let dynamicValue: any = '';
          if (configItem.target_value_type !== 'fixed_value') {
            if (configItem.target_value.includes('.')) {
              dynamicValue = extractDataByPath(drillParams.rowData, configItem.target_value);
            } else if (configItem.target_field_type === 'basic' || !configItem.target_field_type) {
              dynamicValue = drillParams.rowData?.[configItem.target_value] ?? searchItem.value;
            } else {
              dynamicValue = drillParams.rowData?.event_data?.[configItem.target_value] ?? searchItem.value;
            }
          }

          return {
            ...searchItem,
            value: configItem.target_value_type === 'fixed_value'
              ? configItem.target_value
              : dynamicValue,
          };
        });
        syncSearchListToStorage();
        clearDrillDownParams(uid);
      } else {
        const cachedValues = searchValuesMap.value[getSearchValuesCacheKey(uid)];
        searchListMap.value[uid] = (data.config?.input_variable || []).map((item: any) => {
          const searchItem = createBkVisionSearchItem(item);
          if (cachedValues && cachedValues[searchItem.raw_name] !== undefined) {
            searchItem.value = cachedValues[searchItem.raw_name];
          }
          return searchItem;
        });
        syncSearchListToStorage();
      }

      if (!drillParams && canApplyUrlParamsToUid(uid)) {
        const urlParams = getFlatToolParamsFromRoute(route.query as Record<string, unknown>, {
          inputRawNames,
        });
        const urlApplied = applyUrlParamsToSearchList(searchListMap.value[uid], urlParams);
        if (urlApplied.hasApplied) {
          searchListMap.value[uid] = urlApplied.list;
          syncSearchListToStorage();
          markUrlParamsOwner(uid);
        }
      }
      const shouldAutoExecute = shouldAutoExecuteToolOnLoad(data.tool_type, {
        searchList: searchListMap.value[uid],
        hasDrillParams: !!drillParams,
      });

      // 等待 searchList 同步到子组件后再执行，避免 execute 时 tool_variables 未带上 URL 参数
      nextTick(() => {
        nextTick(() => {
          const ref = toolContentRefs.value[uid];
          if (ref) {
            if (shouldAutoExecute) {
              ref.executeBkVision();
            }
          }
          // 始终用当前工具自身参数重写 URL，清掉上一工具残留的扁平业务参数
          if (props.activeUid === uid) {
            syncToolParamsToRoute(uid);
          }
          markRouteQueryApplied(uid);
        });
      });
    }
    if (data.tool_type === 'smart_page') {
      return;
    }
  };

  const getToolNameAndType = (uid: string): { name: string; type: string } => {
    const tool = props.toolList.find(item => item.uid === uid);
    if (tool) {
      return {
        name: tool.name || '',
        type: tool.tool_type || '',
      };
    }
    const allTool = allToolsData.value?.find((item: ToolDetailModel) => item.uid === uid);
    return {
      name: allTool?.name || '',
      type: allTool?.tool_type || '',
    };
  };

  // 游戏详情数据（从 URL 恢复，保证链接可跨页面打开）
  const gameDetailDataMap = ref<Record<string, any>>({});
  const gameDetailInitialTabMap = ref<Record<string, string>>({});
  const gameDetailToolUidMap = ref<Record<string, string>>({});
  const gameDetailNameResolvingMap = ref<Record<string, boolean>>({});

  const getToolTabName = (item: ToolInfo) => {
    if (!item.uid.startsWith('game_detail_')) return item.name;
    const gameData = gameDetailDataMap.value[item.uid];
    if (gameData) {
      return buildGameDetailTabLabel(gameData, {
        resolving: !!gameDetailNameResolvingMap.value[item.uid],
      });
    }
    return item.name;
  };

  const syncOpenedGameDetailTabName = (uid: string) => {
    const tool = props.toolList.find(t => t.uid === uid);
    if (!tool) return;
    tool.name = getToolTabName(tool);
  };

  const resolveGameDetailNameIfNeeded = async (uid: string) => {
    if (!uid.startsWith('game_detail_') || gameDetailNameResolvingMap.value[uid]) return;
    const gameData = gameDetailDataMap.value[uid];
    const toolUid = gameDetailToolUidMap.value[uid];
    if (!needsResolveGameDetailName(gameData) || !toolUid) return;

    gameDetailNameResolvingMap.value[uid] = true;
    try {
      const name = await fetchGameDetailNameByOpenid(toolUid, gameData.openid, gameData.gameid);
      if (!name || !gameDetailDataMap.value[uid]) return;
      gameDetailDataMap.value[uid] = {
        ...gameDetailDataMap.value[uid],
        name,
      };
      syncOpenedGameDetailTabName(uid);
    } finally {
      gameDetailNameResolvingMap.value[uid] = false;
      syncOpenedGameDetailTabName(uid);
    }
  };

  const resolveSmartPageToolUid = (): string => {
    const fromList = props.toolList.find(t => t.tool_type === 'smart_page')?.uid;
    if (fromList) return fromList;
    return allToolsData.value?.find((t: ToolDetailModel) => t.tool_type === 'smart_page')?.uid || '';
  };

  const restoreGameDetailFromRoute = () => {
    if (isSyncingToolRoute.value) return;
    const routeUid = typeof route.params.uid === 'string' ? route.params.uid : '';
    if (!routeUid.startsWith('game_detail_')) return;

    const parsed = parseGameDetailFromRoute(route.query as Record<string, unknown>, {
      fallbackToolUid: resolveSmartPageToolUid(),
    });
    if (!parsed) return;

    const existing = gameDetailDataMap.value[routeUid];
    gameDetailDataMap.value[routeUid] = {
      ...parsed.gameData,
      name: existing?.name && existing.name !== String(existing.gameid || '')
        ? existing.name
        : parsed.gameData.name,
      // 内存中已有 ctx 时优先保留，避免刷新前顶栏信息被空值覆盖
      ctx: parsed.gameData.ctx || existing?.ctx || '',
      exchangeRate: parsed.gameData.exchangeRate || existing?.exchangeRate || '',
      accountNature: parsed.gameData.accountNature || existing?.accountNature || '',
      wechatCommid: parsed.gameData.wechatCommid || existing?.wechatCommid || '',
    };
    // 仅当 URL 显式带了 initial_tab，或本地尚未记录时才写入，避免丢失用户当前子 tab
    const urlInitialTab = getRouteQueryValue((route.query as Record<string, unknown>).initial_tab);
    if (urlInitialTab || !gameDetailInitialTabMap.value[routeUid]) {
      gameDetailInitialTabMap.value[routeUid] = parsed.initialTab;
    }
    gameDetailToolUidMap.value[routeUid] = parsed.toolUid;
    void resolveGameDetailNameIfNeeded(routeUid);
  };

  restoreGameDetailFromRoute();

  watch(
    () => [route.params.uid, route.query],
    () => {
      restoreGameDetailFromRoute();
    },
    { deep: true },
  );

  watch(
    () => route.query,
    () => {
      if (isSyncingToolRoute.value) return;
      const uid = props.activeUid;
      const routeUid = typeof route.params.uid === 'string' ? route.params.uid : '';
      if (!uid || uid !== routeUid || uid.startsWith('game_detail_')) return;
      if (!shouldReapplyRouteQuery(uid)) return;
      if (!toolDetailMap.value[uid] || toolDetailMap.value[uid].tool_type === 'smart_page') return;
      if (!searchListMap.value[uid]?.length) return;
      reapplyUrlParamsForUid(uid);
    },
    { deep: true },
  );

  watch(
    () => props.scopeParams,
    () => {
      if (props.activeUid) {
        nextTick(() => syncRouteForTool(props.activeUid));
      }
    },
    { deep: true },
  );

  watch(
    () => allToolsData.value?.length,
    () => {
      restoreGameDetailFromRoute();
    },
  );

  const handleOpenGameDetail = (gameData: Record<string, any>, initialTab?: string) => {
    const gameUid = buildGameDetailUid(gameData);
    // 缓存游戏数据（保留 gameid 用于子接口查询）
    gameDetailDataMap.value[gameUid] = {
      name: gameData.name,
      openid: gameData.openid || '',
      gameid: gameData.gameid || '',
      ctx: gameData.ctx || '',
      wechat: gameData.wechat || '',
      platType: gameData.platType || '',
      platAccount: gameData.platAccount || '',
      loginDays31: gameData.loginDays31 || 0,
      coinBalance: gameData.coinBalance || 0,
      totalRecharge: gameData.totalRecharge || 0,
      totalGift: gameData.totalGift || 0,
      totalIssue: gameData.totalIssue || 0,
      exchangeRate: gameData.exchangeRate ?? '',
      accountNature: gameData.accountNature || '',
      wechatCommid: gameData.wechatCommid || '',
    };
    // 找到 smart_page 工具的 uid，传递给 game-detail 用于接口调用
    const smartPageToolUid = resolveSmartPageToolUid();
    if (smartPageToolUid) {
      gameDetailToolUidMap.value[gameUid] = smartPageToolUid;
    }
    // 缓存初始 tab
    gameDetailInitialTabMap.value[gameUid] = initialTab || 'overview';
    // 构造一个 ToolInfo 实例用于 tab 展示
    const gameTool = new ToolInfo({
      uid: gameUid,
      name: buildGameDetailTabLabel(gameData),
      version: 1,
      tool_type: 'game_detail',
      description: '',
      namespace: '',
      is_bkvision: false,
      favorite: false,
      strategies: [],
      tags: [],
      created_by: '',
      created_at: '',
      updated_by: '',
      updated_at: '',
    } as any);
    emit('addTool', gameTool);
    emit('switchTab', gameUid);
    nextTick(() => {
      syncGameDetailToRoute(gameUid);
    });
  };

  // 处理下钻事件：在新浏览器标签页中打开目标工具
  const handleOpenFieldDown = (
    drillDownItem: OutputFields,
    drillDownItemRowData: Record<string, any>,
    activeUid?: string,
  ) => {
    const targetUid = activeUid || drillDownItem.drill_config[0]?.tool.uid;
    if (!targetUid) return;

    // 获取对应的 drill_config
    const drillConfig = drillDownItem.drill_config.find(c => c.tool.uid === targetUid)?.config || [];

    try {
      Object.keys(sessionStorage)
        .filter(key => key.startsWith('drill_'))
        .forEach(key => sessionStorage.removeItem(key));
    } catch {
      // 静默处理
    }

    const drillKey = `drill_${Date.now()}_${Math.random().toString(36)
      .slice(2, 10)}`;
    try {
      sessionStorage.setItem(drillKey, JSON.stringify({
        drillConfig,
        rowData: drillDownItemRowData,
      }));
    } catch {
      // sessionStorage 写入失败时静默处理
    }

    const routeData = router.resolve({
      name: 'toolDetail',
      params: { uid: targetUid },
      query: {
        drillKey,
      },
    });

    window.open(routeData.href, '_blank');
  };

  // smart_page（审计用户画像）查询状态在 sessionStorage 中按 toolUid 区分存储的 key 前缀
  // 关闭工具 tab 时清理对应 key，避免下次打开时仍恢复上次输入
  const STORAGE_KEY_PROFILE_QUERY_PREFIX = 'tool_audit_profile_query_';

  // 监听工具列表变化，清理已关闭工具的缓存数据
  watch(
    () => props.toolList,
    (newList) => {
      const activeUids = new Set(newList.map(t => t.uid));
      // 清理不在列表中的工具缓存
      Object.keys(toolDetailMap.value).forEach((uid) => {
        if (!activeUids.has(uid)) {
          delete toolDetailMap.value[uid];
          delete searchListMap.value[uid];
          searchValuesMap.value = clearSearchValuesCacheByUid(searchValuesMap.value, uid);
          delete toolContentRefs.value[uid];
        }
      });
      // 清理不在列表中的游戏详情缓存
      Object.keys(gameDetailDataMap.value).forEach((uid) => {
        if (!activeUids.has(uid)) {
          delete gameDetailDataMap.value[uid];
          delete gameDetailInitialTabMap.value[uid];
          delete gameDetailToolUidMap.value[uid];
        }
      });
      // 清理已关闭的 smart_page 工具在 sessionStorage 中保存的查询输入
      // key 格式为 前缀 + uid[:scene:xx | :system:xx]
      try {
        Object.keys(sessionStorage)
          .filter(key => key.startsWith(STORAGE_KEY_PROFILE_QUERY_PREFIX))
          .forEach((key) => {
            const cacheKey = key.slice(STORAGE_KEY_PROFILE_QUERY_PREFIX.length);
            if (!cacheKey) return;
            const stillOpen = [...activeUids].some(uid => cacheKey === uid || cacheKey.startsWith(`${uid}:`));
            if (!stillOpen) {
              sessionStorage.removeItem(key);
            }
          });
      } catch {
        // 静默处理
      }
      syncSearchValuesToStorage();
    },
    { deep: true },
  );

  defineExpose({
    syncRouteForTool,
  });
</script>

<style scoped lang="postcss">
.tool-info-panel {
  display: flex;
  width: 100%;
  height: 100%;
  flex-direction: column;
  background: var(--bk-theme-surface-page);
}

.panel-tab {
  position: relative;
  z-index: 1;
  display: grid;
  grid-template-columns: 50px minmax(0, 1fr);
  align-items: center;
  height: 52px;
  overflow: visible;
  background: var(--bk-theme-surface-default);
  border-bottom: 1px solid var(--bk-theme-border-default);
  box-shadow: var(--bk-theme-card-shadow);
}

.tab-box {
  display: flex;
  height: 100%;
  min-width: 0;
  padding-right: var(--bk-theme-space-4);
  overflow: hidden;
  white-space: nowrap;
  align-items: center;
}

.tab-icon {
  display: flex;
  width: 100%;
  height: 100%;
  color: var(--bk-theme-text-weak);
  cursor: pointer;
  background-color: var(--bk-theme-table-header-bg);
  border-right: 1px solid var(--bk-theme-border-default);
  transition: all .15s;
  align-items: center;
  justify-content: center;
}

.tab-icon:hover {
  color: var(--bk-theme-color-brand-2);
  background: var(--bk-theme-surface-muted);
}

.home-icon {
  display: block;
  width: 21px;
  height: 24px;
  cursor: pointer;
}

.tab-add-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  margin-left: 4px;
  font-size: 16px;
  color: #979ba5;
  cursor: pointer;
  border-radius: 50%;
  transition: all .15s;
  flex: 0 0 auto;

  &:hover {
    color: #63656e;
    background: #f0f1f5;
  }

  &:active {
    color: #3a84ff;
    background: #e1ecff;
  }
}

.panel-tab-item {
  position: relative;
  display: flex;
  height: 100%;
  max-width: 280px;
  min-width: 40px;
  padding: 0 var(--bk-theme-space-8);
  cursor: pointer;
  background: var(--bk-theme-table-header-bg);
  border-right: 1px solid var(--bk-theme-border-default);
  transition: all .15s;
  align-items: center;
  flex: 1 1 auto;
  gap: var(--bk-theme-space-4);

}

.panel-tab-item:hover {
  background: var(--bk-theme-surface-muted);
}


.panel-tab-item:hover .delete-fill {
  opacity: 100%;
}

.tab-tool-icon {
  flex: 0 0 auto;
  width: 16px;
  height: 16px;
}

.panel-tab-item.active {
  background: var(--bk-theme-surface-default);
}

.panel-tab-item.active .tab-text {
  font-weight: 500;
  color: var(--bk-theme-color-brand-2);
}

.panel-tab-item.active .delete-fill {
  opacity: 100%;
}

.tab-text {
  flex: 1;
  overflow: hidden;
  font-size: 14px;
  color: var(--bk-theme-text-default);
  text-overflow: ellipsis;
  white-space: nowrap;
  transition: color .15s;
}

.delete-fill {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 16px;
  height: 16px;
  margin-left: var(--bk-theme-space-4);
  font-size: 16px;
  line-height: 1;
  color: var(--bk-theme-text-weak);
  cursor: pointer;
  opacity: 0%;
  transition: all .15s;
  flex: 0 0 auto;
}

.delete-fill:hover {
  opacity: 100%;
  filter: brightness(.8);
}

.panel-content {
  /* flex:1 填满 tab 之外的所有空间，内容溢出时可滚动 */
  flex: 1;
  min-height: 0;
  padding: var(--bk-theme-space-16) var(--bk-theme-space-24);
  overflow-y: auto;
  background: var(--bk-theme-surface-page);
}

.panel-content::-webkit-scrollbar {
  width: 4px;
}

.panel-content::-webkit-scrollbar-track {
  background: transparent;
}

.panel-content::-webkit-scrollbar-thumb {
  background: var(--bk-theme-border-default);border-radius: 999px;
}

.panel-content::-webkit-scrollbar-thumb:hover {
  background: var(--bk-theme-border-strong);
}

.rename-form {
  padding: var(--bk-theme-space-8) 0;
}

.rename-label {
  margin-bottom: var(--bk-theme-space-8);
  font-size: 14px;
  color: var(--bk-theme-text-strong);
}

.rename-required {
  color: var(--bk-theme-color-danger-2);
}

</style>

<style lang="postcss">
.tab-context-menu {
  position: fixed;
  z-index: 9999;
  min-width: 80px;
  padding: var(--bk-theme-space-4) 0;
  background: var(--bk-theme-surface-default);
  border-radius: var(--bk-theme-tag-radius);
  box-shadow: 0 2px 12px 0 rgb(0 0 0 / 15%);
}

.tab-context-menu .context-menu-divider {
  height: 1px;
  margin: var(--bk-theme-space-4) 0;
  background: var(--bk-theme-border-default);
}

.tab-context-menu .context-menu-item {
  padding: var(--bk-theme-space-8) var(--bk-theme-space-16);
  font-size: 12px;
  line-height: 20px;
  color: var(--bk-theme-text-default);
  cursor: pointer;
  transition: background .15s;
}

.tab-context-menu .context-menu-item:hover {
  color: var(--bk-theme-color-brand-2);
  background: var(--bk-theme-select-banner-bg);
}
</style>
