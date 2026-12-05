import glob
import json
import os
import shutil
from typing import Any, Callable, List

import appPaths
from util.configUtil.configTypes import (
    RoleTemplatePreset,
    AppConfig,
    SettingConfig,
    TeamPreset,
)

from .migrations import migrate_setting

_cached_app_config: AppConfig | None = None
_cached_config_dir: str | None = None
_cached_preset_dir: str | None = None


def ensure_config_dir(config_dir: str) -> None:
    """把配置目录**准备好**（建目录 + 补 `setting.json` + 同步 `setting.README.md`）。

    **写盘副作用只允许发生在这里**，`load()` 是纯读（见 `_load_setting` 的注释）。
    调用约定：
    - 应用启动引导对 `appPaths.CONFIG_DIR` 调一次：命令行入口是 `backend_main.main()`，
      桌面入口是 `desktopEntry.main()`（它比 `backend_main` 更早读配置，外壳只建目录、
      不写 `setting.json`）；两者都只传 `appPaths.CONFIG_DIR`，不接受外部传入的目录；
    - 显式传目录的人（测试、脚本、`--config-dir`）**自己负责准备**，
      要么先调本函数，要么自己放好 `setting.json`。

    为什么不靠"检测是否在测试环境"来跳过写盘（改造前的做法）：
    `PYTEST_CURRENT_TEST` 只在 pytest **用例进程内**存在，任何用例之外的进程
    （脚本 / 子进程 / 一行 `python -c`）都没有它 ⇒ 跳过失效 ⇒ 直接把 README
    写进仓库内的配置目录。判断"谁在调"永远不如**把副作用集中到一个显式入口**可靠。

    Args:
        config_dir: 目标配置目录（不存在会被创建）。不做默认值兜底——默认目录由
            启动引导自己传 `appPaths.CONFIG_DIR`，避免这里偷偷改写到别的目录。
    """
    os.makedirs(config_dir, exist_ok=True)
    _copy_template_if_missing("config_template.json", config_dir, "setting.json")
    sync_file_if_changed("docs/setting.README.md", config_dir, "setting.README.md")


def _resolve_config_dir(config_dir: str | None) -> str:
    if config_dir is not None:
        return os.path.abspath(config_dir)
    return appPaths.CONFIG_DIR


def _resolve_preset_dir() -> str:
    return appPaths.PRESET_DIR


def get_db_path() -> str:
    return SettingConfig().db_path


def _load_prompt(file_path: str) -> str:
    full_path = os.path.join(appPaths.ASSETS_DIR, file_path)
    with open(full_path, "r", encoding="utf-8") as f:
        return f.read().strip()


def _load_role_templates(config_dir: str) -> List[RoleTemplatePreset]:
    role_templates_dir = os.path.join(config_dir, "role_templates")
    raw_templates = load_json_objects_from_dir(role_templates_dir)
    templates: list[RoleTemplatePreset] = []
    for raw_template in raw_templates:
        template = RoleTemplatePreset.model_validate(raw_template)
        if not template.soul and template.prompt_file:
            template = template.model_copy(update={"soul": _load_prompt(template.prompt_file)})
        templates.append(template)
    return templates


def _load_teams(config_dir: str) -> List[TeamPreset]:
    teams_dir = os.path.join(config_dir, "teams")
    raw_teams = load_json_objects_from_dir(teams_dir)
    return [TeamPreset.model_validate(team) for team in raw_teams]


def _copy_template_if_missing(src_name: str, dest_dir: str, dest_name: str | None = None) -> None:
    resolved_dest_name = dest_name or src_name
    src_path = os.path.join(appPaths.ASSETS_DIR, src_name)
    dest_path = os.path.join(dest_dir, resolved_dest_name)

    if os.path.isfile(dest_path):
        return

    if not os.path.isfile(src_path):
        raise FileNotFoundError(
            f"配置模板不存在: {src_path}\n"
            f"请检查程序安装是否完整。"
        )

    shutil.copy(src_path, dest_path)


def sync_file_if_changed(src_name: str, dest_dir: str, dest_name: str | None = None) -> None:
    """同步文件到目标目录，不存在或内容不一致时更新。"""
    resolved_dest_name = dest_name or src_name
    src_path = os.path.join(appPaths.ASSETS_DIR, src_name)
    dest_path = os.path.join(dest_dir, resolved_dest_name)

    if not os.path.isfile(src_path):
        raise FileNotFoundError(
            f"模板文件不存在: {src_path}\n"
            f"请检查程序安装是否完整。"
        )

    # 不存在则直接复制
    if not os.path.isfile(dest_path):
        shutil.copy(src_path, dest_path)
        return

    # 内容不一致则更新
    with open(src_path, "r", encoding="utf-8") as f:
        src_content = f.read()
    with open(dest_path, "r", encoding="utf-8") as f:
        dest_content = f.read()

    if src_content != dest_content:
        shutil.copy(src_path, dest_path)


def _load_setting(config_dir: str) -> SettingConfig:
    """读取 `setting.json`。**纯读：绝不建目录、绝不写盘。**

    改造前这里塞了三个写盘副作用（`makedirs` / 补 `setting.json` / 同步 README），
    于是**任何**调 `load(某目录)` 的人都被强制接受副作用——包括只想读配置的测试与
    一行 `python -c` 脚本，结果把 README 写进了仓库里的配置目录。
    现在读路径只负责"读"，目录就绪交给 `ensure_config_dir()`。

    报错必须**能指认是哪个路径**，不许静默用默认值兜底：调用方漏了准备目录时，
    报"目录不存在"比拿一份默认配置跑下去安全得多。
    """
    path = os.path.join(config_dir, "setting.json")

    if not os.path.isdir(config_dir):
        raise FileNotFoundError(
            f"配置目录不存在：{config_dir}（读配置不会自动创建目录；"
            f"启动引导请先调用 configUtil.ensure_config_dir，测试请自己准备目录）"
        )

    if not os.path.isfile(path):
        raise FileNotFoundError(
            f"配置文件不存在：{path}（读配置不会自动补模板；"
            f"请先调用 configUtil.ensure_config_dir 或自行放置 setting.json）"
        )

    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    if not isinstance(cfg, dict):
        raise ValueError(f"setting.json 内容必须是对象: {path}")

    migrate_setting(cfg)

    # 测试环境下支持通过环境变量强制指定 Mock LLM 端口，解决并发测试时的端口冲突。
    # go 驱动（`llm_mock_server`）的剧本按 id 寻址（`/mock/{script_id}/v1/...`），
    # 由 `TEAMAGENT_MOCK_LLM_SCRIPT_ID` 声明；未声明即 python 驱动的老形态（无前缀）。
    mock_port = os.environ.get("TEAMAGENT_MOCK_LLM_PORT")
    mock_script = os.environ.get("TEAMAGENT_MOCK_LLM_SCRIPT_ID")
    mock_prefix = f"/mock/{mock_script}" if mock_script else ""
    if mock_port and os.environ.get("TEAMAGENT_ENV") == "test":
        for p in cfg.get("llm_providers", []):
            p_type = str(p.get("type", "")).lower()
            if p_type == "anthropic":
                p.setdefault("urls", {})["anthropic"] = (
                    f"http://127.0.0.1:{mock_port}{mock_prefix}/v1/messages"
                )
            else:
                p.setdefault("urls", {})[p_type] = (
                    f"http://127.0.0.1:{mock_port}{mock_prefix}/v1/chat/completions"
                )

    return SettingConfig.model_validate(cfg)


def load_json_objects_from_dir(dir_path: str) -> list[dict[str, Any]]:
    """加载目录下全部 json 文件，按文件名排序返回 json 对象列表。"""
    result: list[dict[str, Any]] = []
    for path in sorted(glob.glob(os.path.join(dir_path, "*.json"))):
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError(f"JSON 文件内容必须是对象: {path}")
        result.append(data)
    return result


def get_app_config() -> AppConfig:
    if _cached_app_config is None:
        raise RuntimeError("AppConfig 未初始化，请先调用 configUtil.load(...)")
    return _cached_app_config


def get_language() -> str:
    """获取当前语言设置。"""
    return get_app_config().setting.language


def set_language(lang: str) -> None:
    """修改语言设置并持久化到 setting.json。"""
    update_setting(lambda s: setattr(s, "language", lang))


def is_loaded() -> bool:
    """判断配置是否已加载。"""
    return _cached_app_config is not None


def is_initialized() -> bool:
    """判断系统是否已完成 LLM 服务初始化配置。

    至少有一个已启用的服务时返回 True，否则返回 False。
    若 AppConfig 未加载，返回 False。
    """
    if _cached_app_config is None:
        return False
    setting = _cached_app_config.setting
    if not setting.llm_providers:
        return False
    return setting.is_llm_configured


def is_demo_mode() -> bool:
    """当前是否启用演示模式。"""
    if _cached_app_config is None:
        return False
    return bool(_cached_app_config.setting.demo_mode.enabled)


def load(config_dir: str = None, preset_dir: str = None, force_reload: bool = False) -> AppConfig:
    """一次性加载所有配置，写入缓存并返回。

    Args:
        preset_dir: 指定 role_templates/teams 的查找目录；为 None 时使用默认 preset/。
    """
    global _cached_app_config, _cached_config_dir, _cached_preset_dir

    resolved_config_dir = _resolve_config_dir(config_dir)
    resolved_preset_dir = os.path.abspath(preset_dir) if preset_dir else _resolve_preset_dir()
    if not force_reload and _cached_app_config is not None and _cached_config_dir == resolved_config_dir:
        return _cached_app_config

    role_templates = _load_role_templates(resolved_preset_dir)
    teams = _load_teams(resolved_preset_dir)
    setting = _load_setting(resolved_config_dir)

    app_config = AppConfig(
        role_templates_preset=role_templates,
        teams_preset=teams,
        setting=setting,
    )
    _cached_app_config = app_config
    _cached_config_dir = resolved_config_dir
    _cached_preset_dir = resolved_preset_dir
    return app_config


def update_setting(mutator: Callable[[SettingConfig], None]) -> None:
    """原子性地修改内存中的 SettingConfig，然后同步写回文件。

    mutator 函数接收当前 SettingConfig，直接就地修改字段值。
    调用完成后自动触发 _save_setting_to_file()。
    """
    if _cached_app_config is None:
        raise RuntimeError("AppConfig 未初始化，请先调用 configUtil.load(...)")
    mutator(_cached_app_config.setting)
    _save_setting_to_file()


def _save_setting_to_file() -> None:
    """将当前内存中的 SettingConfig 序列化后写回 setting.json。

    写入策略：先写临时文件再 os.replace，确保原子性。
    采用 JSON 合并写回：读取原文件 → 更新 llm_services / default_llm_server → 写回，
    保留原文件中的 _comment 等非模型字段。
    使用 exclude_defaults=True 排除与默认值相同的字段，保持配置文件精简。
    """
    path = os.path.join(_cached_config_dir, "setting.json")

    # 读取原始 JSON（保留 _comment 等非模型字段）
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)

    setting = _cached_app_config.setting
    
    raw["version"] = setting.version
    raw.pop("llm_services", None)
    raw.pop("default_llm_server", None)
    raw["llm_providers"] = [
        p.model_dump(exclude_defaults=True, mode="json") for p in setting.llm_providers
    ]
    raw["default_models"] = setting.default_models.model_dump(exclude_defaults=True, mode="json")
    raw["context_config"] = setting.context_config.model_dump(exclude_defaults=True, mode="json")

    raw["language"] = setting.language
    raw["development_mode"] = setting.development_mode
    raw["auth"] = setting.auth.model_dump(exclude_defaults=True, mode="json")
    raw["third_party_services"] = setting.third_party_services.model_dump(exclude_defaults=True, mode="json")

    # 清理 null 值后原子写入
    from util import jsonUtil
    raw = jsonUtil.clean_null_values(raw)
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(raw, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp_path, path)
