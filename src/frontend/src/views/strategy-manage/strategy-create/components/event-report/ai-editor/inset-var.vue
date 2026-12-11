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
  <bk-sideslider
    v-model:isShow="isShowRight"
    class="inset-var"
    quick-close
    :title="t('引用变量')"
    transfer
    :width="960">
    <template #default>
      <div class="inset-var-content">
        <bk-tab
          v-model:active="active"
          class="inset-var-tab"
          type="card-grid">
          <bk-tab-panel
            :label="t('风险信息')"
            name="risk">
            <div clss="risk-panel">
              <risk-info
                @insert="handleInsert" />
            </div>
          </bk-tab-panel>
          <bk-tab-panel
            :label="t('事件信息')"
            name="event">
            <event-info
              ref="eventInfoRef"
              :event-data="eventData"
              :table-data="eventInfoData"
              @insert="handleInsert" />
          </bk-tab-panel>
        </bk-tab>
      </div>
    </template>
  </bk-sideslider>
</template>

<script setup lang="tsx">
  import { ref, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import EventInfo from './event-info.vue';
  import RiskInfo from './risk-info.vue';

  interface Props {
    visible: boolean;
    eventInfoData?: any[];
    eventData?: any[];
  }

  interface Emits {
    (e: 'update:visible', value: boolean): void;
    (e: 'confirm', value: string): void;
  }

  interface expose {
  }

  const props = withDefaults(defineProps<Props>(), {
    eventInfoData: () => [],
    eventData: () => [],
  });
  const emits = defineEmits<Emits>();
  const isShowRight = ref(false);
  const eventInfoRef = ref();
  const { t } = useI18n();
  const active = ref('risk');


  const handleInsert = (variableText: string) => {
    emits('confirm', variableText);
  };

  // 同步 visible 和 isShowRight
  watch(() => props.visible, (newVal: boolean) => {
    isShowRight.value = newVal;
  }, { immediate: true });

  watch(() => isShowRight.value, (newVal: boolean) => {
    if (!newVal) {
      emits('update:visible', false);
    }
  });

  defineExpose<expose>({
  });
</script>

<style lang="postcss" scoped>
.inset-var-content {
  min-height: calc(100vh - 64px);
  margin-top: var(--bk-theme-space-12);
  background-color: var(--bk-theme-surface-default);
}

.inset-var {
  :deep(.bk-modal-body) {
    position: relative;
    background-color: var(--bk-theme-surface-page);
    box-shadow: none;
  }

  :deep(.bk-tab-content) {
    padding: 0;
  }
}

.risk-panel {
  margin-left: var(--bk-theme-space-32);
  background-color: var(--bk-theme-surface-subtle);
}

.inset-var-tab {
  :deep(.bk-tab-header) {
    padding-left: var(--bk-theme-space-32);
    background-color: var(--bk-theme-surface-page);
  }

  :deep(.t-table__header--fixed:not(.t-table__header--multiple) > tr > th) {
    background-color: var(--bk-theme-surface-muted);
  }
}

</style>
