# SPDX-License-Identifier: GPL-3.0-only
"""可选组件注册表与安装器（设置 › 组件与模型 的后端）。

设计见 docs/DESIGN_components_and_settings_redesign.md。

* 本模块只做「聚合与适配」：下载底座复用 ai.llama_models._download_from_url
  （Range 续传 / 取消 / 证书错误识别），模型与引擎的现有查找函数保持不动。
* 所有安装动作：先下到 ``.part`` → sha256 硬校验 → 解压到临时目录 → 原子落位。
  任一环节失败，现有状态零改动。
* 只会写用户数据目录（get_data_dir()）；**永不写、永不删**随包（bundled）资产，
  也不动系统里的外部安装。
* 返回值一律是 ``(code, detail)`` 结构化结果，不上抛原始异常 / URL；文案归 UI 层 i18n。
* 当前交付平台：macOS arm64（ffmpeg / llama.cpp / Ollama 三个二进制）。
  模型文件不挑平台。
"""
from __future__ import annotations

import hashlib
import os
import platform
import shutil
import sys
import tarfile
import tempfile
import zipfile
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable

from acouscope.utils.config import get_data_dir

ProgressFn = Callable[[float], None]
CancelFn = Callable[[], bool]


class Status(str, Enum):
    NOT_INSTALLED = "not_installed"
    INSTALLED = "installed"   # 在用户数据目录里，可删除
    BUNDLED = "bundled"       # 随安装包，只读
    EXTERNAL = "external"     # 系统里的其他安装（PATH 等），只读


#: install() / install_from_file() 的结果码
OK = "ok"
CANCELLED = "cancelled"
FAILED = "failed"                # 下载 / 解压 / 落位失败
BAD_CHECKSUM = "bad_checksum"
NO_SPACE = "no_space"
UNSUPPORTED = "unsupported"      # 当前平台无此组件
NO_NETWORK = "no_network"


@dataclass(frozen=True)
class Component:
    id: str
    group: str                    # media | pitch_model | engine | ai_model
    name_key: str                 # i18n 键
    desc_key: str
    size_bytes: int               # 下载大小（实测值，见 docs 附录 A）
    disk_bytes: int               # 落盘后占用（用于磁盘预检）
    urls: tuple[str, ...] = ()
    sha256: str = ""              # 下载件（zip / tgz / 文件本体）的 sha256
    inner_sha256: str = ""        # zip 内二进制的 sha256（可选，多一层防线）
    macos_arm64_only: bool = False
    # 仅 GGUF 组件使用：对应 llama_models 目录里的 model_id
    gguf_id: str = ""


# --------------------------------------------------------------------------
# 事实来源（均已实测，见设计文档附录 A；升级版本时须重新取证再改，禁臆造）
# --------------------------------------------------------------------------
_FFMPEG_ZIP_URL = "https://www.osxexperts.net/ffmpeg80arm.zip"
_LLAMA_TAG = "b10818"
_LLAMA_URL = ("https://github.com/ggml-org/llama.cpp/releases/download/"
              f"{_LLAMA_TAG}/llama-{_LLAMA_TAG}-bin-macos-arm64.tar.gz")
_OLLAMA_TAG = "v0.33.3"
_OLLAMA_URL = ("https://github.com/ollama/ollama/releases/download/"
               f"{_OLLAMA_TAG}/ollama-darwin.tgz")
_RMVPE_URL = ("https://huggingface.co/lj1995/VoiceConversionWebUI/"
              "resolve/main/rmvpe.onnx")
_SWIFT_URL = ("https://github.com/mirkolotzek/swift-f0/releases/download/"
              "v0.1.0/swift_f0.onnx")

_MB = 1 << 20

COMPONENTS: tuple[Component, ...] = (
    Component(
        id="ffmpeg", group="media",
        name_key="components.ffmpeg.name", desc_key="components.ffmpeg.desc",
        size_bytes=22_400_365, disk_bytes=52_000_000,
        urls=(_FFMPEG_ZIP_URL,),
        sha256="0d4efcaf6a098430a708e0af694a84792938921fa126162787ae98c6151d7a95",
        inner_sha256="77d2c853f431318d55ec02676d9b2f185ebfdddb9f7677a251fbe453affe025a",
        macos_arm64_only=True,
    ),
    Component(
        id="swift_f0", group="pitch_model",
        name_key="components.swift_f0.name", desc_key="components.swift_f0.desc",
        size_bytes=399_114, disk_bytes=399_114,
        urls=(_SWIFT_URL,),
        sha256="fa91bb45512b90339cf4b00a599ba8fe3a253c46419fcfe6b46df77a8a8336a5",
    ),
    Component(
        id="rmvpe", group="pitch_model",
        name_key="components.rmvpe.name", desc_key="components.rmvpe.desc",
        size_bytes=361_688_443, disk_bytes=361_688_443,
        urls=(_RMVPE_URL,),
        sha256="5370e71ac80af8b4b7c793d27efd51fd8bf962de3a7ede0766dac0befa3660fd",
    ),
    Component(
        id="llama_cpp", group="engine",
        name_key="components.llama_cpp.name", desc_key="components.llama_cpp.desc",
        size_bytes=11_128_108, disk_bytes=30_000_000,
        urls=(_LLAMA_URL,),
        sha256="0eac0924b2b233a97caa9528422c0573f4ebe247add3e8927c46266acc6c8184",
        macos_arm64_only=True,
    ),
    Component(
        id="ollama", group="engine",
        name_key="components.ollama.name", desc_key="components.ollama.desc",
        size_bytes=159_236_337, disk_bytes=520_000_000,
        urls=(_OLLAMA_URL,),
        sha256="342db03df80bb9db84ff64246031bd5f70c09b59ff52fa5cc9aaae3476cc4a9d",
        macos_arm64_only=True,
    ),
    Component(
        id="qwen25vl_3b", group="ai_model",
        name_key="components.qwen25vl_3b.name",
        desc_key="components.qwen25vl_3b.desc",
        size_bytes=2_774_658_784, disk_bytes=2_774_658_784,
        gguf_id="qwen2.5-vl-3b-instruct-q4_k_m",
    ),
    Component(
        id="qwen25vl_7b", group="ai_model",
        name_key="components.qwen25vl_7b.name",
        desc_key="components.qwen25vl_7b.desc",
        size_bytes=5_536_191_744, disk_bytes=5_536_191_744,
        gguf_id="qwen2.5-vl-7b-instruct-q4_k_m",
    ),
)

_BY_ID = {c.id: c for c in COMPONENTS}


class MissingComponentError(RuntimeError):
    """缺少某个可选组件（可在 设置 › 组件与模型 安装）。

    继承 RuntimeError：既有 ``except RuntimeError / Exception`` 处理不受影响；
    界面层凭 ``cid`` 提示并跳转到组件页。
    """

    def __init__(self, cid: str, message: str):
        super().__init__(message)
        self.cid = cid


#: AI 引擎二进制缺失时，经 failed 信号传递的哨兵文本（界面层据此跳转组件页，
#: 不走「一键切远程」兜底模态）。
MISSING_ENGINE_MSG = "acouscope:missing-engine"


def missing_component_of(exc: object) -> str | None:
    """异常若表示「缺组件」则返回组件 id，否则 None。绝不抛异常。"""
    cid = getattr(exc, "cid", None)
    return cid if isinstance(exc, MissingComponentError) and cid in _BY_ID else None


def list_components() -> tuple[Component, ...]:
    return COMPONENTS


def get_component(cid: str) -> Component:
    return _BY_ID[cid]


def platform_supported(c: Component) -> bool:
    """二进制类组件目前只交付 macOS arm64；模型文件不挑平台。"""
    if not c.macos_arm64_only:
        return True
    return sys.platform == "darwin" and platform.machine() == "arm64"


# --------------------------------------------------------------------------
# 路径
# --------------------------------------------------------------------------
def user_bin_dir() -> Path:
    return get_data_dir() / "bin"


def user_ffmpeg_path() -> Path:
    return user_bin_dir() / "ffmpeg"


def user_llama_dir() -> Path:
    return get_data_dir() / "engines" / "llama_cpp" / "current"


def user_models_dir() -> Path:
    return get_data_dir() / "models"


_MODEL_FILES = {"rmvpe": "rmvpe.onnx", "swift_f0": "swift_f0.onnx"}


def _is_under(path: str | None, root: Path) -> bool:
    if not path:
        return False
    try:
        Path(path).resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _bundle_root() -> Path:
    return Path(__file__).resolve().parents[1] / "resources"


# --------------------------------------------------------------------------
# 状态
# --------------------------------------------------------------------------
def effective_path(cid: str) -> str | None:
    """当前实际生效的文件路径；未安装返回 None。"""
    c = get_component(cid)
    if c.gguf_id:
        from acouscope.ai import llama_models as lm
        return str(lm.model_path(c.gguf_id)) if lm.is_model_ready(c.gguf_id) else None
    if cid == "ffmpeg":
        from acouscope.audio.io import _get_ffmpeg_path
        return _get_ffmpeg_path()
    if cid == "llama_cpp":
        from acouscope.ai.llama_runtime import find_llama_binary
        return find_llama_binary()
    if cid == "ollama":
        from acouscope.ai.ollama_runtime import find_ollama_binary
        return find_ollama_binary()
    if cid == "rmvpe":
        from acouscope.analysis.backends.rmvpe import _resolve_model_path
        return _resolve_model_path()
    if cid == "swift_f0":
        from acouscope.analysis.backends.swift_f0 import _resolve_model_path
        return _resolve_model_path()
    return None


def status(cid: str) -> Status:
    c = get_component(cid)
    path = effective_path(cid)
    if not path:
        return Status.NOT_INSTALLED
    if c.gguf_id:
        return Status.INSTALLED
    data = get_data_dir()
    if _is_under(path, data):
        return Status.INSTALLED
    if _is_under(path, _bundle_root()) or getattr(sys, "_MEIPASS", None) and \
            _is_under(path, Path(sys._MEIPASS)):
        return Status.BUNDLED
    return Status.EXTERNAL


def installed_bytes(cid: str) -> int:
    """用户目录里该组件实际占用（BUNDLED / EXTERNAL / 未装 → 0）。"""
    c = get_component(cid)
    total = 0
    for p in _owned_paths(c):
        try:
            if p.is_dir():
                for f in p.rglob("*"):
                    if f.is_file() and not f.is_symlink():
                        total += f.stat().st_size
            elif p.is_file():
                total += p.stat().st_size
        except OSError:
            pass
    return total


def _owned_paths(c: Component) -> list[Path]:
    """该组件在用户数据目录里的全部落点（remove / 占用统计共用）。"""
    if c.gguf_id:
        from acouscope.ai import llama_models as lm
        info = lm.get_model_info(c.gguf_id)
        return [lm.models_dir() / f.filename for f in info.files]
    if c.id == "ffmpeg":
        return [user_ffmpeg_path()]
    if c.id == "llama_cpp":
        return [user_llama_dir()]
    if c.id == "ollama":
        from acouscope.ai import ollama_engines as oe
        return [oe.user_engines_root()]
    if c.id in _MODEL_FILES:
        return [user_models_dir() / _MODEL_FILES[c.id]]
    return []


# --------------------------------------------------------------------------
# 工具
# --------------------------------------------------------------------------
def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _disk_free(path: Path) -> int:
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return shutil.disk_usage(str(probe)).free


def _download(c: Component, dest: Path, on_progress: ProgressFn | None,
              is_cancelled: CancelFn | None) -> str:
    """把 c.urls 依次尝试下载到 dest（经 .part 续传）。返回结果码。"""
    from acouscope.ai.interpreter import CancelledError
    from acouscope.ai import llama_models as lm

    part = dest.with_name(dest.name + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    for url in c.urls:
        for _attempt in range(3):
            resume = part.stat().st_size if part.is_file() else 0
            try:
                ok = lm._download_from_url(url, part, resume, c.size_bytes,
                                           is_cancelled, on_progress)
            except CancelledError:
                return CANCELLED
            except lm._InterruptedStream:
                continue          # 断流：保留 .part，续传重试
            except Exception:
                ok = False
            if ok and part.is_file():
                os.replace(part, dest)
                return OK
            break                 # 该源不可用 → 换下一个源
    return NO_NETWORK


# --------------------------------------------------------------------------
# 落位
# --------------------------------------------------------------------------
def _safe_member(name: str) -> bool:
    p = Path(name)
    return not p.is_absolute() and ".." not in p.parts


def _install_file(c: Component, src: Path) -> str:
    """单文件模型：校验后原子落到 models/。"""
    target = user_models_dir() / _MODEL_FILES[c.id]
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    shutil.copyfile(src, tmp)
    os.replace(tmp, target)
    return OK


def _install_ffmpeg(c: Component, src: Path) -> str:
    with tempfile.TemporaryDirectory(dir=_ensure(user_bin_dir())) as td:
        try:
            with zipfile.ZipFile(src) as z:
                names = [n for n in z.namelist() if n == "ffmpeg"]
                if not names:
                    return FAILED
                z.extract("ffmpeg", td)
        except (zipfile.BadZipFile, OSError):
            return FAILED
        out = Path(td) / "ffmpeg"
        if c.inner_sha256 and sha256_of(out).lower() != c.inner_sha256:
            return BAD_CHECKSUM
        os.chmod(out, 0o755)
        os.replace(out, user_ffmpeg_path())
    return OK


_LLAMA_KEEP_PREFIX = ("lib",)
_LLAMA_KEEP_NAMES = ("llama-server", "ggml-metal-tuning", "LICENSE")


def _install_llama(c: Component, src: Path) -> str:
    """整套同目录落位（llama-server + dylib）：先解到临时目录，再整体替换 current/。"""
    dest = user_llama_dir()
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".llama_", dir=dest.parent))
    try:
        with tarfile.open(src, "r:gz") as tar:
            for m in tar.getmembers():
                parts = Path(m.name).parts
                if len(parts) != 2 or not _safe_member(m.name):
                    continue              # 只取 <顶层目录>/<文件>
                base = parts[1]
                if not (base in _LLAMA_KEEP_NAMES
                        or base.startswith(_LLAMA_KEEP_PREFIX)):
                    continue
                if m.issym():
                    # 符号链接只允许指向同目录内的文件名
                    if "/" in m.linkname or ".." in m.linkname:
                        continue
                    os.symlink(m.linkname, tmp / base)
                elif m.isfile():
                    f = tar.extractfile(m)
                    if f is None:
                        continue
                    with open(tmp / base, "wb") as out:
                        shutil.copyfileobj(f, out)
                    os.chmod(tmp / base, 0o755 if m.mode & 0o111 else 0o644)
        if not os.access(tmp / "llama-server", os.X_OK):
            return FAILED
        (tmp / "VERSION").write_text(_LLAMA_TAG, encoding="utf-8")
        old = dest.with_name("current.old")
        shutil.rmtree(old, ignore_errors=True)
        if dest.exists():
            os.replace(dest, old)
        os.replace(tmp, dest)
        shutil.rmtree(old, ignore_errors=True)
        return OK
    except (tarfile.TarError, OSError):
        return FAILED
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _install_ollama(c: Component, src: Path) -> str:
    from acouscope.ai import ollama_engines as oe
    root = oe._ensure_root()
    ver_dir = root / _OLLAMA_TAG
    if not oe._extract_tgz(src, ver_dir):
        return FAILED
    try:
        oe._set_current_version(_OLLAMA_TAG)
    except OSError:
        return FAILED
    return OK


def _ensure(p: Path) -> Path:
    p.mkdir(parents=True, exist_ok=True)
    return p


_INSTALLERS = {
    "ffmpeg": _install_ffmpeg,
    "llama_cpp": _install_llama,
    "ollama": _install_ollama,
    "rmvpe": _install_file,
    "swift_f0": _install_file,
}


def _finalize(c: Component, archive: Path) -> str:
    """校验 sha256 并落位（下载件与「从本地文件安装」共用）。"""
    if c.sha256 and sha256_of(archive).lower() != c.sha256:
        return BAD_CHECKSUM
    return _INSTALLERS[c.id](c, archive)


# --------------------------------------------------------------------------
# 对外动作
# --------------------------------------------------------------------------
def install(cid: str, on_progress: ProgressFn | None = None,
            is_cancelled: CancelFn | None = None) -> tuple[str, str]:
    """下载并安装；阻塞（由 UI 后台线程调用）。返回 (结果码, 详情)。"""
    c = get_component(cid)
    if not platform_supported(c):
        return (UNSUPPORTED, "")
    if c.gguf_id:
        return _install_gguf(c, on_progress, is_cancelled)
    dl_dir = _ensure(get_data_dir() / "downloads")
    if _disk_free(dl_dir) < c.size_bytes + c.disk_bytes:
        return (NO_SPACE, "")
    archive = dl_dir / Path(c.urls[0]).name
    code = _download(c, archive, on_progress, is_cancelled)
    if code != OK:
        return (code, "")
    try:
        code = _finalize(c, archive)
    finally:
        if code != OK:
            archive.unlink(missing_ok=True)   # 校验失败的下载件不留
    if code == OK:
        archive.unlink(missing_ok=True)
        if on_progress:
            on_progress(1.0)
    return (code, "")


def install_from_file(cid: str, path: str | Path) -> tuple[str, str]:
    """从用户已下载的本地文件安装（离线用）：同样做 sha256 硬校验。"""
    c = get_component(cid)
    if not platform_supported(c):
        return (UNSUPPORTED, "")
    if c.gguf_id:
        return (UNSUPPORTED, "")
    p = Path(path)
    if not p.is_file():
        return (FAILED, "")
    return (_finalize(c, p), "")


def _install_gguf(c: Component, on_progress, is_cancelled) -> tuple[str, str]:
    from acouscope.ai import llama_models as lm
    from acouscope.ai.interpreter import CancelledError
    try:
        lm.download_model(c.gguf_id, on_progress, is_cancelled)
    except CancelledError:
        return (CANCELLED, "")
    except lm.LlamaModelError as exc:
        text = str(exc)
        return (NO_SPACE if "磁盘" in text else FAILED, "")
    except Exception:
        return (FAILED, "")
    return (OK, "")


def remove(cid: str) -> bool:
    """删除用户目录里的安装；BUNDLED / EXTERNAL 不动。返回是否删除了东西。"""
    c = get_component(cid)
    removed = False
    for p in _owned_paths(c):
        try:
            if c.id == "ollama":
                from acouscope.ai import ollama_engines as oe
                oe.restore_default()
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
                removed = True
            elif p.exists() or p.is_symlink():
                p.unlink()
                removed = True
        except OSError:
            pass
    return removed
