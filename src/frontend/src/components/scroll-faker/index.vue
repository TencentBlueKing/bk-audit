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
    ref="scrollBox"
    class="scroll-faker"
    :class="{
      [`theme-${theme}`]: theme,
    }"
    :style="boxState.styles"
    @mouseenter="handleCalcScroller">
    <div
      ref="scrollContent"
      class="scroll-faker-content"
      @mouseenter="handleContentMouseenter"
      @mouseleave="handleContentMouseleave"
      @scroll="handleContentScroll">
      <slot />
    </div>
    <div
      v-if="boxState.isRenderVerticalScroll"
      ref="verticalScroll"
      class="scrollbar-vertical"
      @mouseenter="handleVerticalMouseenter"
      @mouseleave="handleVerticalMouseleave"
      @scroll="handleVerticalScroll">
      <div
        class="scrollbar-inner"
        :style="{ height: `${boxState.contentScrollHeight}px` }">
          &nbsp;
      </div>
    </div>
    <div
      v-if="boxState.isRenderHorizontalScrollbar"
      ref="horizontalScrollbar"
      class="scrollbar-horizontal"
      @mouseenter="handleHorizontalMouseenter"
      @mouseleave="handleHorizontalMouseleave"
      @scroll="handleHorizontalScroll">
      <div
        class="scrollbar-inner"
        :style="{ width: `${boxState.contentScrollWidth}px` }">
        &nbsp;
      </div>
    </div>
  </div>
</template>
<script lang="ts">
  import _ from 'lodash';
  import {
    nextTick,
    onBeforeUnmount,
    onMounted,
    ref,
  } from 'vue';

  import useBoxState from './hooks/use-box-state';
  import useContent from './hooks/use-content';
  import useHorizotal from './hooks/use-horizotal';
  import useVertical from './hooks/use-vertical';

  export interface IContext {
    $refs: {
      scrollBox: any,
      scrollContent: any
    }
  }
</script>
<script setup lang="ts">
  defineProps({
    theme: {
      type: String,
      default: '',
    },
  });

  const emit = defineEmits(['scroll', 'reach-bottom']);

  const scrollBox = ref();
  const scrollContent = ref();
  const verticalScroll = ref();
  const horizontalScrollbar = ref();

  const {
    state: boxState,
    initState,
  } = useBoxState();

  const {
    isContentScroll,
    mouseenter: handleContentMouseenter,
    mouseleave: handleContentMouseleave,
  } = useContent();

  const {
    isVerticalScroll,
    mouseenter: handleVerticalMouseenter,
    mouseleave: handleVerticalMouseleave,
  } = useVertical();

  const {
    mouseenter: handleHorizontalMouseenter,
    mouseleave: handleHorizontalMouseleave,
  } = useHorizotal();

  // 内容高度变化后校正 scrollTop，避免自定义滑块滞后（空表搜索后常见）
  const clampContentScroll = () => {
    const el = scrollContent.value as HTMLElement | undefined;
    if (!el) return;
    const maxScrollTop = Math.max(0, el.scrollHeight - el.clientHeight);
    if (el.scrollTop > maxScrollTop) {
      el.scrollTop = maxScrollTop;
    }
    if (verticalScroll.value) {
      const maxBar = Math.max(0, verticalScroll.value.scrollHeight - verticalScroll.value.clientHeight);
      if (verticalScroll.value.scrollTop > maxBar) {
        verticalScroll.value.scrollTop = maxBar;
      } else {
        verticalScroll.value.scrollTop = el.scrollTop;
      }
    }
  };

  const refreshScroller = async () => {
    initState();
    // 等假滑块 inner 高度落到 DOM 后再 clamp，否则会用旧 scrollHeight 算导致不同步
    await nextTick();
    clampContentScroll();
  };

  // mouseenter 可节流；尺寸变化需立刻重算，否则空表塌陷后假滑块会滞后一拍
  const handleCalcScroller = _.throttle(() => {
    void refreshScroller();
  }, 100);
  let resizeRafId = 0;
  const handleContentResize = () => {
    if (resizeRafId) {
      cancelAnimationFrame(resizeRafId);
    }
    resizeRafId = requestAnimationFrame(() => {
      resizeRafId = 0;
      void refreshScroller();
    });
  };
  // 内容区滚动
  const handleContentScroll = _.throttle((event) => {
    const {
      scrollTop,
      scrollLeft,
      scrollHeight,
      clientHeight,
    } = event.target;
    if (isContentScroll.value && verticalScroll.value) {
      verticalScroll.value.scrollTo(0, scrollTop);
    }
    if (isContentScroll.value && horizontalScrollbar.value) {
      horizontalScrollbar.value.scrollLeft = scrollLeft;
    }
    // 触底判断
    const isBottom = scrollHeight - scrollTop <= clientHeight + 5; // 5px容差
    if (isBottom) {
      emit('reach-bottom'); // 触发自定义事件
    }
    emit('scroll', event);
  }, 30);
  // 垂直滚动条滚动
  const handleVerticalScroll = _.throttle((event) => {
    if (isVerticalScroll.value) {
      scrollContent.value.scrollTop = event.target.scrollTop;
    }
  }, 30);
  // 水平滚动条滚动
  const handleHorizontalScroll = _.throttle((event) => {
    if (horizontalScrollbar.value) {
      scrollContent.value.scrollLeft = event.target.scrollLeft;
    }
  }, 30);

  let contentResizeObserver: ResizeObserver | undefined;
  let contentMutationObserver: MutationObserver | undefined;
  let lastContentScrollHeight = 0;
  let lastContentScrollWidth = 0;

  // 容器常是 height:100%，内部变矮不会触发 ResizeObserver，需靠 scrollHeight 变化补检
  const syncIfContentMetricsChanged = () => {
    const el = scrollContent.value as HTMLElement | undefined;
    if (!el) return;
    if (
      el.scrollHeight === lastContentScrollHeight
      && el.scrollWidth === lastContentScrollWidth
    ) {
      return;
    }
    lastContentScrollHeight = el.scrollHeight;
    lastContentScrollWidth = el.scrollWidth;
    handleContentResize();
  };

  onMounted(() => {
    handleCalcScroller();
    if (scrollContent.value) {
      lastContentScrollHeight = scrollContent.value.scrollHeight;
      lastContentScrollWidth = scrollContent.value.scrollWidth;
      // 容器尺寸变化
      if (typeof ResizeObserver !== 'undefined') {
        contentResizeObserver = new ResizeObserver(() => {
          syncIfContentMetricsChanged();
        });
        contentResizeObserver.observe(scrollContent.value);
        const firstChild = scrollContent.value.firstElementChild;
        if (firstChild) {
          contentResizeObserver.observe(firstChild);
        }
      }
      // 子树增删/替换（空搜换空态）时补检 scrollHeight
      if (typeof MutationObserver !== 'undefined') {
        contentMutationObserver = new MutationObserver(() => {
          syncIfContentMetricsChanged();
        });
        contentMutationObserver.observe(scrollContent.value, {
          childList: true,
          subtree: true,
        });
      }
    }
  });

  onBeforeUnmount(() => {
    if (resizeRafId) {
      cancelAnimationFrame(resizeRafId);
      resizeRafId = 0;
    }
    contentResizeObserver?.disconnect();
    contentResizeObserver = undefined;
    contentMutationObserver?.disconnect();
    contentMutationObserver = undefined;
  });

  const getScroll = () => {
    const {
      scrollLeft,
      scrollTop,
    } = scrollContent.value;
    return {
      scrollLeft,
      scrollTop,
    };
  };

  const scrollTo = (scrollLeft: number, scrollTop: number) => {
    scrollContent.value.scrollTo(scrollLeft, scrollTop);
  };

  defineExpose({
    getScroll,
    scrollTo,
    refresh: refreshScroller,
    boxState,
  });
</script>
<style lang='postcss'>
  .scroll-faker {
    position: relative;
    height: 100%;

    &:hover {
      & > .scrollbar-vertical,
      & > .scrollbar-horizontal {
        opacity: 100%;
      }
    }

    &.theme-dark {
      & > .scrollbar-vertical,
      & > .scrollbar-horizontal {
        &::-webkit-scrollbar-thumb {
          background-color: rgb(255 255 255 / 20%);
        }

        &:hover {
          &::-webkit-scrollbar-thumb {
            background-color: rgb(255 255 255 / 28%);
          }
        }
      }
    }

    & > .scroll-faker-content {
      height: 100%;
      overflow: scroll scroll;

      &::-webkit-scrollbar {
        width: 0;
        height: 0;
      }
    }

    & > .scrollbar-vertical,
    & > .scrollbar-horizontal {
      z-index: 2;
      cursor: pointer;
      opacity: 0%;
      transition: .15s;

      &::-webkit-scrollbar-thumb {
        background-color: rgb(151 155 165 / 80%);
        border-radius: var(--bk-theme-tag-radius);
      }

      &:hover {
        z-index: 10000000;
        opacity: 100%;

        &::-webkit-scrollbar-thumb {
          background-color: rgb(151 155 165 / 90%);
          border-radius: 7px;
        }
      }
    }

    & > .scrollbar-vertical {
      position: absolute;
      top: 0;
      right: 0;
      bottom: 0;
      width: 14px;
      overflow: hidden scroll;

      &::-webkit-scrollbar {
        width: 6px;
      }

      &:hover {
        &::-webkit-scrollbar {
          width: 14px !important;
        }
      }

      .scrollbar-inner {
        width: 100%;
      }
    }

    & > .scrollbar-horizontal {
      position: absolute;
      right: 0;
      bottom: 0;
      left: 0;
      height: 14px;
      overflow: scroll hidden;

      &::-webkit-scrollbar {
        height: 6px;
      }

      &:hover {
        &::-webkit-scrollbar {
          height: 14px !important;
        }
      }

      .scrollbar-inner {
        height: 100%;
      }
    }
  }
</style>
