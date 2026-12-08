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
    class="step3"
    :class="{ 'with-sidebar': route.params?.isShowSideBar === 'true' }">
    <div :class="route.params?.isShowSideBar === 'true' ? 'step3-box-with-sidebar' :'step3-box'">
      <div class="step3-icon-card bk-theme-card bk-theme-card--flush">
        <system-info :data="systemDetail" />
      </div>
      <div class="step3-report-card bk-theme-card bk-theme-card--flush">
        <data-report
          ref="dataReportRef"
          @data-enabled="handleGetDataEnabled" />
      </div>
    </div>
  </div>
</template>
<script setup lang="ts">
  import { useRoute } from 'vue-router';

  import SystemModel from '@model/meta/system';

  import DataReport from '@views/system-manage/detail/components/data-report/index.vue';
  import SystemInfo from '@views/system-manage/detail/components/system-info/index.vue';

  interface Props {
    systemDetail: SystemModel;
  }
  interface Emits {
    (e: 'isDataEnabled', value: boolean): void
  }
  defineProps<Props>();
  const emit = defineEmits<Emits>();
  const route = useRoute();

  const handleGetDataEnabled  = (val: boolean) => {
    emit('isDataEnabled', val);
  };

</script>
<style scoped lang="postcss">
  .step3 {
    position: relative;
    width: 100%;
    height: calc(100vh - 120px);
    overflow: auto;

    &.with-sidebar {
      height: auto;
      overflow: visible;
    }

    .step3-box,
    .step3-box-with-sidebar {
      display: flex;
      flex-direction: column;
      gap: var(--bk-theme-page-gap);
    }

    /* 和第二步列表同一套外边距：整宽，左右 24，底栏不跟这张卡片的宽度走 */
    .step3-box {
      position: relative;
      padding: var(--bk-theme-space-16) var(--bk-theme-space-24);
      margin-top: var(--bk-theme-space-32);
    }

    .step3-box-with-sidebar {
      margin-top: var(--bk-theme-space-32);
      padding-bottom: var(--bk-theme-space-24);
    }

    /* 与系统详情预览的头像卡片同一套内边距，侧栏模式原来把这块内边距清成 0 */
    .step3-icon-card :deep(.system-detail-box),
    .step3-icon-card :deep(.system-detail-box.is-with-sidebar) {
      padding: var(--bk-theme-space-24);
    }

    .step3-report-card {
      overflow: hidden;
    }

    /* 和第二步操作卡片同一套内边距 */
    .step3-report-card :deep(.log-report-list) {
      padding: var(--bk-theme-space-16) var(--bk-theme-space-24);
    }
  }
</style>
