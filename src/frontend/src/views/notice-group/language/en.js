/*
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
*/
export default {
  noticeManage: {
    新建: 'New',
    通知组: 'Notification Group',
    通知组名称: 'Group name',
    说明: 'Description',
    最近更新人: 'Last modified by',
    最近更新时间: 'Last modified  at',
    操作: 'Actions',
    编辑: 'Edit',
    删除: 'Delete',
    新增通知组: 'New',
    跟踪: 'Monitoring',
    通知对象: 'Notify to',
    请选择通知对象: 'Please select Notification Group',
    请输入通知组名称: 'Please enter the Notification Group name',
    '处理套餐中使用了电话语音通知，拨打的顺序是按通知对象顺序依次拨打，用户组内无法保证顺序': 'If phone voice notification is used in the process tools, the calls will be made in the order of the notification receiver. The order cannot be guaranteed within the notification group.',
    请输入用户名: 'Please enter the username',
    找不到对应用户: 'No corresponding user found',
    通知方式: 'Notify by',
    邮件: 'Email',
    短信: 'SMS',
    语音: 'Voice',
    微信: 'Wechat',
    企业微信: 'Wework',
    机器人: 'Wework robot',
    请输入说明: 'Please enter the Description',
    '请输入群ID,多个ID以分号隔开': 'Please enter the Group ID, separated by ;',
    提交: 'Submit',
    通知组详情: 'Notification Group details',
    通知方式不能为空: 'Notify by is required',
    通知对象不能为空: 'Notify to is required',
    通知组名称不能为空: 'Team name cannot be empty',
    编辑通知组: 'Edit Notification Group',
    新建通知组: 'New Notification Group',
    删除成功: 'Delete successfully',
    编辑成功: 'Edit successfully',
    新建成功: 'New successfully',
    克隆成功: 'Clone successfully',
    无可选变量: 'No optional variables',
    '请输入用户名，或通过输入$使用变量': 'Please enter a username, or use a variable by entering $',
    'ID、用户组名称、说明、组内成员、通知方式、被引用、更新人': 'ID, name, description, members, notify by, references, updater',
    请选择通知方式: 'Select a notify method',
    请选择被引用策略: 'Select a referencing strategy',
    暂无被引用策略: 'No referencing strategies',
    查看策略: 'View strategy',
    ID只允许输入整数: 'ID only allows integers',
    责任人上级: 'Owner\'s superior',
    '该用户组已被 {count} 个策略引用，不能删除，请先解除引用': 'This user group is referenced by {count} strategies and cannot be deleted. Remove the references first.',
    '确认修改组内成员？': 'Change the group members?',
    '仅含邮箱成员时只支持邮件通知，已绑定的企微群将被清空。': 'Email-only groups only support email notifications. Bound WeCom groups will be cleared.',
  },
};
