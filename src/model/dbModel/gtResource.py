"""团队资源元数据（#433，表 `team_resources`）。

设计依据：`docs/design/2026-12-02-resource-storage/step2_technical.md` §2.2。

**物理文件不在库里**：本表只存元数据，文件本身落 `RESOURCES_ROOT/team_<id>/<桶>/<uuid><ext>`，
库里以 `storage_rel_path`（相对 `RESOURCES_ROOT`）指认。该字段**不对外序列化**——
它属于实现细节，且泄露宿主绝对/相对布局对调用方无用（`JSON_EXCLUDE`）。

几个字段口径：

* `resource_path`：规范化逻辑路径，恒以 `/` 开头（如 `/reports/q4/sales.csv`）。归一与
  拒绝（`..`、反斜杠、连续 `//`、控制字符）在 `util/resourceUtil.py` 里做，**本模型不做业务校验**。
* `creator_id`：`-1` 表示 Operator（`SpecialAgent.OPERATOR`），`> 0` 为 Agent ID。
  删除权限按它判定（Agent 只能删自己的），所以它是**权限字段**不只是审计字段。
* `mime_type`：入库时结合扩展名修正通用流类型（`detect_mime_type`）。
* `sha256`：内容摘要，用于同一内容的重复上传识别与排障，不参与唯一约束——
  「相同 `resource_path` 重复上传生成两条独立资源」是产品明确行为（step1 §2「只读不覆盖」）。
"""

from __future__ import annotations

import peewee

from .base import DbModelBase


class GtResource(DbModelBase):
    """一条团队资源记录（元数据）。"""

    team_id:          int = peewee.IntegerField()
    creator_id:       int = peewee.IntegerField()
    resource_path:    str = peewee.TextField()
    mime_type:        str = peewee.TextField()
    size_bytes:       int = peewee.BigIntegerField()
    sha256:           str = peewee.TextField()
    description:      str = peewee.TextField(default="")
    storage_rel_path: str = peewee.TextField()

    #: `storage_rel_path` 是实现细节，不进对外 JSON（服务层直接复用本模型的序列化）。
    JSON_EXCLUDE = ["storage_rel_path"]

    def to_json(self) -> dict:
        """序列化时真的排掉 `JSON_EXCLUDE` 里的字段。

        为什么不能只挂 `JSON_EXCLUDE` 了事：`DbModelBase.to_json()` 把**字段名（str）**
        传给 `playhouse.shortcuts.model_to_dict(exclude=...)`，而这个参数在 peewee 3.19 里
        参与比对的是**字段对象**（`field in exclude`），字符串永远不会命中 ⇒ 基类这条排除
        目前实际是空操作（实测 `GtRoom` 的四个 `JSON_EXCLUDE` 字段同样没被排掉，已上报）。
        基类不在本单改动：那会改变既有 room 接口的返回字段，属于别的交付面。
        """
        payload = super().to_json()
        for name in self.JSON_EXCLUDE:
            payload.pop(name, None)
        return payload

    class Meta:
        table_name = "team_resources"
        indexes = (
            (("team_id", "resource_path"), False),
            (("team_id", "mime_type"), False),
            (("team_id", "creator_id"), False),
        )
