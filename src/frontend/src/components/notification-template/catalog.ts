export type NoticeChannel = 'wecom' | 'mail' | 'sms' | 'voice';

export interface TemplateVariable {
  key: string;
  label: string;
}

export interface NoticeTypeMeta {
  id: string;
  label: string;
  trigger: string;
  receivers: string;
  variables: TemplateVariable[];
  convergeSelectable: boolean;
}

export interface ChannelContent {
  subject: string;
  body: string;
}

export type NoticeTemplateMap = Record<string, Record<NoticeChannel, ChannelContent>>;

const commonVariables: TemplateVariable[] = [
  { key: 'notice.receiver', label: '通知对象' },
  { key: 'notice.time', label: '通知时间' },
  { key: 'risk.id', label: '风险 ID' },
  { key: 'risk.title', label: '风险标题' },
  { key: 'risk.level', label: '等级' },
  { key: 'risk.status', label: '状态' },
  { key: 'risk.strategy_name', label: '策略' },
  { key: 'risk.scenario', label: '场景' },
  { key: 'risk.current_operator', label: '处理人' },
  { key: 'risk.owner', label: '责任人' },
  { key: 'risk.url', label: '风险链接' },
  { key: 'risk.first_discover_time', label: '首次发现时间' },
  { key: 'risk.hazard', label: '风险危害' },
  { key: 'risk.guidance', label: '处理指引' },
];

const deadlineVariables: TemplateVariable[] = [
  { key: 'deadline.limit', label: '完成时限' },
  { key: 'deadline.overdue', label: '已超时时长' },
  { key: 'deadline.remind_count', label: '催单次数' },
  { key: 'deadline.upgrade_group', label: '升级用户组' },
];

const convergeVariables: TemplateVariable[] = [
  { key: 'converge.rule_name', label: '规则名称' },
  { key: 'converge.origin_type', label: '原通知类型' },
  { key: 'converge.count', label: '合并数量' },
  { key: 'converge.window', label: '窗口' },
  { key: 'converge.start', label: '开始时间' },
  { key: 'converge.end', label: '结束时间' },
  { key: 'converge.scene', label: '场景' },
  { key: 'converge.summary', label: '消息摘要列表' },
  { key: 'converge.all_url', label: '查看全部链接' },
];

export const noticeChannels: Array<{ id: NoticeChannel; label: string }> = [
  { id: 'wecom', label: '企业微信' },
  { id: 'mail', label: '邮件' },
  { id: 'sms', label: '短信' },
  { id: 'voice', label: '电话' },
];

export const noticeTypes: NoticeTypeMeta[] = [
  {
    id: 'risk_handle',
    label: '风险处理通知',
    trigger: '风险单进入「待处理」时',
    receivers: '风险单处理人、关注人',
    variables: commonVariables,
    convergeSelectable: true,
  },
  {
    id: 'risk_confirm',
    label: '风险确认通知',
    trigger: '风险单进入「待确认」时',
    receivers: '确认人',
    variables: commonVariables,
    convergeSelectable: true,
  },
  {
    id: 'risk_remind',
    label: '风险处理超时催单',
    trigger: '风险超过完成时限并到达催单时机',
    receivers: '当前处理人',
    variables: [...commonVariables, ...deadlineVariables.filter(item => item.key !== 'deadline.upgrade_group')],
    convergeSelectable: true,
  },
  {
    id: 'risk_upgrade',
    label: '风险升级通知',
    trigger: '风险达到升级时机',
    receivers: '策略选择的升级用户组',
    variables: [...commonVariables, ...deadlineVariables],
    convergeSelectable: true,
  },
  {
    id: 'risk_close',
    label: '风险关闭 / 标记误报',
    trigger: '人工关单或标记误报',
    receivers: '处理人、关注人',
    variables: commonVariables,
    convergeSelectable: true,
  },
  {
    id: 'package_fail',
    label: '处理套餐执行失败',
    trigger: '自动或人工执行处理套餐失败',
    receivers: '处理人、关注人',
    variables: commonVariables,
    convergeSelectable: true,
  },
  {
    id: 'converge',
    label: '消息收敛通知',
    trigger: '收敛窗口结束且消息数不少于 2',
    receivers: '收敛桶对应的最终接收对象',
    variables: convergeVariables,
    convergeSelectable: false,
  },
];

export const sampleValues: Record<string, string> = {
  'notice.receiver': '张三',
  'notice.time': '2026-01-22 11:51:00',
  'risk.id': 'R2026012228771',
  'risk.title': '王五 批量授权异常',
  'risk.level': '中',
  'risk.status': '待处理',
  'risk.strategy_name': '高危行为命中规则',
  'risk.scenario': '账号安全审计',
  'risk.current_operator': '张三',
  'risk.owner': '王五',
  'risk.url': 'https://audit.example/risk/R2026012228771',
  'risk.first_discover_time': '2026-01-22 11:51:00',
  'risk.hazard': '可能导致越权访问',
  'risk.guidance': '核对授权范围并回收多余权限',
  'deadline.limit': '7 天',
  'deadline.overdue': '1 天',
  'deadline.remind_count': '1',
  'deadline.upgrade_group': '风险升级用户组',
  'converge.rule_name': '常规风险通知收敛',
  'converge.origin_type': '风险处理通知',
  'converge.count': '4',
  'converge.window': '5 分钟',
  'converge.start': '2026-01-22 11:50:00',
  'converge.end': '2026-01-22 11:55:00',
  'converge.scene': '账号安全审计',
  'converge.summary': '1. 批量授权异常；2. 异地登录',
  'converge.all_url': 'https://audit.example/notice/converge',
};

const wecomRiskBody = [
  '**[{{risk.status}}] {{risk.title}}**',
  '>风险ID：<font color="comment">{{risk.id}}</font>',
  '>风险等级：<font color="comment">{{risk.level}}</font>',
  '>策略：<font color="comment">{{risk.strategy_name}}</font>',
  '>场景：<font color="comment">{{risk.scenario}}</font>',
  '>当前处理人：<font color="comment">{{risk.current_operator}}</font>',
  '>责任人：<font color="comment">{{risk.owner}}</font>',
  '>首次发现时间：<font color="comment">{{risk.first_discover_time}}</font>',
  '>风险危害：<font color="comment">{{risk.hazard}}</font>',
  '>处理指引：<font color="comment">{{risk.guidance}}</font>',
  '',
  '请尽快处理该风险，如有疑问请联系审计同学。',
  '[查看风险详情]({{risk.url}})',
].join('\n');

const mailRiskBody = [
  '{{risk.title}}',
  '请尽快处理该风险，以降低风险可能造成的损失',
  '风险信息',
  '• 风险ID：{{risk.id}}',
  '• 风险等级：{{risk.level}}',
  '• 处理状态：{{risk.status}}',
  '• 风险命中策略：{{risk.strategy_name}}',
  '• 所属场景：{{risk.scenario}}',
  '• 当前处理人：{{risk.current_operator}}',
  '• 责任人：{{risk.owner}}',
  '• 首次发现时间：{{risk.first_discover_time}}',
  '• 风险描述：{{risk.hazard}}',
  '风险危害',
  '{{risk.hazard}}',
  '处理指引',
  '{{risk.guidance}}',
  '查看风险单详情',
  '本邮件由蓝鲸审计中心自动发送，请勿直接回复。',
].join('\n');

const smsRiskBody = '【蓝鲸审计中心】您有一条风险标题为：{{risk.title}}的审计风险待处理，请尽快处理 {{risk.url}}';
const voiceRiskBody = '蓝鲸审计中心提醒您，您有一条风险标题为：{{risk.title}}的审计风险待处理，请尽快处理。';

const convergeBody = [
  '规则：{{converge.rule_name}}',
  '原通知类型：{{converge.origin_type}}',
  '合并数量：{{converge.count}}',
  '窗口：{{converge.window}}（{{converge.start}} - {{converge.end}}）',
  '场景：{{converge.scene}}',
  '{{converge.summary}}',
  '查看全部：{{converge.all_url}}',
].join('\n');

function channel(subject: string, body: string): ChannelContent {
  return { subject, body };
}

function riskChannels(): Record<NoticeChannel, ChannelContent> {
  return {
    wecom: channel('', wecomRiskBody),
    mail: channel('【蓝鲸审计中心】风险待处理 {{risk.title}}', mailRiskBody),
    sms: channel('', smsRiskBody),
    voice: channel('', voiceRiskBody),
  };
}

export function createBuiltinTemplates(): NoticeTemplateMap {
  const map = {} as NoticeTemplateMap;
  noticeTypes.forEach((item) => {
    if (item.id === 'converge') {
      map[item.id] = {
        wecom: channel('', convergeBody),
        mail: channel('[消息收敛] {{converge.rule_name}}', convergeBody),
        sms: channel('', '消息收敛 {{converge.count}} 条，规则 {{converge.rule_name}}。{{converge.all_url}}'),
        voice: channel('', '您有 {{converge.count}} 条通知已合并，规则 {{converge.rule_name}}。'),
      };
      return;
    }
    map[item.id] = riskChannels();
  });
  return map;
}

export function cloneTemplates(source: NoticeTemplateMap): NoticeTemplateMap {
  return JSON.parse(JSON.stringify(source)) as NoticeTemplateMap;
}

export function findNoticeType(id: string) {
  return noticeTypes.find(item => item.id === id) || noticeTypes[0];
}
