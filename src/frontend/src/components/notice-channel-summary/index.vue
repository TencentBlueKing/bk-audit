<template>
  <span class="notice-channel-summary">
    <template v-if="items.length">
      <span
        v-for="(item, index) in items"
        :key="item.id"
        class="summary-item">
        <span v-if="index > 0">、</span>{{ item.label }}
      </span>
    </template>
    <span v-else>--</span>
  </span>
</template>
<script setup lang="ts">
  import { computed } from 'vue';

  interface ChannelInput {
    id: string;
    label?: string;
  }

  interface Props {
    channels?: Array<string | ChannelInput>;
    labels?: Record<string, string>;
  }

  const props = defineProps<Props>();

  const order = ['weixin', 'wechat', 'rtx', 'wecom', 'wecom_group', 'mail', 'email', 'sms', 'voice', 'phone'];
  const shortLabel: Record<string, string> = {
    weixin: '企微',
    wechat: '企微',
    rtx: '企微',
    wecom: '企微',
    mail: '邮件',
    email: '邮件',
    sms: '短信',
    voice: '电话',
    phone: '电话',
    wecom_group: '企微群',
  };

  const items = computed(() => {
    const source = (props.channels || []).map((item) => {
      if (typeof item === 'string') {
        return { id: item, label: props.labels?.[item] || shortLabel[item] || item };
      }
      return {
        id: item.id,
        label: item.label || props.labels?.[item.id] || shortLabel[item.id] || item.id,
      };
    });
    return source.slice().sort((left, right) => {
      const leftIndex = order.indexOf(left.id);
      const rightIndex = order.indexOf(right.id);
      return (leftIndex === -1 ? order.length : leftIndex) - (rightIndex === -1 ? order.length : rightIndex);
    });
  });
</script>
<style lang="postcss" scoped>
  .notice-channel-summary {
    color: var(--audit-neutral-text-01);
  }
</style>
