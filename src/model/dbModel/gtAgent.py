from __future__ import annotations

import peewee

from constants import EmployStatus, DriverType
from util import i18nUtil
from .base import DbModelBase, EnumField, JsonField, JsonFieldWithClass


class GtAgent(DbModelBase):
    team_id: int = peewee.IntegerField()
    name: str = peewee.CharField(null=False)
    role_template_id: int = peewee.IntegerField(null=False)
    employ_status: EmployStatus = EnumField(EmployStatus, default=EmployStatus.ON_BOARD)
    model: str = peewee.CharField(default="")
    driver: DriverType = EnumField(DriverType, default=DriverType.NATIVE)
    employee_number: int = peewee.IntegerField(default=0)
    i18n: dict = JsonField(default=dict)  # 多语言数据，含 display_name
    allow_tools: list[str] | None = JsonField(null=True)
    allow_skills: list[str] | None = JsonFieldWithClass(list[str], null=True)
    # 头像编号（#517）：`NULL` = **未设置** ⇒ 前端沿用「按 name 哈希」的老规则
    # （`frontend/src/avatar.ts`）；非空 = 用户显式选定 `frontend/public/avatars/NNN.png`。
    # 取值范围由写入路径校验（`constants.AVATAR_INDEX_MIN/MAX`），DB 层不加约束，
    # 理由见 `assets/migrate/0028_add_agent_avatar.sql` 的注释。
    avatar_index: int | None = peewee.IntegerField(null=True, default=None)

    @property
    def display_name(self) -> str:
        """返回 Agent 的显示名称（从 i18n.display_name 解析，缺省回退到 name）。"""
        return i18nUtil.extract_i18n_str(
            self.i18n.get("display_name") if self.i18n else None,
            default=self.name,
        ) or self.name

    class Meta:
        table_name = "agents"
        indexes = (
            (("team_id", "name"), False),  # 非唯一索引，允许离职成员名字被复用
            (("team_id", "employee_number"), True),
        )
