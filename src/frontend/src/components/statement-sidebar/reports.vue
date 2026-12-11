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
  <div ref="sidebarRef" class="statement-sidebar">
    <!-- 固定顶部区域 -->
    <div
      class="sidebar-header"
      :class="{ 'is-stuck': sidebarStuck }">
      <!-- 场景系统选择器 -->
      <div class="scene-selector-wrapper">
        <scene-system-selector
          ref="sceneSystemSelectorRef"
          v-model="selectedScene"
          :list-scope="['scene', 'system']"
          :popover-width="400"
          scene-permission="view_scene"
          system-permission="view_system"
          width="100%"
          @change="(val: any) => handleSceneChange(val as SceneItem)" />
      </div>

      <!-- 我的收藏分组 -->
      <div class="side-group is-favorite">
        <div
          class="side-group-header"
          @click="toggleFavoritesGroup">
          <img
            class="side-pentagram-title"
            :src="favoriteItems.length === 0 ? pentagramSvg : pentagramFillSvg">
          <span class="side-group-name">
            {{ t('我的收藏') }}
            <span class="favorite-count">{{ favoriteItems.length }}</span>
          </span>
          <audit-icon
            class="side-group-arrow"
            :class="{ expanded: isFavoritesExpanded }"
            type="angle-line-down" />
        </div>
        <div
          v-show="isFavoritesExpanded"
          class="side-group-children"
          @click="handleMenuClick('favorite')">
          <audit-menu-item
            v-for="child in favoriteItems"
            :key="child.id"
            class="favorite-item"
            :class="[(child.id === route.params.id && !clickFavorite) ? 'active-weak' :
              ((child.id === route.params.id && clickFavorite) ? 'active' : '')]"
            :index="child.id"
            @mouseenter="hoveredFavoriteItemId = child.id"
            @mouseleave="hoveredFavoriteItemId = null">
            <span class="side-child-dot" />
            <tool-tip-text
              class="side-item-name"
              :data="child.name"
              :line="1"
              placement="right"
              reference-selector=".statement-sidebar"
              :flip="false"
              theme="dark"
              :tip="isAggregateMode && getItemSource(child.id)
                ? `${child.name}\n${getItemSource(child.id)}`
                : undefined" />

            <audit-icon
              v-if="!collapsed && hoveredFavoriteItemId === child.id"
              class="side-pentagram-close"
              type="close"
              @click.stop="handleToggleFavorite(child, false)" />
          </audit-menu-item>
        </div>
      </div>
      <!-- 搜索框 -->
      <div
        v-if="allSideRoutes.length > 0"
        class="search-wrapper">
        <bk-input
          v-model="searchKeyword"
          class="search-input"
          clearable
          :placeholder="t('搜索 报表名称')"
          type="search" />
      </div>
    </div>

    <!-- 可滚动列表区域 -->
    <div class="sidebar-list">
      <!-- 分组列表 -->
      <div
        v-for="side in filteredSideRoutes"
        :key="side.id">
        <div
          v-if="isAggregateMode"
          class="side-scene-header">
          <bk-tag
            class="type-tag"
            :class="[`type-${side.type}`]">
            {{ side.type === 'scene' ? t('场景') : t('系统') }}
          </bk-tag>
          <span class="side-scene-name">
            <tool-tip-text
              :data="`${side.name}(${side.id})`"
              :line="1"
              placement="right"
              reference-selector=".statement-sidebar"
              :flip="false"
              style="display: inline-block;max-width: 200px; vertical-align: middle;"
              theme="dark" />
          </span>
        </div>
        <div
          v-for="group in side.children"
          :key="group.id"
          class="side-group">
          <!-- 分组标题 -->
          <div
            class="side-group-header"
            @click="toggleGroup(group.id)">
            <img
              class="side-pentagram-title"
              src="@images/folder.svg">
            <span class="side-group-name">
              <tool-tip-text
                class="side-group-title"
                :data="group.name"
                :line="1"
                placement="right"
                reference-selector=".statement-sidebar"
                :flip="false"
                theme="dark" />
            </span>
            <audit-icon
              class="side-group-arrow"
              :class="{ expanded: expandedGroups.includes(group.id) }"
              type="angle-line-down" />
          </div>
          <!-- 子表项 -->
          <div
            v-show="expandedGroups.includes(group.id)"
            class="side-group-children"
            @click="handleMenuClick('group')">
            <audit-menu-item
              v-for="child in group.children"
              :key="`${side.id}_${child.id}`"
              class="menu-item-with-favorite"
              :class="[(getActiveKey(child.id, side.id) === activeMenuId && clickFavorite) ? 'active-weak' :
                ((getActiveKey(child.id, side.id) === activeMenuId && !clickFavorite) ? 'active' : '')]"
              :index="getActiveKey(child.id, side.id)"
              @click.stop="handleChildClick(child.id, side.id)"
              @mouseenter="hoveredItemId = getActiveKey(child.id, side.id)"
              @mouseleave="hoveredItemId = null">
              <span class="side-child-dot" />
              <tool-tip-text
                class="side-item-name"
                :data="child.name"
                :line="1"
                placement="right"
                reference-selector=".statement-sidebar"
                :flip="false"
                theme="dark" />
              <!-- 已收藏：常量显示实心星 -->
              <img
                v-if="!collapsed && favoriteIdSet.has(String(child.id))"
                class="side-pentagram-fill"
                src="@images/pentagram-fill.svg"
                @click.stop="handleToggleFavorite(child, false)">
              <!-- 未收藏：hover时或选中时均显示空心星 -->
              <img
                v-else-if="!collapsed"
                v-show="isShowPentagram(child.id, side.id)"
                class="side-pentagram"
                src="@images/pentagram.svg"
                @click.stop="handleToggleFavorite(child, true)">
            </audit-menu-item>
          </div>
        </div>
      </div>
      <div
        v-if="showEmpty"
        class="side-empty">
        <bk-exception
          scene="part"
          :type="searchKeyword.trim() ? 'search-empty' : 'empty'">
          <div class="side-empty-text">
            {{ searchKeyword.trim() ? t('未找到匹配报表') : t('暂无数据') }}
          </div>
        </bk-exception>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
  import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute, useRouter } from 'vue-router';

  import PanelModelService from '@service/report-config';

  import useEventBus from '@hooks/use-event-bus';
  import useRequest from '@hooks/use-request';

  import AuditMenuItem from '@components/audit-menu/item.vue';
  import SceneSystemSelector from '@components/scene-system-selector/index.vue';

  import pentagramSvg from '@images/pentagram.svg';
  import pentagramFillSvg from '@images/pentagram-fill.svg';

  import ToolTipText from '@/components/show-tooltips-text/index.vue';
  import { getSceneSystemParams } from '@/utils/assist/scene-system-params';

  interface MenuDataType {
    id: string;
    name: string;
    group_ids: number[];
    priority_index?: number;
    favorite_created_at?: string | null;
    groups?: { group_id: number; priority_index: number }[];
  }

  interface SideRouteItem {
    id: number;
    name: string;
    priority_index: number;
    scene_id?: number;
    children: MenuDataType[];
  }

  interface SceneItem {
    id: string;
    name: string;
    type: 'aggregate' | 'scene' | 'system';
  }

  interface ScopeParams {
    scope_id: string;
    scope_type: string;
  }

  interface SceneSystemSelectorLists {
    sceneList: SceneItem[];
    systemList: SceneItem[];
  }

  interface Props {
    menuData: MenuDataType[];
  }

  const props = withDefaults(
    defineProps<Props>(),
    {
      menuData: () => [],
    },
  );

  const { emit } = useEventBus();
  const { t } = useI18n();
  const route = useRoute();
  const router = useRouter();
  const sceneChangeItem = ref<SceneItem | null>(null);
  const sceneSystemSelectorRef = ref();
  // 场景选择器
  const selectedScene = ref<SceneItem | null>();
  const sceneSystemSelectorList = ref<SceneSystemSelectorLists>({} as SceneSystemSelectorLists);
  // useRequest.onSuccess 不回传 run 参数，用标记驱动切换后跳转
  let pendingSceneChangeNavigate = false;
  // 区分首屏 URL 同步与用户主动切换场景，避免深链报表被覆盖为第一个
  let hasCompletedInitialSceneSync = false;

  /** 从选中项直接解析 scope，避免 router.replace 未完成时读到旧 URL */
  const resolveScopeFromSceneItem = (item: SceneItem): ScopeParams => {
    if (item.id === 'allSecen') {
      return { scope_id: '', scope_type: 'cross_scene' };
    }
    if (item.id === 'allSystem') {
      return { scope_id: '', scope_type: 'cross_system' };
    }
    return {
      scope_id: String(item.id),
      scope_type: item.type === 'system' ? 'system' : 'scene',
    };
  };

  const resolveCurrentScope = (): ScopeParams => {
    if (sceneChangeItem.value) {
      return resolveScopeFromSceneItem(sceneChangeItem.value);
    }
    return getSceneSystemParams();
  };

  // 场景切换
  const handleSceneChange = (val: SceneItem) => {
    sceneSystemSelectorList.value = sceneSystemSelectorRef.value.getLists();
    sceneChangeItem.value = val;
    searchKeyword.value = '';
    const rawId = route.params.id;
    const deepLinkedId = Array.isArray(rawId) ? rawId[0] : rawId;
    // 首屏按 URL 恢复场景且已带目标报表时，保留深链；用户主动切换时再跳到第一个
    pendingSceneChangeNavigate = hasCompletedInitialSceneSync || !deepLinkedId;
    hasCompletedInitialSceneSync = true;
    // 先清空旧目录，避免切换过程中仍展示上一场景树
    groups.value = [];
    sideRoutes.value = [];
    allSideRoutes.value = [];

    const scope = resolveScopeFromSceneItem(val);
    emit('refresh-menu', scope);
    // 只走偏好 → 分组一条链路，避免与 getSceneSystemParams（旧 URL）并行抢跑
    fetchPanelPreference();
  };

  /** 当前路由报表是否已出现在侧栏目录中（深链打开时用于保留目标报表） */
  const isPanelInSideRoutes = (panelId: string): boolean => {
    if (!panelId) return false;
    for (const scene of allSideRoutes.value) {
      for (const group of scene.children || []) {
        if (group.children?.some(child => String(child.id) === panelId)) {
          return true;
        }
      }
    }
    return false;
  };

  const isOnStatementRoute = () => (
    route.name === 'statementManage' || route.name === 'statementManageDetail'
  );

  // 场景切换后默认选中第一个子菜单项
  // 深链（全局报表/报表管理跳转）已带目标 id 且该报表在当前目录中时，保留原报表，勿覆盖为第一个
  const navigateToFirstChild = (): boolean => {
    if (!isOnStatementRoute()) {
      return false;
    }
    const rawId = route.params.id;
    const currentId = Array.isArray(rawId) ? rawId[0] : String(rawId || '');
    // 目录尚未建好时返回 false，保留 pending，等菜单/分组就绪后再决策
    if (currentId && allSideRoutes.value.length > 0 && isPanelInSideRoutes(currentId)) {
      return true;
    }

    const firstScene = allSideRoutes.value[0];
    if (firstScene?.children?.length > 0) {
      const firstGroup = firstScene.children[0];
      if (firstGroup?.children?.length > 0) {
        const firstChild = firstGroup.children[0];
        const scope = resolveCurrentScope();
        // 用当前选中场景写 query，避免保留切换前的旧 scope
        const query: Record<string, string> = { ...route.query as Record<string, string> };
        if (scope.scope_type === 'cross_scene') {
          query.scene_id = 'allSecen';
          query.scope_id = '';
          query.scope_type = 'cross_scene';
        } else if (scope.scope_type === 'cross_system') {
          query.scene_id = 'allSystem';
          query.scope_id = '';
          query.scope_type = 'cross_system';
        } else if (scope.scope_type && scope.scope_id) {
          query.scene_id = scope.scope_id;
          query.scope_id = scope.scope_id;
          query.scope_type = scope.scope_type;
        }
        delete query.sceneId;
        router.replace({
          name: 'statementManageDetail',
          params: { id: firstChild.id },
          query,
        });
        return true;
      }
    }
    return false;
  };

  // 侧边栏宽度阈值，小于此值认为是收起状态
  const COLLAPSED_WIDTH_THRESHOLD = 100;
  // 侧边栏宽度
  const sidebarWidth = ref(0);
  // 侧边栏是否收起（根据宽度判断）
  const collapsed = computed(() => sidebarWidth.value < COLLAPSED_WIDTH_THRESHOLD);
  // ResizeObserver 实例
  let resizeObserver: ResizeObserver | null = null;
  // 吸顶区：滚动容器滚动时给顶部三项加阴影示意
  const sidebarRef = ref<HTMLElement>();
  const sidebarStuck = ref(false);
  let sidebarScroller: HTMLElement | null = null;
  const syncSidebarStuck = () => {
    sidebarStuck.value = !!sidebarScroller && sidebarScroller.scrollTop > 0;
  };
  const initStuckScrollListener = () => {
    sidebarScroller = sidebarRef.value?.closest('.scroll-faker-content') as HTMLElement | null;
    sidebarScroller?.addEventListener('scroll', syncSidebarStuck, { passive: true });
    syncSidebarStuck();
  };

  // 监听侧边栏宽度变化
  const initResizeObserver = () => {
    const sideElement = document.querySelector('.audit-navigation-side');
    if (sideElement) {
      resizeObserver = new ResizeObserver((entries) => {
        for (const entry of entries) {
          sidebarWidth.value = entry.contentRect.width;
        }
      });
      resizeObserver.observe(sideElement);
      // 初始化宽度
      sidebarWidth.value = sideElement.clientWidth;
    }
  };

  // 搜索关键词
  const searchKeyword = ref('');

  const clickFavorite = ref(false);
  // 鼠标悬停的菜单项ID
  const hoveredItemId = ref<string | null>(null);
  // 鼠标悬停的收藏菜单项ID
  const hoveredFavoriteItemId = ref<string | null>(null);

  // 收藏状态 ID 集合（独立响应式，确保 UI 即时更新）
  const favoriteIdSet = computed(() => new Set(localMenuData.value
    .filter(item => item.favorite_created_at !== null)
    .map(item => String(item.id))));

  // 聚合模式下，获取子菜单项所属的所有场景来源信息（一个场景一行）
  const getItemSource = (childId: string): string => {
    if (sceneChangeItem.value?.type !== 'aggregate') {
      return '';
    }
    const sources: string[] = [];
    for (const scene of allSideRoutes.value) {
      for (const group of scene.children || []) {
        if (group.children?.some(child => String(child.id) === String(childId))) {
          sources.push(`${scene.name}(${scene.id})`);
          break; // 同一场景只需加入一次
        }
      }
    }
    return sources.join('\n');
  };

  // 判断是否为聚合模式
  const isAggregateMode = computed(() => sceneChangeItem.value?.type === 'aggregate');

  // 聚合模式下，使用 sceneId + panelId 作为唯一标识，避免同一报表在多处高亮
  const getActiveKey = (panelId: string | number, sceneId: string | number): string => {
    if (isAggregateMode.value) {
      return `${sceneId}_${panelId}`;
    }
    return String(panelId);
  };

  // 当前选中的菜单项唯一标识（聚合模式: sceneId_panelId, 非聚合模式: panelId）
  const activeMenuId = computed(() => {
    const rawId = route.params.id;
    const id = Array.isArray(rawId) ? rawId[0] : String(rawId);
    if (!id || !isAggregateMode.value) {
      return id;
    }
    // 聚合模式：从 query 中获取 sceneId，组合成唯一 key
    const querySceneId = route.query.sceneId as string | undefined;
    if (querySceneId) {
      return `${querySceneId}_${id}`;
    }
    // 兜底：遍历查找当前报表所属的第一个场景
    for (const scene of allSideRoutes.value) {
      for (const group of scene.children || []) {
        if (group.children?.some(child => String(child.id) === id)) {
          return `${scene.id}_${id}`;
        }
      }
    }
    return id;
  });

  // 点击子菜单项时，聚合模式下携带 sceneId 信息
  const handleChildClick = (panelId: string | number, sceneId: string | number) => {
    clickFavorite.value = false;
    const query = { ...route.query } as Record<string, any>;
    // 跳转入口带来的 group_id 仅用于首次定位，侧栏内切换时清除，避免误展开旧分组
    delete query.group_id;
    if (isAggregateMode.value) {
      router.push({
        name: 'statementManageDetail',
        params: { id: String(panelId) },
        query: { ...query, sceneId: String(sceneId) },
      });
    } else {
      router.push({
        name: 'statementManageDetail',
        params: { id: String(panelId) },
        query,
      });
    }
  };

  // 未收藏项：hover 或选中时显示空心星
  const isShowPentagram = (panelId: string | number, sceneId: string | number): boolean => {
    const key = getActiveKey(panelId, sceneId);
    return hoveredItemId.value === key || key === activeMenuId.value;
  };

  // 侧边路由数组变量，与reportGroups类型相同
  const sideRoutes = ref<SideRouteItem[]>([]);

  // 根据搜索关键词过滤后的侧边路由
  const filteredSideRoutes = computed(() => {
    const keyword = searchKeyword.value.trim().toLowerCase();
    if (!keyword) {
      return allSideRoutes.value;
    }
    return allSideRoutes.value
      .map(side => ({
        ...side,
        children: (side.children || [])
          .map(group => ({
            ...group,
            children: (group.children || []).filter(child => String(child?.name || '').toLowerCase().includes(keyword)),
          }))
          .filter(group => group.children.length > 0),
      }))
      .filter(side => side.children.length > 0);
  });

  // 是否显示暂无数据
  const showEmpty = computed(() => {
    if (searchKeyword.value.trim()) {
      return filteredSideRoutes.value.length === 0;
    }
    return sideRoutes.value.length === 0 && favoriteItems.value.length === 0;
  });

  // 展开的分组ID列表
  const expandedGroups = ref<number[]>([]);

  // 我的收藏分组是否展开
  const isFavoritesExpanded = ref(true);

  // 本地菜单数据副本，支持乐观更新
  const localMenuData = ref<MenuDataType[]>([]);

  // 乐观更新标记，防止被 props 覆盖
  let optimisticUpdateTime = 0;
  const OPTIMISTIC_DEBOUNCE = 2000; // 2秒内不同步

  // 同步 props 数据到本地副本（跳过最近的乐观更新）
  watch(() => props.menuData, (val) => {
    if (Date.now() - optimisticUpdateTime < OPTIMISTIC_DEBOUNCE) {
      return; // 跳过，保留乐观更新状态
    }
    localMenuData.value = val.map(item => ({ ...item }));
  }, { immediate: true, deep: true });

  // 获取收藏的菜单项（基于本地数据，支持乐观更新）
  const favoriteItems = computed(() => localMenuData.value.filter(item => item.favorite_created_at !== null));
  const handleMenuClick = (type: 'favorite' | 'group') => {
    clickFavorite.value = type === 'favorite';
  };
  // 切换分组展开/收起
  const toggleGroup = (groupId: number) => {
    const index = expandedGroups.value.indexOf(groupId);
    if (index > -1) {
      expandedGroups.value.splice(index, 1);
    } else {
      expandedGroups.value.push(groupId);
    }
    // 保存用户偏好
    savePanelPreference();
  };

  // 切换我的收藏展开/收起
  const toggleFavoritesGroup = () => {
    isFavoritesExpanded.value = !isFavoritesExpanded.value;
    // 保存用户偏好
    savePanelPreference();
  };
  // 收藏/取消收藏处理
  const {
    run: updateFavorite,
  } = useRequest(PanelModelService.updateFavorite, {
    defaultValue: {},
    onSuccess: () => {
      const scope = resolveCurrentScope();
      emit('refresh-menu', scope);
      setTimeout(() => {
        fetchGroups(scope);
      }, 0);
    },
  });

  const handleToggleFavorite = (item: MenuDataType, isFavorite: boolean) => {
    // 乐观更新：只更新 localMenuData，通过 favoriteIdSet computed 派发到所有 UI
    optimisticUpdateTime = Date.now();
    const target = localMenuData.value.find(i => i.id === item.id);
    if (target) {
      target.favorite_created_at = isFavorite ? new Date().toISOString() : null;
    }
    updateFavorite({
      panel_id: item.id,
      favorite: isFavorite,
    });
  };

  // 用户偏好配置
  interface PanelPreference {
    expandedGroupIds?: number[];
    isFavoritesExpanded?: boolean;
  }
  const userPreference = ref<PanelPreference>({});

  // 获取用户偏好
  const {
    run: fetchPanelPreference,
  } = useRequest(PanelModelService.fetchPanelPreference, {
    defaultValue: null,
    onSuccess: (data: { config: string } | null) => {
      if (data && data.config) {
        try {
          userPreference.value = JSON.parse(data.config);
        } catch (e) {
          userPreference.value = {};
        }
      } else {
        // 返回空对象，默认展开全部
        userPreference.value = {};
      }
      const scope = resolveCurrentScope();
      // 场景尚未选中时不要请求分组（否则 rebuild 时空 sceneChangeItem 会清空目录树）
      if (!sceneChangeItem.value || !scope.scope_type) {
        return;
      }
      fetchGroups(scope);
    },
  });

  // 更新用户偏好
  const {
    run: updatePanelPreference,
  } = useRequest(PanelModelService.updatePanelPreference, {
    defaultValue: {},
  });

  // 保存用户偏好到服务器
  const savePanelPreference = () => {
    const preference: PanelPreference = {
      expandedGroupIds: expandedGroups.value,
      isFavoritesExpanded: isFavoritesExpanded.value,
    };
    updatePanelPreference({
      config: JSON.stringify(preference),
    });
  };
  // sceneSystemSelector 返回的列表数据结构
  const allSideRoutes = ref<Array<{
    id: string;
    name: string;
    type: 'aggregate' | 'scene' | 'system';
    scene_id: string;
    children: SideRouteItem[];
  }>>([]);
  // 获取分组
  const groups = ref<Array<{ id: number; name: string; priority_index: number; scene_id?: number }>>([]);

  const applyExpandedPreference = () => {
    // expandedGroupIds 为空数组表示用户主动全部收起；undefined 表示没有偏好，默认展开
    if (userPreference.value.expandedGroupIds !== undefined) {
      expandedGroups.value = userPreference.value.expandedGroupIds;
    } else {
      expandedGroups.value = sideRoutes.value.map(g => g.id);
    }
    if (userPreference.value.isFavoritesExpanded !== undefined) {
      isFavoritesExpanded.value = userPreference.value.isFavoritesExpanded;
    }
  };

  /**
   * 从报表管理 / 全局报表跳转打开某报表时，确保其所属分组展开，便于侧栏定位上下文。
   * 不写回偏好：仅保证当前打开态可见，不强行改用户历史收起习惯。
   */
  const ensureActiveReportGroupExpanded = () => {
    const rawId = route.params.id;
    const panelId = Array.isArray(rawId) ? rawId[0] : String(rawId || '');
    if (!panelId) return;

    const preferredGroupIdRaw = route.query.group_id;
    const preferredGroupId = preferredGroupIdRaw !== undefined && preferredGroupIdRaw !== null
      ? Number(Array.isArray(preferredGroupIdRaw) ? preferredGroupIdRaw[0] : preferredGroupIdRaw)
      : NaN;
    if (!Number.isNaN(preferredGroupId) && !expandedGroups.value.includes(preferredGroupId)) {
      expandedGroups.value.push(preferredGroupId);
    }

    // 菜单数据里直接带有 group_ids，目录树尚未重建时也可先展开
    const menuItem = props.menuData.find(item => String(item.id) === panelId)
      || localMenuData.value.find(item => String(item.id) === panelId);
    menuItem?.group_ids?.forEach((groupId) => {
      if (!expandedGroups.value.includes(groupId)) {
        expandedGroups.value.push(groupId);
      }
    });

    const querySceneId = (route.query.sceneId || route.query.scene_id) as string | undefined;
    const expandGroupIfMatch = (group: SideRouteItem, sceneId?: string | number) => {
      if (querySceneId && sceneId !== undefined && String(sceneId) !== String(querySceneId) && isAggregateMode.value) {
        return;
      }
      const matched = group.children?.some(child => String(child.id) === panelId);
      if (matched && !expandedGroups.value.includes(group.id)) {
        expandedGroups.value.push(group.id);
      }
    };

    if (allSideRoutes.value.length > 0) {
      allSideRoutes.value.forEach((scene) => {
        (scene.children || []).forEach(group => expandGroupIfMatch(group, scene.id));
      });
      return;
    }

    sideRoutes.value.forEach(group => expandGroupIfMatch(group));
  };

  /** 当前选中是否为系统空间（单系统 / 我的所有系统） */
  const isSystemScopeSelection = (item: SceneItem | null | undefined) => {
    if (!item) return false;
    return item.type === 'system' || (item.type === 'aggregate' && item.id === 'allSystem');
  };

  /**
   * 系统视角下分组接口固定返回空；用菜单数据组装默认分组，保证侧栏可展示报表
   */
  const buildSystemScopeSideRoutes = () => {
    if (!sceneChangeItem.value) {
      sideRoutes.value = [];
      allSideRoutes.value = [];
      return;
    }
    const children = [...props.menuData]
      .map(menuItem => ({
        ...menuItem,
        priorityIndexForSort: menuItem.priority_index ?? 0,
      }))
      .sort((a, b) => (b.priorityIndexForSort ?? 0) - (a.priorityIndexForSort ?? 0));

    if (children.length === 0) {
      sideRoutes.value = [];
      allSideRoutes.value = [];
      return;
    }

    const defaultGroup: SideRouteItem = {
      id: -1,
      name: t('全部'),
      priority_index: 0,
      children,
    };
    sideRoutes.value = [defaultGroup];
    allSideRoutes.value = [{
      scene_id: sceneChangeItem.value.id,
      id: sceneChangeItem.value.id,
      name: sceneChangeItem.value.name,
      type: sceneChangeItem.value.type,
      children: [defaultGroup],
    }];
  };

  /** 用当前 groups + menuData 组装目录树（菜单异步到达后可再次调用） */
  const rebuildSideRoutes = (options?: { navigateToFirst?: boolean }) => {
    if (!sceneChangeItem.value) {
      allSideRoutes.value = [];
      return;
    }

    // 系统空间无场景分组，直接按菜单扁平展示
    if (isSystemScopeSelection(sceneChangeItem.value)) {
      buildSystemScopeSideRoutes();
      applyExpandedPreference();
      // 系统默认分组不在历史偏好中时，默认展开
      sideRoutes.value.forEach((group) => {
        if (!expandedGroups.value.includes(group.id)) {
          expandedGroups.value.push(group.id);
        }
      });
      ensureActiveReportGroupExpanded();
      if (options?.navigateToFirst && navigateToFirstChild()) {
        pendingSceneChangeNavigate = false;
      }
      return;
    }

    sideRoutes.value = groups.value.map(item => ({
      scene_id: item.scene_id,
      id: item.id,
      name: item.name,
      priority_index: item.priority_index,
      children: props.menuData
        .filter(menuItem => Array.isArray(menuItem.group_ids)
          && menuItem.group_ids.map(String).includes(String(item.id)))
        .map((menuItem) => {
          const groupInfo = Array.isArray(menuItem.groups)
            ? menuItem.groups.find(g => String(g.group_id) === String(item.id))
            : undefined;
          return { ...menuItem, priorityIndexForSort: groupInfo?.priority_index ?? 0 };
        })
        .sort((a, b) => (b.priorityIndexForSort ?? 0) - (a.priorityIndexForSort ?? 0)),
    }))
      .sort((a, b) => b.priority_index - a.priority_index)
      .filter(group => group.children.length > 0);

    if (sceneChangeItem.value.type === 'aggregate') {
      const selectType = sceneSystemSelectorList.value.sceneList.filter(i => i.id !== 'allSecen');
      allSideRoutes.value = selectType.map((scene: SceneItem) => {
        const children = sideRoutes.value.filter(side => side.scene_id === Number(scene.id));
        return {
          id: scene.id,
          name: scene.name,
          type: scene.type,
          scene_id: scene.id,
          children,
        };
      }).filter(i => i.children.length > 0);
    } else {
      allSideRoutes.value = [{
        scene_id: sceneChangeItem.value.id,
        id: sceneChangeItem.value.id,
        name: sceneChangeItem.value.name,
        type: sceneChangeItem.value.type,
        children: sideRoutes.value,
      }].filter(i => i.children.length > 0);
    }

    applyExpandedPreference();
    ensureActiveReportGroupExpanded();

    // 菜单可能晚于分组到达：仅在真正跳转成功后清除标记
    if (options?.navigateToFirst && navigateToFirstChild()) {
      pendingSceneChangeNavigate = false;
    }
  };

  const {
    run: fetchGroups,
  } = useRequest(PanelModelService.fetchGroups, {
    defaultValue: [],
    onSuccess: (data: Array<{ id: number; name: string; priority_index: number; scene_id?: number }>) => {
      if (!isOnStatementRoute()) {
        return;
      }
      groups.value = data;
      rebuildSideRoutes({ navigateToFirst: pendingSceneChangeNavigate });
    },
  });

  // 菜单异步晚于分组到达时，用已有 groups 重建目录树
  // 系统空间分组恒为空，仍需在菜单到达后重建
  watch(() => props.menuData, () => {
    if (!sceneChangeItem.value) return;
    if (groups.value.length > 0 || isSystemScopeSelection(sceneChangeItem.value)) {
      rebuildSideRoutes({ navigateToFirst: pendingSceneChangeNavigate });
    }
  }, { deep: true });

  // 聚合模式下，根据 panelId 查找所属场景并 emit
  const emitPanelScene = () => {
    const rawId = route.params.id;
    const id = Array.isArray(rawId) ? rawId[0] : String(rawId);
    // 非聚合模式（单场景/单系统）时立即清除 tag
    const isAggregateMode = route.query.scope_type === 'cross_scene'
      || route.query.scope_type === 'cross_system';
    if (!id || !isAggregateMode) {
      emit('panel-scene-change', null);
      return;
    }
    let sceneGroup: { id: string; name: string; type: string } | undefined;
    for (const scene of allSideRoutes.value) {
      for (const group of scene.children || []) {
        if (group.children?.some(child => child.id === id)) {
          sceneGroup = scene;
          break;
        }
      }
      if (sceneGroup) break;
    }
    if (sceneGroup) {
      emit('panel-scene-change', { id: sceneGroup.id, name: sceneGroup.name, type: sceneGroup.type });
    } else {
      emit('panel-scene-change', null);
    }
  };

  // 路由变化时触发（正常切换）
  watch(() => route.params.id, () => {
    emitPanelScene();
    ensureActiveReportGroupExpanded();
  }, { immediate: true });
  // allSideRoutes 数据加载完成时也触发（刷新恢复）
  watch(allSideRoutes, (newVal) => {
    if (newVal.length > 0) {
      ensureActiveReportGroupExpanded();
      if (sceneChangeItem.value?.type === 'aggregate') {
        emitPanelScene();
      }
    }
  });

  onMounted(() => {
    // 初始化侧边栏宽度监听
    initResizeObserver();
    initStuckScrollListener();
    // 组件挂载时先获取用户偏好，再获取分组数据
    setTimeout(() => {
      fetchPanelPreference();
    }, 100);
  });

  onBeforeUnmount(() => {
    // 清理 ResizeObserver
    if (resizeObserver) {
      resizeObserver.disconnect();
      resizeObserver = null;
    }
    sidebarScroller?.removeEventListener('scroll', syncSidebarStuck);
  });

</script>

<style lang="postcss" scoped>
  .statement-sidebar {
    display: flex;
    flex-direction: column;
    width: 100%;
    height: 100%;
    max-height: 100%;
  }

  /* 侧栏整体在 scroll-faker 内滚动时，顶部三项（场景选择器 / 我的收藏 / 搜索框）吸顶 */
  .sidebar-header {
    position: sticky;
    top: 0;
    z-index: 1;
    flex-shrink: 0;
    background-color: var(--bk-theme-surface-default);

    /* 吸住后才加阴影示意，未滚动时保持无阴影 */
    &.is-stuck {
      box-shadow: var(--bk-theme-card-shadow-hover);
    }
  }

  .sidebar-list {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
  }

  .scene-selector-wrapper {
    width: calc(100%);padding: var(--bk-theme-space-8) var(--bk-theme-space-12);

    :deep(.scene-system-selector) {
      background: var(--bk-theme-surface-muted);
      box-shadow: none;
    }
  }

  .search-wrapper {
    width: calc(100%);padding: var(--bk-theme-space-8) var(--bk-theme-space-12);

    :deep(.bk-input) {
      background-color: var(--bk-theme-surface-muted) !important;
      border: none !important;
      border-radius: var(--bk-theme-title-select-radius);
      box-shadow: none !important;

      &.is-focused,
      &.is-focused:not(.is-readonly),
      &:focus,
      &:active,
      &:focus-within {
        border: none !important;
        outline: none !important;
        box-shadow: none !important;
      }
    }

    :deep(.bk-input--text) {
      color: var(--bk-theme-text-default) !important;
      background-color: transparent !important;
      border: none !important;
      outline: none !important;
      box-shadow: none !important;

      &::placeholder {
        color: var(--bk-theme-text-disabled);
      }

      &:focus,
      &:active {
        border: none !important;
        outline: none !important;
        box-shadow: none !important;
      }
    }

    :deep(.bk-input--suffix-icon) {
      color: var(--bk-theme-text-weak) !important;
      background-color: transparent !important;
    }

    :deep(.search-input) {
      .bk-input {
        background-color: var(--bk-theme-surface-muted) !important;
        border: none !important;
        box-shadow: none !important;

        &.is-focused {
          border: none !important;
          box-shadow: none !important;
        }
      }
    }
  }

  .side-group {
    margin-bottom: var(--bk-theme-space-2);

    &.is-favorite {
      background: var(--bk-theme-surface-subtle);

      .side-group-header,
      .side-group-header:hover {
        background: var(--bk-theme-surface-subtle);
      }
    }
  }

  .side-group-header {
    display: flex;
    align-items: center;
    height: 40px;
    padding: 0 var(--bk-theme-space-4);
    margin: 0 var(--bk-theme-space-12);
    font-size: 14px;
    color: var(--bk-theme-nav-side-text);
    cursor: pointer;
    border-radius: var(--bk-theme-nav-side-active-radius);

    &:hover {
      color: var(--bk-theme-nav-side-text);
      background: var(--bk-theme-surface-subtle);
    }
  }

  .side-pentagram {
    position: absolute;
    top: 50%;
    right: var(--bk-theme-space-4);
    width: 16px;
    height: 16px;
    cursor: pointer;
    transform: translateY(-50%);
  }

  .side-pentagram-title {
    position: relative;
    left: var(--bk-theme-space-2);
    width: 14px;
    height: 14px;
    margin-right: var(--bk-theme-space-12);
    flex-shrink: 0;
  }

  .side-pentagram-close {
    position: absolute;
    top: 50%;
    right: var(--bk-theme-space-4);
    width: 16px;
    height: 16px;
    margin-right: 0;
    cursor: pointer;
    transform: translateY(-50%);
  }

  .side-pentagram-fill {
    position: absolute;
    top: 50%;
    right: var(--bk-theme-space-4);
    width: 16px;
    height: 16px;
    cursor: pointer;
    transform: translateY(-50%);
    transition: all .2s ease;
  }

  .favorite-count {
    position: relative;
    display: inline-block;
    padding: 0 var(--bk-theme-space-8);
    margin-left: var(--bk-theme-space-8);
    font-size: 12px;
    color: var(--bk-theme-text-disabled);
    background-color: var(--bk-theme-surface-muted);
    border-radius: 50%;
  }

  .side-group-folder-icon {
    margin-right: var(--bk-theme-space-12);
    font-size: 16px;
    color: var(--bk-theme-nav-side-icon);
  }

  .side-group-name {
    flex: 1;
    min-width: 0;
    overflow: hidden;
  }

  .side-group-title {
    display: block;
    max-width: 100%;
  }

  .side-group-arrow {
    flex-shrink: 0;
    margin-left: var(--bk-theme-space-8);
    font-size: 12px;
    color: var(--bk-theme-nav-side-text);
    transition: transform .2s ease;

    &.expanded {
      transform: rotate(0deg);
    }

    &:not(.expanded) {
      transform: rotate(-90deg);
    }
  }

  .side-group-children {
    :deep(.audit-menu-item) {
      position: relative;
    }
  }

  .favorite-item,
  .menu-item-with-favorite {
    display: flex;
    align-items: center;
    box-sizing: border-box;
    padding-right: calc(var(--bk-theme-space-16) + var(--bk-theme-space-16) + var(--bk-theme-space-4));
  }

  .side-item-name {
    flex: 1 1 auto;
    min-width: 0;
    max-width: 100%;
  }

  /* 我的收藏 - 激活/悬停背景色 */
  :deep(.audit-menu-item.favorite-item) {
    color: var(--bk-theme-nav-side-text);
    background: transparent;
  }

  :deep(.audit-menu-item.favorite-item.active) {
    color: var(--bk-theme-nav-side-text-active);
    background: var(--bk-theme-nav-side-active-bg);
  }

  :deep(.audit-menu-item.favorite-item.active-weak) {
    color: var(--bk-theme-nav-side-text);
    background: var(--bk-theme-color-brand-7);
  }

  :deep(.audit-menu-item.favorite-item:hover) {
    background: var(--bk-theme-surface-soft);
  }

  /* 其他分组 - 激活/悬停背景色 */
  :deep(.audit-menu-item.menu-item-with-favorite.active) {
    color: var(--bk-theme-nav-side-text-active);
    background: var(--bk-theme-nav-side-active-bg);
  }

  :deep(.audit-menu-item.menu-item-with-favorite.active:hover) {
    color: var(--bk-theme-nav-side-text-active);
    background: var(--bk-theme-nav-side-active-bg);
  }

  :deep(.audit-menu-item.menu-item-with-favorite.active-weak) {
    color: var(--bk-theme-nav-side-text);
    background: var(--bk-theme-color-brand-7);
  }

  :deep(.audit-menu-item.menu-item-with-favorite:hover) {
    background: var(--bk-theme-surface-subtle);
  }

  .side-child-dot {
    display: inline-block;
    width: 6px;
    height: 6px;
    margin-right: var(--bk-theme-space-12);
    background: var(--bk-theme-nav-side-icon);
    border-radius: 50%;
    flex-shrink: 0;
  }

  :deep(.audit-menu-item.active) {
    .side-child-dot {
      background: var(--bk-theme-color-brand-2);
    }
  }

  .side-empty {
    display: flex;
    align-items: center;
    justify-content: center;
    height: 100%;
    min-height: 240px;
  }

  .side-empty-text {
    color: var(--bk-theme-text-default);
  }

  .side-scene-header {
    display: flex;
    padding: var(--bk-theme-space-12) var(--bk-theme-space-16);
    font-size: 13px;
    border-top: 1px solid var(--bk-theme-nav-side-border);
    align-items: center;
  }

  .side-scene-name {
    overflow: hidden;
    color: var(--bk-theme-nav-side-text);
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .type-tag {
    flex-shrink: 0;
    height: 18px;
    padding: 0 var(--bk-theme-space-4);
    margin-right: var(--bk-theme-space-8);
    font-size: var(--bk-theme-font-size-sm);
    line-height: 18px;
    color: var(--bk-theme-text-inverse);
    border: none;
    border-radius: var(--bk-theme-tag-radius);

    &.type-aggregate {
      background-color: #ba69f4;
    }

    &.type-scene {
      background-color: var(--bk-theme-color-brand-3);
    }

    &.type-system {background-color: var(--bk-theme-color-warn-2);
    }
  }
</style>
