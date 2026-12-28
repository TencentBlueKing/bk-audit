<!-- eslint-disable max-len -->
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
  <bk-config-provider
    :locale="bkuiLocal">
    <layout
      ref="layoutRef"
      class="layout-box"
      :config-data="configData">
      <template #header>
        <router-back v-if="!(route.meta?.isNoBack) || route.params?.isShowSideBar === 'true'" />
        <span>{{ t(pageTitle) }}</span>
        <!-- 聚合模式下显示当前面板所属场景标签 -->
        <span v-if="route.name === 'statementManageDetail'">
          <bk-tag
            v-if="panelSceneTag"
            class="title-scene-tag"
            :class="[`type-${panelSceneTag.type}`]">
            {{ panelSceneTag.name }}({{ panelSceneTag.id }})
          </bk-tag>
          <span
            v-if="showPanelDescription"
            class="title-tip">
            <span> | </span>
            <span class="title-tip-text">{{ panelDescription }}</span>
          </span>
        </span>

        <span
          v-if="route.meta?.isShowTitleTip"
          class="title-tip">
          <span v-if="titleTip !==''"> | </span>
          <span class="title-tip-text">{{ titleTip }}</span>
        </span>
        <span
          v-if="route.meta?.isShowSceneSelector"
          class="title-scene-selector">
          <scene-system-selector
            v-model="selectedScene"
            :is-all-secen="!route.meta?.hideAllScenes"
            :list-scope="['scene']"
            :popover-width="400"
            scene-permission="view_scene"
            system-permission="view_system"
            width="208px"
            @change="handleSceneChange" />
        </span>
        <div
          id="teleport-router-link"
          style="margin-left: 14px;" />
        <div
          id="teleport-nav-step"
          style="flex: 1;" />
        <div
          id="teleport-generate-report"
          style="align-self: center;" />
      </template>
      <template #headerRight>
        <bk-dropdown class="site-top-dropdown-menu">
          <div class="site-help-btn">
            <audit-icon
              style="font-size: 19px;"
              :type="locale === 'zh-CN' ? 'lang-zh' : 'lang-en'" />
          </div>
          <template #content>
            <bk-dropdown-menu>
              <bk-dropdown-item
                class="language-option-item"
                :class="{
                  'active': locale === 'zh-CN'
                }"
                @click="handleSwitchLang('zh-CN')">
                <audit-icon type="lang-zh" />
                <span>简体中文</span>
              </bk-dropdown-item>
              <bk-dropdown-item
                class="language-option-item"
                :class="{
                  'active': locale === 'en-US'
                }"
                @click="handleSwitchLang('en')">
                <audit-icon type="lang-en" />
                <span>English</span>
              </bk-dropdown-item>
            </bk-dropdown-menu>
          </template>
        </bk-dropdown>
        <bk-dropdown class="site-top-dropdown-menu">
          <div class="site-help-btn">
            <audit-icon
              class="version-log-icon"
              type="help-document-fill" />
          </div>
          <template #content>
            <bk-dropdown-menu>
              <bk-dropdown-item @click="handleVersionLog">
                {{ t('版本日志') }}
              </bk-dropdown-item>
            </bk-dropdown-menu>
          </template>
        </bk-dropdown>
        <bk-dropdown class="site-top-dropdown-menu">
          <div class="account-info-btn">
            <audit-user-display
              empty-text=""
              :user-id="userInfo.username" />
            <audit-icon
              class="logout-btn"
              type="angle-fill-down" />
          </div>
          <template #content>
            <bk-dropdown-menu>
              <bk-dropdown-item @click="handleLogout">
                {{ t('退出登录') }}
              </bk-dropdown-item>
            </bk-dropdown-menu>
          </template>
        </bk-dropdown>
      </template>
      <template
        v-if="showNodeSide"
        #nodeSideContent>
        <keep-alive-router-view />
      </template>
      <keep-alive-router-view v-if="!showNodeSide" />
      <version-log v-model:is-show="isShowVersionLog" />
    </layout>
  </bk-config-provider>
</template>
<script setup lang="ts">
  import bkuiLocalEN from 'bkui-vue/dist/locale/en.esm.js';
  import bkuiLocalZHCN from 'bkui-vue/dist/locale/zh-cn.esm.js';
  import Cookie from 'js-cookie';
  import {
    computed,
    ref,
    watch,
  } from 'vue';
  import { useI18n } from 'vue-i18n';
  import {
    useRoute,
  } from 'vue-router';

  import AccountManageService from '@service/account-manage';
  import EntryManageService from '@service/entry-manage';
  import RootManageService from '@service/root-manage';

  import AccountModel from '@model/account/account';
  import ConfigModel from '@model/root/config';

  import useEventBus from '@hooks/use-event-bus';
  import useRequest from '@hooks/use-request';

  import RouterBack from '@components/router-back/index.vue';
  import KeepAliveRouterView from '@components/keep-alive-router-view/index.vue';
  import SceneSystemSelector from '@components/scene-system-selector/index.vue';
  import VersionLog from '@components/version-log/index.vue';

  import { useReadyRoute } from '@utils/assist/ready-route';

  import Layout from './layout.vue';

  interface SceneItem {
    id: string;
    name: string;
    type: 'aggregate' | 'scene' | 'system';
  }

  const { locale, t } = useI18n();
  const route = useRoute();
  const { showNodeSide } = useReadyRoute();
  const isShowVersionLog = ref(false);

  const bkuiLocal = locale.value === 'en-US' ? bkuiLocalEN : bkuiLocalZHCN;
  const steps = ref<Array<{ title: string }>>([]);
  const {
    data: userInfo,
  } = useRequest(AccountManageService.fetchUserInfo, {
    defaultValue: new AccountModel(),
    manual: true,
  });

  // 场景选择器
  const selectedScene = ref<SceneItem | null>();
  const layoutRef = ref();
  const pageTitle = computed(() => route.meta.title || layoutRef.value?.titleRef || '' as string);
  // 报表详情页的描述信息（来自 layoutRef 的 descriptionRef）
  const panelDescription = computed(() => (layoutRef.value as any)?.descriptionRef || '');
  // 没有副说明时后端会给占位符 --。这时标题后的分隔线和占位符都不展示。
  const showPanelDescription = computed(() => {
    const text = String(panelDescription.value ?? '').trim();
    return text !== '' && text !== '--';
  });
  // 聚合模式下当前面板所属场景标签（来自 layoutRef 的 currentPanelScene）
  const panelSceneTag = computed(() => (layoutRef.value as any)?.currentPanelScene || null);
  const titleTip = computed(() => {
    const paramTip = route.params?.routeTitleTp as string | string[] | undefined;
    const queryTip = route.query?.routeTitleTp as string | string[] | undefined;
    const value = Array.isArray(paramTip) ? paramTip[0] : paramTip
      || (Array.isArray(queryTip) ? queryTip[0] : queryTip);
    return value ? String(value) : '';
  });

  const handleVersionLog = () => {
    isShowVersionLog.value = true;
  };

  const {
    data: configData,
  } =  useRequest(RootManageService.config, {
    defaultValue: new ConfigModel(),
    manual: true,
  });

  const {
    run: fetchLogout,
  } = useRequest(EntryManageService.fetchLogout);

  const handleLogout = async () => {
    await fetchLogout();
    const loginUrl = configData.value.login_url;
    const currentUrl = window.location.href;
    const formattedLoginUrl = /^(https?:\/\/|\/\/)/.test(loginUrl) ? loginUrl : `//${loginUrl}`;
    window.location.href = `${formattedLoginUrl}?is_from_logout=1&c_url=${encodeURIComponent(currentUrl)}`;
  };

  const handleSwitchLang = (lang: string) => {
    Cookie.remove(configData.value.language.name, { path: '' });
    Cookie.set(configData.value.language.name, lang, {
      expires: 3600,
      domain: configData.value.language.domain,
    });
    window.location.reload();
  };

  // 事件总线
  const { emit } = useEventBus();

  // 场景切换
  const handleSceneChange = (value: SceneItem | null) => {
    emit('scene-change', value);
  };

  watch(() => route, () => {
    if (route.meta.hasStep) {
      const titles = route.meta.stepTitles as string[];
      steps.value = titles.map(item => ({
        title: t(item),
      }));
    }
  }, {
    immediate: true,
    deep: true,
  });
</script>
<style lang="postcss">
.account-info-btn {
  height: 32px;
  font-size: var(--bk-theme-font-size-base);
  line-height: 32px;
  color: var(--bk-theme-nav-top-text);
  cursor: pointer;

  &:hover {
    color: var(--bk-theme-nav-top-text-active);
  }
}

.logout-btn {margin-left: var(--bk-theme-space-2);
  font-size: 12px;
}

.site-help-btn {
  display: flex;
  width: 32px;
  height: 32px;margin-right: var(--bk-theme-space-16);
  color: var(--bk-theme-nav-top-text);
  align-items: center;
  justify-content: center;

  &:hover {
    color: var(--bk-theme-nav-top-text-active);
    cursor: pointer;
    background: var(--bk-theme-nav-top-hover);
    border-radius: var(--bk-theme-radius-full);
  }
}

.site-top-dropdown-menu {
  .bk-dropdown-menu {margin-top: var(--bk-theme-space-4);
  }
}

.language-option-item {
  &:hover {
    background: var(--bk-theme-fill-selected) !important;
  }

  &.active {
    color: var(--bk-theme-color-brand-2) !important;
    background: var(--bk-theme-fill-selected);
  }

  i {margin-right: var(--bk-theme-space-4);
    font-size: 14px;
  }
}

.title-scene-selector {
  margin-left: var(--bk-theme-space-16);
}

.title-tip {
  display: inline-flex;
  align-items: center;margin-left: var(--bk-theme-space-16);
  font-size: var(--bk-theme-font-size-base);
  font-weight: var(--bk-theme-font-weight-regular);
  color: var(--bk-theme-text-weak);
}

.title-tip-text {
  display: inline-block;
  max-width: 400px;margin-left: var(--bk-theme-space-16);
  overflow: hidden;
  font-size: var(--bk-theme-font-size-base);
  font-weight: var(--bk-theme-font-weight-regular);
  line-height: var(--bk-theme-nav-height);
  color: var(--bk-theme-text-weak);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.bk-tag.title-scene-tag {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  height: 24px;padding: 0 var(--bk-theme-space-12);margin-left: var(--bk-theme-space-8);
  font-size: var(--bk-theme-font-size-base);
  font-weight: var(--bk-theme-font-weight-regular);
  line-height: var(--bk-theme-line-height-base);
  color: var(--bk-theme-text-default);
  background-color: var(--bk-theme-surface-soft);
  border: none;
  border-radius: var(--bk-theme-tag-radius);

  &:hover {
    background-color: var(--bk-theme-surface-soft);
  }
}
</style>
