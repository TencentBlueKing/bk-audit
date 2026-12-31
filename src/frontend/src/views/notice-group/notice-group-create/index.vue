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
  <audit-sideslider
    ref="sidesliderRef"
    v-model:isShow="showCreate"
    :before-close="beforeSidesliderClose"
    :show-footer="false"
    :title="isEditMode ? t('编辑用户组') : t('新建用户组')"
    :width="960">
    <div class="create-notice-group">
      <bk-loading :loading="isEditDataLoading">
        <audit-form
          ref="formRef"
          form-type="vertical"
          :model="formData"
          :rules="rules">
          <bk-form-item
            class="is-required"
            :label="t('用户组名称')"
            property="group_name">
            <bk-input
              v-model="formData.group_name"
              :maxlength="50"
              :placeholder="t('请输入用户组名称')"
              show-word-limit />
          </bk-form-item>
          <bk-form-item
            :class="{ 'is-required': !wecomEnabled }"
            :label="t('组内成员')"
            property="group_member">
            <audit-user-selector-tenant
              v-model="formData.group_member"
              allow-create
              :multiple="multiple"
              :placeholder="t('选择内置对象，或输入用户名、邮箱')"
              :user-group="variableList"
              :user-group-name="t('可使用变量')" />
            <bk-alert
              v-if="hasEmailMember"
              theme="info"
              :title="t('邮箱成员仅通过邮件通知，且无法登录审计中心')"
              style="margin-top: var(--bk-theme-space-8)" />
            <bk-alert
              v-if="hasEmailMember && !externalEmailEnabled"
              theme="warning"
              :title="t('外部邮箱通知未启用')"
              style="margin-top: var(--bk-theme-space-8)" />
          </bk-form-item>
          <bk-form-item
            class="is-required"
            :label="t('通知方式')"
            property="notice_config">
            <div
              class="channel-table"
              :class="{ 'channel-table-fill': !wecomEnabled }">
              <div
                v-for="item in personalMsgType"
                :key="item.id"
                class="channel-col">
                <div class="channel-head">
                  <img
                    alt=""
                    height="16"
                    :src="channelIcon(item.id)"
                    width="16">
                  <span>{{ channelTitle(item) }}</span>
                </div>
                <div class="channel-body">
                  <span
                    v-bk-tooltips="{
                      content: channelDisabledTip(item.id),
                      disabled: !channelDisabled(item.id),
                    }">
                    <bk-checkbox
                      v-model="formData.notice_config[item.id]"
                      :disabled="channelDisabled(item.id)" />
                  </span>
                </div>
              </div>
              <div
                v-if="wecomEnabled"
                class="channel-col channel-col-group">
                <div class="channel-head">
                  <img
                    alt=""
                    height="16"
                    :src="getAssetsFile('weixinqun.svg')"
                    width="16">
                  <span>{{ t('企微群') }}</span>
                </div>
                <div class="channel-body wecom-actions">
                  <span
                    v-bk-tooltips="{
                      content: t('仅含邮箱成员时不能绑定企微群'),
                      disabled: !isEmailOnlyGroup,
                    }">
                    <bk-popover
                      v-if="boundCount"
                      :content="boundTip"
                      placement="top">
                      <bk-button
                        :disabled="isEmailOnlyGroup"
                        text
                        theme="primary"
                        @click="openBind">
                        <audit-icon type="link" />
                        {{ t('已绑定 {count} 个群', { count: boundCount }) }}
                      </bk-button>
                    </bk-popover>
                    <bk-button
                      v-else
                      :disabled="isEmailOnlyGroup"
                      text
                      theme="primary"
                      @click="openBind">
                      <audit-icon type="link" />
                      {{ t('绑定已有群') }}
                    </bk-button>
                  </span>
                  <span class="wecom-divider" />
                  <bk-popover
                    :content="t('功能开发中')"
                    placement="top">
                    <span class="developing-action">
                      <audit-icon type="link" />
                      {{ t('一键拉群') }}
                    </span>
                  </bk-popover>
                </div>
              </div>
            </div>
            <template v-if="hasUnavailableWeixin">
                <bk-alert
                  class="mt8"
                  theme="warning"
                  :title="t('微信当前不可选，原有配置已保留，可手动移除。')" />
                <bk-button
                  class="mt8"
                  text
                  theme="primary"
                  @click="handleRemoveWeixin">
                  {{ t('移除微信') }}
                </bk-button>
              </template>
          </bk-form-item>
          <bk-form-item
            :label="t('说明')"
            property="description">
            <bk-input
              v-model="formData.description"
              :maxlength="2000"
              :placeholder="t('请输入说明')"
              :rows="2"
              show-word-limit
              type="textarea" />
          </bk-form-item>
        </audit-form>
        <div class="form-actions">
          <bk-button
            class="w88"
            :loading="isSubmiting || isEditSubmiting"
            theme="primary"
            @click="handleSubmit">
            {{ t('确定') }}
          </bk-button>
          <bk-button
            class="w88"
            @click="closeDialog">
            {{ t('取消') }}
          </bk-button>
        </div>
      </bk-loading>
    </div>
    <bk-dialog
      v-model:is-show="bindVisible"
      quick-close
      :title="t('绑定已有群')"
      width="960">
      <div class="bind-steps">
        <p>
          <span>1. </span>
          <strong>{{ t('添加机器人：') }}</strong>
          {{ t('在目标企微群中，点击右上角「...」→「消息推送」→「添加」，搜索并添加「蓝鲸审计中心消息通知」机器人。如果使用自己的机器人，需要在「机器人类型」中选择「自有」并填写机器人 Key（见第 2 步）') }}
        </p>
        <p>
          <span>2. </span>
          <strong>{{ t('获取机器人 Key（仅在使用自己的机器人时需要）：') }}</strong>
          {{ t('在群内 @你的机器人，随便发送一条消息，然后点击消息上的机器人名称，就能看到它的 Webhook 地址。'
            + 'URL 中 key= 后面的内容就是机器人 Key。在下方「机器人类型」中选择「自有」，并将这个 Key 填入「机器人 Key」') }}
        </p>
        <p>
          <span>3. </span>
          <strong>{{ t('获取群 ID：') }}</strong>
          {{ t('企业微信左侧菜单「消息」上方有「智能助手」，直接问它：企微群名为「替换为企微群名」的群 ID 是什么？') }}
        </p>
        <p>
          <span>4. </span>
          <strong>{{ t('填写群 ID：') }}</strong>
          {{ t('将群 ID 填入下方输入框，多个群 ID 用逗号分隔。每行对应一种机器人类型和一个机器人 Key；需要使用多个机器人时，点击「添加」') }}
        </p>
      </div>
      <div class="bind-labels">
        <span>{{ t('机器人类型') }}</span>
        <span>{{ t('机器人 Key') }}</span>
        <span>{{ t('群 ID') }}</span>
        <span class="bind-actions" />
      </div>
      <div
        v-for="(row, index) in bindDraft"
        :key="index"
        class="bind-row">
        <bk-select
          v-model="row.botType"
          class="bind-bot-type"
          :clearable="false"
          @change="(value: string) => handleBotTypeChange(index, value as WecomBotType)">
          <bk-option
            v-for="option in botTypeOptions"
            :key="option.value"
            :label="option.label"
            :value="option.value" />
        </bk-select>
        <bk-input
          v-model="row.key"
          :disabled="row.botType === 'default'"
          :placeholder="row.botType === 'default'
            ? t('使用蓝鲸机器人无需填写机器人 Key')
            : t('请输入机器人 Key')" />
        <bk-input
          v-model="row.groupIds"
          :placeholder="t('多个群 ID 用逗号分隔')" />
        <span class="bind-actions">
          <button
            class="icon-button"
            type="button"
            :aria-label="t('添加')"
            @click="addBindRow(index)">
            <audit-icon type="plus-circle" />
          </button>
          <button
            class="icon-button"
            type="button"
            :aria-label="t('删除')"
            @click="removeBindRow(index)">
            <audit-icon type="reduce-fill" />
          </button>
        </span>
      </div>
      <p
        v-if="bindError"
        class="bind-error">
        {{ bindError }}
      </p>
      <template #footer>
        <div class="bind-footer">
          <bk-button
            theme="primary"
            @click="confirmBind">
            {{ t('确认') }}
          </bk-button>
          <bk-button @click="bindVisible = false">
            {{ t('取消') }}
          </bk-button>
        </div>
      </template>
    </bk-dialog>
  </audit-sideslider>
</template>
<script setup lang="ts">
  import {
    computed,
    nextTick,
    ref,
    watch,
  } from 'vue';
  import { useI18n } from 'vue-i18n';

  import MetaManageService from '@service/meta-manage';
  import NoticeManageService from '@service/notice-group';

  import NoticeGroupsModel from '@model/notice/notice-group';
  import { noticeMemberValues } from '@model/notice/notice-protocol';

  import useMessage from '@hooks/use-message';
  import useRequest from '@hooks/use-request';

  import { changeConfirm } from '@utils/assist';
  import { openAuditConfirm } from '@utils/assist/audit-confirm';

  import getAssetsFile from '@/utils/getAssetsFile';


  interface NoticeWay{
    [key: string|number]: boolean
  }
  interface GroupUpdatePayload {
    created: boolean;
    groupId?: number;
  }
  interface Emits {
    (e:'update', payload?: GroupUpdatePayload):void
  }
  interface Exposes {
    show(id?: number): void;
    showClone(id: number): void;
  }
  type WecomBotType = 'custom' | 'default';
  interface WecomRow {
    botType: WecomBotType;
    key: string;
    groupIds: string;
  }
  const MAIL_CHANNEL_IDS = ['mail', 'email'];
  const emits = defineEmits<Emits>();
  const { messageSuccess, messageError } = useMessage();
  const wecomEnabled = ref(false);
  const externalEmailEnabled = ref(false);
  const isEditMode = ref(false);
  const multiple = true;
  const formData = ref({
    group_id: 0,
    group_name: '',
    notice_config: {} as NoticeWay,
    group_member: [] as Array<string>,
    description: '',
  });
  const formRef = ref();
  const { t } = useI18n();
  const loadFeatureFlags = async () => {
    const [wecom, email] = await Promise.all([
      MetaManageService.fetchFeature({ feature_id: 'notice_wecom_group' }).catch(() => ({ enabled: false })),
      MetaManageService.fetchFeature({ feature_id: 'notice_external_email' }).catch(() => ({ enabled: false })),
    ]);
    wecomEnabled.value = Boolean(wecom?.enabled);
    externalEmailEnabled.value = Boolean(email?.enabled);
  };
  const showCreate = ref(false);
  const hydrating = ref(false);
  const awaitingDetail = ref(false);
  const cloneAfterLoad = ref(false);
  const botTypeOptions = computed<Array<{ value: WecomBotType; label: string }>>(() => [
    { value: 'custom', label: t('自有') },
    { value: 'default', label: t('蓝鲸') },
  ]);
  const emptyWecomRow = (): WecomRow => ({ botType: 'default', key: '', groupIds: '' });
  const handleBotTypeChange = (index: number, botType: WecomBotType) => {
    if (botType === 'default') {
      bindDraft.value[index].key = '';
    }
  };
  const wecomRows = ref<WecomRow[]>([emptyWecomRow()]);
  const bindVisible = ref(false);
  const bindDraft = ref<WecomRow[]>([emptyWecomRow()]);
  const bindError = ref('');
  const rules = computed(() => ({
    group_member: [
      {
        validator: (value: Array<string>) => (value || []).length > 0
          || (wecomEnabled.value && validWecomRows().length > 0),
        message: wecomEnabled.value ? t('请添加组内成员或绑定企微群') : t('请添加组内成员'),
        trigger: 'change',
      },
    ],
    group_name: [
      {
        validator: (value: string) => {
          const text = `${value || ''}`.trim();
          return text.length >= 1 && text.length <= 50;
        },
        message: t('用户组名称长度为 1～50 个字符'),
        trigger: 'blur',
      },
    ],
    description: [
      {
        validator: (value: string) => `${value || ''}`.length <= 2000,
        message: t('说明最多 2000 个字符'),
        trigger: 'change',
      },
    ],
    notice_config: [
      {
        validator: () => {
          const members = formData.value.group_member || [];
          const personalSelected = personalChannelIds().filter(id => formData.value.notice_config[id]);
          const wecomBound = wecomEnabled.value && validWecomRows().length > 0;
          if (!members.length) {
            return wecomBound && !personalSelected.length;
          }
          if (isEmailOnlyGroup.value) {
            return personalSelected.length === 1
              && MAIL_CHANNEL_IDS.includes(personalSelected[0])
              && !wecomBound;
          }
          if (!personalSelected.length) {
            return false;
          }
          return members.every(memberHasChannel);
        },
        message: t('请选择通知方式，且每个成员都要有可用渠道'),
        trigger: 'change',
      },
    ],
  }));

  // 保存告警组
  const {
    run: addGroup,
    loading: isSubmiting,
  } = useRequest(NoticeManageService.addGroup, {
    defaultValue: {} as { group_id?: number },
    onSuccess: (data) => {
      window.changeConfirm = false;
      isEditMode.value ? messageSuccess(t('编辑成功')) : messageSuccess(t('新建成功'));
      showCreate.value = false;
      emits('update', {
        created: !isEditMode.value,
        groupId: data?.group_id,
      });
    },
  });
  const {
    run: updateGroup,
    loading: isEditSubmiting,
  } = useRequest(NoticeManageService.updateGroup, {
    defaultValue: {},
    onSuccess: () => {
      window.changeConfirm = false;
      messageSuccess(t('编辑成功'));
      showCreate.value = false;
      emits('update', { created: false });
    },
  });

  // 格式化通知方式
  const filerNoticeWay = (value: Array<{
    msg_type: string
  }>) => {
    const noticeWay = value.reduce((result, item) => {
      // eslint-disable-next-line no-param-reassign
      result[item.msg_type] = true;
      return result;
    }, {} as NoticeWay);
    return noticeWay;
  };

  const {
    run: fetchRetriveGroup,
    loading: isEditDataLoading,
  } = useRequest(NoticeManageService.getGroupDetail, {
    defaultValue: new NoticeGroupsModel(),
    onSuccess: (data) => {
      formData.value.group_id = cloneAfterLoad.value ? 0 : data.group_id;
      formData.value.group_name = cloneAfterLoad.value
        ? `${data.group_name}_副本`.slice(0, 50)
        : data.group_name;
      formData.value.group_member = noticeMemberValues(data.group_member);
      formData.value.notice_config = filerNoticeWay(data.notice_config);
      formData.value.description = data.description;
      wecomRows.value = toWecomRows(data.wecom_groups || []);
      applyMemberChannelConstraint();
      cloneAfterLoad.value = false;
    },
  });

  // 可使用变量
  const variableList = ref<{id:string, name:string}[]>([]);
  const { run: fetchVariableList } = useRequest(MetaManageService.fetchVariableList, {
    manual: true,
    defaultValue: [],
    onSuccess: (data) => {
      variableList.value = (Array.isArray(data) ? data : []).map(item => ({
        id: item.value,
        name: item.label || item.value,
      }));
    },
  });


  const personalChannelIds = () => personalMsgType.value.map((item: { id: string }) => item.id);

  const channelTitle = (item: { id: string; name: string }) => {
    if (item.id === 'voice' || item.id === 'phone' || item.name === '语音') {
      return t('电话');
    }
    return t(item.name);
  };
  const channelIcon = (id: string) => {
    if (id === 'wecom_group') {
      return getAssetsFile('weixinqun.svg');
    }
    return getAssetsFile(
      ['weixin', 'wechat', 'rtx', 'wecom'].includes(id) ? 'weixin.svg' : `${id}.svg`,
    );
  };
  const isEmailMember = (value: string) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.trim());
  const memberHasChannel = (member: string) => {
    const enabled = personalChannelIds().filter(id => formData.value.notice_config[id]);
    if (isEmailMember(member)) {
      return enabled.some(id => MAIL_CHANNEL_IDS.includes(id));
    }
    return enabled.length > 0;
  };
  const hasEmailMember = computed(() => (formData.value.group_member || []).some(isEmailMember));
  const isEmailOnlyGroup = computed(() => {
    const members = formData.value.group_member || [];
    return members.length > 0 && members.every(isEmailMember);
  });
  const channelDisabled = (id: string) => {
    if (!(formData.value.group_member || []).length) {
      return true;
    }
    return isEmailOnlyGroup.value && !MAIL_CHANNEL_IDS.includes(id);
  };
  const channelDisabledTip = (id: string) => {
    if (!(formData.value.group_member || []).length) {
      return t('无成员时仅支持企业微信群通知');
    }
    if (isEmailOnlyGroup.value && !MAIL_CHANNEL_IDS.includes(id)) {
      return t('仅含邮箱成员时只支持邮件通知');
    }
    return '';
  };
  const applyMemberChannelConstraint = () => {
    const members = formData.value.group_member || [];
    if (isEmailOnlyGroup.value) {
      personalChannelIds().forEach((id) => {
        formData.value.notice_config[id] = MAIL_CHANNEL_IDS.includes(id);
      });
      wecomRows.value = [emptyWecomRow()];
      return;
    }
    if (!members.length) {
      personalChannelIds().forEach((id) => {
        formData.value.notice_config[id] = false;
      });
      return;
    }
    if (!personalChannelIds().some(id => formData.value.notice_config[id])) {
      applyDefaultChannels();
    }
    // 邮箱成员只能收邮件，混合组需保留邮件渠道
    if (hasEmailMember.value) {
      personalChannelIds()
        .filter(id => MAIL_CHANNEL_IDS.includes(id))
        .forEach((id) => {
          formData.value.notice_config[id] = true;
        });
    }
  };

  const splitGroupIds = (value: string) => value.split(/[,，]/).map(item => item.trim()).filter(Boolean);
  const validWecomRows = (rows = wecomRows.value) => rows.filter(row => splitGroupIds(row.groupIds).length);
  const boundCount = computed(() => validWecomRows().reduce((sum, row) => sum + splitGroupIds(row.groupIds).length, 0));
  const boundTip = computed(() => t('群 ID：{ids}', {
    ids: validWecomRows().flatMap(row => splitGroupIds(row.groupIds)).join(', '),
  }));

  const toWecomRows = (
    groups: Array<{ chat_id?: string; bot_key?: string; use_default_bot_key?: boolean }>,
  ) => {
    if (!groups.length) {
      return [emptyWecomRow()];
    }
    const grouped = new Map<string, { botType: WecomBotType; key: string; ids: string[] }>();
    groups.forEach((item) => {
      const isDefault = item.use_default_bot_key === true;
      const botType: WecomBotType = isDefault ? 'default' : 'custom';
      const key = isDefault ? '' : (item.bot_key || '');
      const groupKey = `${botType}:${key}`;
      const current = grouped.get(groupKey) || { botType, key, ids: [] };
      if (item.chat_id) {
        current.ids.push(item.chat_id);
      }
      grouped.set(groupKey, current);
    });
    return [...grouped.values()].map(item => ({
      botType: item.botType,
      key: item.key,
      groupIds: item.ids.join(', '),
    }));
  };
  const toWecomGroups = () => validWecomRows().flatMap(row => splitGroupIds(row.groupIds).map((chatId) => {
    const item: { mode: 'bind'; chat_id: string; bot_key?: string } = {
      mode: 'bind',
      chat_id: chatId,
      bot_key: row.botType === 'default' ? '' : row.key,
    };
    return item;
  }));
  const resetForm = () => {
    formData.value = {
      group_id: 0,
      group_name: '',
      notice_config: {} as NoticeWay,
      group_member: [] as Array<string>,
      description: '',
    };
    wecomRows.value = [emptyWecomRow()];
  };
  const applyDefaultChannels = () => {
    if (!Array.isArray(msgType.value)) {
      return;
    }
    personalMsgType.value.forEach((item: { id: string }) => {
      formData.value.notice_config[item.id] = true;
    });
  };

  const openBind = () => {
    if (isEmailOnlyGroup.value) {
      return;
    }
    bindError.value = '';
    bindDraft.value = (wecomRows.value.length ? wecomRows.value : [emptyWecomRow()])
      .map(row => ({ botType: row.botType, key: row.key, groupIds: row.groupIds }));
    bindVisible.value = true;
  };
  const addBindRow = (index: number) => {
    bindDraft.value.splice(index + 1, 0, emptyWecomRow());
  };
  const removeBindRow = (index: number) => {
    if (bindDraft.value.length === 1) {
      bindDraft.value[0] = emptyWecomRow();
      return;
    }
    bindDraft.value.splice(index, 1);
  };
  const confirmBind = () => {
    const rows = bindDraft.value.map(row => ({
      botType: row.botType,
      key: row.botType === 'default' ? '' : row.key.trim(),
      groupIds: row.groupIds.trim(),
    }));
    const meaningful = rows.filter(row => row.key || row.groupIds);
    if (!meaningful.length) {
      if (boundCount.value) {
        wecomRows.value = [emptyWecomRow()];
        bindError.value = '';
        bindVisible.value = false;
        return;
      }
      bindError.value = t('请输入群 ID');
      return;
    }
    if (meaningful.some(row => !splitGroupIds(row.groupIds).length)) {
      bindError.value = t('请输入群 ID');
      return;
    }
    if (meaningful.some(row => row.botType === 'custom' && !row.key)) {
      bindError.value = t('请输入机器人 Key');
      return;
    }
    const seen = new Map<string, Set<string>>();
    const duplicated = meaningful.some((row) => {
      const groupKey = `${row.botType}:${row.key}`;
      const ids = seen.get(groupKey) || new Set<string>();
      seen.set(groupKey, ids);
      return splitGroupIds(row.groupIds).some((id) => {
        if (ids.has(id)) {
          return true;
        }
        ids.add(id);
        return false;
      });
    });
    if (duplicated) {
      bindError.value = t('同一机器人下群 ID 不能重复');
      return;
    }
    wecomRows.value = meaningful;
    bindError.value = '';
    bindVisible.value = false;
  };

  let confirmingEmailMember = false;
  // InfoBox 为单例，确认期间关闭侧栏会覆盖当前确认框
  const beforeSidesliderClose = () => (confirmingEmailMember ? false : changeConfirm());
  const confirmEmailMember = async (previousMembers: string[]) => {
    confirmingEmailMember = true;
    const confirmed = await openAuditConfirm({
      kind: 'danger',
      title: t('确认修改组内成员？'),
      description: t('仅含邮箱成员时只支持邮件通知，已绑定的企微群将被清空。'),
    }).promise;
    if (!showCreate.value) {
      confirmingEmailMember = false;
      return;
    }
    if (confirmed) {
      confirmingEmailMember = false;
      applyMemberChannelConstraint();
      return;
    }
    formData.value.group_member = previousMembers;
    await nextTick();
    confirmingEmailMember = false;
  };

  watch(() => [...(formData.value.group_member || [])], (_members, previousMembers) => {
    if (!showCreate.value || hydrating.value || confirmingEmailMember) {
      return;
    }
    if (isEmailOnlyGroup.value && wecomEnabled.value && boundCount.value) {
      confirmEmailMember(previousMembers);
      return;
    }
    applyMemberChannelConstraint();
  });
  // 单个 checkbox 和人员选择器不会触发表单项校验
  watch([() => formData.value.notice_config, () => formData.value.group_member, wecomRows], () => {
    if (!showCreate.value || hydrating.value || !formRef.value) {
      return;
    }
    if (rules.value.notice_config[0].validator()) {
      formRef.value.clearValidate('notice_config');
    }
    if (rules.value.group_member[0].validator(formData.value.group_member)) {
      formRef.value.clearValidate('group_member');
    }
  }, { deep: true });
  watch([formData, wecomRows], () => {
    if (showCreate.value && !hydrating.value) {
      window.changeConfirm = true;
    }
  }, { deep: true });
  watch(isEditDataLoading, (loading, wasLoading) => {
    if (wasLoading && !loading && awaitingDetail.value) {
      awaitingDetail.value = false;
      nextTick(() => {
        hydrating.value = false;
        window.changeConfirm = 'popover';
      });
    }
  });

  // 获取通知方式
  const hasLoadedMsgType = ref(false);
  const {
    data: msgType,
    loading: isMsgTypeLoading,
  } = useRequest(NoticeManageService.fetchMsgType, {
    defaultValue: [],
    manual: true,
    onSuccess: () => {
      hasLoadedMsgType.value = true;
    },
  });
  watch(isMsgTypeLoading, (loading) => {
    if (loading) {
      hasLoadedMsgType.value = false;
    }
  }, { flush: 'sync' });
  const hasUnavailableWeixin = computed(() => hasLoadedMsgType.value && !isMsgTypeLoading.value
    && !!formData.value.notice_config.weixin
    && !msgType.value.some((item: { id: string }) => item.id === 'weixin'));
  const personalMsgType = computed(() => (
    (Array.isArray(msgType.value) ? msgType.value : []).filter((item: { id: string }) => item.id !== 'wecom_group')
  ));
  watch(msgType, () => {
    if (!showCreate.value || isEditMode.value || awaitingDetail.value) {
      return;
    }
    if (Object.keys(formData.value.notice_config).length) {
      return;
    }
    hydrating.value = true;
    applyDefaultChannels();
    applyMemberChannelConstraint();
    nextTick(() => {
      hydrating.value = false;
    });
  });

  const handleRemoveWeixin = () => {
    formData.value.notice_config.weixin = false;
    window.changeConfirm = true;
  };

  // 提交
  const handleSubmit = () => {
    formRef.value.validate().then((validator: any) => {
      if (hasEmailMember.value && !externalEmailEnabled.value) {
        messageError(t('外部邮箱通知未启用'));
        return;
      }
      if (!isEditMode.value) {
        // eslint-disable-next-line no-param-reassign
        delete validator.id;
      }
      const saveGroup = isEditMode.value ? updateGroup : addGroup;
      const members = formData.value.group_member || [];
      const wecomGroups = wecomEnabled.value && !isEmailOnlyGroup.value
        ? toWecomGroups()
        : [];
      let noticeConfig = personalChannelIds()
        .filter(id => formData.value.notice_config[id])
        .map(msgTypeId => ({ msg_type: msgTypeId }));
      if (!members.length) {
        noticeConfig = [];
      } else if (isEmailOnlyGroup.value) {
        noticeConfig = [{ msg_type: 'mail' }];
      }
      // 存量微信渠道需由用户手动移除，未移除时交给后端校验
      if (formData.value.notice_config.weixin && !noticeConfig.some(item => item.msg_type === 'weixin')) {
        noticeConfig.push({ msg_type: 'weixin' });
      }
      if (wecomGroups.length) {
        noticeConfig.push({ msg_type: 'wecom_group' });
      }
      saveGroup({
        ...validator,
        notice_config: noticeConfig,
        wecom_groups: wecomGroups,
      });
    });
  };

  const closeDialog = async () => {
    try {
      await changeConfirm();
      showCreate.value = false;
      if (window.changeConfirm === 'popover') {
        window.changeConfirm = false;
      }
    } catch {
      // 用户取消离开
    }
  };

  const releaseHydration = () => {
    nextTick(() => {
      hydrating.value = false;
      window.changeConfirm = 'popover';
    });
  };

  defineExpose<Exposes>({
    show(id?: number) {
      hydrating.value = true;
      cloneAfterLoad.value = false;
      resetForm();
      loadFeatureFlags();
      if (!variableList.value.length) {
        fetchVariableList();
      }
      showCreate.value = true;
      isEditMode.value = !!id;
      if (isEditMode.value) {
        awaitingDetail.value = true;
        fetchRetriveGroup({
          group_id: id,
        });
        return;
      }
      applyDefaultChannels();
      applyMemberChannelConstraint();
      releaseHydration();
    },
    showClone(id: number) {
      hydrating.value = true;
      cloneAfterLoad.value = true;
      resetForm();
      loadFeatureFlags();
      if (!variableList.value.length) {
        fetchVariableList();
      }
      showCreate.value = true;
      isEditMode.value = false;
      awaitingDetail.value = true;
      fetchRetriveGroup({
        group_id: id,
      });
    },
  });
</script>
<style lang="postcss" scoped>
.create-notice-group {
  padding: var(--bk-theme-space-24);
  background-color: var(--bk-theme-surface-default);

  .w88 {
    width: 88px;
  }

  :deep(.bk-user-selector .tag-wrapper) {
    max-width: 100%;
    min-width: 0;
  }

  :deep(.bk-user-selector .user-tag.bk-tag) {
    max-width: 100% !important;
    min-width: 0;
  }

  :deep(.bk-user-selector .user-tag .bk-tag-text) {
    min-width: 0;
  }

  :deep(.bk-user-selector .custom-tag) {
    display: block;
    max-width: 100%;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  :deep(.bk-user-selector .bk-tag-close) {
    flex-shrink: 0;
  }
}

.form-actions {
  display: flex;
  gap: var(--bk-theme-space-8);
  margin-top: var(--bk-theme-space-24);
}

.channel-table {
  display: flex;
  width: 100%;
  overflow: hidden;
  border: var(--bk-theme-table-frame-border);
  border-radius: var(--bk-theme-table-frame-radius);
}

.channel-col {
  display: flex;
  flex-direction: column;
  width: 140px;
  border-right: 1px solid var(--bk-theme-border-default);
}

.channel-table-fill .channel-col {
  flex: 1;
  width: auto;
}

.channel-col:last-child,
.channel-col-group {
  border-right: 0;
}

.channel-col-group {
  flex: 1;
  width: auto;
}

.channel-head {
  display: flex;
  gap: var(--bk-theme-space-8);
  align-items: center;
  justify-content: center;
  height: 42px;
  font-size: var(--bk-theme-font-size-sm);
  color: var(--bk-theme-text-strong);
  background: var(--bk-theme-surface-subtle);
  border-bottom: 1px solid var(--bk-theme-border-default);
}

.channel-body {
  display: flex;
  flex: 1;
  align-items: center;
  justify-content: center;
  min-height: 48px;
  background: var(--bk-theme-surface-default);
}

.wecom-actions {
  gap: var(--bk-theme-space-24);
}

.wecom-divider {
  width: 1px;
  height: 16px;
  background: var(--bk-theme-border-default);
}

.developing-action {
  display: inline-flex;
  gap: var(--bk-theme-space-6);
  align-items: center;
  font-size: var(--bk-theme-font-size-sm);
  line-height: 20px;
  color: var(--bk-theme-text-disabled);
  cursor: not-allowed;
}

.channel-body :deep(.bk-button-text svg path),
.developing-action :deep(svg path) {
  fill: currentColor;
}

.channel-body :deep(.bk-button.is-text),
.channel-body :deep(.bk-button-text) {
  display: inline-flex;
  gap: var(--bk-theme-space-6);
  align-items: center;
  height: auto;
  font-size: var(--bk-theme-font-size-sm);
  line-height: var(--bk-theme-line-height-sm);
}

.bind-steps {
  display: flex;
  flex-direction: column;
  gap: var(--bk-theme-space-8);
  margin-bottom: var(--bk-theme-space-16);
  padding: var(--bk-theme-space-16);
  font-size: var(--bk-theme-font-size-sm);
  line-height: 20px;
  color: var(--bk-theme-text-default);
  background: var(--bk-theme-surface-muted);
  border-radius: var(--bk-theme-tag-radius);
}

.bind-steps p {
  margin: 0;
}

.bind-labels,
.bind-row {
  display: grid;
  grid-template-columns: 88px minmax(0, 1fr) minmax(0, 1fr) 44px;
  gap: var(--bk-theme-space-12);
  align-items: center;
}

.bind-labels {
  margin-bottom: var(--bk-theme-space-8);
  font-size: var(--bk-theme-font-size-sm);
  line-height: 20px;
  color: var(--bk-theme-text-default);
}

.bind-row {
  margin-bottom: var(--bk-theme-space-8);
}

.bind-bot-type {
  width: 100%;
}

.bind-footer {
  display: flex;
  gap: var(--bk-theme-space-8);
  justify-content: flex-end;
}

.bind-actions {
  display: inline-flex;
  flex: 0 0 44px;
  gap: var(--bk-theme-space-12);
  align-items: center;
  justify-content: flex-start;
  width: 44px;
}

.icon-button {
  display: inline-flex;
  padding: 0;
  font-size: var(--bk-theme-font-size-lg);
  color: var(--bk-theme-text-weak);
  cursor: pointer;
  background: transparent;
  border: 0;
}

.bind-error {
  margin: 0;
  font-size: var(--bk-theme-font-size-sm);
  line-height: var(--bk-theme-line-height-sm);
  color: var(--bk-theme-color-danger-2);
}
</style>
