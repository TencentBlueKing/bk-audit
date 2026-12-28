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
  <bk-user-display-name
    v-if="displayNameReady && isDisplayableUserId(normalizedUserId)"
    :key="normalizedUserId"
    :user-id="normalizedUserId" />
  <span v-else>{{ normalizedUserId || emptyText }}</span>
</template>
<script setup lang="ts">
  import {
    computed,
    onBeforeUnmount,
    ref,
  } from 'vue';

  import {
    isDisplayableUserId,
    isTenantDisplayNameReady,
    subscribeTenantDisplayNameReady,
  } from '@utils/assist/tenant-display-name';

  interface Props {
    userId?: string | number | null;
    emptyText?: string;
  }

  const props = withDefaults(defineProps<Props>(), {
    userId: '',
    emptyText: '--',
  });

  const displayNameReady = ref(isTenantDisplayNameReady());
  const unsubscribe = subscribeTenantDisplayNameReady((ready) => {
    displayNameReady.value = ready;
  });

  const normalizedUserId = computed(() => {
    if (props.userId === null || props.userId === undefined) {
      return '';
    }
    return String(props.userId).trim();
  });

  onBeforeUnmount(() => {
    unsubscribe();
  });
</script>
