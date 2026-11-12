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
  <div>
    <notice-component
      v-if="showNotice.enabled"
      :api-url="apiUrl"
      @show-alert-change="showAlertChange" />
  </div>
  <div
    class="audit-navigation"
    :class="{
      'is-fixed': isSideMenuFixed,
      'show-notice-navigation': showNotice.enabled && showAlert
    }">
    <div
      class="audit-navigation-side"
      :class="{
        'is-side-collapsed': isSideCollapsed,
        'is-side-hidden': hideSidebar,
      }"
      :style="sideStyles">
      <div
        class="audit-navigation-header"
        :class="{
          'show-notice-navigation-header': showNotice.enabled && showAlert
        }">
        <div class="audit-logo">
          <slot name="logo" />
        </div>
        <div>
          <slot name="headerCenter" />
        </div>
        <div class="audit-navigation-body-header-right">
          <slot name="headerRight" />
        </div>
      </div>
      <slot name="sideAppendBefore" />
      <div
        v-if="showNodeSide && !hideSidebar"
        class="none-side">
        <slot name="nodeSideContent" />
      </div>
      <div
        v-if="!showNodeSide && !hideSidebar"
        class="audit-side-menu"
        :class="{
          'show-notice-side-menu': showNotice.enabled && showAlert
        }"
        @mouseenter="handleSideMouseenter"
        @mouseleave="handleSideMouseleave">
        <scroll-faker>
          <slot name="side" />
        </scroll-faker>
      </div>
      <div
        v-if="(!showNodeSide && !hideSidebar && !hideToggleBtn) || showSideBarParam"
        class="audit-side-toggle-btn">
        <audit-icon
          class="fixed-flag"
          :class="{'is-open': isSideMenuFixed}"
          type="navi-expand"
          @click.stop="handleSideFlodToggle" />
      </div>
    </div>
    <div
      class="audit-navigation-main"
      :class="{
        'show-notice-navigation-main': showNotice.enabled && showAlert,
        'is-statement-page': isStatementPage
      }"
      :style="mainStyles">
      <div
        id="headerTips"
        ref="headerTipsRef">
        <slot name="headerTips" />
      </div>
      <div
        v-if="!hideSidebar || keepPageTitle"
        class="page-title">
        <slot name="header" />
      </div>
      <!-- <div
        class="audit-navigation-body-header"
        :style="bodyHeaderStyles">
        <slot name="header" />
      </div> -->
      <scroll-faker
        id="auditNavigationContent"
        ref="contentScroll"
        :style="scrollStyles">
        <div
          class="audit-navigation-content"
          :style="contentStyles">
          <div class="navigation-content-wrapper">
            <slot />
          </div>
        </div>
      </scroll-faker>
    </div>
  </div>
</template>
<script setup lang="ts">
  import _ from 'lodash';
  import {
    computed,
    onBeforeUnmount,
    onMounted,
    ref,
  } from 'vue';

  import useEventBus from '@hooks/use-event-bus';
  import useFeature from '@hooks/use-feature';

  import NoticeComponent from '@blueking/notice-component';

  import { useReadyRoute } from '@utils/assist/ready-route';

  interface Emits{
    (e: 'menu-flod', value: boolean):void
  }
  const emit = defineEmits<Emits>();
  const { emit: emits } = useEventBus();
  const { feature: showNotice } = useFeature('bknotice');
  const {
    readyRoute,
    showSideBarParam,
    showNodeSide,
    hideSidebar,
  } = useReadyRoute();
  const hideToggleBtn = computed(() => Boolean(readyRoute.value.meta?.hideToggleBtn));
  // 隐藏侧栏但保留页面标题（二级导航只有一项时）
  const keepPageTitle = computed(() => Boolean(readyRoute.value.meta?.keepPageTitle));
  const isStatementPage = computed(() => readyRoute.value.meta?.navName === 'auditStatement');
  const apiUrl = `${window.PROJECT_CONFIG.AJAX_URL_PREFIX}/api/v1/bk-notice/announcements/`;
  // const TOGGLE_CACHE = 'navigation_toggle_status';
  const PAGE_MIN_WIDTH = 1366;
  const PAGE_MIDDLE_WIDTH = 1920;
  const SIDE_LEFT_EXPAND_SMALL_WIDTH = 240;
  const SIDE_LEFT_EXPAND_BIG_WIDTH = 280;
  // 收起后只留图标和子级圆点，不再留文字和选择框的空位
  const SIDE_LEFT_INEXPAND_WIDTH = 48;

  // const isSideMenuFixed = ref(Boolean(localStorage.getItem(TOGGLE_CACHE)));
  const isSideMenuFixed = ref(true);

  const isSideMenuHover = ref(false);
  const pageWidth = ref(PAGE_MIN_WIDTH);
  const sideLeftExpandWidth = ref();

  // 报表、检索等页面把内容放在侧栏槽位，不能沿用普通菜单的收起宽度和隐藏样式
  const usesCustomSide = computed(() => showNodeSide.value && !hideSidebar.value);
  const isSideCollapsed = computed(() => (
    !usesCustomSide.value && !isSideMenuFixed.value && !isSideMenuHover.value
  ));

  const realSideWidth = computed(() => {
    if (hideSidebar.value) {
      return 0;
    }
    if (usesCustomSide.value || isSideMenuFixed.value) {
      return sideLeftExpandWidth.value;
    }
    return SIDE_LEFT_INEXPAND_WIDTH;
  });
  const zIndex = ref(1999);
  const sideStyles = computed(() => {
    if (isSideMenuHover.value) {
      return {
        width: `${sideLeftExpandWidth.value}px`,
        zIndex: zIndex.value,
      };
    }
    return {
      width: `${realSideWidth.value}px`,
      zIndex: zIndex.value,
    };
  });

  const mainStyles = computed(() => ({
    marginLeft: `${realSideWidth.value}px`,
    zIndex: 1999,
  }));
  // const bodyHeaderStyles = computed(() => ({
  //   left: `${realSideWidth.value}px`,
  // }));
  // 在 script setup 部分添加
  const headerTipsRef = ref<HTMLElement | null>(null);

  const scrollStyles = computed(() => {
    // 提示节点始终存在，没有内容时高度是 0，不能按标题带预扣，否则滚动区比视口矮一截
    // 顶栏 52 + 标题带 64（上下各 16 padding + 32 行）；有公告时再加 40
    const headerTipsHeight = headerTipsRef.value?.offsetHeight ?? 0;
    const contentHeaderHeight = showNotice.value.enabled && showAlert.value ? 156 : 116;
    return {
      width: `calc(100vw - ${realSideWidth.value}px)`,
      height: `calc(100vh - ${contentHeaderHeight + headerTipsHeight}px)`,
    };
  });


  const contentStyles = computed(() => ({
    width: `${pageWidth.value - realSideWidth.value}px`,
  }));

  const init = () => {
    const windowInnerWidth = window.innerWidth;
    pageWidth.value = windowInnerWidth < PAGE_MIN_WIDTH ? PAGE_MIN_WIDTH : windowInnerWidth;
    sideLeftExpandWidth.value = windowInnerWidth < PAGE_MIDDLE_WIDTH
      ? SIDE_LEFT_EXPAND_SMALL_WIDTH
      : SIDE_LEFT_EXPAND_BIG_WIDTH;
  };
  /**
   * @desc 鼠标移入
   */
  let hoverTimer = 0;
  let delayIndexTimer = 0;
  const handleSideMouseenter = () => {
    if (isSideMenuFixed.value) {
      return;
    }
    clearTimeout(hoverTimer);
    zIndex.value = 4000;
    hoverTimer = setTimeout(() => {
      isSideMenuHover.value = true;
      emit('menu-flod', false);
    }, 50);
  };
  /**
   * @desc 鼠标移出
   */
  const handleSideMouseleave = () => {
    if (isSideMenuFixed.value) {
      return;
    }
    clearTimeout(hoverTimer);
    hoverTimer = setTimeout(() => {
      isSideMenuHover.value = false;
      emit('menu-flod', true);

      clearTimeout(delayIndexTimer);
      delayIndexTimer = setTimeout(() => {
        zIndex.value = 1999;
      }, 20);
    }, 50);
  };
  /**
   * @desc 切换左侧面板是否固定的状态
   */
  const handleSideFlodToggle = () => {
    isSideMenuFixed.value = !isSideMenuFixed.value;
    // if (isSideMenuFixed.value) {
    //   localStorage.setItem(TOGGLE_CACHE, 'true');
    // } else {
    //   localStorage.setItem(TOGGLE_CACHE, '');
    // }
    if (!isSideMenuFixed.value) {
      emit('menu-flod', isSideMenuFixed.value);
    }
  };
  const resizeHandler = _.throttle(init, 100);

  onMounted(() => {
    init();
    emit('menu-flod', !isSideMenuFixed.value);
    window.addEventListener('resize', resizeHandler);
  });
  onBeforeUnmount(() => {
    window.removeEventListener('resize', resizeHandler);
  });

  const showAlert = ref(false);
  const showAlertChange = (isShow: boolean) => {
    showAlert.value = isShow;
    // 发送通知中心状态两个条件：1.拥有enable权限，2.通知中心有内容
    emits('show-notice', showNotice.value.enabled && isShow);
  };
</script>
<style lang="postcss">
.audit-navigation {
  line-height: 19px;

  &.is-field {
    .fixed-flag {
      transform: rotateZ(180deg) !important;
    }

    .audit-navigation-side {
      transition: none;
    }

    .audit-navigation-main {
      margin-left: var(--bk-theme-nav-side-width);
    }
  }

  /*
   * 标题必须静态（避免滚动改高度抖动）。
   * 上下各 16 padding + 32 行 = 64，文案在 fix 带内垂直居中。
   */
  .page-title {
    position: relative;
    z-index: 2;
    display: flex;
    box-sizing: border-box;
    flex-shrink: 0;
    height: calc(var(--bk-theme-page-title-height) + var(--bk-theme-space-16) * 2);
    padding: var(--bk-theme-space-16) var(--bk-theme-space-24);
    margin-top: 0;
    font-size: var(--bk-theme-page-title-size);
    font-weight: var(--bk-theme-page-title-weight);
    line-height: 1;
    color: var(--bk-theme-page-title-color);
    background: var(--bk-theme-surface-page);
    align-items: center;
  }

  .page-title > * {
    display: inline-flex;
    align-items: center;
    line-height: 1;
  }

  .audit-navigation-header {
    position: fixed;
    top: 0;
    right: 0;
    left: 0;
    display: flex;
    height: var(--bk-theme-nav-height);
    min-width: 1200px;
    padding-right: var(--bk-theme-space-24);
    font-size: var(--bk-theme-font-size-base);
    color: var(--bk-theme-nav-top-text);
    background: var(--bk-theme-nav-top-bg);
    align-items: center;
  }

  .audit-navigation-side {
    position: fixed;
    top: var(--bk-theme-nav-height);
    bottom: 0;
    left: 0;
    z-index: 2000;
    display: flex;
    width: var(--bk-theme-nav-side-width);
    font-size: var(--bk-theme-font-size-base);
    background: var(--bk-theme-nav-side-bg);
    border-right: 1px solid var(--bk-theme-nav-side-border);
    transition: all .3s;
    flex-direction: column;

    &.is-side-hidden {
      width: 0;
      overflow: hidden;
      background: transparent;
      border-right-width: 0;
      transition: none;
    }

    .audit-side-menu {
      width: 100%;
      padding-top: var(--bk-theme-space-16);
      overflow: hidden;
      flex: 1 1 auto;

      .scroll-faker-content {
        overflow-x: hidden;
      }

      .scene-system-selector {
        background: var(--bk-theme-surface-muted);
        box-shadow: none;
      }
    }

    &.is-side-collapsed {
      .search-wrapper,
      .audit-menu-group-title,
      .side-group-name,
      .side-group-arrow,
      .selector-text,
      .selector-arrow,
      .type-tag-full {
        display: none;
      }

      .scene-selector-wrapper {
        display: flex;
        justify-content: center;padding: var(--bk-theme-space-8) 0 var(--bk-theme-space-6);
        margin: 0;
      }

      .scene-system-selector {
        width: auto !important;
        height: auto;
        padding: 0;
        background: transparent !important;
        border: none !important;
        justify-content: center;
      }

      .selector-content {
        flex: none;
        justify-content: center;
      }

      .type-tag {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        width: 22px;
        height: 22px;
        padding: 0;
        margin: 0;
        line-height: 22px;
      }

      .type-tag-short {
        display: inline;
        font-size: 12px;
        line-height: 22px;
      }

      .side-group-header,
      .audit-menu-item,
      .side-group-children .audit-menu-item {
        display: flex;
        align-items: center;
        justify-content: center;
        height: 40px;
        padding: 0;
        overflow: hidden;
        font-size: 0;
        line-height: 40px;
      }

      .side-group-icon,
      .menu-item-icon,
      .audit-menu-item .audit-icon {
        display: inline-flex;
        width: 16px;
        height: 16px;
        margin: 0;
        font-size: 16px;
        line-height: 16px;
        flex-shrink: 0;
        align-items: center;
        justify-content: center;
      }

      .side-child-dot {
        margin: 0;
      }

      .audit-side-toggle-btn {
        justify-content: center;
        margin-left: 0;
      }
    }

    .audit-side-toggle-btn {
      display: flex;
      height: 56px;
      margin-top: auto;
      margin-left: var(--bk-theme-space-16);
      font-size: var(--bk-theme-font-size-lg);
      color: var(--bk-theme-nav-side-icon);
      align-items: center;

      .fixed-flag {
        padding: var(--bk-theme-space-8);
        cursor: pointer;
        border-radius: var(--bk-theme-tag-radius);
        transform: rotateZ(0deg);
        transition: all .15s;

        &:hover {
          color: var(--bk-theme-nav-side-text);
          background: var(--bk-theme-surface-subtle);
        }
      }

      .is-open {
        transform: rotateZ(180deg) !important;
      }
    }
  }

  .audit-navigation-body-header {
    position: fixed;
    top: 0;
    right: 0;
    left: var(--bk-theme-nav-side-width);
    z-index: 1999;
    display: flex;
    align-items: center;
    height: var(--bk-theme-nav-height);
    padding-right: var(--bk-theme-space-24);
    padding-left: var(--bk-theme-space-24);
    font-size: var(--bk-theme-font-size-lg);
    color: var(--bk-theme-text-strong);
    background: var(--bk-theme-surface-default);
  }

  .audit-navigation-body-header-right {
    display: flex;
    align-items: center;
    margin-left: auto;
  }

  .audit-navigation-content {
    height: 100%;

    .navigation-content-wrapper {
      position: relative;
      box-sizing: border-box;
      height: 100%;
      /* 顶距已由 .page-title padding-bottom 承担，避免不滚动时下间距叠成两倍 */
      padding: var(--bk-theme-page-padding);
      padding-top: 0;
    }
  }

  .audit-logo {
    display: flex;
    align-items: center;
    min-width: var(--bk-theme-nav-side-width);
  }
}

.show-notice-navigation {
  height: calc(100vh - 40px);
  overflow: hidden;
}

.show-notice-navigation-main {
  height: calc(100vh - 40px);
}

.show-notice-side-menu {
  padding-top: var(--bk-theme-space-32);
}

.show-notice-navigation-header {
  top: 40px !important;
}

.audit-navigation-main {
  padding-top: var(--bk-theme-nav-height);
  background: var(--bk-theme-surface-page);
}

.audit-navigation-main.is-statement-page {
  background: var(--bk-theme-surface-muted);
}

/* 标题栏跟随内容区底色，避免报表页出现色差 */
.audit-navigation-main.is-statement-page .page-title {
  background: var(--bk-theme-surface-muted);
}

.none-side {
  width: 100vw;
  height: 100%;
  background: var(--bk-theme-nav-side-bg);
}
</style>
