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
    v-if="isShow"
    class="header-tips">
    <audit-icon
      class="menu-item-icon"
      type="remind-fill" />
    <span class="tips-text">
      {{ t('当前系统未完成配置') }}：1.<span :class="isPending ? 'tips-link' : ''">
        {{ t('注册系统信息') }}</span>
      -> 2.<span
        :class="isPermissionModel ? 'tips-link' : ''"
        @click="handleRouterChange(isPermissionModel, 'permission_model')">{{ t('注册权限模型') }}
      </span>-> 3.<span
        :class="isCollector ? 'tips-link' : ''"
        @click="handleRouterChange(isCollector, 'collector')">{{ t('上报日志数据') }}</span>
    </span>
  </div>
</template>

<script setup lang="ts">
  import { onMounted, onUnmounted, ref } from 'vue';
  import { useI18n } from 'vue-i18n';
  import {
    useRoute,
    useRouter,
  } from 'vue-router';

  import SystemModel from '@model/meta/system';

  import useEventBus from '@hooks/use-event-bus';

  const { t } = useI18n();
  const router = useRouter();
  const route = useRoute();
  const { on, off } = useEventBus();
  const isPending = ref(false);
  const isPermissionModel = ref(false);
  const isCollector = ref(false);
  const isShow = ref(false);
  const systemInfo = ref();

  const handleRouterChange = (isTo: boolean, step: string) => {
    if (isTo) {
      router.push({
        name: 'systemAccessSteps',
        query: {
          step: (() => {
            if (step === 'collector') {
              return 3;
            }
            if (systemInfo.value.collector_count === 0 && systemInfo.value.resource_type_count === 0) {
              return 1.5;
            }
            return 2;
          })(),
          showModelType: 'false',
          isNewSystem: 'false',
          stepStage: step,
          type: systemInfo.value.permission_type,
        },
        params: {
          id: route.params.id,
          isShowSideBar: 'true',
        },
      });
    }
  };
  // 监听事件
  onMounted(() => {
    on('get-system-info', (data: unknown) => {
      if (data && typeof data === 'object' && 'system_stage' in data) {
        const systemData = data as SystemModel;
        systemInfo.value = systemData;
        isShow.value = (systemData.system_stage !== 'completed');
        isPending.value = (systemData.system_stage === 'pending');
        // 权限模型可跳过：进入日志上报阶段后仍保留补配入口
        isPermissionModel.value = (systemData.system_stage === 'permission_model' || systemData.system_stage === 'collector');
        isCollector.value = (systemData.system_stage === 'collector' || systemData.system_stage === 'permission_model');
      }
    });
  });

  // 组件卸载时移除监听
  onUnmounted(() => {
    off('get-system-info');
  });
</script>

<style scoped lang="postcss">
.header-tips {
  width: 100%;
  height: 32px;
  font-size: 12px;
  line-height: 32px;
  letter-spacing: 0;
  color: var(--bk-theme-text-default);background: var(--bk-theme-status-warn-bg);border: 1px solid var(--bk-theme-status-warn-bg);

  .menu-item-icon {
    margin-right: var(--bk-theme-space-4);
    margin-left: var(--bk-theme-space-12);color: var(--bk-theme-color-warn-2);
  }

  .tips-text {
    .tips-link {color: var(--bk-theme-color-brand-3);
      cursor: pointer;
    }
  }

}
</style>
