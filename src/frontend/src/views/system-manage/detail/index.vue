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
  <skeleton-loading
    fullscreen
    :loading="loading"
    :name="skeletonLoadingName">
    <div class="system-manage-detail-header">
      <system-info :data="data" />
    </div>
    <bk-tab
      v-model:active="contentType"
      class="system-manage-detail-tab"
      type="card-grid"
      @change="handleChange">
      <bk-tab-panel
        v-for="item in panels"
        :key="item.name"
        :label="item.label"
        :name="item.name">
        <template #label>
          <div class="customize-label">
            <span
              v-if="(item.name === 'accessModel' && !data.model_count) ||
                (item.name === 'dataReport' && !data.collector_count)">
              <audit-icon
                v-bk-tooltips="{
                  content: item.name === 'accessModel' ? t('未完成权限模型配置，请尽快配置') : t('未完成日志数据上报，请尽快配置，避免影响后续策略使用'),
                }"
                style="font-size: 16px; color: #f59500;"
                type="alert" />
            </span>
            <div class="label-name">
              <div style="display: flex; align-items: center;">
                <h3>
                  {{ item.label }}
                </h3>
                <span
                  v-if="item.name !== 'basicInfo' && item.name !== 'systemDiagnosis'"
                  v-bk-tooltips="{
                    content: item.name === 'accessModel'
                      ? t('资源与操作数据', {
                        resource_count: data.resource_type_count,
                        action_count: data.action_count,
                      })
                      : t('日志采集配置', {count: data.collector_count}),
                  }"
                  class="count">
                  {{ item.name === 'accessModel' ? data.model_count : data.collector_count }}
                </span>
              </div>
              <span class="label-describe">{{ item.describe }}</span>
            </div>
          </div>
        </template>
      </bk-tab-panel>
    </bk-tab>
    <!-- 已访问 tab 保活，避免切换时卸载取消请求再重复发起 -->
    <div class="system-manage-detail-tab-content">
      <template
        v-for="item in panels"
        :key="item.name">
        <component
          :is="contentComponentMap[item.name as keyof typeof contentComponentMap]"
          v-if="visitedTabs.has(item.name)"
          v-show="contentType === item.name"
          :can-edit-system="canEditSystem"
          :data="data"
          :show-create-form="item.name === 'dataReport' ? true : undefined"
          @update-system-detail="handleUpdateSystemDetail" />
      </template>
    </div>
  </skeleton-loading>
</template>
<script setup lang="ts">
  import {
    computed,
    defineAsyncComponent,
    nextTick,
    onMounted,
    ref,
    watch,
  } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRoute, useRouter } from 'vue-router';

  import MetaManageService from '@service/meta-manage';

  import SystemModel from '@model/meta/system';

  import useEventBus from '@hooks/use-event-bus';
  import useRouterBack from '@hooks/use-router-back';
  import useUrlSearch from '@hooks/use-url-search';

  import AccessModel from './components/access-model/index.vue';
  import BasicInfo from './components/basic-info/index.vue';
  import DataReport from './components/data-report/index.vue';
  import SystemInfo from './components/system-info/index.vue';

  import useRequest from '@/hooks/use-request';

  const { t } = useI18n();
  const router = useRouter();
  const route = useRoute();
  const { emit } = useEventBus();

  const contentComponentMap = {
    basicInfo: BasicInfo,
    accessModel: AccessModel,
    dataReport: DataReport,
    systemDiagnosis: defineAsyncComponent(() => import('./components/system-diagnosis/index.vue')),
  };
  const panels = [
    {
      name: 'basicInfo',
      label: t('系统信息'),
      describe: t('产品创建审计中心的系统信息'),
    },
    {
      name: 'accessModel',
      label: t('权限模型'),
      describe: t('产品或研发注册资源与操作'),
    },
    {
      name: 'dataReport',
      label: t('日志上报'),
      describe: t('研发通过SDK上报日志数据'),
    },
    {
      name: 'systemDiagnosis',
      label: t('系统诊断'),
      describe: t('诊断系统接入状态与数据质量'),
    },
  ].filter(panel => panel.name !== 'systemDiagnosis' || !route.meta.hideSystemDiagnosis);

  const contentType = ref<keyof typeof contentComponentMap>('basicInfo');

  const { getSearchParams } = useUrlSearch();
  const searchParams = getSearchParams();
  if (searchParams.contentType
    && panels.some(panel => panel.name === searchParams.contentType)) {
    contentType.value = searchParams.contentType as keyof typeof contentComponentMap;
  }

  const visitedTabs = ref(new Set<string>([contentType.value]));

  const skeletonLoadingName = computed(() => (contentType.value === 'accessModel'
    ? 'systemDetailList'
    : 'systemDetail'));

  const canEditSystem = computed(() => data.value.source_type !== 'iam_v3' && data.value.source_type !== 'iam_v4');

  const markVisited = (value: string) => {
    if (visitedTabs.value.has(value)) {
      return;
    }
    visitedTabs.value = new Set([...visitedTabs.value, value]);
  };

  const handleChange = (value: 'basicInfo' | 'accessModel' | 'dataReport' | 'systemDiagnosis') => {
    markVisited(value);
    // 仅更新 URL，不派发 popstate，避免干扰路由/组件生命周期
    const curSearchParams = new URLSearchParams(window.location.search);
    curSearchParams.set('contentType', value);
    window.history.replaceState({}, '', `?${curSearchParams.toString()}`);
  };

  watch(contentType, (value) => {
    markVisited(value);
  });

  const {
    data,
    loading,
    run: fetchSystemDetail,
  } = useRequest(MetaManageService.fetchSystemDetail, {
    defaultParams: {
      id: route.params.id,
    },
    defaultValue: new SystemModel(),
    onSuccess: (result) => {
      emit('get-system-info', result);
    },
  });

  const handleUpdateSystemDetail = () => {
    fetchSystemDetail({
      id: route.params.id,
    });
  };
  onMounted(() => {
    nextTick(() => {
      if (route.params.id !== '') {
        fetchSystemDetail({
          id: route.params.id,
        });
      }
    });
  });
  useRouterBack(() => {
    router.push({
      name: 'systemList',
    });
  });
</script>
<style lang="postcss">
  .system-manage-detail-header {
    background: var(--bk-theme-surface-default);
    border-radius: var(--bk-theme-card-radius);
    box-shadow: var(--bk-theme-card-shadow);
  }

  .system-manage-detail-tab {
    margin-top: var(--bk-theme-space-16);

    .bk-tab-header-item {
      padding: var(--bk-theme-space-8) var(--bk-theme-space-12);
      height: 54px;

      .customize-label {
        display: flex;
        line-height: 22px;

        .label-name {
          margin-left: var(--bk-theme-space-4);

          .count {
            width: 23px;
            height: 16px;
            margin-left: var(--bk-theme-space-4);
            line-height: 16px;
            text-align: center;
            background: var(--bk-theme-surface-muted);
            border-radius: var(--bk-theme-message-radius);
          }

          h3 {
            font-size: var(--bk-theme-font-size-base);
          }

          .label-describe {
            font-size: 12px;
            line-height: 16px;
            color: var(--bk-theme-border-strong);
          }
        }
      }
    }

    /* 内容区移到 tab 外部保活，隐藏面板默认空白区域 */
    .bk-tab-content {
      display: none;
    }
  }

  .system-manage-detail-tab-content {
    border-radius: 0 var(--bk-theme-card-radius) var(--bk-theme-card-radius) var(--bk-theme-card-radius);
    background: var(--bk-theme-surface-default);
    box-shadow: var(--bk-theme-card-shadow);
  }
</style>
