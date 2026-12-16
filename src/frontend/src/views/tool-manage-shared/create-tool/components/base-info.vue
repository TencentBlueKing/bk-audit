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
  <card-part-vue
    ref="cardRef"
    :title="t('基础信息')">
    <template #content>
      <div class="flex-center">
        <bk-form-item
          class="is-required"
          :label="t('工具名称')"
          label-width="160"
          property="name"
          required
          style="flex: 1; margin-right: var(--bk-theme-space-16)">
          <audit-skeleton
            v-if="detailLoading"
            custom-class="tool-field-skeleton"
            height="32"
            width="100%" />
          <bk-input
            v-else
            v-model="formData.name"
            :maxlength="32"
            :placeholder="namePlaceholder"
            show-word-limit
            style="width: 100%;"
            @blur="trimName" />
        </bk-form-item>
        <bk-form-item
          :label="t('工具标签')"
          label-width="160"
          property="tags"
          style="flex: 1;">
          <audit-skeleton
            v-if="detailLoading || tagLoading"
            custom-class="tool-field-skeleton"
            height="32"
            width="100%" />
          <bk-select
            v-else
            v-model="formData.tags"
            allow-create
            class="bk-select"
            filterable
            :input-search="false"
            multiple
            multiple-mode="tag"
            :placeholder="t('请选择')"
            :search-placeholder="t('请输入关键字')">
            <bk-option
              v-for="(item, index) in allTagData"
              :key="index"
              :label="item.tag_name"
              :value="item.tag_id" />
          </bk-select>
        </bk-form-item>
      </div>
      <div class="base-info-row">
        <bk-form-item
          class="mr16"
          :class="{ 'is-required': isApi }"
          label-width="160"
          property="usage_scene"
          :required="isApi"
          style="flex: 1;">
          <template #label>
            <span
              v-bk-tooltips="{ content: usageSceneLabelTip }"
              class="underline-dashed">
              {{ t('工具使用场景') }}
            </span>
          </template>
          <audit-skeleton
            v-if="detailLoading"
            custom-class="tool-field-skeleton"
            height="32"
            width="100%" />
          <div
            v-else
            ref="usageSceneRef"
            v-bk-tooltips="{
              content: apiSceneTip,
              disabled: isApi,
            }"
            class="usage-scene"
            :class="{ 'is-disabled': !isApi }">
            <bk-radio-group
              v-model="formData.usage_scene"
              :disabled="!isApi"
              type="card">
              <bk-radio-button label="data_query">
                {{ t('数据查询') }}
              </bk-radio-button>
              <bk-radio-button label="data_analysis">
                {{ t('数据分析') }}
              </bk-radio-button>
            </bk-radio-group>
            <span
              v-if="isApi && usageSceneHint"
              class="usage-scene-hint">
              <audit-icon
                class="usage-scene-hint-icon"
                type="tishi" />
              {{ usageSceneHint }}
            </span>
          </div>
        </bk-form-item>
        <bk-form-item
          class="square-display-item"
          style="flex: 1;">
          <template #label>
            <span
              v-bk-tooltips="{ content: squareDisplayTip }"
              class="underline-dashed">
              {{ t(isApi ? '在工具广场展示' : '是否展示') }}
            </span>
          </template>
          <audit-skeleton
            v-if="detailLoading"
            custom-class="tool-field-skeleton"
            height="32"
            width="44" />
          <bk-switcher
            v-else
            v-model="showInSquare"
            theme="primary" />
        </bk-form-item>
      </div>
      <div class="base-info-row">
        <bk-form-item
          class="mr16"
          :label="t('工具说明')"
          label-width="160"
          property="description"
          required
          style="flex: 1;">
          <audit-skeleton
            v-if="detailLoading"
            custom-class="tool-field-skeleton"
            height="76"
            width="100%" />
          <bk-input
            v-else
            v-model.trim="formData.description"
            :maxlength="formData.tool_type === 'api' ? 100 : 2000"
            :placeholder="formData.tool_type === 'api' ? t('请输入') : t('请输入说明')"
            :resize="false"
            show-word-limit
            style="width: 100%;"
            type="textarea" />
        </bk-form-item>
        <div style="flex: 1;" />
      </div>
    </template>
  </card-part-vue>
</template>

<script setup lang="ts">
  import { computed, nextTick, ref } from 'vue';
  import { useI18n } from 'vue-i18n';

  import { usageHint } from '@views/tools/api-tool/ui-extension';

  import type { FormData } from '../types';

  import CardPartVue from './card-part.vue';

  defineProps<{
    tagLoading: boolean;
    detailLoading?: boolean;
    allTagData: Array<{
      tag_id: string;
      tag_name: string;
    }>;
  }>();

  const formData = defineModel<FormData>('formData', { required: true });
  const cardRef = ref<{ expand: () => void }>();
  const usageSceneRef = ref<HTMLElement>();
  const trimName = () => {
    const next = (formData.value.name || '').trim();
    if (formData.value.name !== next) formData.value.name = next;
  };

  const focusUsageScene = () => {
    cardRef.value?.expand();
    nextTick(() => {
      usageSceneRef.value?.scrollIntoView({ block: 'center' });
      usageSceneRef.value?.querySelector('input')?.focus();
    });
  };

  defineExpose({ focusUsageScene });

  const { t } = useI18n();
  const namePlaceholder = t('请输入，32字符内');
  const squareDisplayTip = t('仅控制工具是否在工具广场展示。关闭后，审计策略中配置的下钻仍可正常使用。');
  const usageSceneLabelTip = t('按工具的主要操作选择文案，预览会显示使用页的标题和主按钮');
  const apiSceneTip = t('api场景可使用');
  const isApi = computed(() => formData.value.tool_type === 'api');
  const usageSceneHint = computed(() => usageHint(formData.value.usage_scene || ''));
  const showInSquare = computed({
    get: () => formData.value.status !== 'unpublished',
    set: (value: boolean) => {
      formData.value.status = value ? 'published' : 'unpublished';
    },
  });
</script>

<style lang="postcss" scoped>
  .flex-center {
    display: flex;
    align-items: center;
  }

  .base-info-row {
    display: flex;
    align-items: flex-start;
  }

  .usage-scene {
    display: flex;
    flex-wrap: nowrap;
    gap: var(--bk-theme-space-8);
    align-items: center;
    min-height: 32px;
  }

  .usage-scene :deep(.bk-radio-group) {
    flex: none;
    width: auto;
  }

  .usage-scene-hint {
    display: inline-flex;
    flex: none;
    gap: var(--bk-theme-space-8);
    align-items: center;
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-text-default);
    white-space: nowrap;
  }

  .usage-scene-hint-icon {
    flex: none;
    font-size: 16px;
    line-height: 16px;
    color: var(--bk-theme-text-default);
  }

  .square-display-item {
    flex: 1;
  }

  .square-display-item :deep(.bk-form-content) {
    display: flex;
    align-items: center;
    height: var(--bk-theme-space-32);
  }

  .usage-scene.is-disabled {
    width: fit-content;
    cursor: not-allowed;
  }

  .usage-scene.is-disabled :deep(.bk-radio-group) {
    pointer-events: none;
  }

  .underline-dashed {
    text-decoration: underline;
    text-decoration-style: dashed;
    text-decoration-color: var(--bk-theme-border-strong);
    text-underline-offset: 4px;
  }

  :deep(.tool-field-skeleton) {
    border-radius: var(--bk-theme-control-radius);
  }
</style>
