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
from typing import Any

from pypika.queries import QueryBuilder, Table

from core.sql.builder.identifiers import validate_table_name


class BKBaseQueryBuilder(QueryBuilder):
    """
    数据平台SQL构造器
    """

    QUOTE_CHAR = "`"


class BkBaseTable(Table):
    """
    数据平台表

    表名裸拼进入 FROM 子句（quote_char=None），因此必须白名单校验。
    内部构造的派生表（子查询字符串）须显式声明 raw_sql=True 豁免，
    该开关不暴露给任何请求参数。
    """

    def __init__(self, name: str, *args: Any, raw_sql: bool = False, **kwargs: Any) -> None:
        super().__init__(name, *args, **kwargs)
        self._raw_sql = raw_sql

    def get_sql(self, **kwargs: Any) -> str:
        # 注意：Table.name 是 pypika 的属性代理（返回 Field 对象），
        # 真实表名在 _table_name，必须用它校验。
        if not self._raw_sql:
            validate_table_name(self._table_name)
        kwargs["quote_char"] = None
        kwargs["alias_quote_char"] = "`"
        return super().get_sql(**kwargs)
