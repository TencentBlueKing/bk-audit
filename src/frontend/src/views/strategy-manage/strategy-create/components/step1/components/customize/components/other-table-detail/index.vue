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
  <div class="other-table-detail">
    <bk-button
      class="structure-preview"
      text
      theme="primary"
      @click="dataStructurePreview">
      <audit-icon
        class="structure-preview-icon"
        type="view" />
      {{ t('数据结构预览') }}
    </bk-button>
    <div class="detail-form">
      <div class="detail-row">
        <span
          class="detail-label"
          v-bk-tooltips="labelTip(t('数据名称'))">
          <span class="detail-label-text">{{ t('数据名称') }}</span><span class="detail-label-colon">：</span>
        </span>
        <span class="detail-value">
          <audit-skeleton
            v-if="rtMetaLoading"
            :height="16"
            :width="220" />
          <template v-else>{{ rtMeta.result_table_name || '-' }}</template>
        </span>
      </div>
      <div class="detail-row">
        <span
          class="detail-label"
          v-bk-tooltips="labelTip(t('数据ID'))">
          <span class="detail-label-text">{{ t('数据ID') }}</span><span class="detail-label-colon">：</span>
        </span>
        <span class="detail-value">
          <audit-skeleton
            v-if="rtMetaLoading"
            :height="16"
            :width="260" />
          <template v-else>{{ rtMeta.result_table_id || '-' }}</template>
        </span>
      </div>
      <div class="detail-row">
        <span
          class="detail-label"
          v-bk-tooltips="labelTip(t('中文名称'))">
          <span class="detail-label-text">{{ t('中文名称') }}</span><span class="detail-label-colon">：</span>
        </span>
        <span class="detail-value">
          <audit-skeleton
            v-if="rtMetaLoading"
            :height="16"
            :width="180" />
          <template v-else>{{ rtMeta.result_table_name_alias || '-' }}</template>
        </span>
      </div>
      <div class="detail-row">
        <span
          class="detail-label"
          v-bk-tooltips="labelTip(t('数据管理员'))">
          <span class="detail-label-text">{{ t('数据管理员') }}</span><span class="detail-label-colon">：</span>
        </span>
        <span class="detail-value">
          <audit-skeleton
            v-if="rtMetaLoading"
            :height="16"
            :width="72" />
          <audit-user-names
            v-else
            empty-text="-"
            separator=","
            :users="rtMeta.managers" />
        </span>
      </div>
      <div class="detail-row detail-row-tags">
        <span
          class="detail-label"
          v-bk-tooltips="labelTip(t('业务运维人员'))">
          <span class="detail-label-text">{{ t('业务运维人员') }}</span><span class="detail-label-colon">：</span>
        </span>
        <span class="detail-value">
          <audit-skeleton
            v-if="rtMetaLoading"
            :height="22"
            :width="88" />
          <edit-tag
            v-else-if="bizRoleMembers.length"
            :data="bizRoleMembers"
            is-user
            :show-copy="false" />
          <template v-else>
            -
          </template>
        </span>
      </div>
      <div class="detail-row">
        <span
          class="detail-label"
          v-bk-tooltips="labelTip(t('表类型'))">
          <span class="detail-label-text">{{ t('表类型') }}</span><span class="detail-label-colon">：</span>
        </span>
        <span class="detail-value">
          <audit-skeleton
            v-if="rtMetaLoading"
            :height="16"
            :width="48" />
          <template v-else>{{ rtMeta.processing_type || '-' }}</template>
        </span>
      </div>
    </div>
  </div>
</template>
<script setup lang="ts">
  import { computed, watch } from 'vue';
  import { useI18n } from 'vue-i18n';

  import StrategyManageService from '@service/strategy-manage';

  import RtMetaModel from '@model/strategy/rt-meta';

  import EditTag from '@components/edit-box/tag.vue';

  import useRequest from '@/hooks/use-request';

  interface Props {
    rtId: string | Array<string>;
  }
  interface Emits {
    (e: 'show-structure-preview', rtId: string | Array<string>, currentViewField: string): void;
  }

  const props = defineProps<Props>();
  const emit = defineEmits<Emits>();

  const { t } = useI18n();
  const labelTip = (text: string) => ({
    content: text,
    disabled: [...text].length <= 5,
  });

  // 获取表格信息
  const {
    data: rtMeta,
    loading: rtMetaLoading,
    run: fetchTableRtMeta,
  } = useRequest(StrategyManageService.fetchTableRtMeta, {
    defaultValue: new RtMetaModel(),
  });
  const bizRoleMembers = computed(() => rtMeta.value.sensitivity_info?.biz_role_memebers || []);

  const dataStructurePreview = () => {
    emit('show-structure-preview', props.rtId, '');
  };

  watch(() => props.rtId, () => {
    fetchTableRtMeta({
      table_id: props.rtId,
    });
  }, {
    immediate: true,
  });
</script>
<style scoped lang="postcss">
  .other-table-detail {
    position: relative;
    width: 624px;
    max-width: 100%;
    padding: var(--bk-theme-space-12) var(--bk-theme-space-24);
    margin-top: var(--bk-theme-space-8);
    background-color: var(--bk-theme-surface-page);
    border-radius: var(--bk-theme-control-radius);
    box-sizing: border-box;
  }

  .structure-preview {
    position: absolute;
    top: 12px;
    right: 16px;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
  }

  .structure-preview-icon {
    margin-right: var(--bk-theme-space-4);
    font-size: 16px;
  }

  .detail-form {
    display: grid;
    grid-template-columns: calc(5.5em + 1em) minmax(0, 1fr);
    column-gap: var(--bk-theme-space-8);
    align-items: center;
  }

  .detail-row {
    display: contents;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
  }

  .detail-label {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    width: calc(5.5em + 1em);
    min-width: 0;
    padding: var(--bk-theme-space-4) 0;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
    white-space: nowrap;
  }

  .detail-label-text {
    min-width: 0;
    max-width: 5.5em;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .detail-label-colon {
    flex: none;
  }

  .detail-value {
    min-width: 0;
    padding: 3px 108px 3px 0;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-strong);
    word-break: break-all;
  }

  .detail-row-tags .detail-label,
  .detail-row-tags .detail-value {
    padding-top: var(--bk-theme-space-2);
    padding-bottom: var(--bk-theme-space-2);
  }

  .other-table-detail :deep(.audit-edit-tag__label.bk-tag) {
    height: 22px;
    padding: 0 var(--bk-theme-space-8);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
    background: var(--bk-theme-border-weak);
    border-color: transparent;
    border-radius: var(--bk-theme-control-radius);
  }

  .other-table-detail :deep(.bk-tag ~ .bk-tag) {
    margin-left: var(--bk-theme-space-8);
  }
</style>
