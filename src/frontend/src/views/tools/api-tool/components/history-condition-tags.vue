<!--
  TencentBlueKing is pleased to support the open source community by making
  蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
  Copyright (C) 2023 THL A29 Limited,
  a Tencent company. All rights reserved.
  Licensed under the MIT License (the "License");
  you may not use this file except in compliance with the License.
  You may obtain a copy of the License at http://opensource.org/licenses/MIT
  Unless required by applicable law or agreed to in writing,
  software distributed under the License is distributed on an "AS IS" BASIS,
  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
  See the License for the specific language governing permissions and limitations under the License.
-->
<template>
  <span
    ref="hostRef"
    class="history-tags-host">
  <bk-popover
    arrow
    boundary="body"
    :click-content-auto-hide="false"
    disable-outside-click
    :ext-cls="`history-condition-pop ${popUid}`"
    :is-show="popShow && truncated"
    :padding="0"
    placement="bottom"
    theme="light"
    trigger="manual"
    :z-index="100030">
    <span
      ref="rootRef"
      class="history-tags"
      :class="{ 'is-truncated': truncated }"
      @mouseenter="openPop"
      @mouseleave="closePop">
      <bk-tag
        v-for="(item, index) in visibleConditions"
        :key="item.label"
        class="history-condition-tag audit-tag-no-ellipsis"
        :class="{ 'is-clipped': index === clippedIndex }"
        :style="index === clippedIndex ? { maxWidth: `${clippedWidth}px` } : undefined">
        {{ `${item.label} ${item.display}` }}
      </bk-tag>
      <span
        ref="measureRef"
        class="history-tags-measure"
        aria-hidden="true">
        <bk-tag
          v-for="item in displayConditions"
          :key="`measure-${item.label}`"
          class="history-condition-tag audit-tag-no-ellipsis">
          {{ `${item.label} ${item.display}` }}
        </bk-tag>
      </span>
    </span>
    <template #content>
      <div
        class="history-pop"
        @mouseenter="keepPop"
        @mouseleave="closePop">
        <div
          v-for="item in displayConditions"
          :key="item.label"
          class="history-pop-row">
          <div class="history-pop-label">
            <show-tooltips-text
              :data="item.label"
              :max-width="320" />
            <span>：</span>
          </div>
          <show-tooltips-text
            class="history-pop-value"
            :data="item.display"
            :max-width="320" />
        </div>
      </div>
    </template>
  </bk-popover>
  </span>
</template>
<script setup lang="ts">
  import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';

  import ShowTooltipsText from '@components/show-tooltips-text/index.vue';

  import { displayGameBusinessValue, type GameBusinessLabelMap } from '../game-business-label';

  import type { HistoryCondition } from './history-drawer.vue';

  const props = withDefaults(defineProps<{
    conditions: HistoryCondition[];
    businessLabels?: GameBusinessLabelMap;
  }>(), {
    businessLabels: () => ({}),
  });

  const hostRef = ref<HTMLElement>();
  const rootRef = ref<HTMLElement>();
  const measureRef = ref<HTMLElement>();
  const clippedIndex = ref(-1);
  const clippedWidth = ref(0);
  const truncated = ref(false);
  const popShow = ref(false);
  const popUid = `history-condition-pop-${Math.random().toString(36).slice(2, 10)}`;
  const TAG_GAP = 4;
  const MIN_CLIP = 48;
  let popTimer = 0;
  let pointerDown = false;
  let observer: ResizeObserver | null = null;

  const displayConditions = computed(() => props.conditions
    .filter(item => !item.hidden)
    .map(item => ({
      label: item.label,
      display: displayGameBusinessValue(item.rawName, item.value, props.businessLabels || {}) || '--',
    })));

  const visibleConditions = computed(() => (
    clippedIndex.value < 0
      ? displayConditions.value
      : displayConditions.value.slice(0, clippedIndex.value + 1)
  ));

  const measure = () => {
    const root = rootRef.value;
    const measureRoot = measureRef.value;
    if (!root || !measureRoot) return;
    const available = hostRef.value?.clientWidth || root.clientWidth;
    const widths = Array.from(measureRoot.querySelectorAll<HTMLElement>('.bk-tag'))
      .map(el => el.offsetWidth);
    if (!widths.length || available <= 0) {
      clippedIndex.value = -1;
      clippedWidth.value = 0;
      truncated.value = false;
      return;
    }
    let used = 0;
    let full = 0;
    for (let index = 0; index < widths.length; index += 1) {
      const need = (index ? TAG_GAP : 0) + widths[index];
      if (used + need > available) break;
      used += need;
      full += 1;
    }
    if (full >= widths.length) {
      clippedIndex.value = -1;
      clippedWidth.value = 0;
      truncated.value = false;
      return;
    }
    const gapBeforeNext = full ? TAG_GAP : 0;
    const remaining = available - used - gapBeforeNext;
    if (remaining >= MIN_CLIP || full === 0) {
      clippedIndex.value = full;
      clippedWidth.value = full === 0 ? available : remaining;
    } else {
      clippedIndex.value = full - 1;
      const natural = widths[full - 1];
      clippedWidth.value = Math.max(MIN_CLIP, natural - (MIN_CLIP - remaining));
    }
    truncated.value = true;
  };

  const popStillHovered = () => Boolean(
    document.querySelector(`.${popUid}:hover`)
    || (popShow.value && document.querySelector('[data-tippy-root]:hover')),
  );
  const hidePop = () => {
    window.clearTimeout(popTimer);
    popShow.value = false;
    releaseHistoryConditionPop(hidePop);
  };
  const openPop = () => {
    window.clearTimeout(popTimer);
    if (!truncated.value) return;
    claimHistoryConditionPop(hidePop);
    popShow.value = true;
  };
  const closePop = () => {
    window.clearTimeout(popTimer);
    const tryClose = () => {
      if (pointerDown || popStillHovered()) {
        popTimer = window.setTimeout(tryClose, 200);
        return;
      }
      hidePop();
    };
    popTimer = window.setTimeout(tryClose, 200);
  };
  const keepPop = () => {
    window.clearTimeout(popTimer);
  };
  const markPointerDown = () => {
    pointerDown = true;
  };
  const markPointerUp = () => {
    pointerDown = false;
  };

  watch(displayConditions, () => {
    nextTick(measure);
  });

  onMounted(() => {
    window.addEventListener('pointerdown', markPointerDown, true);
    window.addEventListener('pointerup', markPointerUp, true);
    observer = new ResizeObserver(() => measure());
    if (hostRef.value) observer.observe(hostRef.value);
    else if (rootRef.value) observer.observe(rootRef.value);
    nextTick(measure);
  });
  onUnmounted(() => {
    hidePop();
    window.removeEventListener('pointerdown', markPointerDown, true);
    window.removeEventListener('pointerup', markPointerUp, true);
    observer?.disconnect();
  });
</script>
<script lang="ts">
  // script setup 里的变量按实例隔离。提示贴边改位置时会进到另一行，必须用模块级关闭函数收掉上一层。
  let activeHistoryConditionPopCloser: (() => void) | null = null;

  const claimHistoryConditionPop = (closer: () => void) => {
    if (activeHistoryConditionPopCloser && activeHistoryConditionPopCloser !== closer) {
      activeHistoryConditionPopCloser();
    }
    activeHistoryConditionPopCloser = closer;
  };

  const releaseHistoryConditionPop = (closer: () => void) => {
    if (activeHistoryConditionPopCloser === closer) {
      activeHistoryConditionPopCloser = null;
    }
  };
</script>
<style lang="postcss" scoped>
  .history-tags-host {
    display: flex;
    align-items: stretch;
    width: 100%;
    height: 42px;
    min-width: 0;
    margin: -8px 0;
  }

  .history-tags {
    position: relative;
    display: inline-flex;
    flex-wrap: nowrap;
    gap: var(--bk-theme-space-4);
    align-items: center;
    width: max-content;
    max-width: 100%;
    height: 42px;
    min-width: 0;
    overflow: hidden;
  }

  .history-condition-tag {
    flex: 0 0 auto;
    max-width: none;
  }

  .history-condition-tag.is-clipped {
    flex: 0 1 auto;
    min-width: 0;
  }

  .history-condition-tag.is-clipped :deep(.bk-tag-text) {
    display: block;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .history-tags-measure {
    position: absolute;
    top: 0;
    left: 0;
    display: inline-flex;
    gap: var(--bk-theme-space-4);
    visibility: hidden;
    pointer-events: none;
  }

  .history-tags-measure :deep(.history-condition-tag) {
    max-width: none;
  }
</style>
