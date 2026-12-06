import io
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import desktopEntry


class TestReadDesktopParams:
    def test_missing_flag(self):
        with pytest.raises(desktopEntry.DesktopParamError) as exc_info:
            desktopEntry._read_desktop_params({})
        assert exc_info.value.code == desktopEntry.ERROR_INVALID_ENV

    def test_invalid_port(self):
        with pytest.raises(desktopEntry.DesktopParamError):
            desktopEntry._read_desktop_params({
                "TOGOSPACE_DESKTOP": "1",
                "TOGOSPACE_DESKTOP_PORT": "abc",
                "TOGOSPACE_DESKTOP_TOKEN": "token",
            })

    def test_port_out_of_range(self):
        with pytest.raises(desktopEntry.DesktopParamError):
            desktopEntry._read_desktop_params({
                "TOGOSPACE_DESKTOP": "1",
                "TOGOSPACE_DESKTOP_PORT": "70000",
                "TOGOSPACE_DESKTOP_TOKEN": "token",
            })

    def test_empty_token(self):
        with pytest.raises(desktopEntry.DesktopParamError):
            desktopEntry._read_desktop_params({
                "TOGOSPACE_DESKTOP": "1",
                "TOGOSPACE_DESKTOP_PORT": "8180",
                "TOGOSPACE_DESKTOP_TOKEN": "   ",
            })

    def test_valid_params(self):
        params = desktopEntry._read_desktop_params({
            "TOGOSPACE_DESKTOP": "1",
            "TOGOSPACE_DESKTOP_PORT": "18180",
            "TOGOSPACE_DESKTOP_TOKEN": "secret",
            "TOGOSPACE_PARENT_PID": "123",
        })
        assert params.port == 18180
        assert params.token == "secret"
        assert params.parent_pid == 123

    def test_invalid_parent_pid_ignored(self):
        params = desktopEntry._read_desktop_params({
            "TOGOSPACE_DESKTOP": "1",
            "TOGOSPACE_DESKTOP_PORT": "8180",
            "TOGOSPACE_DESKTOP_TOKEN": "secret",
            "TOGOSPACE_PARENT_PID": "not-a-pid",
        })
        assert params.parent_pid is None


class TestMarkers:
    def test_ready_marker_format(self, capsys):
        desktopEntry.emit_ready("127.0.0.1", 8180)
        assert capsys.readouterr().out == "[TOGO] READY url=http://127.0.0.1:8180\n"

    def test_migration_markers(self, capsys):
        desktopEntry.emit_migration_start()
        desktopEntry.emit_migration_end()
        assert capsys.readouterr().out.splitlines() == [
            "[TOGO] MIGRATION_START",
            "[TOGO] MIGRATION_END",
        ]

    def test_error_marker_is_single_line(self, capsys):
        desktopEntry.emit_error(2, "第一行\n第二行")
        out = capsys.readouterr().out
        assert out == "[TOGO] ERROR code=2 message=第一行 第二行\n"


class TestOutputEncoding:
    """#245：Windows 上 stdout 默认 cp1252，中文 marker 会抛 UnicodeEncodeError 吞掉真实错误。"""

    @staticmethod
    def _cp1252_stdout() -> tuple[io.BytesIO, io.TextIOWrapper]:
        raw = io.BytesIO()
        return raw, io.TextIOWrapper(raw, encoding="cp1252", errors="strict", newline="\n")

    def test_configure_output_encoding_makes_chinese_readable(self, monkeypatch):
        raw, stream = self._cp1252_stdout()
        monkeypatch.setattr(desktopEntry.sys, "stdout", stream)
        monkeypatch.setattr(desktopEntry.sys, "stderr", stream)

        desktopEntry._configure_output_encoding()
        desktopEntry.emit_error(desktopEntry.ERROR_INVALID_ENV, "TOGOSPACE_DESKTOP 必须为 1")
        stream.flush()

        text = raw.getvalue().decode("utf-8")  # 真按 UTF-8 写出来了
        assert "[TOGO] ERROR code=1 message=TOGOSPACE_DESKTOP 必须为 1" in text
        assert "\\u" not in text  # 不是转义形态：用户看到的是中文

    def test_emit_marker_falls_back_when_stream_cannot_reconfigure(self, monkeypatch):
        """流没有 reconfigure（pythonw / 特殊重定向）时，marker 仍必须以转义形态送出去。"""

        class ExplodingStream:
            def __init__(self):
                self.buffer = io.BytesIO()

            def write(self, _text):  # 模拟 cp1252 strict 下 print 抛错
                raise UnicodeEncodeError("charmap", "必", 0, 1, "character maps to <undefined>")

            def flush(self):
                pass

        stream = ExplodingStream()
        monkeypatch.setattr(desktopEntry.sys, "stdout", stream)

        desktopEntry._configure_output_encoding()  # 无 reconfigure ⇒ 静默跳过
        desktopEntry.emit_error(desktopEntry.ERROR_INVALID_ENV, "必须为 1")  # 不得抛异常

        written = stream.buffer.getvalue()
        assert b"[TOGO] ERROR code=1 message=" in written
        assert b"\\u5fc5" in written  # 中文退化成转义，但 code 已送达外壳


class TestApplyDesktopOverrides:
    """桌面形态 bind_host 口径（#487）：**缺省只监听本机，显式配置优先**。

    这里用真 `SettingConfig` 而不是 `SimpleNamespace`，因为判定「用户到底有没有写这一项」
    靠的是 pydantic v2 的 `model_fields_set`——用假对象就验不到这条判据本身。
    """

    @staticmethod
    def _setting(monkeypatch, **overrides):
        from util.configUtil.configTypes import SettingConfig

        setting = SettingConfig.model_validate(overrides)
        app_config = SimpleNamespace(setting=setting)
        monkeypatch.setattr(desktopEntry.configUtil, "get_app_config", lambda: app_config)
        return setting

    @staticmethod
    def _apply(monkeypatch, port=18180, token="secret"):
        update_setting = MagicMock()
        monkeypatch.setattr(desktopEntry.configUtil, "update_setting", update_setting)
        changed = desktopEntry._apply_desktop_overrides(
            desktopEntry.DesktopParams(port=port, token=token, parent_pid=None)
        )
        return changed, update_setting

    def test_absent_bind_host_defaults_to_loopback(self, monkeypatch):
        """新装（模板不带 bind_host）⇒ 桌面版只监听 127.0.0.1，不对局域网开放。"""
        setting = self._setting(monkeypatch, bind_port=8180)
        # 前提必须在 apply 之前查：pydantic 的字段赋值本身也会把该字段记进 model_fields_set
        assert "bind_host" not in setting.model_fields_set, "前提：这一项没被显式配置"

        changed, update_setting = self._apply(monkeypatch)

        assert setting.bind_host == "127.0.0.1"
        assert setting.bind_port == 18180  # 端口仍取外壳传入值
        assert setting.auth.enabled is True  # 强制鉴权不受 bind_host 影响
        assert setting.auth.token == "secret"
        assert changed is True
        update_setting.assert_called_once()

    @pytest.mark.parametrize("configured", ["0.0.0.0", "127.0.0.1", "192.168.31.23"])
    def test_explicit_bind_host_is_respected(self, monkeypatch, configured):
        """显式写了就照用户的来：0.0.0.0 开放局域网、127.0.0.1 只本机（都不能被强行改掉）。"""
        setting = self._setting(monkeypatch, bind_host=configured)

        self._apply(monkeypatch)

        assert setting.bind_host == configured

    def test_blank_bind_host_falls_back_to_loopback(self, monkeypatch, caplog):
        """写了空串/空白 ⇒ 当坏配置处理，回落回环并告警（不能让 Tornado 监听全部网卡）。"""
        setting = self._setting(monkeypatch, bind_host="   ")

        with caplog.at_level("WARNING"):
            self._apply(monkeypatch)

        assert setting.bind_host == "127.0.0.1"
        assert any("bind_host 为空" in record.message for record in caplog.records), caplog.text

    def test_auth_is_forced_even_with_wildcard_bind(self, monkeypatch):
        """对局域网开放时鉴权仍必须强制开启（交付标准第 3 条）。"""
        setting = self._setting(monkeypatch, bind_host="0.0.0.0", auth_enabled=False, token="")

        self._apply(monkeypatch)

        assert setting.bind_host == "0.0.0.0"
        assert setting.auth.enabled is True
        assert setting.auth.token == "secret"

    def test_same_auth_values_do_not_persist(self, monkeypatch):
        setting = self._setting(
            monkeypatch, bind_host="127.0.0.1", bind_port=18180, auth={"enabled": True, "token": "secret"}
        )

        changed, update_setting = self._apply(monkeypatch)

        assert changed is False
        update_setting.assert_not_called()


def test_config_template_does_not_pin_bind_host():
    """新装模板不得写死 `bind_host`（#487 的落点前提）。

    模板一旦写了 `0.0.0.0`，桌面形态会把它当成「用户显式配置」照单全收，等于新装即对
    局域网开放。非桌面形态（Docker/服务器）不受影响：它取的是 `SettingConfig` 的默认值
    `0.0.0.0`，与模板是否写这一项无关。
    """
    import json
    from pathlib import Path

    template_path = Path(desktopEntry.appPaths.ASSETS_DIR) / "config_template.json"
    template = json.loads(template_path.read_text(encoding="utf-8"))

    assert "bind_host" not in template, f"模板不允许写 bind_host：{template.get('bind_host')!r}"


class TestStdinProbe:
    def test_eof_triggers_shutdown(self):
        called = threading.Event()
        thread = desktopEntry._install_stdin_probe(
            on_eof=called.set,
            stream=io.StringIO(""),
        )
        thread.join(timeout=2)
        assert called.is_set()
