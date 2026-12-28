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
    class="strategy-create-card-part bk-theme-card bk-theme-card--flush"
    :class="{ 'is-collapsed': isCollapse }">
    <div
      class="card-part-title"
      @click="handleChangeCollapse">
      <slot name="title">
        <span class="card-part-title-default">
          <audit-icon
            v-if="showIcon"
            class="card-part-collapse-icon"
            :class="{ 'is-collapsed': isCollapse }"
            type="angle-line-down" />
          <span class="card-part-title-text">
            {{ title }}
            <span class="card-part-title-description">
              {{ titleDescription }}
            </span>
          </span>
        </span>
      </slot>
    </div>

    <div
      v-show="showContent && !isCollapse"
      class="card-part-content">
      <slot name="content" />
    </div>
  </div>
</template>

<script setup lang='ts'>
  import {
    ref,
  } from 'vue';

  interface Props{
    title?: string,
    showContent?:boolean,
    showIcon?:boolean,
    titleDescription?:string,
    isOpen?:boolean,
  }
  const props = withDefaults(defineProps<Props>(), {
    showContent: true,
    showIcon: true,
    title: '',
    titleDescription: '',
    isOpen: true,
  });

  const isCollapse = ref(false);

  const expand = () => {
    isCollapse.value = false;
  };

  defineExpose({ expand });

  const handleChangeCollapse = () => {
    if (props.isOpen) {
      isCollapse.value = !isCollapse.value;
    }
  };
</script>

<style scoped lang="postcss">
.strategy-create-card-part {
  padding-bottom: var(--bk-theme-space-24);

  &.is-collapsed {
    padding-bottom: 0;
  }

  /* width: 82%; */
  margin-bottom: var(--bk-theme-space-16);

  >.card-part-title {
    display: flex;
    height: 53px;
    padding: 0 var(--bk-theme-space-16);

    /* font-family: PingFangSC-SNaNpxibold; */
    font-size: 14px;
    font-weight: 600;
    color: var(--bk-theme-text-strong);
    cursor: pointer;
    align-items: center;
    justify-content: space-between;

    .card-part-title-default {
      display: flex;
      align-items: center;
    }

    .card-part-collapse-icon {
      display: inline-block;
      margin-right: var(--bk-theme-space-8);
      font-size: 14px;
      color: var(--bk-theme-text-default);
      transition: transform .2s ease;

      &.is-collapsed {
        transform: rotate(-90deg);
      }
    }

    .card-part-title-text {
      display: inline-flex;
      align-items: center;
    }

    .card-part-title-description {
      margin-left: var(--bk-theme-space-8);
      font-size: 12px;
      font-weight: 400;
      line-height: 20px;
      letter-spacing: 0;
      color: var(--bk-theme-text-weak);
    }
  }

  >.card-part-content {
    padding: var(--bk-theme-space-8) var(--bk-theme-space-16) 0;
    overflow: hidden;

    :deep(> .bk-form-item:last-child),
    :deep(> :last-child > .bk-form-item:last-child) {
      margin-bottom: 0;
    }
  }
}
</style>
