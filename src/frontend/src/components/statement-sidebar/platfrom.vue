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
  <div class="scene-sidebar">
    <!-- 场景管理 -->
    <audit-menu-item
      class="top-level-menu-item"
      :class="{ active: currentRoute === 'platformSceneConfig' }"
      index="platformSceneConfig"
      @click="handleMenuClick('platformSceneConfig')">
      <audit-icon
        class="menu-item-icon"
        type="rule" />
      {{ t('场景管理') }}
    </audit-menu-item>

    <!-- 全局资源 -->
    <div class="side-group">
      <div
        class="side-group-header"
        @click="toggleGroup('resourceManage')">
        <audit-icon
          class="side-group-icon"
          type="baobiao" />
        <span class="side-group-name">{{ t('全局资源') }}</span>
        <audit-icon
          class="side-group-arrow"
          :class="{ expanded: expandedGroups.includes('resourceManage') }"
          type="angle-line-down" />
      </div>
      <div
        v-show="expandedGroups.includes('resourceManage')"
        class="side-group-children">
        <audit-menu-item
          :class="{
            active: [
              'platformStrategyList',
              'platformStrategyCreate',
              'platformStrategyEdit',
              'platformStrategyClone',
              'platformStrategyUpgrade',
            ].includes(currentRoute),
          }"
          index="platformStrategyList"
          @click="handleMenuClick('platformStrategyList')">
          <span class="side-child-dot" />
          {{ t('全局策略') }}
        </audit-menu-item>
        <audit-menu-item
          :class="{ active: ['platformToolConfig', 'platformToolCreate', 'platformToolEdit'].includes(currentRoute) }"
          index="platformToolConfig"
          @click="handleMenuClick('platformToolConfig')">
          <span class="side-child-dot" />
          {{ t('全局工具') }}
        </audit-menu-item>
        <audit-menu-item
          :class="{ active: currentRoute === 'platformReportConfig' }"
          index="platformReportConfig"
          @click="handleMenuClick('platformReportConfig')">
          <span class="side-child-dot" />
          {{ t('全局报表') }}
        </audit-menu-item>
      </div>
    </div>

    <!-- 平台设置 -->
    <div class="side-group">
      <div
        class="side-group-header"
        @click="toggleGroup('platformSetting')">
        <audit-icon
          class="side-group-icon"
          type="setting" />
        <span class="side-group-name">{{ t('平台设置') }}</span>
        <audit-icon
          class="side-group-arrow"
          :class="{ expanded: expandedGroups.includes('platformSetting') }"
          type="angle-line-down" />
      </div>
      <div
        v-show="expandedGroups.includes('platformSetting')"
        class="side-group-children">
        <audit-menu-item
          :class="{ active: currentRoute === 'platformNotificationSetting' }"
          index="platformNotificationSetting"
          @click="handleMenuClick('platformNotificationSetting')">
          <span class="side-child-dot" />
          {{ t('通知设置') }}
        </audit-menu-item>
      </div>
    </div>

    <!-- 数据管理 -->
    <div class="side-group">
      <div
        class="side-group-header"
        @click="toggleGroup('dataManage')">
        <audit-icon
          class="side-group-icon"
          type="baobiao" />
        <span class="side-group-name">{{ t('数据管理') }}</span>
        <audit-icon
          class="side-group-arrow"
          :class="{ expanded: expandedGroups.includes('dataManage') }"
          type="angle-line-down" />
      </div>
      <div
        v-show="expandedGroups.includes('dataManage')"
        class="side-group-children">
        <audit-menu-item
          :class="{ active: currentRoute === 'storageManage' }"
          index="storageManage"
          @click="handleMenuClick('storageManage')">
          <span class="side-child-dot" />
          {{ t('存储管理') }}
        </audit-menu-item>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
  import { computed, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute, useRouter } from 'vue-router';

  import AuditMenuItem from '@components/audit-menu/item.vue';

  const { t } = useI18n();
  const route = useRoute();
  const router = useRouter();

  // 当前激活的路由
  const currentRoute = computed(() => route.name as string);

  // 展开的分组列表
  const expandedGroups = ref<string[]>(['resourceManage', 'dataManage', 'platformSetting']);

  // 切换分组展开/收起
  const toggleGroup = (groupId: string) => {
    const index = expandedGroups.value.indexOf(groupId);
    if (index > -1) {
      expandedGroups.value.splice(index, 1);
    } else {
      expandedGroups.value.push(groupId);
    }
  };

  // 菜单点击处理
  const handleMenuClick = (routeName: string) => {
    router.push({ name: routeName, query: route.query });
  };

  // 路由与分组的映射关系
  const routeGroupMap: Record<string, string> = {
    platformReportConfig: 'resourceManage',
    platformToolConfig: 'resourceManage',
    platformToolCreate: 'resourceManage',
    platformToolEdit: 'resourceManage',
    platformStrategyList: 'resourceManage',
    platformStrategyCreate: 'resourceManage',
    platformStrategyEdit: 'resourceManage',
    platformStrategyClone: 'resourceManage',
    platformStrategyUpgrade: 'resourceManage',
    storageManage: 'dataManage',
    storageList: 'dataManage',
    platformNotificationSetting: 'platformSetting',
  };

  // 监听路由变化，自动展开对应分组
  watch(() => route.name, (newRouteName) => {
    const groupId = routeGroupMap[newRouteName as string];
    if (groupId && !expandedGroups.value.includes(groupId)) {
      expandedGroups.value.push(groupId);
    }
  }, { immediate: true });
</script>

<style lang="postcss" scoped>
  .scene-sidebar {
    width: 100%;
  }

  .menu-item-icon {
    display: inline-flex;
    width: 16px;
    margin-right: var(--bk-theme-space-12);
    font-size: 16px;
    justify-content: center;
    flex-shrink: 0;
  }

  :deep(.top-level-menu-item) {
    display: flex;
    align-items: center;
    padding-right: var(--bk-theme-space-12);
    padding-left: var(--bk-theme-space-12);
  }

  .side-group {
    margin-bottom: var(--bk-theme-space-2);
  }

  .side-group-header {
    display: flex;
    align-items: center;
    height: 40px;
    padding: 0 var(--bk-theme-space-12);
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

  .side-group-icon {
    display: inline-flex;
    width: 16px;
    margin-right: var(--bk-theme-space-12);
    font-size: 16px;
    color: var(--bk-theme-nav-side-text);
    justify-content: center;
    flex-shrink: 0;
  }

  .side-group-name {
    flex: 1;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .side-group-arrow {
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
      display: flex;
      align-items: center;
      padding-left: var(--bk-theme-space-12);
    }
  }

  .side-child-dot {
    display: inline-flex;
    flex-shrink: 0;
    align-items: center;
    justify-content: center;
    width: 16px;
    height: 16px;
    margin-right: var(--bk-theme-space-12);

    &::before {
      width: 6px;
      height: 6px;
      background: var(--bk-theme-nav-side-icon);
      border-radius: 50%;
      content: '';
    }
  }

  :deep(.audit-menu-item.active) {
    .side-child-dot::before {
      background: var(--bk-theme-color-brand-2);
    }
  }
</style>
