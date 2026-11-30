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
  <div class="render-info-item">
    <span
      v-bk-tooltips="labelTip"
      class="info-label"
      :class="{ 'is-limit': labelLimit }">
      <span class="info-label-text">{{ label }}</span><span class="info-label-colon">：</span>
    </span>
    <span
      v-bk-tooltips="{
        content,
        disabled: hasToolTips,
        extCls: 'info-label-tooltips',
      }"
      class="info-value"
      @mouseenter="enter">
      <slot />
    </span>
  </div>
</template>
<script setup lang="ts">
  import { computed, ref } from 'vue';

  const props = defineProps({
    label: {
      type: String,
      default: () => '',
    },
    labelLimit: {
      type: Boolean,
      default: false,
    },
  });

  const labelTip = computed(() => ({
    content: props.label,
    disabled: !props.labelLimit || [...props.label].length <= 5,
  }));

  let hasToolTips = false;
  const content = ref('');

  const enter = (e: MouseEvent) => {
    const { target } = e;
    const { offsetWidth, scrollWidth } = target as HTMLElement;
    hasToolTips = offsetWidth >= scrollWidth;
    content.value = (e.target as HTMLElement).innerText;
  };
</script>
<style lang="postcss" scoped>
  .render-info-item {
    display: flex;

    .info-label {
      min-width: 96px;
      color: var(--bk-theme-text-weak);
      text-align: right;
      white-space: nowrap;
      flex: 0 0 auto;
    }

    .info-label.is-limit {
      display: inline-flex;
      align-items: center;
      justify-content: flex-end;
      width: calc(5.5em + 1em);
      min-width: calc(5.5em + 1em);
      white-space: nowrap;
      flex: 0 0 calc(5.5em + 1em);
    }

    .info-label.is-limit .info-label-text {
      min-width: 0;
      max-width: 5.5em;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }

    .info-label-colon {
      flex: none;
    }

    .info-label.is-limit {
      display: inline-flex;
      align-items: center;
      justify-content: flex-end;
      width: calc(5.5em + 1em);
      min-width: calc(5.5em + 1em);
      white-space: nowrap;
      flex: 0 0 calc(5.5em + 1em);
    }

    .info-label.is-limit .info-label-text {
      min-width: 0;
      max-width: 5.5em;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }

    .info-label-colon {
      flex: none;
    }

    .info-value {
      padding-left: var(--bk-theme-space-12);
      overflow: hidden;
      color: var(--bk-theme-text-default);
      text-overflow: ellipsis;
      flex: 1;
    }
  }
</style>
<style>
  .info-label-tooltips {
    max-width: 816px;
    word-break: break-all;
  }
</style>
