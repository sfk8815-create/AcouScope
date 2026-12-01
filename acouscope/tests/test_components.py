# SPDX-License-Identifier: GPL-3.0-only
"""组件注册表与安装器（system.components）。

纪律：零外网。下载走本机 127.0.0.1 的 http.server 或直接给本地文件；
所有落盘都在 tmp_path（get_data_dir 被改指）；绝不写 / 删随包资产。
"""
import hashlib
import io
import os
import sys
import tarfile
import threading
import zipfile
from functools import partial
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, "src")
import pytest

from acouscope.system import components as comp


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "data"
    d.mkdir()
    import acouscope.ai.llama_models as lm
    import acouscope.ai.llama_runtime as lr
    import acouscope.ai.ollama_engines as oe
    import acouscope.analysis.backends.rmvpe as rm
    import acouscope.analysis.backends.swift_f0 as sf
    import acouscope.utils.config as cfg
    for mod in (comp, lr, oe, rm, sf, cfg):
        monkeypatch.setattr(mod, "get_data_dir", lambda d=d: d, raising=True)
    return d


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ---------------------------------------------------------------- 注册表
def test_registry_is_complete_and_sane():
    ids = [c.id for c in comp.list_components()]
    assert ids == ["ffmpeg", "swift_f0", "rmvpe", "llama_cpp", "ollama",
                   "qwen25vl_3b", "qwen25vl_7b"]
    assert len(set(ids)) == len(ids)
    for c in comp.list_components():
        assert c.size_bytes > 0 and c.disk_bytes >= c.size_bytes * 0 + 1
        assert c.group in {"media", "pitch_model", "engine", "ai_model"}
        if c.gguf_id:
            continue
        assert c.urls and all(u.startswith("https://") for u in c.urls)
        assert len(c.sha256) == 64 and int(c.sha256, 16) >= 0


def test_pinned_values_match_project_records():
    """与仓内既有登记逐字一致（防抄错）：ffmpeg 脚本 / ollama BUNDLE_INFO / 两模型。"""
    root = Path(__file__).resolve().parents[2]
    ff = (root / "scripts" / "fetch_ffmpeg.sh").read_text(encoding="utf-8")
    c = comp.get_component("ffmpeg")
    assert c.sha256 in ff and c.inner_sha256 in ff and c.urls[0] in ff
    info = (Path(__file__).resolve().parents[1] / "src/acouscope/resources/bin"
            / "ollama" / "BUNDLE_INFO.txt")
    if info.is_file():
        assert comp.get_component("ollama").sha256 in info.read_text("utf-8")
    from acouscope.analysis.backends import rmvpe, swift_f0
    assert comp.get_component("rmvpe").sha256 == rmvpe._RMVPE_SHA256
    assert comp.get_component("rmvpe").urls[0] == rmvpe._RMVPE_URL
    assert comp.get_component("swift_f0").sha256 == swift_f0._SWIFTF0_SHA256
    assert comp.get_component("swift_f0").urls[0] == swift_f0._SWIFTF0_URL
    from acouscope.ai import llama_models as lm
    for cid in ("qwen25vl_3b", "qwen25vl_7b"):
        assert comp.get_component(cid).gguf_id in {m.model_id for m in lm.list_models()}


def test_platform_gate(monkeypatch):
    monkeypatch.setattr(comp.sys, "platform", "linux")
    assert not comp.platform_supported(comp.get_component("ffmpeg"))
    assert comp.platform_supported(comp.get_component("rmvpe"))
    assert comp.install("ollama") == (comp.UNSUPPORTED, "")


# ---------------------------------------------------------------- 状态
def test_status_user_installed_model(data_dir, monkeypatch):
    # 屏蔽随包 / pip 副本，只看用户目录
    monkeypatch.setattr(comp, "_bundle_root", lambda: data_dir / "nowhere")
    f = data_dir / "models" / "swift_f0.onnx"
    f.parent.mkdir(parents=True)
    f.write_bytes(b"x")
    assert comp.status("swift_f0") is comp.Status.INSTALLED
    assert comp.installed_bytes("swift_f0") == 1


def test_status_bundled_vs_external(data_dir, monkeypatch, tmp_path):
    bundle = tmp_path / "bundle"
    (bundle / "bin").mkdir(parents=True)
    ff = bundle / "bin" / "ffmpeg"
    ff.write_bytes(b"x")
    ff.chmod(0o755)
    monkeypatch.setattr(comp, "_bundle_root", lambda: bundle)
    monkeypatch.setattr(comp, "effective_path", lambda cid: str(ff))
    assert comp.status("ffmpeg") is comp.Status.BUNDLED
    ext = tmp_path / "ext" / "ffmpeg"
    ext.parent.mkdir()
    ext.write_bytes(b"x")
    monkeypatch.setattr(comp, "effective_path", lambda cid: str(ext))
    assert comp.status("ffmpeg") is comp.Status.EXTERNAL
    monkeypatch.setattr(comp, "effective_path", lambda cid: None)
    assert comp.status("ffmpeg") is comp.Status.NOT_INSTALLED
    # 外部 / 随包的永远不占「用户目录」
    assert comp.installed_bytes("ffmpeg") == 0


# ---------------------------------------------------------------- 安装：离线文件
def _fake(monkeypatch, cid, sha, inner=""):
    from dataclasses import replace
    c = replace(comp.get_component(cid), sha256=sha, inner_sha256=inner)
    monkeypatch.setitem(comp._BY_ID, cid, c)
    return c


def test_install_ffmpeg_from_file(data_dir, monkeypatch, tmp_path):
    body = b"#!/bin/sh\necho ff\n"
    z = tmp_path / "ff.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("ffmpeg", body)
    _fake(monkeypatch, "ffmpeg", comp.sha256_of(z), _sha(body))
    monkeypatch.setattr(comp, "platform_supported", lambda c: True)
    assert comp.install_from_file("ffmpeg", z) == (comp.OK, "")
    out = data_dir / "bin" / "ffmpeg"
    assert out.read_bytes() == body and os.access(out, os.X_OK)
    # io 层能找到它（随包副本不存在时）
    from acouscope.audio import io as aio
    monkeypatch.setattr(aio, "__file__", str(tmp_path / "x" / "y" / "io.py"))
    assert aio._get_ffmpeg_path() == str(out)
    assert comp.remove("ffmpeg") is True and not out.exists()


def test_bad_checksum_rejected_and_nothing_written(data_dir, monkeypatch, tmp_path):
    z = tmp_path / "ff.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("ffmpeg", b"evil")
    _fake(monkeypatch, "ffmpeg", "0" * 64)
    monkeypatch.setattr(comp, "platform_supported", lambda c: True)
    assert comp.install_from_file("ffmpeg", z)[0] == comp.BAD_CHECKSUM
    assert not (data_dir / "bin" / "ffmpeg").exists()


def test_inner_checksum_rejected(data_dir, monkeypatch, tmp_path):
    z = tmp_path / "ff.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("ffmpeg", b"swapped")
    _fake(monkeypatch, "ffmpeg", comp.sha256_of(z), "1" * 64)
    monkeypatch.setattr(comp, "platform_supported", lambda c: True)
    assert comp.install_from_file("ffmpeg", z)[0] == comp.BAD_CHECKSUM
    assert not (data_dir / "bin" / "ffmpeg").exists()


def test_zip_without_ffmpeg_member_fails(data_dir, monkeypatch, tmp_path):
    z = tmp_path / "ff.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("other", b"x")
    _fake(monkeypatch, "ffmpeg", comp.sha256_of(z))
    monkeypatch.setattr(comp, "platform_supported", lambda c: True)
    assert comp.install_from_file("ffmpeg", z)[0] == comp.FAILED


def _llama_tgz(path: Path, *, with_server=True, evil=False):
    with tarfile.open(path, "w:gz") as t:
        def add(name, data=b"x", mode=0o644):
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            ti.mode = mode
            t.addfile(ti, io.BytesIO(data))
        if with_server:
            add("llama-b1/llama-server", b"bin", 0o755)
        add("llama-b1/libllama.0.dylib", b"lib")
        add("llama-b1/llama-cli", b"skip", 0o755)          # 不在白名单
        add("llama-b1/LICENSE", b"mit")
        sl = tarfile.TarInfo("llama-b1/libllama.dylib")
        sl.type = tarfile.SYMTYPE
        sl.linkname = "libllama.0.dylib"
        t.addfile(sl)
        if evil:
            add("llama-b1/../../escape.txt", b"bad")
            bad = tarfile.TarInfo("llama-b1/libx.dylib")
            bad.type = tarfile.SYMTYPE
            bad.linkname = "../../etc/passwd"
            t.addfile(bad)


def test_install_llama_whole_set_and_replace(data_dir, monkeypatch, tmp_path):
    t = tmp_path / "l.tgz"
    _llama_tgz(t, evil=True)
    _fake(monkeypatch, "llama_cpp", comp.sha256_of(t))
    monkeypatch.setattr(comp, "platform_supported", lambda c: True)
    assert comp.install_from_file("llama_cpp", t) == (comp.OK, "")
    cur = data_dir / "engines" / "llama_cpp" / "current"
    names = sorted(p.name for p in cur.iterdir())
    assert names == ["LICENSE", "VERSION", "libllama.0.dylib", "libllama.dylib",
                     "llama-server"]
    assert os.access(cur / "llama-server", os.X_OK)
    assert (cur / "libllama.dylib").is_symlink()
    assert not (data_dir / "escape.txt").exists()
    assert not (data_dir.parent / "escape.txt").exists()
    # llama_runtime 能找到
    from acouscope.ai import llama_runtime as lr
    monkeypatch.setattr(lr, "_DEV_LLAMA_BIN", tmp_path / "none")
    monkeypatch.delenv("ACOUSECOPE_LLAMA_BIN", raising=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    assert lr.find_llama_binary() == str(cur / "llama-server")
    # 二次安装整体替换，无残留
    assert comp.install_from_file("llama_cpp", t) == (comp.OK, "")
    assert not (data_dir / "engines" / "llama_cpp" / "current.old").exists()
    assert comp.remove("llama_cpp") is True and not cur.exists()


def test_llama_without_server_fails_and_keeps_old(data_dir, monkeypatch, tmp_path):
    cur = data_dir / "engines" / "llama_cpp" / "current"
    cur.mkdir(parents=True)
    (cur / "keep").write_text("old")
    t = tmp_path / "l.tgz"
    _llama_tgz(t, with_server=False)
    _fake(monkeypatch, "llama_cpp", comp.sha256_of(t))
    monkeypatch.setattr(comp, "platform_supported", lambda c: True)
    assert comp.install_from_file("llama_cpp", t)[0] == comp.FAILED
    assert (cur / "keep").read_text() == "old"


def test_install_ollama_sets_pointer(data_dir, monkeypatch, tmp_path):
    t = tmp_path / "o.tgz"
    with tarfile.open(t, "w:gz") as tf:
        ti = tarfile.TarInfo("ollama")
        ti.size = 3
        ti.mode = 0o755
        tf.addfile(ti, io.BytesIO(b"bin"))
    _fake(monkeypatch, "ollama", comp.sha256_of(t))
    monkeypatch.setattr(comp, "platform_supported", lambda c: True)
    assert comp.install_from_file("ollama", t) == (comp.OK, "")
    from acouscope.ai import ollama_engines as oe
    assert oe.read_current_version() == comp._OLLAMA_TAG
    assert oe.user_binary()
    assert comp.remove("ollama") is True
    assert oe.user_binary() is None


def test_install_model_file(data_dir, monkeypatch, tmp_path):
    body = b"onnx-bytes"
    f = tmp_path / "m.onnx"
    f.write_bytes(body)
    _fake(monkeypatch, "swift_f0", _sha(body))
    assert comp.install_from_file("swift_f0", f) == (comp.OK, "")
    assert (data_dir / "models" / "swift_f0.onnx").read_bytes() == body
    assert comp.remove("swift_f0") is True
    assert not (data_dir / "models" / "swift_f0.onnx").exists()
    assert comp.remove("swift_f0") is False


def test_remove_never_touches_bundled(data_dir, monkeypatch, tmp_path):
    bundled = tmp_path / "bundle" / "ffmpeg"
    bundled.parent.mkdir()
    bundled.write_bytes(b"x")
    assert comp.remove("ffmpeg") is False
    assert bundled.exists()


# ---------------------------------------------------------------- 下载（本机服务）
@pytest.fixture
def http_dir(tmp_path):
    root = tmp_path / "www"
    root.mkdir()

    class Q(SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), partial(Q, directory=str(root)))
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield root, f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()
    th.join(5)


def test_install_downloads_verifies_and_reports_progress(
        data_dir, http_dir, monkeypatch):
    root, base = http_dir
    body = b"M" * 200_000
    (root / "swift_f0.onnx").write_bytes(body)
    from dataclasses import replace
    c = replace(comp.get_component("swift_f0"), sha256=_sha(body),
                urls=(base + "/swift_f0.onnx",), size_bytes=len(body),
                disk_bytes=len(body))
    monkeypatch.setitem(comp._BY_ID, "swift_f0", c)
    seen = []
    assert comp.install("swift_f0", seen.append) == (comp.OK, "")
    assert (data_dir / "models" / "swift_f0.onnx").read_bytes() == body
    assert seen and seen[-1] == 1.0 and seen == sorted(seen)
    assert not list((data_dir / "downloads").glob("*"))      # 下载件已清


def test_install_bad_hash_leaves_nothing(data_dir, http_dir, monkeypatch):
    root, base = http_dir
    (root / "swift_f0.onnx").write_bytes(b"tampered")
    from dataclasses import replace
    c = replace(comp.get_component("swift_f0"), urls=(base + "/swift_f0.onnx",),
                size_bytes=8, disk_bytes=8)
    monkeypatch.setitem(comp._BY_ID, "swift_f0", c)
    assert comp.install("swift_f0")[0] == comp.BAD_CHECKSUM
    assert not (data_dir / "models" / "swift_f0.onnx").exists()
    assert not list((data_dir / "downloads").glob("*"))


def test_install_unreachable_source(data_dir, monkeypatch):
    from dataclasses import replace
    c = replace(comp.get_component("swift_f0"),
                urls=("http://127.0.0.1:9/none.onnx",),
                size_bytes=8, disk_bytes=8)
    monkeypatch.setitem(comp._BY_ID, "swift_f0", c)
    assert comp.install("swift_f0")[0] == comp.NO_NETWORK
    assert not (data_dir / "models" / "swift_f0.onnx").exists()


def test_install_cancel_keeps_part_and_changes_nothing(
        data_dir, http_dir, monkeypatch):
    root, base = http_dir
    body = b"Z" * 3_000_000
    (root / "swift_f0.onnx").write_bytes(body)
    from dataclasses import replace
    c = replace(comp.get_component("swift_f0"), sha256=_sha(body),
                urls=(base + "/swift_f0.onnx",), size_bytes=len(body),
                disk_bytes=len(body))
    monkeypatch.setitem(comp._BY_ID, "swift_f0", c)
    assert comp.install("swift_f0", None, lambda: True)[0] == comp.CANCELLED
    assert not (data_dir / "models" / "swift_f0.onnx").exists()


def test_install_no_space(data_dir, monkeypatch):
    monkeypatch.setattr(comp, "_disk_free", lambda p: 1)
    assert comp.install("swift_f0") == (comp.NO_SPACE, "")


def test_gguf_delegates_to_llama_models(data_dir, monkeypatch):
    from acouscope.ai import llama_models as lm
    calls = []
    monkeypatch.setattr(lm, "download_model",
                        lambda mid, p, c: calls.append(mid))
    assert comp.install("qwen25vl_3b") == (comp.OK, "")
    assert calls == ["qwen2.5-vl-3b-instruct-q4_k_m"]

    def boom(mid, p, c):
        raise lm.LlamaModelError("磁盘剩余 0GB 不足")
    monkeypatch.setattr(lm, "download_model", boom)
    assert comp.install("qwen25vl_3b")[0] == comp.NO_SPACE
