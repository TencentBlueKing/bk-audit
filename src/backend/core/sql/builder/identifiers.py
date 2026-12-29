# -*- coding: utf-8 -*-
"""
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
"""
import re
from typing import Optional

from core.sql.exceptions import InvalidIdentifierError

# 标识符白名单：只允许字母、数字与下划线。
# 首字符允许数字，因为 BKBase 结果表 ID 形如 591_bkaudit_event。
IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9_]+$")
# 表名允许 db.table 点分形态（如 591_bkaudit_event.doris）
TABLE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)*$")


def validate_identifier(name: str) -> str:
    """校验列名，拒绝非白名单标识符进入 SQL。

    PyPika 的 format_quotes 只包裹引号、不转义标识符内部的引号字符，
    因此在构造层用白名单统一收敛标识符形态。

    :param name: 待校验的列名
    :return: 校验通过的标识符原值
    :raises InvalidIdentifierError: 标识符不满足白名单
    """
    if not isinstance(name, str) or not IDENTIFIER_PATTERN.fullmatch(name):
        raise InvalidIdentifierError(name)
    return name


def validate_table_name(name: str) -> str:
    """校验表名，允许 db.table 点分形态。

    :param name: 待校验的表名
    :return: 校验通过的表名原值
    :raises InvalidIdentifierError: 表名不满足白名单
    """
    if not isinstance(name, str) or not TABLE_NAME_PATTERN.fullmatch(name):
        raise InvalidIdentifierError(name)
    return name


def escape_alias(name: str, quote_char: Optional[str] = "`") -> str:
    """清洗别名：把内部的引号字符翻倍，不做白名单拒绝。

    别名只出现在 SELECT 输出侧，列名与表名才进入 WHERE / FROM 子句，
    因此别名按输出侧处理、只需保证不被拆开即可。

    生产报告模板存在中文属性名（如 ``count(event.gse索引)``），
    白名单拒绝会打断这些策略的报告渲染，故此处允许 Unicode 字符。

    注意：PyPika 的 ``as_()`` 内部已用 ``alias_quote_char`` 包裹别名，
    因此这里只做引号翻倍、**不加外层引号**，否则会产生双重引号。

    :param name: 待清洗的别名
    :param quote_char: 引号字符，默认反引号；为 None 时只校验非空
    :return: 清洗后的别名（不含外层引号）
    :raises InvalidIdentifierError: 别名为空或非字符串
    """
    if not isinstance(name, str) or not name:
        raise InvalidIdentifierError(name)
    if not quote_char:
        return name
    return name.replace(quote_char, quote_char * 2)


def quote_identifier(name: str, quote_char: Optional[str] = "`") -> str:
    """校验后转义标识符：把内部的引号字符翻倍。

    白名单已排除引号字符，此处转义作为纵深防御——一旦未来放宽白名单，
    转义仍能阻止标识符被拆开。

    :param name: 待处理的标识符
    :param quote_char: 引号字符，默认反引号；为 None 时只校验不加引号
    :return: 校验并转义后的标识符
    :raises InvalidIdentifierError: 标识符不满足白名单
    """
    validate_identifier(name)
    if not quote_char:
        return name
    escaped = name.replace(quote_char, quote_char * 2)
    return f"{quote_char}{escaped}{quote_char}"
