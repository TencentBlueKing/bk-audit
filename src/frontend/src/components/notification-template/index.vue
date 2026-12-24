<template>
  <div
    class="notification-template"
    :class="{ 'is-channel-tabs': channelTabs }">
    <div
      v-if="channelTabs"
      class="channel-tab-bar">
      <button
        v-for="item in noticeChannels"
        :key="item.id"
        class="channel-tab"
        :class="{ active: channel === item.id }"
        type="button"
        @click="handleChannelChange(item.id)">
        <img
          alt=""
          height="16"
          :src="channelIcon(item.id)"
          width="16">
        {{ t(item.label) }}
      </button>
    </div>
    <div
      v-if="!channelTabs"
      class="template-head">
      <div class="head-main">
        <div class="type-field">
          <span class="type-label">{{ t('通知类型') }}</span>
          <bk-select
            class="type-select"
            :clearable="false"
            :disabled="!allowTypeSwitch"
            :model-value="noticeType"
            @change="handleTypeChange">
            <bk-option
              v-for="item in noticeTypes"
              :id="item.id"
              :key="item.id"
              :name="t(item.label)" />
          </bk-select>
        </div>
        <div class="type-meta">
          <span class="meta">
            <span class="meta-label">{{ t('触发时机') }}：</span>
            <span class="meta-value">{{ t(currentType.trigger) }}</span>
          </span>
          <span class="meta">
            <span class="meta-label">{{ t('通知对象') }}：</span>
            <span class="meta-value">{{ t(currentType.receivers) }}</span>
          </span>
        </div>
      </div>
      <span class="updater">--</span>
    </div>
    <div class="template-body">
      <div
        v-if="!channelTabs"
        class="channel-switch">
        <button
          v-for="item in noticeChannels"
          :key="item.id"
          :class="{ active: channel === item.id }"
          type="button"
          @click="handleChannelChange(item.id)">
          <img
            alt=""
            height="14"
            :src="channelIcon(item.id)"
            width="14">
          {{ t(item.label) }}
        </button>
      </div>
      <bk-alert
        :show-icon="true"
        theme="info">
        <template #title>
          <span class="alert-copy">
            <span>{{ channelAlert }}</span>
            <span
              v-if="channel === 'wecom'"
              class="alert-link">{{ t('消息推送配置说明') }}</span>
          </span>
        </template>
      </bk-alert>
      <div class="editor-layout">
        <div class="source-column">
          <div
            v-if="channel === 'mail'"
            class="mail-subject">
            <span class="field-caption">{{ t('邮件主题') }}</span>
            <bk-input
              v-if="mode === 'edit'"
              v-model="buffer.subject"
              @change="markDirty" />
            <div
              v-else
              class="subject-readonly"><template
              v-for="(part, index) in subjectParts"
              :key="index"><span :class="{ variable: part.variable }">{{ part.text }}</span></template></div>
          </div>
          <span
            v-if="channel === 'mail'"
            class="field-caption">{{ t('正文') }}</span>
          <div
            class="source-box"
            :class="{
              'is-editor': mode === 'edit' && usesRichToolbar,
              'is-editing': mode === 'edit',
              'is-full': editorFull,
            }">
            <div
              v-if="mode === 'edit' && usesRichToolbar"
              class="rich-toolbar">
              <div class="tool-icons">
                <button
                  v-for="item in formatTools"
                  :key="item.id"
                  type="button"
                  @click="applyFormat(item.id)">
                  <img
                    alt=""
                    :src="toolIcon(item.icon)"
                    :style="item.id === 'redo' ? { transform: 'scaleX(-1)' } : undefined">
                </button>
                <span class="tool-split" />
                <button
                  v-for="item in alignTools"
                  :key="item.id"
                  type="button"
                  @click="applyFormat(item.id)">
                  <img
                    alt=""
                    :src="toolIcon(item.icon)">
                </button>
                <span class="tool-split" />
                <button
                  v-for="item in insertTools"
                  :key="item.id"
                  type="button"
                  @click="applyFormat(item.id)">
                  <img
                    alt=""
                    :src="toolIcon(item.icon)">
                </button>
              </div>
              <div class="tool-side">
                <bk-popover
                  :arrow="false"
                  class="cite-popover"
                  ext-cls="notice-var-popover"
                  placement="bottom-end"
                  theme="light"
                  trigger="click"
                  :width="citePopoverWidth"
                  @after-hidden="handleCitePopoverHidden"
                  @after-show="handleCitePopoverShow">
                  <button
                    class="cite-entry"
                    type="button">
                    <audit-icon
                      class="cite-icon"
                      type="bianliang" />
                    {{ t(channel === 'wecom' ? '引用字段' : '引用变量') }}
                  </button>
                  <template #content>
                    <variable-popover
                      :aggregation-preset="citeAggregationPreset"
                      :groups="variableGroups"
                      :search-placeholder="strategyCite ? t('搜索字段名或字段中文名') : undefined"
                      single-line
                      :width="citePopoverWidth"
                      @insert="insertFromPopover" />
                  </template>
                </bk-popover>
                <button
                  class="tool-full"
                  type="button"
                  @click="editorFull = !editorFull">
                  <img
                    alt=""
                    :src="toolIcon('fullscreen.svg')">
                </button>
              </div>
            </div>
            <div
              v-else-if="mode === 'edit'"
              class="source-toolbar">
              <bk-popover
                :arrow="false"
                class="cite-popover"
                ext-cls="notice-var-popover"
                placement="bottom-end"
                theme="light"
                trigger="click"
                :width="citePopoverWidth"
                @after-hidden="handleCitePopoverHidden"
                @after-show="handleCitePopoverShow">
                <button
                  class="cite-entry"
                  type="button">
                  <audit-icon
                    class="cite-icon"
                    type="bianliang" />
                  {{ t('引用变量') }}
                </button>
                <template #content>
                  <variable-popover
                    :aggregation-preset="citeAggregationPreset"
                    :groups="variableGroups"
                    :search-placeholder="strategyCite ? t('搜索字段名或字段中文名') : undefined"
                    single-line
                    :width="citePopoverWidth"
                    @insert="insertFromPopover" />
                </template>
              </bk-popover>
            </div>
            <button
              v-if="mode !== 'edit' && !channelTabs"
              class="edit-entry"
              type="button"
              @click="emit('request-edit')">
              {{ t('编辑') }}
            </button>
            <textarea
              v-if="mode === 'edit'"
              ref="bodyRef"
              v-model="buffer.body"
              class="body-input"
              @input="handleBodyInput" />
            <div
              v-else-if="channel === 'mail'"
              class="mail-source">
              <p
                v-for="(line, index) in mailSourceLines"
                :key="index"
                :class="`mail-source-${line.kind}`"><template
                v-for="(part, partIndex) in line.parts"
                :key="partIndex"><span :class="{ variable: part.variable }">{{ part.text }}</span></template></p>
            </div>
            <pre
              v-else
              class="source-text"><template
              v-for="(part, index) in sourceParts"
              :key="index"><span :class="{ variable: part.variable }">{{ part.text }}</span></template></pre>
            <p
              v-if="mode !== 'edit' && counterText"
              class="counter">
              {{ counterText }}
            </p>
            <p
              v-if="errorText"
              class="error-text">
              {{ errorText }}
            </p>
          </div>
        </div>
        <div class="preview-pane">
          <div class="preview-head">
            <div class="preview-title-row">
              <div class="preview-title">{{ t('效果预览') }}</div>
            </div>
            <div
              v-if="!previewEmpty"
              class="preview-toolbar">
              <bk-popover
                ref="samplePickerRef"
                :arrow="false"
                :click-content-auto-hide="false"
                ext-cls="notice-sample-picker"
                placement="bottom-start"
                theme="light"
                trigger="click"
                :width="360"
                @after-hidden="sampleKeyword = ''">
                <button
                  class="sample-select"
                  type="button">
                  <span
                    class="sample-level"
                    :class="levelClass(selectedSampleValues['risk.level'])">{{ selectedSampleValues['risk.level'] }}</span>
                  <span class="sample-text">{{ selectedSampleValues['risk.title'] }} {{ selectedSampleValues['risk.id'] }}</span>
                </button>
                <template #content>
                  <div class="sample-picker">
                    <bk-input
                      v-model="sampleKeyword"
                      clearable
                      :placeholder="t('搜索风险ID或标题')" />
                    <div
                      v-if="visiblePreviewSamples.length"
                      class="sample-picker-list">
                      <button
                        v-for="item in visiblePreviewSamples"
                        :key="item.id"
                        class="sample-picker-item"
                        :class="{ active: item.id === selectedSampleId }"
                        type="button"
                        @click="selectPreviewSample(item.id)">
                        <span
                          class="sample-level"
                          :class="levelClass(item.level)">{{ item.level }}</span>
                        <span class="sample-picker-main">
                          <span class="sample-picker-title">{{ item.title }}</span>
                          <span class="sample-picker-meta">{{ item.id }} · {{ item.status }}</span>
                        </span>
                      </button>
                    </div>
                    <p
                      v-else
                      class="sample-picker-empty">
                      {{ t('没有匹配的风险单') }}
                    </p>
                    <p
                      v-if="previewSampleHasMore"
                      class="sample-picker-more">
                      {{ t('还有更多结果，请继续输入关键词') }}
                    </p>
                  </div>
                </template>
              </bk-popover>
              <bk-button
                class="test-send"
                @click="handleTestSend">
                {{ t('发送测试通知') }}
              </bk-button>
            </div>
          </div>
          <div
            v-if="previewEmpty"
            class="preview-empty">
            <bk-exception
              scene="part"
              type="empty">
              <p class="preview-empty-title">{{ t('当前策略还没有产生风险') }}</p>
              <p class="preview-empty-desc">{{ t('产生后即可在这里预览真实通知效果') }}</p>
            </bk-exception>
          </div>
          <div
            v-else-if="channel === 'wecom'"
            class="preview-card">
            <div class="preview-logo">
              <img
                alt=""
                height="20"
                :src="auditLogo"
                width="20">
            </div>
            <div class="message-card">
              <p
                v-for="(piece, index) in previewPieces.filter(item => item.type === 'title')"
                :key="`title-${index}`"
                class="message-title">
                {{ piece.value }}
              </p>
              <div
                v-for="(piece, index) in previewPieces.filter(item => item.type === 'field')"
                :key="`field-${index}`"
                class="message-field">
                <span class="field-label">{{ piece.label }}</span>
                <span :class="fieldValueClass(piece)">{{ piece.value }}</span>
              </div>
              <p
                v-for="(piece, index) in previewPieces.filter(item => item.type === 'text')"
                :key="`text-${index}`"
                class="message-text">
                {{ piece.value }}
              </p>
              <div
                v-if="previewPieces.some(item => item.type === 'action')"
                class="message-action">
                <a
                  class="detail-button"
                  :href="previewRiskDetailHref"
                  rel="noopener noreferrer"
                  target="_blank">
                  {{ previewPieces.find(item => item.type === 'action')?.label }}
                </a>
              </div>
            </div>
          </div>
          <div
            v-else-if="channel === 'mail'"
            class="mail-preview">
            <p class="mail-preview-subject">{{ renderedSubject }}</p>
            <div class="mail-divider" />
            <template
              v-for="(line, index) in mailLines"
              :key="index">
              <p
                v-if="line.kind === 'title'"
                class="mail-title">
                {{ line.text }}
              </p>
              <p
                v-else-if="line.kind === 'section'"
                class="mail-section">
                {{ line.text }}
              </p>
              <p
                v-else-if="line.kind === 'field'"
                class="mail-field">
                <span>{{ line.label }}：</span>
                <span :class="line.label === '风险等级' ? levelClass(line.value) : ''">{{ line.value }}</span>
              </p>
              <a
                v-else-if="line.kind === 'link'"
                class="mail-link"
                :href="previewRiskDetailHref"
                rel="noopener noreferrer"
                target="_blank">
                {{ line.text }}
              </a>
              <p
                v-else-if="line.kind === 'footer'"
                class="mail-footer">
                {{ line.text }}
              </p>
              <p
                v-else
                class="mail-text">
                {{ line.text }}
              </p>
            </template>
          </div>
          <div
            v-else-if="channel === 'sms'"
            class="sms-preview">
            <p class="sms-number">1069 0000 8866</p>
            <p class="sms-meta">{{ t('短信 · 今天 09:43') }}</p>
            <p class="sms-bubble">{{ renderedBody }}</p>
          </div>
          <div
            v-else
            class="voice-preview">
            <div class="voice-head">
              <span class="voice-badge">
                <img
                  alt=""
                  height="18"
                  :src="channelIcon('voice')"
                  width="18">
              </span>
              <div>
                <p class="voice-name">{{ t('蓝鲸审计中心 · 语音来电') }}</p>
                <p class="voice-sub">{{ t('接通后播报，未接听时按语音顺序呼叫下一位') }}</p>
              </div>
            </div>
            <p class="voice-script">「{{ renderedBody }}」</p>
            <button
              class="voice-listen"
              type="button"
              @click="handlePreviewListen">
              <audit-icon
                class="play-icon"
                type="play-fill" />
              {{ t('试听播报') }}
            </button>
          </div>
        </div>
      </div>
      <div
        v-if="showRestoreAction"
        class="restore-row">
        <div class="restore-slot">
          <bk-button
            class="preview-restore"
            text
            theme="primary"
            @click="handleRestoreClick">
            <audit-icon
              class="preview-restore-icon"
              type="redo" />
            {{ restoreLabel }}
          </bk-button>
        </div>
      </div>
      <div
        v-if="mode === 'edit' && !channelTabs"
        class="editor-actions">
        <bk-button
          theme="primary"
          @click="handleSave">
          {{ t('保存') }}
        </bk-button>
        <bk-button @click="handleCancel">
          {{ t('取消') }}
        </bk-button>
      </div>
    </div>
    <div
      v-if="channelTabs && mode === 'edit'"
      class="channel-tab-footer">
      <bk-button
        class="channel-tab-action"
        theme="primary"
        @click="handleSave">
        {{ t('保存') }}
      </bk-button>
      <bk-button
        class="channel-tab-action"
        @click="handleCancel">
        {{ t('取消') }}
      </bk-button>
    </div>
    <bk-dialog
      v-model:is-show="testVisible"
      class="test-send-dialog"
      :quick-close="false"
      :title="t('发送企业微信测试通知')"
      width="640">
      <bk-alert
        :show-icon="true"
        theme="info"
        :title="t('按当前企业微信预览发送测试消息，不影响正式通知。')" />
      <bk-form
        ref="testFormRef"
        class="test-form"
        form-type="vertical"
        :model="testForm"
        :rules="testRules">
        <bk-form-item :label="t('发送方式')">
          <bk-radio-group
            v-model="sendMethod"
            class="test-methods"
            :with-validate="false">
            <bk-radio label="wecom">{{ t('企业微信') }}</bk-radio>
            <bk-radio label="group">{{ t('绑定已有群') }}</bk-radio>
            <span
              v-bk-tooltips="{ content: t('功能开发中') }">
              <bk-radio
                disabled
                label="pull">{{ t('一键拉群') }}</bk-radio>
            </span>
          </bk-radio-group>
        </bk-form-item>
        <bk-form-item
          v-if="sendMethod === 'wecom'"
          :label="t('通知对象')"
          property="receivers"
          required>
          <div class="receiver-field">
            <audit-user-selector-tenant
              v-model="testForm.receivers"
              allow-create
              multiple
              :placeholder="t('请选择')" />
            <angle-down class="receiver-angle" />
          </div>
        </bk-form-item>
        <template v-else>
          <bk-form-item
            :label="t('机器人 Key')"
            property="robotKey"
            required>
            <bk-input
              v-model="testForm.robotKey"
              :placeholder="t('请输入机器人 Key')"
              :with-validate="false" />
          </bk-form-item>
          <bk-form-item
            :label="t('群 ID')"
            property="groupIds"
            required>
            <bk-input
              v-model="testForm.groupIds"
              :placeholder="t('多个群 ID 用逗号分隔，例如：wrkSFfCgAAx2Lq8mJk0dPa31, wrkSFfCgAA9fXz1qL0n3TzS7')"
              :with-validate="false" />
          </bk-form-item>
        </template>
      </bk-form>
      <template #footer>
        <bk-button
          theme="primary"
          @click="submitTestSend">
          {{ t('发送') }}
        </bk-button>
        <bk-button
          class="bk-dialog-cancel"
          @click="testVisible = false">
          {{ t('取消') }}
        </bk-button>
      </template>
    </bk-dialog>
  </div>
</template>
<script setup lang="ts">
  import {
    computed,
    nextTick,
    onBeforeUnmount,
    onMounted,
    reactive,
    ref,
    watch,
  } from 'vue';
  import { useI18n } from 'vue-i18n';
  import { useRouter } from 'vue-router';
  import AngleDown from 'bkui-vue/lib/icon/angle-down';

  import useMessage from '@hooks/use-message';

  import { openAuditConfirm } from '@utils/assist/audit-confirm';
  import getAssetsFile from '@utils/getAssetsFile';

  import VariablePopover from '@views/strategy-manage/strategy-create/components/step-bksec/variable-popover.vue';
  import type { VariableGroup } from '@views/strategy-manage/strategy-create/components/step-bksec/variable-groups';

  import {
    type ChannelContent,
    type NoticeChannel,
    type NoticeTemplateMap,
    type PreviewRiskSample,
    cloneTemplates,
    createBuiltinTemplates,
    findNoticeType,
    noticeChannels,
    noticeTypes,
    previewJumpRiskId,
    previewRiskPageSize,
    previewRiskSamples,
    buildPreviewSampleValues,
  } from './catalog';
  import {
    noticeEventInsertText,
    type TemplateEventField,
  } from './cite-aggregate';
  import {
    type PreviewPiece,
    parsePreview,
    renderTemplate,
    smsBilling,
    textLength,
    unknownVariables,
    voiceSeconds,
  } from './render';

  interface Props {
    mode: 'edit' | 'preview';
    modelValue: NoticeTemplateMap;
    noticeType: string;
    allowTypeSwitch?: boolean;
    /** 策略侧滑：只展示当前渠道，用标签切换，不铺开全部通知类型 */
    channelTabs?: boolean;
    /** 当前策略还没有风险时，预览区只展示空态，不出现策略选择 */
    previewEmpty?: boolean;
    showRestoreDefault?: boolean;
    /** 策略侧模板：传入后展示风险字段和事件字段，事件字段带聚合 */
    citeEventFields?: TemplateEventField[];
  }
  interface Emits {
    (event: 'update:modelValue', value: NoticeTemplateMap): void;
    (event: 'update:noticeType', value: string): void;
    (event: 'update:dirty', value: boolean): void;
    (event: 'request-edit'): void;
    (event: 'request-preview'): void;
    (event: 'restore-default'): void;
  }

  const router = useRouter();
  const props = withDefaults(defineProps<Props>(), {
    allowTypeSwitch: true,
    channelTabs: false,
    previewEmpty: false,
    showRestoreDefault: false,
    citeEventFields: undefined,
  });
  const emit = defineEmits<Emits>();
  const { t } = useI18n();
  const { messageSuccess, messageError, messageWarn } = useMessage();
  const restoreLabel = computed(() => (
    props.channelTabs ? t('恢复平台默认') : t('恢复内置文案')
  ));
  const channel = ref<NoticeChannel>('wecom');
  const testVisible = ref(false);
  const sendMethod = ref<'wecom' | 'group'>('wecom');
  const testForm = reactive({
    receivers: [] as string[],
    robotKey: '',
    groupIds: '',
  });
  const testFormRef = ref<{ validate: () => Promise<unknown>; clearValidate: () => void }>();
  const testRules = {
    receivers: [{
      validator: (value: string[]) => sendMethod.value !== 'wecom' || value.length > 0,
      message: t('请选择通知对象'),
      trigger: 'change',
    }],
    robotKey: [{
      validator: (value: string) => sendMethod.value !== 'group' || Boolean(value?.trim()),
      message: t('请输入机器人 Key'),
      trigger: 'blur',
    }],
    groupIds: [{
      validator: (value: string) => sendMethod.value !== 'group' || Boolean(value?.trim()),
      message: t('请输入群 ID'),
      trigger: 'blur',
    }],
  };
  const dirty = ref(false);
  const errorText = ref('');
  const editorFull = ref(false);
  const bodyRef = ref<HTMLTextAreaElement>();
  const buffer = reactive<ChannelContent>({ subject: '', body: '' });
  const auditLogo = getAssetsFile('notice-logo.png');
  const toolIcon = (name: string) => getAssetsFile(`notice-${name}`);
  const formatTools = [
    { id: 'undo', icon: 'undo.svg' },
    { id: 'redo', icon: 'redo.svg' },
    { id: 'heading', icon: 'heading.svg' },
    { id: 'bold', icon: 'bold.svg' },
    { id: 'italic', icon: 'italic.svg' },
    { id: 'strike', icon: 'strike.svg' },
    { id: 'underline', icon: 'underline.svg' },
    { id: 'color', icon: 'color.svg' },
  ];
  const alignTools = [
    { id: 'align-left', icon: 'align-left.svg' },
    { id: 'align-center', icon: 'align-center.svg' },
    { id: 'align-right', icon: 'align-right.svg' },
    { id: 'quote', icon: 'quote.svg' },
    { id: 'list-ol', icon: 'list-ol.svg' },
    { id: 'list-ul', icon: 'list-ul.svg' },
  ];
  const insertTools = [
    { id: 'link', icon: 'link.svg' },
    { id: 'image', icon: 'image.svg' },
    { id: 'code', icon: 'code.svg' },
  ];
  const history = ref<string[]>([]);
  const future = ref<string[]>([]);
  const channelIcons: Record<NoticeChannel, string> = {
    wecom: 'weixin.svg',
    mail: 'mail.svg',
    sms: 'sms.svg',
    voice: 'voice.svg',
  };
  const channelIcon = (id: NoticeChannel) => getAssetsFile(channelIcons[id]);

  const usesRichToolbar = computed(() => channel.value === 'wecom' || channel.value === 'mail');
  const currentType = computed(() => findNoticeType(props.noticeType));
  const allowed = computed(() => new Set(currentType.value.variables.map(item => item.key)));
  const committed = computed(() => props.modelValue[props.noticeType][channel.value]);
  const sourceContent = computed(() => (props.mode === 'edit' ? buffer : committed.value));
  const builtinContent = computed(() => createBuiltinTemplates()[props.noticeType][channel.value]);
  const differsFromBuiltin = computed(() => (
    buffer.subject !== builtinContent.value.subject
    || buffer.body !== builtinContent.value.body
  ));
  const showRestoreAction = computed(() => (
    props.mode === 'edit' && (props.channelTabs ? props.showRestoreDefault : differsFromBuiltin.value)
  ));
  const highlightParts = (text: string) => {
    const parts: Array<{ text: string; variable: boolean }> = [];
    const pattern = /\{\{[^}]+\}\}/g;
    let last = 0;
    let matched = pattern.exec(text);
    while (matched) {
      if (matched.index > last) {
        parts.push({ text: text.slice(last, matched.index), variable: false });
      }
      parts.push({ text: matched[0], variable: true });
      last = matched.index + matched[0].length;
      matched = pattern.exec(text);
    }
    if (last < text.length) {
      parts.push({ text: text.slice(last), variable: false });
    }
    return parts;
  };
  const sourceParts = computed(() => highlightParts(sourceContent.value.body));
  const mailSections = new Set(['风险信息', '风险危害', '处理指引']);
  const mailSourceLines = computed(() => sourceContent.value.body.split('\n')
    .filter(line => line.trim())
    .map((line) => {
      const trimmed = line.trim();
      let kind = 'text';
      if (mailSections.has(trimmed)) {
        kind = 'section';
      } else if (trimmed.startsWith('查看')) {
        kind = 'link';
      } else if (trimmed.startsWith('本邮件')) {
        kind = 'footer';
      }
      return { kind, parts: highlightParts(line) };
    }));
  const strategyCite = computed(() => props.citeEventFields !== undefined);
  const citePopoverWidth = computed(() => 600);
  const citePopoverOpen = ref(false);
  let citePopoverObserver: MutationObserver | null = null;
  const stopCitePopoverWatch = () => {
    citePopoverObserver?.disconnect();
    citePopoverObserver = null;
  };
  const keepCitePopoverInSlider = () => {
    if (!strategyCite.value || !citePopoverOpen.value) return;
    const pop = document.querySelector('.notice-var-popover.visible') as HTMLElement | null;
    const slider = document.querySelector('.notice-template-sideslider .bk-modal-content') as HTMLElement | null;
    if (!pop || !slider) return;
    const popRect = pop.getBoundingClientRect();
    const sliderRect = slider.getBoundingClientRect();
    const body = document.querySelector('.is-channel-tabs .template-body') as HTMLElement | null;
    const inset = body
      ? Number.parseFloat(getComputedStyle(body).paddingLeft) || 0
      : Number.parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--bk-theme-space-40')) || 0;
    const minLeft = sliderRect.left + inset;
    let dx = 0;
    if (popRect.left < minLeft) {
      dx = minLeft - popRect.left;
    }
    if (popRect.right + dx > sliderRect.right) {
      dx -= popRect.right + dx - sliderRect.right;
    }
    if (!dx) return;
    const transform = getComputedStyle(pop).transform;
    const matrix = transform === 'none' ? new DOMMatrixReadOnly() : new DOMMatrixReadOnly(transform);
    pop.style.transform = `translate3d(${matrix.m41 + dx}px, ${matrix.m42}px, 0)`;
  };
  const watchCitePopoverPosition = () => {
    stopCitePopoverWatch();
    const pop = document.querySelector('.notice-var-popover.visible') as HTMLElement | null;
    if (!pop) return;
    citePopoverObserver = new MutationObserver(() => {
      keepCitePopoverInSlider();
    });
    citePopoverObserver.observe(pop, {
      attributes: true,
      attributeFilter: ['style'],
    });
  };
  const handleCitePopoverShow = () => {
    citePopoverOpen.value = true;
    nextTick(() => {
      watchCitePopoverPosition();
      keepCitePopoverInSlider();
      requestAnimationFrame(keepCitePopoverInSlider);
    });
  };
  const handleCitePopoverHidden = () => {
    citePopoverOpen.value = false;
    stopCitePopoverWatch();
  };
  const citeAggregationPreset = computed(() => (strategyCite.value ? 'notice' : 'api'));
  const variableGroups = computed<VariableGroup[]>(() => {
    if (!strategyCite.value) {
      return [{
        key: 'risk',
        label: '可用变量',
        showSample: true,
        items: currentType.value.variables.map(item => ({
          token: item.key,
          label: t(item.label),
          sample: selectedSampleValues.value[item.key] || '',
          insertText: `{{${item.key}}}`,
          showSample: true,
        })),
      }];
    }
    return [
      {
        key: 'risk',
        label: '风险字段',
        showSample: true,
        items: currentType.value.variables.map(item => ({
          token: item.key,
          label: t(item.label),
          sample: '',
          insertText: `{{${item.key}}}`,
          showSample: true,
        })),
      },
      {
        key: 'event',
        label: '事件字段',
        showAggregate: true,
        showSample: true,
        items: (props.citeEventFields || []).map(item => ({
          token: `event.${item.fieldName}`,
          label: item.label,
          sample: '',
          insertText: noticeEventInsertText(item.fieldName),
          fieldType: item.fieldType,
          showAggregate: true,
          showSample: true,
        })),
      },
    ];
  });
  const samplePickerRef = ref<{ hide?: () => void }>();
  const sampleKeyword = ref('');
  const selectedSampleId = ref(previewRiskSamples[0]?.id || '');
  const selectedSample = computed(() => (
    previewRiskSamples.find(item => item.id === selectedSampleId.value)
    || previewRiskSamples[0] as PreviewRiskSample
  ));
  const selectedSampleValues = computed(() => buildPreviewSampleValues(selectedSample.value));
  const matchedPreviewSamples = computed(() => {
    const keyword = sampleKeyword.value.trim().toLowerCase();
    if (!keyword) {
      return previewRiskSamples;
    }
    return previewRiskSamples.filter(item => (
      item.id.toLowerCase().includes(keyword) || item.title.toLowerCase().includes(keyword)
    ));
  });
  const visiblePreviewSamples = computed(() => {
    if (sampleKeyword.value.trim()) {
      return matchedPreviewSamples.value;
    }
    return matchedPreviewSamples.value.slice(0, previewRiskPageSize);
  });
  const previewSampleHasMore = computed(() => (
    !sampleKeyword.value.trim() && matchedPreviewSamples.value.length > previewRiskPageSize
  ));
  const selectPreviewSample = (id: string) => {
    selectedSampleId.value = id;
    samplePickerRef.value?.hide?.();
  };
  const previewRiskDetailHref = computed(() => router.resolve({
    name: 'riskManageDetail',
    params: { riskId: previewJumpRiskId },
  }).href);
  const subjectParts = computed(() => highlightParts(sourceContent.value.subject));
  const renderedBody = computed(() => renderTemplate(
    sourceContent.value.body,
    selectedSampleValues.value,
    allowed.value,
  ));
  const renderedSubject = computed(() => renderTemplate(
    sourceContent.value.subject,
    selectedSampleValues.value,
    allowed.value,
  ));
  const previewPieces = computed(() => parsePreview(renderedBody.value));
  const levelClass = (value: string) => {
    if (value === '高') {
      return 'level-high';
    }
    if (value === '低') {
      return 'level-low';
    }
    if (value === '中') {
      return 'level-mid';
    }
    return '';
  };
  const wecomColorClass = (color: string) => {
    if (color === 'warning') {
      return 'wecom-warning';
    }
    if (color === 'info') {
      return 'wecom-info';
    }
    if (color === 'comment') {
      return 'wecom-comment';
    }
    return '';
  };

  /** 风险等级按样例值上色；其余字段沿用模板 font color */
  const fieldValueClass = (piece: PreviewPiece) => {
    if (piece.label === '风险等级：') {
      return levelClass(piece.value);
    }
    return wecomColorClass(piece.color);
  };
  const mailLines = computed(() => {
    const sections = new Set(['风险信息', '风险危害', '处理指引']);
    return renderedBody.value.split('\n').filter(line => line.trim())
      .map((line, index) => {
        const text = line.replace(/^[•·]\s*/, '');
        if (sections.has(text)) {
          return { kind: 'section', text, label: '', value: '' };
        }
        if (text.startsWith('查看')) {
          return { kind: 'link', text, label: '', value: '' };
        }
        if (text.startsWith('本邮件')) {
          return { kind: 'footer', text, label: '', value: '' };
        }
        const splitAt = text.indexOf('：');
        if (splitAt > 0) {
          return {
            kind: 'field',
            text,
            label: text.slice(0, splitAt),
            value: text.slice(splitAt + 1),
          };
        }
        return {
          kind: index === 0 ? 'title' : 'text',
          text,
          label: '',
          value: '',
        };
      });
  });
  const channelAlert = computed(() => {
    if (channel.value === 'mail') {
      return t('正文为富文本，发送为 HTML 邮件');
    }
    if (channel.value === 'sms') {
      return t('纯文本，不支持格式与链接；70 字以内为 1 条，超出按 67 字 / 条拆分计费');
    }
    if (channel.value === 'voice') {
      return t('纯文本，通过语音合成播报；链接不会被播报，建议控制在 20 秒以内');
    }
    return t('企业微信消息，绑定已有的群即可共享该模板。支持企业微信 Markdown。使用详情请参考');
  });
  const counterText = computed(() => {
    if (channel.value === 'sms') {
      const billing = smsBilling(renderedBody.value);
      return t('示例渲染 {length} 字 · 计 {segments} 条短信', billing);
    }
    if (channel.value === 'voice') {
      return t('示例播报约 {seconds} 秒', { seconds: voiceSeconds(renderedBody.value) });
    }
    if (channel.value === 'wecom') {
      return t('示例渲染 {length} / 2048 字符', { length: textLength(renderedBody.value) });
    }
    return '';
  });

  const copyCommitted = () => {
    buffer.subject = committed.value.subject;
    buffer.body = committed.value.body;
    dirty.value = false;
    errorText.value = '';
    emit('update:dirty', false);
  };

  const resizeBodyInput = () => {
    const el = bodyRef.value;
    if (!el) {
      return;
    }
    el.style.height = 'auto';
    el.style.height = `${el.scrollHeight}px`;
  };

  watch(() => [props.noticeType, channel.value, props.mode], () => {
    copyCommitted();
    nextTick(resizeBodyInput);
  }, { immediate: true });

  watch(() => buffer.body, () => {
    nextTick(resizeBodyInput);
  });

  const markDirty = () => {
    dirty.value = true;
    emit('update:dirty', true);
  };

  const handleBodyInput = () => {
    markDirty();
    resizeBodyInput();
  };

  const confirmIfDirty = async () => {
    if (!dirty.value) {
      return true;
    }
    const { changeConfirm } = await import('@utils/assist');
    const previous = window.changeConfirm;
    window.changeConfirm = true;
    try {
      await changeConfirm();
      return true;
    } catch {
      return false;
    } finally {
      window.changeConfirm = previous;
    }
  };

  const handleTypeChange = async (value: string) => {
    if (value === props.noticeType) {
      return;
    }
    if (!await confirmIfDirty()) {
      return;
    }
    emit('update:noticeType', value);
    emit('request-preview');
  };

  const handleChannelChange = async (value: NoticeChannel) => {
    if (value === channel.value) {
      return;
    }
    if (!await confirmIfDirty()) {
      return;
    }
    channel.value = value;
    if (!props.channelTabs) {
      emit('request-preview');
    }
  };

  const remember = () => {
    history.value.push(buffer.body);
    if (history.value.length > 50) {
      history.value.shift();
    }
    future.value = [];
  };

  const writeBody = (next: string, cursor: number) => {
    remember();
    buffer.body = next;
    markDirty();
    requestAnimationFrame(() => {
      resizeBodyInput();
      bodyRef.value?.focus();
      bodyRef.value?.setSelectionRange(cursor, cursor);
    });
  };

  const insertFromPopover = (token: string) => {
    if (!token) {
      return;
    }
    const el = bodyRef.value;
    const start = el?.selectionStart ?? buffer.body.length;
    const end = el?.selectionEnd ?? start;
    writeBody(`${buffer.body.slice(0, start)}${token}${buffer.body.slice(end)}`, start + token.length);
  };

  const wrapSelection = (before: string, after = before) => {
    const el = bodyRef.value;
    const start = el?.selectionStart ?? buffer.body.length;
    const end = el?.selectionEnd ?? start;
    const selected = buffer.body.slice(start, end);
    writeBody(
      `${buffer.body.slice(0, start)}${before}${selected}${after}${buffer.body.slice(end)}`,
      start + before.length + selected.length + after.length,
    );
  };

  const applyFormat = (id: string) => {
    if (id === 'undo') {
      const previous = history.value.pop();
      if (previous === undefined) {
        return;
      }
      future.value.push(buffer.body);
      buffer.body = previous;
      markDirty();
      return;
    }
    if (id === 'redo') {
      const next = future.value.pop();
      if (next === undefined) {
        return;
      }
      history.value.push(buffer.body);
      buffer.body = next;
      markDirty();
      return;
    }
    if (id === 'bold' || id === 'heading') {
      wrapSelection('**');
      return;
    }
    if (id === 'italic') {
      wrapSelection('*');
      return;
    }
    if (id === 'strike') {
      wrapSelection('~~');
      return;
    }
    if (id === 'underline') {
      wrapSelection('<u>', '</u>');
      return;
    }
    if (id === 'color') {
      wrapSelection('<font color="warning">', '</font>');
      return;
    }
    if (id === 'quote') {
      wrapSelection('\n> ', '');
      return;
    }
    if (id === 'list-ul') {
      wrapSelection('\n- ', '');
      return;
    }
    if (id === 'list-ol') {
      wrapSelection('\n1. ', '');
      return;
    }
    if (id === 'link') {
      wrapSelection('[', '](url)');
      return;
    }
    if (id === 'code') {
      wrapSelection('`');
      return;
    }
    if (id === 'image') {
      wrapSelection('![](', ')');
    }
  };

  const validate = () => {
    const content = `${buffer.subject}\n${buffer.body}`;
    const unknown = unknownVariables(content, allowed.value);
    if (unknown.length) {
      errorText.value = t('存在当前通知类型不可用的变量：{keys}', { keys: unknown.join('、') });
      return false;
    }
    if (!buffer.body.trim()) {
      errorText.value = t('正文不能为空');
      return false;
    }
    if (channel.value === 'mail' && !buffer.subject.trim()) {
      errorText.value = t('邮件主题不能为空');
      return false;
    }
    if (channel.value === 'wecom') {
      const length = textLength(renderTemplate(buffer.body, selectedSampleValues.value, allowed.value));
      if (length > 2048) {
        errorText.value = t('企业微信正文超过 2048 字符');
        return false;
      }
    }
    errorText.value = '';
    return true;
  };

  const handleSave = () => {
    if (!validate()) {
      return;
    }
    const next = cloneTemplates(props.modelValue);
    next[props.noticeType][channel.value] = {
      subject: buffer.subject,
      body: buffer.body,
    };
    emit('update:modelValue', next);
    dirty.value = false;
    emit('update:dirty', false);
    messageSuccess(t('已在当前页面更新，刷新后不会保留'));
    emit('request-preview');
  };

  const handleCancel = async () => {
    if (!await confirmIfDirty()) {
      return;
    }
    copyCommitted();
    emit('request-preview');
  };

  const restoreBuiltinCopy = () => {
    const builtin = createBuiltinTemplates()[props.noticeType][channel.value];
    buffer.subject = builtin.subject;
    buffer.body = builtin.body;
    const unchanged = buffer.subject === committed.value.subject && buffer.body === committed.value.body;
    dirty.value = !unchanged;
    errorText.value = '';
    emit('update:dirty', !unchanged);
    nextTick(resizeBodyInput);
  };

  const handleRestoreClick = () => {
    if (props.channelTabs) {
      emit('restore-default');
      return;
    }
    openAuditConfirm({
      kind: 'danger',
      title: t('确认恢复内置文案？'),
      description: t('恢复后，当前通知类型和渠道的编辑内容将替换为内置文案。'),
      confirmText: t('恢复内置文案'),
      cancelText: t('继续编辑'),
      onConfirm() {
        restoreBuiltinCopy();
      },
    });
  };

  const handleTestSend = () => {
    if (props.mode === 'edit' && !validate()) {
      return;
    }
    if (props.mode === 'preview') {
      const content = `${committed.value.subject}\n${committed.value.body}`;
      const unknown = unknownVariables(content, allowed.value);
      if (unknown.length || !committed.value.body.trim()) {
        messageError(t('当前模板未通过校验，测试通知未发送'));
        return;
      }
    }
    if (channel.value === 'wecom') {
      sendMethod.value = 'wecom';
      testForm.receivers = [];
      testForm.robotKey = '';
      testForm.groupIds = '';
      testVisible.value = true;
      nextTick(() => testFormRef.value?.clearValidate());
      return;
    }
    messageWarn(t('测试通知未实际发送'));
  };

  const submitTestSend = async () => {
    try {
      await testFormRef.value?.validate();
    } catch {
      return;
    }
    testVisible.value = false;
    messageWarn(t('测试通知未实际发送'));
  };

  const handlePreviewListen = () => {
    messageWarn(t('试听未实际播报'));
  };

  onMounted(() => {
    window.addEventListener('resize', keepCitePopoverInSlider);
  });
  onBeforeUnmount(() => {
    window.removeEventListener('resize', keepCitePopoverInSlider);
    stopCitePopoverWatch();
  });

  defineExpose({
    revert: copyCommitted,
    confirmIfDirty,
    isDirty: () => dirty.value,
  });
</script>
<style lang="postcss" scoped>
  .notification-template {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-16);
    padding: 0;
  }

  .notification-template.is-channel-tabs {
    gap: var(--bk-theme-space-24);
    height: 100%;
    background: var(--bk-theme-surface-default);
    overflow: hidden;
  }

  .channel-tab-bar {
    display: flex;
    flex-shrink: 0;
    gap: var(--bk-theme-space-8);
    align-items: flex-end;
    width: 100%;
    padding: var(--bk-theme-space-16) 0 0 var(--bk-theme-space-24);
    background: var(--bk-theme-surface-muted);
  }

  .channel-tab {
    position: relative;
    display: inline-flex;
    gap: var(--bk-theme-space-4);
    align-items: center;
    justify-content: center;
    height: 42px;
    padding: 5px var(--bk-theme-space-24);
    font-size: var(--bk-theme-font-size-base);
    line-height: var(--bk-theme-line-height-base);
    color: var(--bk-theme-text-default);
    cursor: pointer;
    background: var(--bk-theme-color-neutral-7);
    border: 0;
    border-radius: var(--bk-theme-tab-radius) var(--bk-theme-tab-radius) 0 0;
  }

  .channel-tab.active {
    z-index: 1;
    color: var(--bk-theme-color-brand-2);
    background: var(--bk-theme-surface-default);
    filter: drop-shadow(2px -2px 3px rgb(0 0 0 / 8%));
  }

  .channel-tab img {
    display: block;
    width: 16px;
    height: 16px;
  }

  .is-channel-tabs .template-body {
    flex: 1;
    gap: var(--bk-theme-space-16);
    align-items: stretch;
    min-height: 0;
    padding: 0 var(--bk-theme-space-40) var(--bk-theme-space-16);
    overflow: auto;
  }

  .is-channel-tabs .editor-layout {
    flex: none;
    align-items: stretch;
    height: auto;
  }

  .is-channel-tabs .source-column,
  .is-channel-tabs .preview-pane {
    height: auto;
  }

  .is-channel-tabs .source-box,
  .is-channel-tabs .preview-card,
  .is-channel-tabs .mail-preview,
  .is-channel-tabs .sms-preview,
  .is-channel-tabs .voice-preview,
  .is-channel-tabs .preview-empty {
    flex: 1;
  }

  .is-channel-tabs .body-input {
    overflow: hidden;
  }

  .is-channel-tabs .source-text,
  .is-channel-tabs .mail-source,
  .is-channel-tabs .preview-card,
  .is-channel-tabs .mail-preview,
  .is-channel-tabs .sms-preview,
  .is-channel-tabs .voice-preview,
  .is-channel-tabs .preview-empty {
    overflow: visible;
  }

  .is-channel-tabs .preview-card,
  .is-channel-tabs .mail-preview {
    background: var(--bk-theme-surface-subtle);
  }

  .is-channel-tabs .sms-preview {
    gap: var(--bk-theme-space-12);
    background: var(--bk-theme-surface-subtle);
  }

  .channel-tab-footer {
    display: flex;
    flex-shrink: 0;
    gap: var(--bk-theme-space-8);
    align-items: center;
    width: 100%;
    padding: var(--bk-theme-space-8) var(--bk-theme-space-40);
    background: var(--bk-theme-sideslider-footer-bg);
    box-shadow: 0 -4px 3px rgb(0 0 0 / 8%);
  }

  .preview-title-row {
    display: flex;
    gap: var(--bk-theme-space-8);
    align-items: center;
    justify-content: space-between;
  }

  .restore-row {
    display: flex;
    flex-shrink: 0;
    gap: var(--bk-theme-space-16);
  }

  .restore-slot {
    display: flex;
    flex: 1;
    justify-content: flex-end;
    min-width: 0;
  }

  .restore-row::after {
    flex-shrink: 0;
    width: 400px;
    content: '';
  }

  .preview-restore {
    flex-shrink: 0;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);

    :deep(.bk-button-text) {
      gap: var(--bk-theme-space-4);
    }
  }

  .preview-restore-icon {
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
  }

  .channel-tab-action {
    width: 88px;
  }

  .template-head,
  .head-main,
  .channel-switch,
  .source-toolbar,
  .editor-actions,
  .preview-toolbar,
  .subject-row,
  .message-field {
    display: flex;
    align-items: center;
  }

  .template-head {
    justify-content: space-between;
    gap: var(--bk-theme-space-16);
  }

  .head-main {
    flex-wrap: nowrap;
    gap: var(--bk-theme-space-32);
    min-width: 0;
  }

  .type-field {
    display: flex;
    flex-shrink: 0;
    gap: var(--bk-theme-space-12);
    align-items: center;
    width: 268px;
    height: 32px;
  }

  .type-label {
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
    white-space: nowrap;
  }

  .type-select {
    flex: 1;
    min-width: 0;
  }

  .type-meta {
    display: flex;
    gap: var(--bk-theme-space-40);
    align-items: center;
    min-width: 0;
  }

  .meta {
    display: flex;
    gap: var(--bk-theme-space-8);
    align-items: center;
    white-space: nowrap;
  }

  .field,
  .meta,
  .updater,
  .counter,
  .wecom-alert,
  .sample-select,
  .message-text,
  .field-label {
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
  }

  .meta-label,
  .updater,
  .counter,
  .field-label {
    color: var(--bk-theme-text-weak);
  }

  .meta-label {
    color: var(--bk-theme-text-default);
  }

  .meta-value {
    color: var(--bk-theme-text-strong);
  }

  .message-text {
    color: var(--bk-theme-text-default);
  }

  .template-body {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-16);
  }

  .channel-switch {
    width: fit-content;
    height: 32px;
    padding: 4px;
    background: var(--bk-theme-surface-soft);
    border-radius: var(--bk-theme-radius-6);
  }

  .channel-switch button {
    display: inline-flex;
    gap: 4px;
    align-items: center;
    height: 24px;
    padding: 0 var(--bk-theme-space-12);
    font-size: var(--bk-theme-font-size-sm);
    color: var(--bk-theme-text-default);
    background: transparent;
    border: 0;
    border-radius: var(--bk-theme-radius-6);
  }

  .channel-switch button.active {
    color: var(--bk-theme-color-brand-2);
    background: var(--bk-theme-surface-default);
    box-shadow: var(--bk-theme-shadow-dropdown);
  }

  .alert-copy {
    display: inline-flex;
    gap: var(--bk-theme-space-8);
    align-items: center;
  }

  .alert-link {
    color: var(--bk-theme-color-brand-2);
  }

  .editor-layout {
    display: flex;
    gap: var(--bk-theme-space-16);
    align-items: stretch;
  }

  .source-column {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: var(--bk-theme-space-12);
    min-width: 0;
  }

  .field-caption {
    font-size: var(--bk-theme-font-size-sm);
    font-weight: var(--bk-theme-font-weight-bold);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-strong);
  }

  .mail-subject {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-8);
  }

  .subject-readonly {
    min-height: 32px;
    padding: 5px var(--bk-theme-space-12);
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    background: var(--bk-theme-surface-subtle);
    border: 1px solid var(--bk-theme-border-strong);
    border-radius: var(--bk-theme-radius-6);
  }

  .source-box {
    position: relative;
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: var(--bk-theme-space-12);
    min-width: 0;
    padding: var(--bk-theme-space-12);
    background: var(--bk-theme-surface-subtle);
    border: 1px solid var(--bk-theme-border-weak);
    border-radius: var(--bk-theme-card-radius);
  }

  .source-toolbar,
  .subject-row,
  .editor-actions,
  .preview-toolbar {
    gap: var(--bk-theme-space-8);
  }

  .source-toolbar {
    justify-content: flex-end;
  }

  .edit-entry {
    position: absolute;
    top: 12px;
    right: 12px;
    min-width: 48px;
    height: 26px;
    padding: 0 12px;
    font-size: var(--bk-theme-font-size-sm);
    line-height: 20px;
    color: var(--bk-theme-color-brand-2);
    cursor: pointer;
    background: var(--bk-theme-surface-default);
    border: 1px solid var(--bk-theme-color-brand-2);
    border-radius: var(--bk-theme-radius-6);
  }

  .source-box.is-editing,
  .source-box.is-editor {
    background: var(--bk-theme-surface-default);
  }

  .source-box.is-editor {
    gap: 0;
    padding: 0;
    border-color: var(--bk-theme-border-weak);
    border-radius: var(--bk-theme-radius-8);
  }

  .source-box.is-full {
    position: fixed;
    top: 0;
    left: 0;
    z-index: 2000;
    width: 100vw;
    height: 100vh;
    border-radius: 0;
  }

  .source-box.is-full .body-input,
  .source-box.is-full .source-text,
  .source-box.is-full .mail-source {
    width: 100%;
    min-height: calc(100vh - 120px);
  }

  .rich-toolbar,
  .source-toolbar {
    position: relative;
  }

  .rich-toolbar {
    position: relative;
    min-height: 40px;
    padding: 12px 132px 12px 16px;
    border-bottom: 1px solid var(--bk-theme-border-default);
  }

  .tool-icons {
    display: flex;
    flex-wrap: wrap;
    gap: 16px;
    align-items: center;
  }

  .tool-icons button,
  .tool-full {
    display: inline-flex;
    flex-shrink: 0;
    align-items: center;
    justify-content: center;
    width: 16px;
    height: 16px;
    padding: 0;
    cursor: pointer;
    background: transparent;
    border: 0;
  }

  .tool-icons button img,
  .tool-full img {
    display: block;
    width: auto;
    max-width: 16px;
    height: auto;
    max-height: 16px;
  }

  .tool-side {
    position: absolute;
    top: 8px;
    right: 15px;
    display: flex;
    gap: 16px;
    align-items: center;
  }

  .cite-entry {
    display: inline-flex;
    flex-shrink: 0;
    gap: 6px;
    align-items: center;
    padding: 0;
    font-size: var(--bk-theme-font-size-sm);
    font-weight: var(--bk-theme-font-weight-regular);
    line-height: 20px;
    color: var(--bk-theme-color-brand-2);
    white-space: nowrap;
    cursor: pointer;
    background: transparent;
    border: 0;
  }

  .cite-icon {
    font-size: 16px;
    line-height: 16px;
  }

  .cite-popover {
    display: inline-flex;
  }

  .tool-split {
    flex-shrink: 0;
    width: 1px;
    height: 16px;
    background: var(--bk-theme-border-default);
  }

  .mail-source {
    display: flex;
    flex-direction: column;
    gap: 4px;
    min-height: 240px;
    padding-right: 64px;
    overflow: visible;
    font-family: var(--bk-theme-font-family);
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
  }

  .mail-source p {
    margin: 0;
  }

  .mail-source-section {
    margin-top: 4px;
    font-weight: var(--bk-theme-font-weight-bold);
    color: var(--bk-theme-text-strong);
  }

  .mail-source-link {
    color: var(--bk-theme-color-brand-2);
  }

  .mail-source-footer {
    color: var(--bk-theme-text-weak);
  }

  .body-input {
    flex: 1;
    width: 100%;
    min-height: 280px;
    padding: 12px 16px;
    overflow: hidden;
    font-family: var(--bk-theme-font-family);
    font-size: var(--bk-theme-font-size-sm);
    line-height: 20px;
    color: var(--bk-theme-text-default);
    resize: none;
    background: transparent;
    border: 0;
    outline: none;
    field-sizing: content;
  }

  .source-text {
    min-height: 240px;
    padding-right: 64px;
    margin: 0;
    overflow: visible;
    font-family: var(--bk-theme-font-family);
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
    white-space: pre-wrap;
  }

  .variable {
    color: var(--bk-theme-color-brand-2);
  }

  .counter,
  .error-text {
    margin: 0;
  }

  .counter {
    margin-top: auto;
    font-size: var(--bk-theme-font-size-mini);
    line-height: 16px;
  }

  .error-text {
    color: var(--audit-danger-02);
  }

  .preview-pane {
    display: flex;
    flex-direction: column;
    flex-shrink: 0;
    gap: var(--bk-theme-space-12);
    width: 400px;
    overflow: visible;
  }

  .preview-empty {
    display: flex;
    flex: 1;
    align-items: flex-start;
    justify-content: center;
    min-height: 0;
    padding: 64px var(--bk-theme-space-16);
    background: var(--bk-theme-surface-subtle);
    border: 1px solid var(--bk-theme-border-weak);
    border-radius: var(--bk-theme-card-radius);
  }

  .preview-empty :deep(.bk-exception) {
    width: 220px;
  }

  .preview-empty-title,
  .preview-empty-desc {
    margin: 0;
    text-align: center;
  }

  .preview-empty-title {
    font-size: var(--bk-theme-font-size-base);
    line-height: var(--bk-theme-line-height-base);
    color: var(--bk-theme-text-strong);
  }

  .preview-empty-desc {
    margin-top: var(--bk-theme-space-8);
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
  }

  .preview-head {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-12);
    align-items: stretch;
  }

  .preview-head .preview-title-row {
    width: 100%;
  }

  .preview-head .preview-toolbar {
    width: 100%;
  }

  .sample-text {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .preview-title,
  .message-title {
    margin: 0;
    font-size: var(--bk-theme-font-size-base);
    font-weight: var(--bk-theme-font-weight-bold);
    line-height: var(--bk-theme-line-height-base);
    color: var(--bk-theme-text-strong);
  }

  .preview-toolbar :deep(.bk-popover) {
    flex: 1;
    min-width: 0;
  }

  .sample-select {
    position: relative;
    display: flex;
    align-items: center;
    width: 100%;
    min-width: 0;
    height: 32px;
    padding: 0 28px 0 8px;
    overflow: hidden;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-default);
    text-align: left;
    cursor: pointer;
    background: var(--bk-theme-surface-default);
    border: 1px solid var(--bk-theme-border-strong);
    border-radius: var(--bk-theme-radius-6);
  }

  .sample-select::after {
    position: absolute;
    top: 12px;
    right: 10px;
    width: 6px;
    height: 6px;
    content: '';
    border-right: 1px solid var(--bk-theme-text-weak);
    border-bottom: 1px solid var(--bk-theme-text-weak);
    transform: rotate(45deg);
  }

  .sample-picker {
    display: flex;
    flex-direction: column;
    gap: var(--bk-theme-space-8);
  }

  .sample-picker-list {
    display: flex;
    flex-direction: column;
    max-height: 320px;
    overflow: auto;
  }

  @supports not selector(::-webkit-scrollbar) {
    .sample-picker-list {
      scrollbar-width: thin;
      scrollbar-color: var(--bk-theme-border-weak) transparent;
    }
  }

  .sample-picker-list::-webkit-scrollbar {
    width: 4px;
    height: 4px;
    appearance: none;
  }

  .sample-picker-list::-webkit-scrollbar-track {
    background: transparent;
  }

  .sample-picker-list::-webkit-scrollbar-thumb {
    background-color: var(--bk-theme-border-weak);
    border-radius: var(--bk-theme-radius-full);
  }

  .sample-picker-list::-webkit-scrollbar-thumb:hover {
    background-color: var(--bk-theme-border-default);
  }

  .sample-picker-list::-webkit-scrollbar-button,
  .sample-picker-list::-webkit-scrollbar-corner {
    display: none;
    width: 0;
    height: 0;
    background: transparent;
    appearance: none;
  }

  .sample-picker-item {
    display: flex;
    gap: var(--bk-theme-space-8);
    align-items: center;
    width: 100%;
    padding: var(--bk-theme-space-8);
    text-align: left;
    cursor: pointer;
    background: transparent;
    border: 0;
    border-radius: var(--bk-theme-radius-6);
  }

  .sample-picker-item:hover,
  .sample-picker-item.active {
    background: var(--bk-theme-fill-hover);
  }

  .sample-picker-main {
    display: flex;
    flex: 1;
    flex-direction: column;
    min-width: 0;
  }

  .sample-picker-title,
  .sample-picker-meta,
  .sample-picker-empty,
  .sample-picker-more {
    margin: 0;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
  }

  .sample-picker-title {
    overflow: hidden;
    color: var(--bk-theme-text-strong);
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .sample-picker-meta,
  .sample-picker-empty,
  .sample-picker-more {
    color: var(--bk-theme-text-weak);
  }

  .sample-picker-empty,
  .sample-picker-more {
    padding: var(--bk-theme-space-8) 0 0;
  }

  .sample-level {
    display: inline-flex;
    flex-shrink: 0;
    align-items: center;
    justify-content: center;
    height: 18px;
    padding: 0 6px;
    margin-right: 8px;
    font-size: var(--bk-theme-font-size-sm);
    line-height: 18px;
    color: var(--bk-theme-surface-default);
    background: var(--bk-theme-color-warn-2);
    border-radius: var(--bk-theme-radius-4);
  }

  .level-high,
  .message-field span.level-high {
    color: var(--bk-theme-color-danger-2);
  }

  .level-mid,
  .message-field span.level-mid {
    color: var(--bk-theme-color-warn-2);
  }

  .level-low,
  .message-field span.level-low {
    color: var(--bk-theme-color-success-1);
  }

  .sample-level.level-high,
  .sample-level.level-mid,
  .sample-level.level-low {
    color: var(--bk-theme-surface-default);
  }

  .sample-level.level-high {
    background: var(--bk-theme-color-danger-2);
  }

  .sample-level.level-low {
    background: var(--bk-theme-color-success-2);
  }

  .source-box:not(.is-editor) .body-input {
    padding: 0;
  }

  .preview-card {
    display: flex;
    flex: 1;
    gap: var(--bk-theme-space-12);
    align-items: flex-start;
    min-height: 280px;
    padding: var(--bk-theme-space-16);
    overflow: visible;
    background: var(--bk-theme-surface-subtle);
    border: 1px solid var(--bk-theme-border-weak);
    border-radius: var(--bk-theme-card-radius);
  }

  .preview-logo {
    display: flex;
    flex-shrink: 0;
    align-items: center;
    justify-content: center;
    width: 28px;
    height: 28px;
    background: var(--bk-theme-surface-default);
    border-radius: var(--bk-theme-radius-6);
    box-shadow: var(--bk-theme-shadow-dropdown);
  }

  .preview-logo img {
    width: 20px;
    height: 20px;
  }

  .message-card {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: 6px;
    align-self: flex-start;
    min-width: 0;
    padding: var(--bk-theme-space-16) var(--bk-theme-space-16) var(--bk-theme-space-12);
    background: var(--bk-theme-surface-default);
    border: 1px solid var(--bk-theme-border-weak);
    border-radius: var(--bk-theme-radius-8);
  }

  .message-field .field-label {
    color: var(--bk-theme-text-weak);
  }

  .message-field span:last-child {
    color: var(--bk-theme-text-default);
  }

  .message-field span.wecom-comment {
    color: var(--bk-theme-text-default);
  }

  .message-field span.wecom-warning {
    color: var(--bk-theme-color-warn-2);
  }

  .message-field span.wecom-info {
    color: var(--bk-theme-color-success-2);
  }

  /* 须在 last-child / wecom-* 之后，否则等级色会被盖掉 */
  .message-field span.level-high {
    color: var(--bk-theme-color-danger-2);
  }

  .message-field span.level-mid {
    color: var(--bk-theme-color-warn-2);
  }

  .message-field span.level-low {
    color: var(--bk-theme-color-success-1);
  }

  .message-field,
  .message-text {
    margin: 0;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
  }

  .message-action {
    padding-top: 6px;
    margin-top: 4px;
    border-top: 1px solid var(--bk-theme-border-weak);
  }

  .detail-button {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 100%;
    padding: 8px var(--bk-theme-space-12);
    font-size: var(--bk-theme-font-size-sm);
    color: var(--bk-theme-color-brand-2);
    text-decoration: none;
    cursor: pointer;
    background: var(--bk-theme-color-brand-7);
    border: 1px solid var(--bk-theme-color-brand-4);
    border-radius: var(--bk-theme-radius-4);
  }

  .mail-preview,
  .sms-preview {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: var(--bk-theme-space-8);
    min-height: 280px;
    padding: var(--bk-theme-space-16);
    overflow: visible;
    background: var(--bk-theme-surface-subtle);
    border: 1px solid var(--bk-theme-border-weak);
    border-radius: var(--bk-theme-card-radius);
  }

  .mail-preview-subject,
  .mail-title {
    margin: 0;
    font-size: var(--bk-theme-font-size-base);
    font-weight: var(--bk-theme-font-weight-bold);
    line-height: var(--bk-theme-line-height-base);
    color: var(--bk-theme-text-strong);
  }

  .mail-section,
  .sms-number {
    margin: 0;
    font-size: var(--bk-theme-font-size-sm);
    font-weight: var(--bk-theme-font-weight-bold);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-text-strong);
  }

  .mail-divider {
    height: 1px;
    margin: 4px 0;
    background: var(--bk-theme-border-weak);
  }

  .mail-field,
  .mail-text,
  .mail-link,
  .mail-footer,
  .sms-meta,
  .sms-bubble,
  .voice-sub,
  .voice-script {
    margin: 0;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
  }

  .mail-field,
  .mail-text {
    color: var(--bk-theme-text-default);
  }

  .mail-section {
    margin-top: 8px;
  }

  .mail-link {
    color: var(--bk-theme-color-brand-2);
    text-decoration: none;
    cursor: pointer;
  }

  .mail-footer,
  .sms-meta {
    color: var(--bk-theme-text-weak);
  }

  .sms-bubble {
    padding: var(--bk-theme-space-12);
    color: var(--bk-theme-text-default);
    background: var(--bk-theme-surface-muted);
    border-radius: var(--bk-theme-radius-8);
  }

  .voice-preview {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: var(--bk-theme-space-12);
    min-height: 280px;
    padding: var(--bk-theme-space-16);
    overflow: visible;
    color: var(--bk-theme-color-neutral-11);
    background: var(--bk-theme-color-neutral-2);
    border-radius: var(--bk-theme-radius-8);
  }

  .voice-head {
    display: flex;
    gap: var(--bk-theme-space-12);
    align-items: center;
  }

  .voice-badge {
    display: flex;
    flex-shrink: 0;
    align-items: center;
    justify-content: center;
    width: 40px;
    height: 40px;
    background: var(--bk-theme-color-success-2);
    border-radius: 50%;
  }

  .voice-badge img {
    filter: brightness(10);
  }

  .voice-preview .voice-name {
    font-size: var(--bk-theme-font-size-base);
    font-weight: var(--bk-theme-font-weight-bold);
    line-height: var(--bk-theme-line-height-base);
    color: var(--bk-theme-color-neutral-11);
  }

  .voice-preview .voice-sub {
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-color-neutral-5);
  }

  .voice-preview .voice-script {
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-color-neutral-8);
  }

  .voice-listen {
    display: inline-flex;
    gap: 6px;
    align-items: center;
    justify-content: center;
    width: 100%;
    height: 32px;
    font-size: var(--bk-theme-font-size-sm);
    line-height: var(--bk-theme-line-height-sm);
    color: var(--bk-theme-color-neutral-11);
    cursor: pointer;
    background: transparent;
    border: 1px solid var(--bk-theme-color-neutral-4);
    border-radius: var(--bk-theme-radius-6);
  }

  .play-icon {
    font-size: 12px;
    color: var(--bk-theme-color-neutral-11);
  }

  .test-form {
    margin-top: var(--bk-theme-space-24);
  }

  .test-methods {
    display: flex;
    gap: 0;
    align-items: center;
  }

  .test-methods > span {
    margin-left: var(--bk-theme-space-24);
  }

  .receiver-field {
    position: relative;
  }

  .receiver-angle {
    position: absolute;
    top: 50%;
    right: var(--bk-theme-space-8);
    display: inline-flex;
    font-size: var(--bk-theme-font-size-sm);
    color: var(--bk-theme-text-weak);
    pointer-events: none;
    transform: translateY(-50%);
  }

  .receiver-angle :deep(svg) {
    width: 12px;
    height: 12px;
  }

  .test-send-dialog :deep(.bk-dialog-title) {
    font-size: var(--bk-theme-font-size-xl);
    font-weight: var(--bk-theme-font-weight-regular);
    line-height: 28px;
    color: var(--bk-theme-text-strong);
  }

  .test-send-dialog :deep(.bk-dialog-content) {
    margin-top: 20px;
  }

  .test-send-dialog :deep(.bk-modal-close) {
    top: var(--bk-theme-space-8);
    right: var(--bk-theme-space-8);
    width: 24px;
    height: 24px;
    font-size: var(--bk-theme-font-size-lg);
  }

  .test-send-dialog :deep(.bk-alert),
  .test-send-dialog :deep(.bk-alert-title) {
    line-height: var(--bk-theme-line-height-sm);
  }

  .test-send-dialog :deep(.bk-form-label),
  .test-send-dialog :deep(.bk-radio) {
    color: var(--bk-theme-text-default);
  }

  .test-send-dialog :deep(.bk-form-item:first-child .bk-form-label) {
    margin-bottom: var(--bk-theme-space-8);
  }

  .test-send-dialog :deep(.bk-radio) {
    font-size: var(--bk-theme-font-size-base);
    line-height: var(--bk-theme-line-height-base);
  }

  .test-send-dialog :deep(.bk-radio-group .bk-radio) {
    margin-left: 0;
  }

  .test-send-dialog :deep(.bk-radio-group .bk-radio ~ .bk-radio) {
    margin-left: var(--bk-theme-space-24);
  }

  .test-send-dialog :deep(.bk-radio.is-disabled) {
    color: var(--bk-theme-text-disabled);
  }

  .test-send-dialog :deep(.bk-dialog-footer) {
    box-sizing: border-box;
    height: 48px;
    background: var(--bk-theme-surface-subtle);
    border-top: 0;
  }

  .test-send-dialog :deep(.bk-user-selector .tags-container) {
    padding-right: 28px;
  }

  .test-send-dialog :deep(.bk-user-selector .search-input::placeholder) {
    color: var(--bk-theme-text-disabled);
  }

  .test-send-dialog :deep(.user-tag) {
    height: 22px;
    background: var(--bk-theme-color-neutral-8);
    border-color: transparent;
    border-radius: var(--bk-theme-tag-radius);
  }

  .body-input,
  .source-text,
  .mail-source,
  .preview-card,
  .mail-preview,
  .sms-preview,
  .voice-preview,
  .is-channel-tabs .template-body {
    scrollbar-width: thin;
    scrollbar-color: var(--bk-theme-border-default) transparent;
  }

  .body-input::-webkit-scrollbar,
  .source-text::-webkit-scrollbar,
  .mail-source::-webkit-scrollbar,
  .preview-card::-webkit-scrollbar,
  .mail-preview::-webkit-scrollbar,
  .sms-preview::-webkit-scrollbar,
  .voice-preview::-webkit-scrollbar,
  .is-channel-tabs .template-body::-webkit-scrollbar {
    width: 4px;
    height: 4px;
    appearance: none;
  }

  .body-input::-webkit-scrollbar-track,
  .source-text::-webkit-scrollbar-track,
  .mail-source::-webkit-scrollbar-track,
  .preview-card::-webkit-scrollbar-track,
  .mail-preview::-webkit-scrollbar-track,
  .sms-preview::-webkit-scrollbar-track,
  .voice-preview::-webkit-scrollbar-track,
  .is-channel-tabs .template-body::-webkit-scrollbar-track {
    background: transparent;
  }

  .body-input::-webkit-scrollbar-thumb,
  .source-text::-webkit-scrollbar-thumb,
  .mail-source::-webkit-scrollbar-thumb,
  .preview-card::-webkit-scrollbar-thumb,
  .mail-preview::-webkit-scrollbar-thumb,
  .sms-preview::-webkit-scrollbar-thumb,
  .voice-preview::-webkit-scrollbar-thumb,
  .is-channel-tabs .template-body::-webkit-scrollbar-thumb {
    background-color: var(--bk-theme-border-default);
    border-radius: var(--bk-theme-radius-full);
  }

  .body-input::-webkit-scrollbar-thumb:hover,
  .source-text::-webkit-scrollbar-thumb:hover,
  .mail-source::-webkit-scrollbar-thumb:hover,
  .preview-card::-webkit-scrollbar-thumb:hover,
  .mail-preview::-webkit-scrollbar-thumb:hover,
  .sms-preview::-webkit-scrollbar-thumb:hover,
  .voice-preview::-webkit-scrollbar-thumb:hover,
  .is-channel-tabs .template-body::-webkit-scrollbar-thumb:hover {
    background-color: var(--bk-theme-border-strong);
  }

  .body-input::-webkit-scrollbar-button,
  .source-text::-webkit-scrollbar-button,
  .mail-source::-webkit-scrollbar-button,
  .preview-card::-webkit-scrollbar-button,
  .mail-preview::-webkit-scrollbar-button,
  .sms-preview::-webkit-scrollbar-button,
  .voice-preview::-webkit-scrollbar-button,
  .is-channel-tabs .template-body::-webkit-scrollbar-button,
  .body-input::-webkit-scrollbar-button:single-button,
  .source-text::-webkit-scrollbar-button:single-button,
  .mail-source::-webkit-scrollbar-button:single-button,
  .preview-card::-webkit-scrollbar-button:single-button,
  .mail-preview::-webkit-scrollbar-button:single-button,
  .sms-preview::-webkit-scrollbar-button:single-button,
  .voice-preview::-webkit-scrollbar-button:single-button,
  .is-channel-tabs .template-body::-webkit-scrollbar-button:single-button,
  .body-input::-webkit-scrollbar-button:vertical:start:decrement,
  .source-text::-webkit-scrollbar-button:vertical:start:decrement,
  .mail-source::-webkit-scrollbar-button:vertical:start:decrement,
  .preview-card::-webkit-scrollbar-button:vertical:start:decrement,
  .mail-preview::-webkit-scrollbar-button:vertical:start:decrement,
  .sms-preview::-webkit-scrollbar-button:vertical:start:decrement,
  .voice-preview::-webkit-scrollbar-button:vertical:start:decrement,
  .is-channel-tabs .template-body::-webkit-scrollbar-button:vertical:start:decrement,
  .body-input::-webkit-scrollbar-button:vertical:start:increment,
  .source-text::-webkit-scrollbar-button:vertical:start:increment,
  .mail-source::-webkit-scrollbar-button:vertical:start:increment,
  .preview-card::-webkit-scrollbar-button:vertical:start:increment,
  .mail-preview::-webkit-scrollbar-button:vertical:start:increment,
  .sms-preview::-webkit-scrollbar-button:vertical:start:increment,
  .voice-preview::-webkit-scrollbar-button:vertical:start:increment,
  .is-channel-tabs .template-body::-webkit-scrollbar-button:vertical:start:increment,
  .body-input::-webkit-scrollbar-button:vertical:end:decrement,
  .source-text::-webkit-scrollbar-button:vertical:end:decrement,
  .mail-source::-webkit-scrollbar-button:vertical:end:decrement,
  .preview-card::-webkit-scrollbar-button:vertical:end:decrement,
  .mail-preview::-webkit-scrollbar-button:vertical:end:decrement,
  .sms-preview::-webkit-scrollbar-button:vertical:end:decrement,
  .voice-preview::-webkit-scrollbar-button:vertical:end:decrement,
  .is-channel-tabs .template-body::-webkit-scrollbar-button:vertical:end:decrement,
  .body-input::-webkit-scrollbar-button:vertical:end:increment,
  .source-text::-webkit-scrollbar-button:vertical:end:increment,
  .mail-source::-webkit-scrollbar-button:vertical:end:increment,
  .preview-card::-webkit-scrollbar-button:vertical:end:increment,
  .mail-preview::-webkit-scrollbar-button:vertical:end:increment,
  .sms-preview::-webkit-scrollbar-button:vertical:end:increment,
  .voice-preview::-webkit-scrollbar-button:vertical:end:increment,
  .is-channel-tabs .template-body::-webkit-scrollbar-button:vertical:end:increment,
  .body-input::-webkit-scrollbar-button:single-button:vertical:decrement,
  .source-text::-webkit-scrollbar-button:single-button:vertical:decrement,
  .mail-source::-webkit-scrollbar-button:single-button:vertical:decrement,
  .preview-card::-webkit-scrollbar-button:single-button:vertical:decrement,
  .mail-preview::-webkit-scrollbar-button:single-button:vertical:decrement,
  .sms-preview::-webkit-scrollbar-button:single-button:vertical:decrement,
  .voice-preview::-webkit-scrollbar-button:single-button:vertical:decrement,
  .is-channel-tabs .template-body::-webkit-scrollbar-button:single-button:vertical:decrement,
  .body-input::-webkit-scrollbar-button:single-button:vertical:increment,
  .source-text::-webkit-scrollbar-button:single-button:vertical:increment,
  .mail-source::-webkit-scrollbar-button:single-button:vertical:increment,
  .preview-card::-webkit-scrollbar-button:single-button:vertical:increment,
  .mail-preview::-webkit-scrollbar-button:single-button:vertical:increment,
  .sms-preview::-webkit-scrollbar-button:single-button:vertical:increment,
  .voice-preview::-webkit-scrollbar-button:single-button:vertical:increment,
  .is-channel-tabs .template-body::-webkit-scrollbar-button:single-button:vertical:increment,
  .body-input::-webkit-scrollbar-corner,
  .source-text::-webkit-scrollbar-corner,
  .mail-source::-webkit-scrollbar-corner,
  .preview-card::-webkit-scrollbar-corner,
  .mail-preview::-webkit-scrollbar-corner,
  .sms-preview::-webkit-scrollbar-corner,
  .voice-preview::-webkit-scrollbar-corner,
  .is-channel-tabs .template-body::-webkit-scrollbar-corner {
    display: none;
    width: 0;
    height: 0;
    background: transparent;
    appearance: none;
  }
</style>
<style lang="postcss">
.notice-var-popover.bk-pop2-content,
.notice-var-popover .bk-pop2-content {
  padding: var(--bk-theme-space-4) 0;
}

.notice-sample-picker.bk-pop2-content,
.notice-sample-picker .bk-pop2-content {
  padding: var(--bk-theme-space-12);
  border-radius: var(--bk-theme-overlay-radius);
  box-shadow: var(--bk-theme-overlay-shadow);
}

@supports not selector(::-webkit-scrollbar) {
  .notice-sample-picker .sample-picker-list {
    scrollbar-width: thin;
    scrollbar-color: var(--bk-theme-border-weak) transparent;
  }
}

.notice-sample-picker .sample-picker-list::-webkit-scrollbar {
  width: 4px;
  height: 4px;
  appearance: none;
}

.notice-sample-picker .sample-picker-list::-webkit-scrollbar-track {
  background: transparent;
}

.notice-sample-picker .sample-picker-list::-webkit-scrollbar-thumb {
  background-color: var(--bk-theme-border-weak);
  border-radius: var(--bk-theme-radius-full);
}

.notice-sample-picker .sample-picker-list::-webkit-scrollbar-thumb:hover {
  background-color: var(--bk-theme-border-default);
}

.notice-sample-picker .sample-picker-list::-webkit-scrollbar-button,
.notice-sample-picker .sample-picker-list::-webkit-scrollbar-corner {
  display: none;
  width: 0;
  height: 0;
  background: transparent;
  appearance: none;
}
</style>
