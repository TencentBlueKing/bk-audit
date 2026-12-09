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
    class="system-detail-box"
    :class="{ 'is-with-sidebar': route.params?.isShowSideBar === 'true' }">
    <img
      class="app-logo"
      :src="displayLogo"
      @error="handleLogoError">
    <div class="system-base-box">
      <div class="system-name">
        {{ data.name }}
        <bk-tag :theme="systemStatusTheme(data.system_status)">
          {{ t(systemStatusText(data.system_status) || '') }}
        </bk-tag>
      </div>
      <div>
        <a
          v-if="data.system_url"
          class="system-site"
          :href="data.system_url"
          target="_blank">
          {{ data.system_url }}
        </a>
        <span v-else>--</span>
      </div>
    </div>
  </div>
</template>
<script setup lang="ts">
  import { computed, ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute } from 'vue-router';

  import MetaManageService from '@service/meta-manage';

  import SystemModel from '@model/meta/system';

  import systemIconUrl from '@images/system.svg';

  import useRequest from '@hooks/use-request';

  interface Props {
    data: SystemModel;
  }

  const props = defineProps<Props>();

  const themeMap: Record<string, 'info' | 'warning' | 'success' | 'danger' | undefined> = {
    normal: 'success',
    incomplete: 'warning',
    abnormal: 'danger',
  };

  const { t } = useI18n();
  const route = useRoute();

  // 复用父组件下发的系统详情，避免重复请求
  const data = computed(() => props.data || new SystemModel());
  const logoFailed = ref(false);
  const displayLogo = computed(() => (
    logoFailed.value || !data.value.logo_url ? systemIconUrl : data.value.logo_url
  ));
  const handleLogoError = () => {
    if (logoFailed.value) {
      return;
    }
    logoFailed.value = true;
  };
  watch(() => data.value.logo_url, () => {
    logoFailed.value = false;
  });

  const {
    data: GlobalChoices,
  } = useRequest(MetaManageService.fetchGlobalChoices, {
    defaultValue: {},
    manual: true,
  });

  const systemStatusTheme = (val: string) => themeMap[val];

  const systemStatusText = (val: string) => {
    if (!GlobalChoices.value?.meta_system_status) return val;
    const statusItem = GlobalChoices.value.meta_system_status.find(item => item.id === val);
    return statusItem?.name || val;
  };
</script>
<style lang="postcss">
  .system-detail-box {
    position: relative;
    display: flex;
    padding: var(--bk-theme-space-24);
    overflow: hidden;
    align-items: flex-start;

    &.is-with-sidebar {
      padding: 0;
    }

    .app-logo {
      flex: 0;
      width: 48px;
      height: 48px;
      margin-right: var(--bk-theme-space-12);
    }

    .system-base-box {
      .system-name {
        display: flex;
        align-items: center;
        gap: var(--bk-theme-space-8);
        font-size: 20px;
        font-weight: bold;
        line-height: 26px;
        color: var(--bk-theme-text-strong);
        word-break: keep-all;
      }

      .system-site {
        display: block;
        max-width: 350px;
        overflow: hidden;
        line-height: 26px;
        text-overflow: ellipsis;
        word-break: keep-all;
        white-space: nowrap;
      }
    }

    .system-delete {
      position: absolute;
      top: 24px;
      right: 24px;color: var(--bk-theme-text-disabled);
      cursor: pointer;

      .bk-button-primary {
        background-color: red;
        border-color: red;
      }
    }
  }
</style>
