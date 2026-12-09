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
    # 头像引用（#517 引入、#518 改为字符串形态）：`<kind>:<payload>`
    #   * `NULL`        = **未设置** ⇒ 前端沿用「按 name 哈希」的老展示规则
    #   * `builtin:044` = 内置素材 `frontend/public/avatars/NNN.png`
    #   * 未来形态（用户自选/上传）预留同一编码空间，见 `constants.AVATAR_KIND_*`。
    # 合法性与 kind 白名单由写入路径校验（`agentController._assert_valid_avatar_ref`），
    # DB 层只负责存：SQLite 的 ALTER 加不了 CHECK，且合法集合会随形态演进扩大，
    # 理由见 `assets/migrate/0028_add_agent_avatar.sql` 的注释。
    avatar: str | None = peewee.CharField(null=True, default=None)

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
