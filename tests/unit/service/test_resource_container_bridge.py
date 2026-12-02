"""容器环境文件桥接回归测试（#433 任务 4）。

分两层测：

1. **纯函数**（`map_container_path_to_host` / `extract_single_tar_member` /
   `build_single_file_tar`）：挂载点映射与 TAR 成员拦截的全部判据都在这里钉住，
   包括最容易被漏掉的「目录 / 软链接是 `docker cp` 的正常成功返回」；
2. **分派**（`upload_from_agent` / `download_to_agent_env`）：用假 `DockerCli` 与
   假 `agentService.get_exec_env_state` 验证三路分派走对了分支、以及 `team_shared`
   只读约束。

真实 `docker cp` 子进程不在这里跑（需要 docker daemon）：`_read_container_tar` 的
超时/取消按进程组回收复用的是 `DockerCli._terminate`，那条路径由
`tests/unit/service/containerService/test_docker_cli.py` 的
`test_timeout_kills_child_process_and_raises` / `test_cancellation_kills_child_process`
覆盖（真子进程 + 真 killpg）。
"""

from __future__ import annotations

import io
import os
import tarfile

import pytest

from constants import CONTAINER_SELF_MOUNT_PATH, CONTAINER_SHARED_MOUNT_PATH, ExecEnv
from dal.db import gtResourceManager
from exception import TogoException
from model.coreModel.agentModel import ExecEnvState
from service import agentService, resourceService
from service.containerService.dockerCli import DockerCliError
from tests.unit.service.conftest import AGENT_ID, TEAM_ID


# ─────────────────────────────────────────────────────────────────────────────
# 假件
# ─────────────────────────────────────────────────────────────────────────────


class _FakeCli:
    """只实现资源桥接用到的两个动作：`run`（用于 `test -e` / `cp -`）与 `binary_path`。"""

    def __init__(self, *, exists_in_container: bool = False, fail_cp: bool = False) -> None:
        self.binary_path = "/usr/bin/docker"
        self.exists = exists_in_container
        self.fail_cp = fail_cp
        self.calls: list[tuple[list[str], bytes | None]] = []

    async def run(self, args, *, timeout_sec, stdin_data=None):
        self.calls.append((list(args), stdin_data))
        if args[:1] == ["exec"]:
            if self.exists:
                return None
            raise DockerCliError("exit status 1", None, returncode=1)
        if self.fail_cp:
            raise DockerCliError("cp failed", None, returncode=1, stderr="boom")
        return None


@pytest.fixture
def container_env(env, monkeypatch):
    """在共用 `env` 基础上把 Agent 置为容器环境，并塞入假 `DockerCli`。"""
    cli = _FakeCli()

    def _state(agent_id: int) -> ExecEnvState:  # noqa: ARG001
        return ExecEnvState(exec_env=ExecEnv.CONTAINER, current_container_id="a1b2c3d4e5f6")

    monkeypatch.setattr(agentService, "get_exec_env_state", _state)
    monkeypatch.setattr(resourceService, "_docker_cli", lambda: cli)
    return env, cli


# ─────────────────────────────────────────────────────────────────────────────
# 1. 纯函数
# ─────────────────────────────────────────────────────────────────────────────


def test_map_container_path_to_host_only_maps_known_mounts():
    """只有两个已知挂载点会被映射；`/tmp/x` 这类容器私有路径一律不映射。"""
    agent_workdir = "/host/ws/team_a/agent/阿张"
    shared_workdir = "/host/ws/team_a/shared"

    assert resourceService.map_container_path_to_host(
        f"{CONTAINER_SELF_MOUNT_PATH}/notes.md",
        agent_workdir=agent_workdir,
        shared_workdir=shared_workdir,
    ) == (os.path.join(agent_workdir, "notes.md"), "self")

    assert resourceService.map_container_path_to_host(
        f"{CONTAINER_SHARED_MOUNT_PATH}/docs/a.csv",
        agent_workdir=agent_workdir,
        shared_workdir=shared_workdir,
    ) == (os.path.join(shared_workdir, "docs", "a.csv"), "shared")

    # 前缀相近但不是挂载点：不能误判（`/workspace/selfish` 不是 `/workspace/self` 之下）
    assert resourceService.map_container_path_to_host(
        "/workspace/selfish/x", agent_workdir=agent_workdir, shared_workdir=shared_workdir
    ) == (None, None)
    assert resourceService.map_container_path_to_host(
        "/tmp/x", agent_workdir=agent_workdir, shared_workdir=shared_workdir
    ) == (None, None)
    # 挂载点本身是目录，不能当文件传
    assert resourceService.map_container_path_to_host(
        CONTAINER_SELF_MOUNT_PATH, agent_workdir=agent_workdir, shared_workdir=shared_workdir
    ) == (None, None)


def _tar_with(*members) -> bytes:
    """按 (name, type, payload) 构造 TAR（type 用 tarfile 常量）。"""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, kind, payload in members:
            info = tarfile.TarInfo(name=name)
            if kind == tarfile.REGTYPE:
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))
            else:
                info.type = kind
                if kind == tarfile.SYMTYPE:
                    info.linkname = "/etc/passwd"
                archive.addfile(info)
    return buffer.getvalue()


def test_build_single_file_tar_roundtrip():
    """构造出的 TAR 能被自己的解析器读回（同一份口径，不会"自洽地错"）。"""
    payload = resourceService.build_single_file_tar("a.csv", b"column\n1\n")
    name, data = resourceService.extract_single_tar_member(payload, limit_bytes=1024)
    assert (name, data) == ("a.csv", b"column\n1\n")


def test_extract_accepts_regular_file_and_uses_basename():
    """正常文件取 basename 作为落盘名（`docker cp` 会带容器内目录结构）。"""
    payload = _tar_with(("app/data/report.csv", tarfile.REGTYPE, b"x,y\n1,2\n"))
    name, data = resourceService.extract_single_tar_member(payload, limit_bytes=1024)
    assert name == "report.csv"
    assert data == b"x,y\n1,2\n"


@pytest.mark.parametrize(
    ("members", "expected_code", "message_fragment"),
    [
        # 目录：`docker cp` 对目录是**成功**返回（打包成目录成员），不拦就会"上传成功且内容为空"
        ((("etc", tarfile.DIRTYPE, b""),), resourceService.ERR_RESOURCE_SOURCE_INVALID, "目录"),
        # 软链接：`docker cp` 把 symlink 打包成 symlink 成员，不拦就等于绕过 realpath 校验
        ((("link.csv", tarfile.SYMTYPE, b""),), resourceService.ERR_RESOURCE_SOURCE_INVALID, "软链接"),
        # 硬链接同理
        ((("hard.csv", tarfile.LNKTYPE, b""),), resourceService.ERR_RESOURCE_SOURCE_INVALID, "软链接"),
        # 空文件
        ((("empty.csv", tarfile.REGTYPE, b""),), resourceService.ERR_RESOURCE_EMPTY, "空文件"),
        # 多成员（路径是目录但被 docker 打成多个成员时的兜底）
        (
            (("a.csv", tarfile.REGTYPE, b"1"), ("b.csv", tarfile.REGTYPE, b"2")),
            resourceService.ERR_RESOURCE_SOURCE_INVALID,
            "单个文件",
        ),
        # 超限
        ((("big.csv", tarfile.REGTYPE, b"x" * 64),), resourceService.ERR_RESOURCE_TOO_LARGE, "上限"),
    ],
)
def test_extract_rejects_non_regular_members(members, expected_code, message_fragment):
    """每条判据都要能指认**是哪一条**挡住的。

    只断言 error_code 会漏掉一类"看起来对、其实是别的分支兜住"的情况：软链接的
    error_code 与"非普通文件"完全一样，把 symlink 那条判据删掉后，`not member.isfile()`
    会接着挡住它，用例仍然全绿——判据已经死了却没人知道。所以同时钉住文案。
    """
    payload = _tar_with(*members)
    limit = 32 if expected_code == resourceService.ERR_RESOURCE_TOO_LARGE else 1024
    with pytest.raises(TogoException) as err:
        resourceService.extract_single_tar_member(payload, limit_bytes=limit)
    assert err.value.error_code == expected_code
    assert message_fragment in err.value.error_message, err.value.error_message


def test_extract_rejects_garbage_payload():
    """`docker cp` 出错时 stdout 可能不是 TAR：必须报「读取失败」而不是崩在 tarfile 上。"""
    with pytest.raises(TogoException) as err:
        resourceService.extract_single_tar_member(b"not a tar at all", limit_bytes=1024)
    assert err.value.error_code == resourceService.ERR_RESOURCE_SOURCE_INVALID


# ─────────────────────────────────────────────────────────────────────────────
# 2. 分派（上传）
# ─────────────────────────────────────────────────────────────────────────────


async def test_upload_from_self_mount_goes_through_host_path(container_env):
    """`/workspace/self/x` 映射回宿主 Agent 工作目录，不入库成容器私有路径。"""
    env, cli = container_env
    (env.agent_workdir / "notes.md").write_text("hello", encoding="utf-8")

    row = await resourceService.upload_from_agent(
        team_id=TEAM_ID,
        creator_id=AGENT_ID,
        agent_id=AGENT_ID,
        file_path=f"{CONTAINER_SELF_MOUNT_PATH}/notes.md",
        agent_workdir=str(env.agent_workdir),
    )

    assert row.resource_path == "/notes.md"
    assert cli.calls == [], "挂载点文件不该走 docker cp"


async def test_upload_from_shared_mount_allowed(container_env):
    """`/workspace/team_shared/x` 可**读**（共享目录的写限制是下载侧的事）。"""
    env, cli = container_env
    shared = env.team_workdir / "shared"
    (shared / "spec.md").write_text("spec", encoding="utf-8")

    row = await resourceService.upload_from_agent(
        team_id=TEAM_ID,
        creator_id=AGENT_ID,
        agent_id=AGENT_ID,
        file_path=f"{CONTAINER_SHARED_MOUNT_PATH}/spec.md",
        agent_workdir=str(env.agent_workdir),
    )

    assert row.resource_path == "/spec.md"
    assert cli.calls == []


async def test_upload_from_container_private_path_uses_docker_cp(container_env, monkeypatch):
    """容器私有路径走 `docker cp` TAR 流；落盘名取成员名。"""
    env, cli = container_env
    payload = resourceService.build_single_file_tar("data.csv", b"a,b\n1,2\n")

    async def _fake_read(_cli, container_id, container_path, *, limit_bytes):
        assert container_id == "a1b2c3d4e5f6"
        assert container_path == "/tmp/data.csv"
        return payload

    monkeypatch.setattr(resourceService, "_read_container_tar", _fake_read)

    row = await resourceService.upload_from_agent(
        team_id=TEAM_ID,
        creator_id=AGENT_ID,
        agent_id=AGENT_ID,
        file_path="/tmp/data.csv",
        agent_workdir=str(env.agent_workdir),
    )

    assert row.resource_path == "/data.csv"
    assert row.size_bytes == len(b"a,b\n1,2\n")
    blob = os.path.join(str(env.root), *row.storage_rel_path.split("/"))
    assert open(blob, "rb").read() == b"a,b\n1,2\n"


async def test_upload_relative_path_in_container_is_rejected(container_env):
    """容器环境下的相对路径无法在宿主侧判定指向，必须报错要求绝对路径。"""
    env, _ = container_env
    with pytest.raises(TogoException) as err:
        await resourceService.upload_from_agent(
            team_id=TEAM_ID,
            creator_id=AGENT_ID,
            agent_id=AGENT_ID,
            file_path="notes.md",
            agent_workdir=str(env.agent_workdir),
        )
    assert err.value.error_code == resourceService.ERR_RESOURCE_SOURCE_INVALID
    assert "绝对路径" in err.value.error_message


async def test_upload_from_mount_rejects_escape_outside_mount_dir(container_env):
    """#442：宿主侧边界放开后，容器模式的两个挂载支路仍必须落在各自挂载目录内。

    `/workspace/self/../../secret.txt` 映射回宿主就是 `<agent_workdir>/../../secret.txt`
    —— 留在团队目录里、但在该 Agent 的工作目录外。这条**曾经**由宿主函数的
    `is_path_within(source, team_workdir)` 顺手拦着；该判定按授权去掉后必须在这里判，
    否则容器里的 Agent 用 `../` 就拿到了宿主任意读权限（容器隔离在这条通道上失效）。
    """
    env, _ = container_env
    (env.team_workdir / "secret.txt").write_text("top secret", encoding="utf-8")

    with pytest.raises(TogoException) as self_escape:
        await resourceService.upload_from_agent(
            team_id=TEAM_ID,
            creator_id=AGENT_ID,
            agent_id=AGENT_ID,
            file_path=f"{CONTAINER_SELF_MOUNT_PATH}/../../secret.txt",
            agent_workdir=str(env.agent_workdir),
        )
    assert self_escape.value.error_code == resourceService.ERR_RESOURCE_SOURCE_INVALID
    assert CONTAINER_SELF_MOUNT_PATH in self_escape.value.error_message

    with pytest.raises(TogoException) as shared_escape:
        await resourceService.upload_from_agent(
            team_id=TEAM_ID,
            creator_id=AGENT_ID,
            agent_id=AGENT_ID,
            file_path=f"{CONTAINER_SHARED_MOUNT_PATH}/../secret.txt",
            agent_workdir=str(env.agent_workdir),
        )
    assert shared_escape.value.error_code == resourceService.ERR_RESOURCE_SOURCE_INVALID
    assert CONTAINER_SHARED_MOUNT_PATH in shared_escape.value.error_message

    assert await gtResourceManager.count_resources(TEAM_ID) == 0, "越界源不得入库"


# ─────────────────────────────────────────────────────────────────────────────
# 3. 分派（下载）
# ─────────────────────────────────────────────────────────────────────────────



async def _one_resource(env):
    return await resourceService.upload_from_bytes(
        team_id=TEAM_ID,
        creator_id=AGENT_ID,
        data=b"payload",
        source_name="a.csv",
        resource_path="/reports/a.csv",
    )


async def test_download_to_self_mount_writes_host_file(container_env):
    """目标在 `/workspace/self` 下 ⇒ 直接写宿主的 Agent 工作目录。"""
    env, cli = container_env
    row = await _one_resource(env)

    result = await resourceService.download_to_agent_env(
        team_id=TEAM_ID,
        agent_id=AGENT_ID,
        agent_workdir=str(env.agent_workdir),
        resource_id=row.id,
        dest_path=f"{CONTAINER_SELF_MOUNT_PATH}/a.csv",
    )

    assert (env.agent_workdir / "a.csv").read_bytes() == b"payload"
    assert result["path"] == str((env.agent_workdir / "a.csv").resolve())
    assert cli.calls == []


async def test_download_to_mount_rejects_escape_outside_mount_dir(container_env):
    """#442：容器模式的下载支路仍只能写进自己的挂载目录（宿主侧才允许任意路径）。

    三向都钉：挂载内可用（正向打底）、`/workspace/self/../../../x` 必须拒、
    容器模式下的相对路径（同样落到宿主）也必须拒。后两条在旧实现里被宿主函数的
    `is_path_within(target, agent_workdir)` 顺手挡着，改为挂载支路显式判定。
    """
    env, _ = container_env
    row = await _one_resource(env)

    ok = await resourceService.download_to_agent_env(
        team_id=TEAM_ID,
        agent_id=AGENT_ID,
        agent_workdir=str(env.agent_workdir),
        resource_id=row.id,
        dest_path=f"{CONTAINER_SELF_MOUNT_PATH}/ok.csv",
    )
    assert ok["path"] == str((env.agent_workdir / "ok.csv").resolve())
    assert (env.agent_workdir / "ok.csv").read_bytes() == b"payload"

    with pytest.raises(TogoException) as self_escape:
        await resourceService.download_to_agent_env(
            team_id=TEAM_ID,
            agent_id=AGENT_ID,
            agent_workdir=str(env.agent_workdir),
            resource_id=row.id,
            dest_path=f"{CONTAINER_SELF_MOUNT_PATH}/../../../escape.csv",
            overwrite=True,
        )
    assert self_escape.value.error_code == resourceService.ERR_RESOURCE_DEST_INVALID
    assert CONTAINER_SELF_MOUNT_PATH in self_escape.value.error_message
    assert not (env.workspace / "escape.csv").exists()

    with pytest.raises(TogoException) as rel_escape:
        await resourceService.download_to_agent_env(
            team_id=TEAM_ID,
            agent_id=AGENT_ID,
            agent_workdir=str(env.agent_workdir),
            resource_id=row.id,
            dest_path="../../../rel-escape.csv",
            overwrite=True,
        )
    assert rel_escape.value.error_code == resourceService.ERR_RESOURCE_DEST_INVALID
    assert not (env.workspace / "rel-escape.csv").exists()


async def test_download_to_shared_mount_is_rejected(container_env):
    """`team_shared` 禁写：团队共享目录不该成为"资源落地"的写入口。"""
    env, _ = container_env
    row = await _one_resource(env)

    with pytest.raises(TogoException) as err:
        await resourceService.download_to_agent_env(
            team_id=TEAM_ID,
            agent_id=AGENT_ID,
            agent_workdir=str(env.agent_workdir),
            resource_id=row.id,
            dest_path=f"{CONTAINER_SHARED_MOUNT_PATH}/a.csv",
        )
    assert err.value.error_code == resourceService.ERR_RESOURCE_DEST_INVALID
    assert not (env.team_workdir / "shared" / "a.csv").exists()


async def test_download_to_container_private_path_sends_tar(container_env):
    """容器私有绝对路径 ⇒ 构造单文件 TAR 送入 `docker cp - <cid>:<dir>`。"""
    env, cli = container_env
    row = await _one_resource(env)

    result = await resourceService.download_to_agent_env(
        team_id=TEAM_ID,
        agent_id=AGENT_ID,
        agent_workdir=str(env.agent_workdir),
        resource_id=row.id,
        dest_path="/tmp/a.csv",
        overwrite=True,
    )

    assert result["path"] == "a1b2c3d4e5f6:/tmp/a.csv"
    cp_calls = [call for call in cli.calls if call[0][:1] == ["cp"]]
    assert len(cp_calls) == 1
    args, stdin_data = cp_calls[0]
    assert args == ["cp", "-", "a1b2c3d4e5f6:/tmp"]
    name, data = resourceService.extract_single_tar_member(stdin_data, limit_bytes=1024)
    assert (name, data) == ("a.csv", b"payload")


async def test_download_to_container_rejects_existing_target_without_overwrite(container_env):
    """容器内目标已存在且未开 overwrite ⇒ 拒绝（`test -e` 退出码 1 才是"不存在"）。"""
    env, cli = container_env
    cli.exists = True
    row = await _one_resource(env)

    with pytest.raises(TogoException) as err:
        await resourceService.download_to_agent_env(
            team_id=TEAM_ID,
            agent_id=AGENT_ID,
            agent_workdir=str(env.agent_workdir),
            resource_id=row.id,
            dest_path="/tmp/a.csv",
        )
    assert err.value.error_code == resourceService.ERR_RESOURCE_EXISTS
    assert [call for call in cli.calls if call[0][:1] == ["cp"]] == []


async def test_upload_from_agent_falls_back_to_host_when_not_loaded(env):
    """Agent 未加载 ⇒ `agentService.get_exec_env_state` 返回宿主，走宿主规则。

    这条同时钉住一个口径：执行环境只存在于 Driver 内存，后端重启后一律回到宿主；
    所以这里**不**替换 `get_exec_env_state`（用真实实现），走的就是线上默认路径。
    """
    (env.agent_workdir / "notes.md").write_text("host-content", encoding="utf-8")

    row = await resourceService.upload_from_agent(
        team_id=TEAM_ID,
        creator_id=AGENT_ID,
        agent_id=AGENT_ID,
        file_path=str(env.agent_workdir / "notes.md"),
        agent_workdir=str(env.agent_workdir),
    )
    assert row.resource_path == "/notes.md"

    # #442 起宿主路径不再要求落在团队工作目录内 ⇒ 目录外也能入库
    outside = env.workspace / "secret.txt"
    outside.write_text("secret", encoding="utf-8")
    outside_row = await resourceService.upload_from_agent(
        team_id=TEAM_ID,
        creator_id=AGENT_ID,
        agent_id=AGENT_ID,
        file_path=str(outside),
        agent_workdir=str(env.agent_workdir),
    )
    assert outside_row.resource_path == "/secret.txt"

    # 保留项：不存在的路径仍按宿主规则拒
    with pytest.raises(TogoException) as err:
        await resourceService.upload_from_agent(
            team_id=TEAM_ID,
            creator_id=AGENT_ID,
            agent_id=AGENT_ID,
            file_path=str(env.workspace / "does-not-exist.txt"),
            agent_workdir=str(env.agent_workdir),
        )
    assert err.value.error_code == resourceService.ERR_RESOURCE_SOURCE_INVALID
