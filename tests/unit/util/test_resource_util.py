r"""`util.resourceUtil` 单元测试（#433 任务 2 验收：覆盖边界情况）。

每个用例只回答一个问题，且问题都是「会真的出错」的那种：

- 路径归一：省略 / 结尾 `/` 是**约定用法**（不是错误），而 `..` / `\` / `//` / 控制字符
  是**真错误**——这两类必须分开判，混在一起的实现会把正常用法当非法输入拒掉；
- 前缀语义相关的字符（`_`、`%`）必须**允许**出现在 `resource_path` 里，它们是普通字符
  而非通配符（DAL 用半开区间而不是 `LIKE`，这里锁住「允许」这一半）；
- MIME：扩展名纠正只针对**通用声明值**，具体声明值要尊重；
- `is_path_within`：软链接逃逸必须被拒（`abspath` 版实现会在这里绿着漏）。
"""

from __future__ import annotations

import os

import pytest

from util.resourceUtil import (
    MAX_PATH_DEPTH,
    MAX_PATH_LENGTH,
    detect_mime_type,
    is_path_within,
    normalize_resource_path,
    sanitize_file_name,
)


class TestSanitizeFileName:
    def test_strips_path_prefixes_from_both_separators(self):
        assert sanitize_file_name("a/b/c.csv") == ("c.csv", None)
        assert sanitize_file_name("C:\\tmp\\c.csv") == ("c.csv", None)
        assert sanitize_file_name("  report.md  ") == ("report.md", None)

    @pytest.mark.parametrize("raw", [None, "", "   ", "/", "a/", "..", "."])
    def test_rejects_empty_or_dot_only_names(self, raw):
        assert sanitize_file_name(raw) == (None, "invalid_file_name")

    @pytest.mark.parametrize("bad", ["a\x00b.csv", "a\nb.csv", "a\x7fb.csv"])
    def test_rejects_control_chars(self, bad):
        assert sanitize_file_name(bad) == (None, "invalid_file_name")


class TestNormalizeResourcePath:
    def test_empty_or_slash_uses_source_name(self):
        assert normalize_resource_path(None, "a.csv") == ("/a.csv", None)
        assert normalize_resource_path("", "a.csv") == ("/a.csv", None)
        assert normalize_resource_path("/", "a.csv") == ("/a.csv", None)

    def test_trailing_slash_appends_source_name(self):
        assert normalize_resource_path("/reports/", "a.csv") == ("/reports/a.csv", None)
        assert normalize_resource_path("/reports/2024/", "a.csv") == ("/reports/2024/a.csv", None)

    def test_missing_leading_slash_is_added(self):
        assert normalize_resource_path("reports/q4/sales.csv", "x.csv") == (
            "/reports/q4/sales.csv",
            None,
        )

    @pytest.mark.parametrize(
        "bad",
        [
            "/a/../b.csv",
            "/../b.csv",
            "/a/./b.csv",
            "\\a\\b.csv",
            "a\\b.csv",
            "/a//b.csv",
            "//a/b.csv",
            "/a/\x01b.csv",
            "/a/b\x7f.csv",
        ],
    )
    def test_rejects_escape_and_separator_abuse(self, bad):
        assert normalize_resource_path(bad, "fallback.csv") == (None, "invalid_resource_path")

    def test_rejects_too_deep_path(self):
        deep = "/" + "/".join(f"s{index}" for index in range(MAX_PATH_DEPTH + 1)) + "/a.csv"
        assert normalize_resource_path(deep, "a.csv") == (None, "invalid_resource_path")
        ok = "/" + "/".join(f"s{index}" for index in range(MAX_PATH_DEPTH - 1)) + "/a.csv"
        assert normalize_resource_path(ok, "a.csv") == (ok, None)

    def test_rejects_too_long_path(self):
        long_name = "a" * (MAX_PATH_LENGTH + 1)
        assert normalize_resource_path("/" + long_name, "a.csv") == (None, "invalid_resource_path")

    def test_requires_valid_source_name_only_when_it_is_used(self):
        # 需要靠源文件名补齐（空路径 / 结尾 `/`）时，源文件名非法必须拒绝
        assert normalize_resource_path("", "..") == (None, "invalid_file_name")
        assert normalize_resource_path("/reports/", "..") == (None, "invalid_file_name")
        # 显式给了完整路径时，源文件名不参与拼接 ⇒ 不必有效
        assert normalize_resource_path("/reports/a.csv", "..") == ("/reports/a.csv", None)

    @pytest.mark.parametrize(
        "path",
        ["/report_2024/sales.csv", "/100%/a.csv", "/a b/c.csv", "/报告/销售.csv", "/a.b/c"],
    )
    def test_allows_sql_wildcards_and_unicode(self, path):
        """`_` / `%` / 空格 / 中文都是**合法普通字符**：DAL 用半开区间而非 `LIKE`，
        所以它们不该被这里拦掉（否则按前缀筛选时用户无法上传同名路径）。"""
        assert normalize_resource_path(path, "x.csv") == (path, None)


class TestDetectMimeType:
    def test_extension_overrides_generic_declared_type(self):
        assert detect_mime_type("a.csv", "application/octet-stream") == "text/csv"
        assert detect_mime_type("a.md", None) == "text/markdown"
        assert detect_mime_type("a.svg", "binary/octet-stream") == "image/svg+xml"

    def test_specific_declared_type_wins_over_unknown_extension(self):
        assert detect_mime_type("a.dat", "image/png") == "image/png"
        assert detect_mime_type("a.bin", "application/pdf; charset=binary") == "application/pdf"

    def test_falls_back_to_octet_stream(self):
        assert detect_mime_type("a.unknownext", None) == "application/octet-stream"

    def test_mimetypes_module_is_used_for_common_types(self):
        assert detect_mime_type("a.png", None) == "image/png"
        assert detect_mime_type("a.pdf", None) == "application/pdf"


class TestIsPathWithin:
    def test_inside_and_equal_are_true(self, tmp_path):
        root = tmp_path / "root"
        root.mkdir()
        child = root / "a" / "b.csv"
        child.parent.mkdir()
        child.write_text("x", encoding="utf-8")
        assert is_path_within(str(child), str(root)) is True
        assert is_path_within(str(root), str(root)) is True

    def test_outside_and_prefix_sibling_are_false(self, tmp_path):
        root = tmp_path / "root"
        root.mkdir()
        sibling = tmp_path / "root_evil"
        sibling.mkdir()
        (sibling / "x.csv").write_text("x", encoding="utf-8")
        assert is_path_within(str(sibling / "x.csv"), str(root)) is False
        # 字符串前缀陷阱：`/root_evil` 以 `/root` 开头，但不是它的子目录
        assert is_path_within(str(sibling), str(root)) is False

    def test_symlink_escape_is_false(self, tmp_path):
        """软链接指向 root 之外 ⇒ 必须判越界（`abspath` 实现会误判为在内部）。"""
        root = tmp_path / "root"
        root.mkdir()
        secret = tmp_path / "setting.json"
        secret.write_text("{}", encoding="utf-8")
        link = root / "passwd_like.json"
        os.symlink(secret, link)
        assert is_path_within(str(link), str(root)) is False

    def test_symlink_inside_root_is_true(self, tmp_path):
        root = tmp_path / "root"
        root.mkdir()
        real = root / "real.csv"
        real.write_text("x", encoding="utf-8")
        link = root / "link.csv"
        os.symlink(real, link)
        assert is_path_within(str(link), str(root)) is True
