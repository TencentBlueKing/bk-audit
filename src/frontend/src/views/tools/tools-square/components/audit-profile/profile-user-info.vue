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
    ref="userInfoRootRef"
    class="top-search">
    <div class="top-search-title">
      {{ t('用户信息') }}
      <audit-icon
        v-if="!isEmpty"
        class="eye-icon"
        :type="accountVisible ? 'view' : 'unview'"
        @click="accountVisible = !accountVisible" />
    </div>
    <!-- 空态：左侧居中文案，右侧保留占位卡 -->
    <div
      v-if="isEmpty"
      class="user-info-content user-info-empty-content">
      <div class="user-info-left user-info-empty">
        <div class="user-info-empty-text">
          {{ t('暂无查询到此用户信息') }}
        </div>
      </div>
      <div class="user-info-right">
        <div class="stat-card responsibility">
          <div class="stat-label">
            {{ t('责任单数') }}
          </div>
          <div class="stat-value-row">
            <div class="stat-value placeholder-value">
              --
            </div>
          </div>
          <img
            class="stat-icon"
            :src="danjvIcon">
        </div>
        <div class="stat-card risk low">
          <div class="stat-label">
            {{ t('风险系数') }}
          </div>
          <div class="stat-value-row">
            <div class="stat-value risk-level placeholder-value">
              --
            </div>
          </div>
          <img
            class="stat-icon"
            :src="warningLowIcon">
        </div>
      </div>
    </div>
    <div
      v-else
      class="user-info-content">
      <div class="user-info-left">
        <div class="user-detail">
          <!-- 第1行：企业微信 | 用户名 -->
          <div class="detail-row">
            <div
              class="detail-group"
              @mouseenter="hoverField = 'wecom'"
              @mouseleave="hoverField = ''">
              <span class="detail-label">{{ t('企业微信') }}：</span>
              <span class="detail-value">{{ userInfo.wecom }}</span>
              <audit-icon
                v-if="hoverField === 'wecom'"
                class="copy-icon"
                type="copy"
                @click="handleCopy(userInfo.wecom)" />
            </div>
            <div class="detail-group">
              <span class="detail-label">{{ t('用户名') }}：</span>
              <span class="detail-value">
                <audit-user-display :user-id="userInfo.username" />
              </span>
            </div>
          </div>
          <!-- 第2行：微信 | QQ。当前、历史各占一行，标签常驻 -->
          <div class="detail-row account-row">
            <!-- 微信 -->
            <div class="detail-group account-field">
              <span class="detail-label">{{ t('微信') }}：</span>
              <div class="account-lines">
                <div
                  ref="wechatCurrentLineRef"
                  class="account-line"
                  :class="{ 'is-expanded': wechatCurrentExpanded }">
                  <span class="tag-current">{{ t('当前') }}</span>
                  <span class="account-flow">
                  <span
                    v-if="wechatCurrentList.length > 0"
                    class="account-values">{{ wechatCurrentDisplay }}</span>
                  <span
                    v-else
                    class="account-empty">{{ t('暂无') }}</span>
                  <span
                    v-if="wechatCurrentList.length > 0"
                    class="account-actions"
                    :class="{ 'is-overflow': wechatCurrentOverflow > 0 }">
                    <span
                      v-if="wechatCurrentOverflow > 0"
                      class="overflow-sep"> ; </span>
                    <button
                      v-if="wechatCurrentOverflow > 0 || wechatCurrentExpanded"
                      class="more-btn"
                      type="button"
                      :aria-label="wechatCurrentExpanded ? t('收起') : t('更多')"
                      @click="wechatCurrentExpanded = !wechatCurrentExpanded">
                      <span
                        v-if="wechatCurrentOverflow > 0"
                        v-bk-tooltips="{ content: wechatCurrentOverflowTip, placement: 'top', theme: 'dark' }"
                        class="overflow-count">+{{ wechatCurrentOverflow }}</span>
                      <audit-icon :type="wechatCurrentExpanded ? 'angle-double-up' : 'angle-double-down'" />
                    </button>
                    <audit-icon
                      v-bk-tooltips="{ content: t('复制当前'), placement: 'top' }"
                      class="copy-icon"
                      type="copy"
                      @click="handleCopy(wechatRawCurrent)" />
                  </span>
                  </span>
                </div>
                <div
                  ref="wechatHistoryLineRef"
                  class="account-line"
                  :class="{ 'is-expanded': wechatHistoryExpanded }">
                  <span class="tag-history">{{ t('历史') }}</span>
                  <span class="account-flow">
                  <span
                    v-if="wechatHistoryList.length > 0"
                    class="account-values">{{ wechatHistoryDisplay }}</span>
                  <span
                    v-else
                    class="account-empty">{{ t('暂无') }}</span>
                  <span
                    v-if="wechatHistoryList.length > 0"
                    class="account-actions"
                    :class="{ 'is-overflow': wechatHistoryOverflow > 0 }">
                    <span
                      v-if="wechatHistoryOverflow > 0"
                      class="overflow-sep"> ; </span>
                    <button
                      v-if="wechatHistoryOverflow > 0 || wechatHistoryExpanded"
                      class="more-btn"
                      type="button"
                      :aria-label="wechatHistoryExpanded ? t('收起') : t('更多')"
                      @click="wechatHistoryExpanded = !wechatHistoryExpanded">
                      <span
                        v-if="wechatHistoryOverflow > 0"
                        v-bk-tooltips="{ content: wechatHistoryOverflowTip, placement: 'top', theme: 'dark' }"
                        class="overflow-count">+{{ wechatHistoryOverflow }}</span>
                      <audit-icon :type="wechatHistoryExpanded ? 'angle-double-up' : 'angle-double-down'" />
                    </button>
                    <audit-icon
                      v-bk-tooltips="{ content: t('复制历史'), placement: 'top' }"
                      class="copy-icon"
                      type="copy"
                      @click="handleCopy(wechatRawHistory)" />
                  </span>
                  </span>
                </div>
              </div>
            </div>
            <!-- QQ -->
            <div class="detail-group account-field">
              <span class="detail-label">QQ：</span>
              <div class="account-lines">
                <div
                  ref="qqCurrentLineRef"
                  class="account-line"
                  :class="{ 'is-expanded': qqCurrentExpanded }">
                  <span class="tag-current">{{ t('当前') }}</span>
                  <span class="account-flow">
                  <span
                    v-if="qqCurrentList.length > 0"
                    class="account-values">{{ qqCurrentDisplay }}</span>
                  <span
                    v-else
                    class="account-empty">{{ t('暂无') }}</span>
                  <span
                    v-if="qqCurrentList.length > 0"
                    class="account-actions"
                    :class="{ 'is-overflow': qqCurrentOverflow > 0 }">
                    <span
                      v-if="qqCurrentOverflow > 0"
                      class="overflow-sep"> ; </span>
                    <button
                      v-if="qqCurrentOverflow > 0 || qqCurrentExpanded"
                      class="more-btn"
                      type="button"
                      :aria-label="qqCurrentExpanded ? t('收起') : t('更多')"
                      @click="qqCurrentExpanded = !qqCurrentExpanded">
                      <span
                        v-if="qqCurrentOverflow > 0"
                        v-bk-tooltips="{ content: qqCurrentOverflowTip, placement: 'top', theme: 'dark' }"
                        class="overflow-count">+{{ qqCurrentOverflow }}</span>
                      <audit-icon :type="qqCurrentExpanded ? 'angle-double-up' : 'angle-double-down'" />
                    </button>
                    <audit-icon
                      v-bk-tooltips="{ content: t('复制当前'), placement: 'top' }"
                      class="copy-icon"
                      type="copy"
                      @click="handleCopy(qqRawCurrent)" />
                  </span>
                  </span>
                </div>
                <div
                  ref="qqHistoryLineRef"
                  class="account-line"
                  :class="{ 'is-expanded': qqHistoryExpanded }">
                  <span class="tag-history">{{ t('历史') }}</span>
                  <span class="account-flow">
                  <span
                    v-if="qqHistoryList.length > 0"
                    class="account-values">{{ qqHistoryDisplay }}</span>
                  <span
                    v-else
                    class="account-empty">{{ t('暂无') }}</span>
                  <span
                    v-if="qqHistoryList.length > 0"
                    class="account-actions"
                    :class="{ 'is-overflow': qqHistoryOverflow > 0 }">
                    <span
                      v-if="qqHistoryOverflow > 0"
                      class="overflow-sep"> ; </span>
                    <button
                      v-if="qqHistoryOverflow > 0 || qqHistoryExpanded"
                      class="more-btn"
                      type="button"
                      :aria-label="qqHistoryExpanded ? t('收起') : t('更多')"
                      @click="qqHistoryExpanded = !qqHistoryExpanded">
                      <span
                        v-if="qqHistoryOverflow > 0"
                        v-bk-tooltips="{ content: qqHistoryOverflowTip, placement: 'top', theme: 'dark' }"
                        class="overflow-count">+{{ qqHistoryOverflow }}</span>
                      <audit-icon :type="qqHistoryExpanded ? 'angle-double-up' : 'angle-double-down'" />
                    </button>
                    <audit-icon
                      v-bk-tooltips="{ content: t('复制历史'), placement: 'top' }"
                      class="copy-icon"
                      type="copy"
                      @click="handleCopy(qqRawHistory)" />
                  </span>
                  </span>
                </div>
              </div>
            </div>
          </div>
          <!-- 第3行：在职状态 | 部门 -->
          <div class="detail-row">
            <div class="detail-group">
              <span class="detail-label">{{ t('在职状态') }}：</span>
              <bk-tag
                :class="{ 'status-resigned': userInfo.status !== '在职' }"
                :theme="userInfo.status === '在职' ? 'success' : ''">
                {{ userInfo.status }}
              </bk-tag>
            </div>
            <div class="detail-group">
              <span class="detail-label">{{ t('部门') }}：</span>
              <span class="detail-value">{{ userInfo.department }}</span>
            </div>
          </div>
        </div>
      </div>
      <div class="user-info-right">
        <div class="stat-card responsibility">
          <div class="stat-label">
            {{ t('责任单数') }}
            <span
              class="view-detail"
              @click="handleViewDetail">
              {{ t('查看详情') }}
              <audit-icon type="jump-link" />
            </span>
          </div>
          <div class="stat-value-row">
            <div class="stat-value">
              {{ userInfo.responsibilityCount }}
            </div>
          </div>
          <img
            class="stat-icon"
            :src="danjvIcon">
        </div>
        <div
          class="stat-card risk"
          :class="riskLevelClass">
          <div class="stat-label">
            {{ t('风险系数') }}
          </div>
          <div class="stat-value-row">
            <div
              class="stat-value risk-level"
              :class="riskLevelClass">
              {{ userInfo.riskLevel }}
            </div>
          </div>
          <img
            class="stat-icon"
            :src="riskWarningIcon">
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
  import {
    computed, nextTick, onBeforeUnmount, onMounted, ref, watch,
  } from 'vue';
  import { useI18n } from 'vue-i18n';

  import danjvIcon from '@images/danjv.svg';
  import warningHighIcon from '@images/warning-high.svg';
  import warningLowIcon from '@images/warning-low.svg';
  import warningMediumIcon from '@images/warning-medium.svg';

  import { execCopy } from '@utils/assist';

  const props = withDefaults(defineProps<Props>(), {
    historyAccounts: () => [],
  });

  const emit = defineEmits<Emits>();

  interface HistoryAccountItem {
    type: string;   // 'wechat' | 'qq' | '微信' | 'QQ'
    account: string;
  }

  interface UserInfo {
    avatar: string;
    wecom: string;
    username: string;
    wechat: string;
    qq: string;
    status: string;
    department: string;
    responsibilityCount: number;
    riskLevel: string;
  }

  interface Props {
    userInfo: UserInfo;
    historyAccounts?: HistoryAccountItem[];
  }

  interface Emits {
    (e: 'viewDetail'): void;
  }

  const { t } = useI18n();

  // 用户信息是否为空（无企微且无用户名视为查不到人员）
  const isEmpty = computed(() => !props.userInfo.wecom && !props.userInfo.username);

  // 标题旁的眼睛图标同时控制微信、QQ 账号显隐
  const accountVisible = ref(false);

  // 超出默认条数后，点击「更多」展开全部账号
  const wechatCurrentExpanded = ref(false);
  const wechatHistoryExpanded = ref(false);
  const qqCurrentExpanded = ref(false);
  const qqHistoryExpanded = ref(false);

  // 当前实际展示条数：先展示全部，单行放不下时再逐项收起
  const wechatCurrentLimit = ref(0);
  const wechatHistoryLimit = ref(0);
  const qqCurrentLimit = ref(0);
  const qqHistoryLimit = ref(0);

  const userInfoRootRef = ref<HTMLElement | null>(null);
  const wechatCurrentLineRef = ref<HTMLElement | null>(null);
  const wechatHistoryLineRef = ref<HTMLElement | null>(null);
  const qqCurrentLineRef = ref<HTMLElement | null>(null);
  const qqHistoryLineRef = ref<HTMLElement | null>(null);

  let fitToken = 0;
  let resizeObserver: ResizeObserver | null = null;

  // hover 状态（企业微信复制图标仍在悬停时出现）
  const hoverField = ref('');

  // ========== 脱敏 / 格式化工具函数 ==========

  // 脱敏单个账号
  const maskSingle = (value: string) => {
    if (!value) return '';
    if (value.length <= 2) return value;
    return `${value[0]}${'*'.repeat(value.length - 2)}${value[value.length - 1]}`;
  };

  // 将原始字符串按分号拆分为数组并清理
  const splitAccounts = (raw: string): string[] => {
    if (!raw) return [];
    return raw.split(';').map(v => v.trim())
      .filter(Boolean);
  };

  // 从历史列表中按类型筛选（兼容 企业微信/wechat/微信/QQ/qq 等多种命名）
  const filterHistoryByType = (type: string): HistoryAccountItem[] => {
    const wechatTypes = ['wechat', '微信', '企业微信', 'wecom'];
    const qqTypes = ['qq', 'QQ'];
    const targetTypes = type === 'wechat' ? wechatTypes : qqTypes;
    return props.historyAccounts.filter(item => targetTypes.includes(item.type));
  };

  // 按当前可展示条数截断；超出部分进「更多」
  const truncateList = (
    list: string[],
    shownCount: number,
  ): { display: string[]; overflow: number } => {
    const visibleCount = Math.max(0, Math.min(shownCount, list.length));
    return {
      display: list.slice(0, visibleCount),
      overflow: list.length - visibleCount,
    };
  };

  const formatOverflowTip = (list: string[], visible: boolean, shownCount: number) => {
    const overflowItems = list.slice(shownCount);
    const fn = visible ? (value: string) => value : maskSingle;
    return overflowItems.map(fn).join(' ; ');
  };

  const isAccountLineOverflow = (lineEl: HTMLElement) => {
    if (lineEl.scrollWidth > lineEl.clientWidth + 1) return true;
    const valuesEl = lineEl.querySelector('.account-values');
    if (!(valuesEl instanceof HTMLElement)) return false;
    return valuesEl.scrollWidth > valuesEl.clientWidth + 1;
  };

  // 先按全部账号测量；单行放不下时再逐项收起
  const fitAccountLine = async (
    lineEl: HTMLElement | null,
    listLength: number,
    expanded: boolean,
    limitRef: { value: number },
    token: number,
  ) => {
    if (listLength <= 0) {
      limitRef.value = 0;
      return;
    }
    limitRef.value = listLength;
    await nextTick();
    if (token !== fitToken || !lineEl || expanded) return;
    while (limitRef.value > 1 && isAccountLineOverflow(lineEl)) {
      if (token !== fitToken) return;
      limitRef.value -= 1;
      await nextTick();
    }
  };

  const fitAllAccountLines = async () => {
    const token = ++fitToken;
    await nextTick();
    if (token !== fitToken) return;
    await fitAccountLine(
      wechatCurrentLineRef.value,
      wechatCurrentList.value.length,
      wechatCurrentExpanded.value,
      wechatCurrentLimit,
      token,
    );
    await fitAccountLine(
      wechatHistoryLineRef.value,
      wechatHistoryList.value.length,
      wechatHistoryExpanded.value,
      wechatHistoryLimit,
      token,
    );
    await fitAccountLine(
      qqCurrentLineRef.value,
      qqCurrentList.value.length,
      qqCurrentExpanded.value,
      qqCurrentLimit,
      token,
    );
    await fitAccountLine(
      qqHistoryLineRef.value,
      qqHistoryList.value.length,
      qqHistoryExpanded.value,
      qqHistoryLimit,
      token,
    );
  };

  // ========== 微信数据计算 ==========
  const wechatHistoryList = computed(() => filterHistoryByType('wechat'));
  const wechatCurrentList = computed(() => splitAccounts(props.userInfo.wechat));

  const wechatCurrentTruncated = computed(() => truncateList(
    wechatCurrentList.value,
    wechatCurrentLimit.value,
  ));
  const wechatHistoryTruncated = computed(() => truncateList(
    wechatHistoryList.value.map(i => i.account),
    wechatHistoryLimit.value,
  ));

  const wechatCurrentDisplay = computed(() => {
    const fn = accountVisible.value ? (v: string) => v : maskSingle;
    return wechatCurrentTruncated.value.display.map(fn).join(' ; ');
  });

  const wechatHistoryDisplay = computed(() => {
    const fn = accountVisible.value ? (v: string) => v : maskSingle;
    return wechatHistoryTruncated.value.display.map(fn).join(' ; ');
  });

  const wechatCurrentOverflow = computed(() => wechatCurrentTruncated.value.overflow);
  const wechatHistoryOverflow = computed(() => wechatHistoryTruncated.value.overflow);

  // 用于复制的原始文本（明文，分号拼接）
  const wechatRawCurrent = computed(() => wechatCurrentList.value.join(';'));
  const wechatRawHistory = computed(() => wechatHistoryList.value.map(i => i.account).join(';'));

  // 「更多」提示：只展示未展开的账号，并跟随眼睛图标的脱敏状态
  const wechatCurrentOverflowTip = computed(() => {
    if (wechatCurrentOverflow.value <= 0) return '';
    return formatOverflowTip(wechatCurrentList.value, accountVisible.value, wechatCurrentLimit.value);
  });
  const wechatHistoryOverflowTip = computed(() => {
    if (wechatHistoryOverflow.value <= 0) return '';
    return formatOverflowTip(
      wechatHistoryList.value.map(i => i.account),
      accountVisible.value,
      wechatHistoryLimit.value,
    );
  });

  // ========== QQ数据计算 ==========
  const qqHistoryList = computed(() => filterHistoryByType('qq'));
  const qqCurrentList = computed(() => splitAccounts(props.userInfo.qq));

  const qqCurrentTruncated = computed(() => truncateList(
    qqCurrentList.value,
    qqCurrentLimit.value,
  ));
  const qqHistoryTruncated = computed(() => truncateList(
    qqHistoryList.value.map(i => i.account),
    qqHistoryLimit.value,
  ));

  const qqCurrentDisplay = computed(() => {
    const fn = accountVisible.value ? (v: string) => v : maskSingle;
    return qqCurrentTruncated.value.display.map(fn).join(' ; ');
  });

  const qqHistoryDisplay = computed(() => {
    const fn = accountVisible.value ? (v: string) => v : maskSingle;
    return qqHistoryTruncated.value.display.map(fn).join(' ; ');
  });

  const qqCurrentOverflow = computed(() => qqCurrentTruncated.value.overflow);
  const qqHistoryOverflow = computed(() => qqHistoryTruncated.value.overflow);

  const qqRawCurrent = computed(() => qqCurrentList.value.join(';'));
  const qqRawHistory = computed(() => qqHistoryList.value.map(i => i.account).join(';'));

  // 「更多」提示：只展示未展开的账号，并跟随眼睛图标的脱敏状态
  const qqCurrentOverflowTip = computed(() => {
    if (qqCurrentOverflow.value <= 0) return '';
    return formatOverflowTip(qqCurrentList.value, accountVisible.value, qqCurrentLimit.value);
  });
  const qqHistoryOverflowTip = computed(() => {
    if (qqHistoryOverflow.value <= 0) return '';
    return formatOverflowTip(
      qqHistoryList.value.map(i => i.account),
      accountVisible.value,
      qqHistoryLimit.value,
    );
  });

  watch(
    () => [props.userInfo.wechat, props.userInfo.qq, props.historyAccounts],
    () => {
      wechatCurrentExpanded.value = false;
      wechatHistoryExpanded.value = false;
      qqCurrentExpanded.value = false;
      qqHistoryExpanded.value = false;
    },
  );

  watch(
    () => [
      props.userInfo.wechat,
      props.userInfo.qq,
      props.historyAccounts,
      accountVisible.value,
      wechatCurrentExpanded.value,
      wechatHistoryExpanded.value,
      qqCurrentExpanded.value,
      qqHistoryExpanded.value,
      isEmpty.value,
    ],
    () => {
      fitAllAccountLines();
    },
  );

  const handleWindowResize = () => {
    fitAllAccountLines();
  };

  onMounted(() => {
    fitAllAccountLines();
    window.addEventListener('resize', handleWindowResize);
    if (!userInfoRootRef.value) return;
    resizeObserver = new ResizeObserver(() => {
      fitAllAccountLines();
    });
    resizeObserver.observe(userInfoRootRef.value);
  });

  onBeforeUnmount(() => {
    window.removeEventListener('resize', handleWindowResize);
    resizeObserver?.disconnect();
    resizeObserver = null;
  });

  // ========== 复制功能 ==========
  const handleCopy = (text: string) => {
    execCopy(text, t('复制成功'));
  };

  const riskLevelClass = computed(() => {
    const level = props.userInfo.riskLevel;
    if (level === '高') return 'high';
    if (level === '中') return 'medium';
    return 'low';
  });

  // 根据风险等级选择对应的警告图标
  const riskWarningIcon = computed(() => {
    const level = props.userInfo.riskLevel;
    if (level === '高') return warningHighIcon;
    if (level === '中') return warningMediumIcon;
    return warningLowIcon;
  });

  // 查看详情
  const handleViewDetail = () => {
    emit('viewDetail');
  };
</script>

<style scoped lang="postcss">
.top-search {padding: var(--bk-theme-space-16) var(--bk-theme-space-24) var(--bk-theme-space-24);
  margin-top: var(--bk-theme-space-12);
  background: var(--bk-theme-surface-default);

  .top-search-title {
    display: flex;
    margin-bottom: var(--bk-theme-space-16);
    font-size: 14px;
    font-weight: 700;
    line-height: 22px;
    letter-spacing: 0;
    color: var(--bk-theme-text-strong);
    align-items: center;
    gap: var(--bk-theme-space-8);

    .eye-icon {
      font-size: 14px;
      font-weight: 400;
      color: var(--bk-theme-text-weak);
      cursor: pointer;

      &:hover {
        color: var(--bk-theme-color-brand-2);
      }
    }
  }
}

/* 用户信息区域 */
.user-info-content {
  display: flex;
  gap: 80px;
}

@media (width <= 1280px) {
  .user-info-content {
    flex-wrap: wrap;
    gap: var(--bk-theme-space-16);
  }
}

.user-info-left {
  display: flex;
  flex: 1;
  min-width: 0;
  gap: var(--bk-theme-space-16);
}

/* 空态：左侧文案居中，右侧保留占位卡 */
.user-info-empty-content {
  align-items: center;
  min-height: 88px;
}

.user-info-empty {
  align-items: center;
  justify-content: center;
}

.user-info-empty-text {
  font-size: 12px;
  font-weight: 400;
  line-height: 20px;
  color: var(--bk-theme-text-weak);
  text-align: center;
}

.user-detail {
  display: flex;
  flex-direction: column;
  width: 100%;
  gap: var(--bk-theme-space-16);
}

.detail-row {
  display: flex;
  font-size: 14px;
  line-height: 22px;
  align-items: center;

  .detail-group {
    display: flex;
    width: 50%;
    min-width: 0;
    align-items: center;
    gap: var(--bk-theme-space-4);
  }

  .detail-label {
    display: inline-block;
    width: 80px;
    font-size: 12px;
    color: var(--bk-theme-text-default);
    text-align: right;
    white-space: nowrap;
    flex-shrink: 0;
  }

  .detail-value {
    font-size: 12px;
    color: var(--bk-theme-text-strong);
  }

  .copy-icon {
    margin-left: var(--bk-theme-space-8);
    font-size: 14px;
    color: var(--bk-theme-text-weak);
    cursor: pointer;

    &:hover {
      color: var(--bk-theme-color-brand-2);
    }
  }
}

/* 微信 / QQ：当前、历史分成两行，操作按钮不随宽度被裁掉 */
.account-row {
  align-items: flex-start;
}

.detail-row .account-field {
  align-items: flex-start;
  min-width: 0;
  max-width: 100%;

  .detail-label {
    line-height: 22px;
  }

  .account-lines {
    display: flex;
    flex: 1;
    flex-direction: column;
    min-width: 0;
    max-width: 100%;
    overflow: hidden;
    gap: var(--bk-theme-space-4);
  }

  .account-line {
    display: flex;
    flex-wrap: nowrap;
    align-items: center;
    width: 100%;
    max-width: 100%;
    min-width: 0;
    overflow: hidden;
    gap: var(--bk-theme-space-4);
  }

  /* 当前标签 - 蓝紫色 */
  .tag-current {
    display: inline-flex;
    width: 32px;
    height: 16px;
    font-size: 10px;
    line-height: 16px;
    color: var(--bk-theme-color-brand-2);
    white-space: nowrap;
    background: #e1efff;
    border-radius: var(--bk-theme-tag-radius);
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }

  /* 历史标签 - 灰色 */
  .tag-history {
    display: inline-flex;
    width: 32px;
    height: 16px;
    font-size: 10px;
    line-height: 16px;
    color: var(--bk-theme-text-default);
    white-space: nowrap;
    background: var(--bk-theme-surface-muted);
    border-radius: var(--bk-theme-tag-radius);
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }

  .account-flow {
    display: flex;
    flex: 1 1 auto;
    align-items: center;
    min-width: 0;
    overflow: hidden;
    gap: var(--bk-theme-space-4);
  }

  .account-values {
    flex: 0 1 auto;
    min-width: 0;
    overflow: hidden;
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-text-strong);
    white-space: nowrap;
    text-overflow: ellipsis;
  }

  .account-line.is-expanded {
    align-items: flex-start;
    overflow: visible;

    .tag-current,
    .tag-history {
      margin-top: var(--bk-theme-space-2);
    }

    .account-flow {
      display: block;
      overflow: visible;
      line-height: 20px;
    }

    .account-values {
      display: inline;
      overflow: visible;
      white-space: normal;
      text-overflow: unset;
    }

    .account-actions {
      display: inline-flex;
      margin-left: var(--bk-theme-space-12);
      vertical-align: middle;
    }
  }

  .account-actions {
    display: inline-flex;
    flex-shrink: 0;
    align-items: center;
    gap: var(--bk-theme-space-4);
    white-space: nowrap;

    &.is-overflow {
      margin-left: calc(0px - var(--bk-theme-space-4));
    }
  }

  .account-empty {
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-text-weak);
  }

  .overflow-count {
    flex-shrink: 0;
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-text-default);
    white-space: nowrap;
    cursor: pointer;
  }

  .overflow-sep {
    flex-shrink: 0;
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-text-strong);
    white-space: nowrap;
  }

  .more-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: var(--bk-theme-space-8);
    min-height: 20px;
    padding: 0;
    font-size: 12px;
    line-height: 12px;
    color: var(--bk-theme-text-default);
    white-space: nowrap;
    cursor: pointer;
    background: transparent;
    border: 0;
    flex-shrink: 0;
  }

  .overflow-sep + .more-btn {
    margin-left: var(--bk-theme-space-4);
  }

  .copy-icon {
    font-size: 16px;
    color: var(--bk-theme-color-brand-2);
    cursor: pointer;
    flex-shrink: 0;
  }
}

@media (width <= 1280px) {
  .account-row {
    flex-direction: column;
    gap: var(--bk-theme-space-8);
  }

  .account-row .detail-group {
    width: 100%;
  }
}

:deep(.status-resigned) {
  color: var(--bk-theme-border-strong) !important;
}

.user-info-right {
  display: flex;
  gap: var(--bk-theme-space-16);
  flex-shrink: 0;
}

.stat-card {
  position: relative;
  display: flex;
  width: 240px;
  min-width: 200px;padding: var(--bk-theme-space-8) var(--bk-theme-space-16);
  overflow: hidden;
  border-radius: var(--bk-theme-radius-8);
  flex-direction: column;

  &.responsibility {
    background: var(--bk-theme-select-banner-bg);
  }

  &.risk {
    background: #fff0f0;


    &.high {
      background: #fff0f0;
    }

    &.medium {
      background: #fff8ed;
    }

    &.low {
      background: var(--bk-theme-surface-subtle);
    }
  }

  .stat-label {
    position: relative;
    z-index: 2;
    display: flex;
    font-size: 12px;
    line-height: 20px;
    color: var(--bk-theme-text-default);
    align-items: center;
    justify-content: space-between;

    .view-detail {
      font-size: 12px;
      color: var(--bk-theme-color-brand-2);
      cursor: pointer;

      &:hover {
        color: var(--bk-theme-color-brand-1);
      }
    }
  }

  .stat-value-row {
    position: relative;
    z-index: 1;
    display: flex;
    align-items: flex-end;
    justify-content: space-between;
    margin-top: var(--bk-theme-space-8);
  }

  .stat-value {
    font-size: 32px;
    font-weight: 700;
    line-height: 40px;
    color: var(--bk-theme-text-strong);

    &.placeholder-value {
      font-weight: 400;
      color: var(--bk-theme-border-strong);
    }

    &.risk-level {
      &.high {
        color: var(--bk-theme-color-danger-2);
      }

      &.medium {
        color: var(--bk-theme-color-warn-2);
      }

      &.low {
        color: var(--bk-theme-color-success-2);
      }

      &.placeholder-value {
        font-weight: 400;
        color: var(--bk-theme-border-strong);
      }
    }
  }

  .stat-icon {
    position: absolute;
    top: 50%;
    right: 16px;
    width: 52px;
    height: 56px;
    pointer-events: none;
    opacity: 80%;
    transform: translateY(-50%);
  }
}
</style>
