# 设计文档：「组件与模型」下载中心 + 设置界面重设计

> 状态：**已确认，P1 已实施（后端 + 页面）；P2、P3 待做**。日期：2026-11-27。
> 用户已确认（2026-11-27）：仅 macOS arm64；Ollama 也改为按需下载；保留 `full` 离线包。
> 进度：步 0 ✅ · 1a ✅（`system/components.py` + 20 例）· 1b ✅（`ui/widgets/components_page.py` + 12 例，挂为设置第 7 页）· 1c ✅（缺 ffmpeg 与缺 AI 引擎时提示并跳页，`tests/test_components_missing.py` 11 例；音高模型缺失沿用既有「询问并下载」流程，未改）· 2a ✅ 2c ✅（`ui/widgets/settings_shell.py`：分组导航 + 搜索 + 页头 + 卡片；「关于」页；10 例）· 2b ✅（8 页全部改为「分组卡片 + 设置行」，开关换拨动式；测试 `test_settings_controls.py` 16 例；未拆 `settings_dialog.py` 文件） · **已定（用户 2026-11-27）：设置做成独立顶层窗口（非模态、单实例、约 980×700），不再放侧栏；面板 <640 宽时仍退化为顶部下拉** · 3 部分：首启提示 ✅、core/full 口径与文档 ✅；**未重新打包、未实测新体积**（需构建机），导出脚本剔除口径未改。
> 范围：`acouscope/`。不涉及 `Essay_writing/`（用户铁律：不碰、不改、不入 git）。
> 本文所有事实均取自当前 HEAD 的实读；标「待核」的项在动手前必须先核实，不得臆造。

---

## 一、目标

1. 把外部依赖（ffmpeg、模型、引擎等）统一放到设置里，由用户自行选择安装，缩小安装包。
2. 重做设置界面：左栏分组导航 + 搜索，右侧「标题 + 副标题 + 卡片」，参照用户给的截图。

非目标：不改分析算法、不改 Rust 核心、不改录音设置页（`RecordSettingsDialog`）、不改 AI 对话页逻辑。

---

## 二、现状调研（实读）

### 2.1 外部依赖清单

| 依赖 | 大小 | 当前位置 | 查找顺序（现有代码） | 下载能力 |
|---|---|---|---|---|
| Ollama 引擎 | 501 MB | `resources/bin/ollama/` | env → 用户级 `engines/ollama` → 包内 → 外部（`ollama_runtime.find_ollama_binary`） | 仅「升级」：`ollama_engines.perform_upgrade`（取最新版 + sha256 + 解压） |
| RMVPE 模型 | 345 MB | `resources/models/rmvpe.onnx` | 用户 `models/` → `_MEIPASS` → 开发副本（`rmvpe._resolve_model_path`） | 有：`RMVPEBackend.download_model(progress_cb)`，来源 HuggingFace，带 sha256 |
| SwiftF0 模型 | 0.4 MB | `resources/models/swift_f0.onnx` | 同上，另有 pip 包内回退 | 有：`SwiftF0Backend.download_model` |
| ffmpeg | 49 MB | `resources/bin/ffmpeg` | 包内 → 系统 PATH（`audio/io._get_ffmpeg_path`） | 无 |
| llama.cpp（llama-server + 动态库） | 约 24 MB | `resources/bin/llama-server`、`lib*.dylib` | env → `_MEIPASS` → 包内 → PATH（`llama_runtime`） | 无 |
| Qwen2.5-VL 3B / 7B（GGUF） | 2.8 GB / 5.5 GB | 用户数据目录 | — | 有：`llama_models.download_model`（HF + hf-mirror 双源、断点重试、sha256、磁盘预检） |
| 可选 pip 包 scipy / samplerate / pyaudio / mcp | 小 | 虚拟环境 | 缺失时自动回退 | 无（不属于本次范围，只做状态显示） |

内置合计约 **920 MB**（ollama 501 + rmvpe 345 + ffmpeg 49 + llama 约 24）。
所有内置二进制均为 macOS arm64（见 `01_Builds/BUILD_MATRIX.md`），放进其他平台包只会白涨体积。

用户数据目录：`get_data_dir()`（macOS = `~/Library/Application Support/AcouScope`）。
现有落点：`models/`（音高模型）、`engines/ollama/`（引擎）。

### 2.2 现有设置界面

- 文件 `ui/widgets/settings_dialog.py`，2408 行，类 `SettingsDialog(QWidget)`。
- 由 `main_window.py:2299` 懒构建，常驻左栏「设置」页（单实例）。
- 结构：`QListWidget`（`nav_list`）+ `QStackedWidget`（`stack`），6 页：常规、音频设备、AI、界面、快捷键、导出（另有 `_build_mcp_tab` 方法）。
- 窄态（H9）：左栏隐藏，改为顶部 `nav_combo` 下拉。
- 每页由 `_wrap_page` 套 `QScrollArea`。
- 主题走 `ui/theme.py` 的令牌与 QSS；`theme.get_icon(name)` 取图标。
- 相关测试（需一并维护）：`tests/test_settings_ai_v2.py`、`test_settings_drawer.py`、`test_gui_audit2_settings_20261107.py`、`test_mcp_settings_r1.py`。

### 2.3 问题

- 导航平铺 6 项，无分组、无搜索。
- 依赖的安装入口散落（AI 页里有模型下载，音高模型无入口，ffmpeg 无入口）。
- 单文件 2408 行，页面构建全在一个类里，难维护。

---

## 三、总体方案

分三期，每期独立可交付、可回滚、先跑测试再进下一期。

| 期 | 内容 | 是否改变安装包 |
|---|---|---|
| P1 | 新增「组件与模型」后端 + 页面（与旧设置并存，作为新增页） | 否 |
| P2 | 重做设置外壳（分组导航、搜索、页头、卡片） | 否 |
| P3 | 安装包瘦身：把可下载组件移出包，首次启动引导 | 是 |

顺序理由：P1 先让「下载」跑通并验证；P3 依赖 P1，且需要用户在构建机上验证，风险最大，放最后。

---

## 四、P1：组件管理后端

### 4.1 新模块 `acouscope/ai/components.py`（暂名，待确认）

统一的「组件注册表」，不重写任何现有下载代码，只做适配与聚合。

```python
@dataclass(frozen=True)
class Component:
    id: str            # "ffmpeg" | "ollama" | "llama_cpp" | "rmvpe" | "swift_f0" | "qwen25vl_3b" | "qwen25vl_7b"
    group: str         # "engine" | "pitch_model" | "ai_model" | "media"
    name_key: str      # i18n 键
    desc_key: str
    size_bytes: int    # 下载大小（实测/官方给出，不得估算后冒充）
    required_by: tuple[str, ...]   # 哪些功能依赖它，如 ("mp3/m4a 导入",)
    platforms: tuple[str, ...]     # 支持的平台

# 每个组件提供四个动作（Protocol）：
def status(c) -> Status          # NOT_INSTALLED | INSTALLED | BUNDLED | EXTERNAL | UPDATE_AVAILABLE | ERROR
def install(c, on_progress, is_cancelled) -> bool
def remove(c) -> bool            # 只删用户目录里的；BUNDLED/EXTERNAL 不可删
def location(c) -> str | None    # 实际生效路径，供界面展示
```

状态含义：

- `BUNDLED`：来自安装包，只读，不可在界面删除（P3 之后新包不再有）。
- `EXTERNAL`：来自系统（如 PATH 里的 ffmpeg、用户自装 ollama）。
- `INSTALLED`：来自用户数据目录，可删。

### 4.2 各组件适配

| 组件 | install | status 判据 | 备注 |
|---|---|---|---|
| rmvpe / swift_f0 | 调现有 `download_model` | `_resolve_model_path()` 是否命中，命中位置决定 BUNDLED / INSTALLED | 复用，零改动 |
| qwen25vl_3b/7b | 调 `llama_models.download_model` | `is_model_ready(id)` | 复用；界面显示 `min_ram_gb`，内存不足给黄色提示，不阻止 |
| ollama | 新增「首次安装」，复用 `ollama_engines` 的下载、sha256、解压 | `find_ollama_binary()` 来源判定 | 现有 `perform_upgrade` 已能做，只需让它在「无任何版本」时也能跑（待核） |
| ffmpeg | **新增**，下载单个二进制到 `get_data_dir()/bin/ffmpeg` | `_get_ffmpeg_path()` 来源判定 | 需要 `_get_ffmpeg_path` 增加「用户目录」候选，置于包内之前（待核顺序） |
| llama_cpp | **新增**，整套同目录落位（llama-server + dylib） | `find_llama_server()` 来源判定 | 同 ollama：整套替换，不得单文件替换 |

### 4.3 下载规范（所有新增下载必须满足）

1. 先下到临时文件 `*.part`，校验通过后 `os.replace` 到目标；失败删除 `.part`。
2. sha256 硬校验；不符即失败，不落位。
3. 下载前磁盘空间预检（沿用 `precheck_disk`）。
4. 可取消、可显示进度（字节数与百分比），在 `QThread` 里跑，界面不卡。
5. 失败重试 + 备用镜像（沿用 `llama_models` 的主站 + hf-mirror 做法）。
6. 只允许 https；证书过期给出明确提示（沿用 `_CertStaleError`）。
7. 不执行下载来的任何内容，不 chmod 之外的操作；二进制 `chmod +x` 后，macOS 需清除隔离属性（待核：`com.apple.quarantine`，urllib 下载的文件通常不带，但解压 tgz 后需实测）。

### 4.4 ★ 必须先核实的外部事实（不得臆造）

动手前逐项取证并记入本文「附录 A」：

| 待核项 | 取证方式 |
|---|---|
| ffmpeg 官方/可信的 macOS arm64 静态构建下载地址、许可证（GPL/LGPL）、sha256 | 查官方发布页；对比现包内 ffmpeg 的 `-version` 与 `-buildconf`，确认许可证是否与本项目 GPL-3.0-only 兼容 |
| llama.cpp 官方 release 的 macOS arm64 资产名与 sha256 | GitHub releases；对照 `resources/bin/LICENSE-llama.cpp.txt` 与现版本 0.23.0（dylib 版本号） |
| Ollama 当前内置版本与官方 sha256 | `scripts/fetch_ollama.sh` 已有 v0.33.3 的核对记录；以官方 `sha256sum.txt` 现读为准 |
| Windows / Linux / Intel Mac 是否要支持 | 询问用户；默认**只做 macOS arm64**（本版只发布 Apple Silicon） |

### 4.5 失败与降级

- 未安装 ffmpeg 时导入 mp3 等：弹出明确提示「需要安装 ffmpeg」，带按钮跳转到「组件与模型」页（替换 `main_window.py:8207` 附近现有的 pydub 提示文案）。
- 未安装音高模型时选择对应后端：同样提示并跳转，不静默回退到其他算法（避免用户以为用了 RMVPE 实际没用）。
- 未安装 Ollama / llama.cpp / 模型时打开 AI 对话：保持现有「懒启动」逻辑，失败文案增加跳转。

---

## 五、P1：组件页界面

页面名「组件与模型」，放在「系统」分组。

```
┌ 组件与模型 ────────────────────────────────────────────┐
│ 按需安装可选组件，节省磁盘空间。               [刷新状态]  │
│                                                          │
│ ┌ 媒体 ──────────────────────────────────────────────┐ │
│ │ ffmpeg    读取 mp3 / m4a / aac 等格式   49 MB        │ │
│ │ ● 已安装（系统）   /opt/homebrew/bin/ffmpeg   [重新安装]│ │
│ └──────────────────────────────────────────────────────┘ │
│ ┌ 音高模型 ──────────────────────────────────────────┐ │
│ │ RMVPE     高精度音高追踪（人声）        345 MB       │ │
│ │ ○ 未安装   [安装]   ▓▓▓▓░░░░ 42%  [取消]            │ │
│ └──────────────────────────────────────────────────────┘ │
│ ┌ AI 引擎与模型 ─────────────────────────────────────┐ │
│ │ Ollama / llama.cpp / Qwen2.5-VL 3B / 7B ...         │ │
│ └──────────────────────────────────────────────────────┘ │
│ 占用空间合计：…   位置：~/Library/Application Support/… [打开文件夹] │
└──────────────────────────────────────────────────────────┘
```

每张组件卡片：名称、一行用途、大小、状态点（绿 / 灰 / 橙 / 红）、生效路径、按钮（安装 / 取消 / 删除 / 重新安装）、进度条（仅下载中显示）。
内存不足的 AI 模型：橙色提示一行，不禁用按钮。

AI 页里原有的模型下载区**保留入口但改为跳转**到本页对应卡片，避免两处各维护一套（P2 完成时做）。

---

## 六、P2：设置外壳重设计

### 6.1 布局（对照用户截图）

```
┌ 左栏（固定宽，约 220） ┬ 右栏 ───────────────────────────────┐
│ 设置                  │ 页标题（大）                          │
│ [🔍 搜索设置…]        │ 副标题（灰）                          │
│ ─ 偏好设置            │ ┌ 卡片 ────────────────────────────┐ │
│ ▣ 常规               │ │ 卡片标题                           │ │
│ ▣ 界面               │ │ 设置项：名称 + 说明      [控件]    │ │
│ ▣ 音频设备           │ │ ──────────────────────────────── │ │
│ ▣ 导出               │ │ 设置项 …                           │ │
│ ▣ 快捷键             │ └────────────────────────────────────┘ │
│ ─ 智能               │                                        │
│ ▣ AI                 │                                        │
│ ▣ MCP                │                                        │
│ ─ 系统               │                                        │
│ ▣ 组件与模型          │                                        │
│ ▣ 关于               │                                        │
└───────────────────────┴────────────────────────────────────────┘
```

分组与现有页的对应（页内容**先原样搬**，不在本期改控件逻辑）：

| 分组 | 页 | 来源 |
|---|---|---|
| 偏好设置 | 常规 | `_build_general_tab` |
| | 界面 | `_build_interface_tab` |
| | 音频设备 | `_build_audio_device_tab` |
| | 导出 | `_build_export_tab` |
| | 快捷键 | `_build_shortcuts_tab` |
| 智能 | AI | `_build_ai_tab` |
| | MCP | `_build_mcp_tab` |
| 系统 | 组件与模型 | P1 新增 |
| | 关于 | 新增（版本、许可证 GPL-3.0-only、检查更新入口，若现有 `update_checker` 可复用） |

### 6.2 新通用控件（放 `ui/widgets/settings/` 新目录）

| 控件 | 作用 |
|---|---|
| `SettingsNav` | 分组标题 + 带图标项 + 选中态；替换 `nav_list` |
| `SettingsSearch` | 搜索框，按页标题与「设置项名称 + 说明」关键字过滤，命中后跳转并高亮 |
| `PageHeader` | 大标题 + 副标题 |
| `SettingsCard` | 圆角卡片，可带标题与图标 |
| `SettingRow` | 一行：左名称 + 说明，右控件；行间分隔线 |
| `ToggleSwitch` | 拨动开关，替代部分复选框（仅用于布尔项，保持 `isChecked/setChecked/toggled` 同名接口，旧代码与测试无需改） |

约束：

- 颜色、圆角、间距一律取 `theme` 令牌，不写 hex 与 px 字面量（沿用现有「禁 hex/px」纪律）。
- 深色 / 浅色主题都要通过。
- 窄态：沿用 H9 的下拉折叠，阈值不变。
- 搜索索引由各页构建时通过 `SettingRow` 自动登记，不手写第二份文案表。

### 6.3 拆文件

`settings_dialog.py`（2408 行）按页拆为 `ui/widgets/settings/pages/*.py`，`SettingsDialog` 只保留外壳与跨页协调。
**拆分只搬代码，不改行为**；每搬一页先跑该页相关测试。保留 `from acouscope.ui.widgets.settings_dialog import SettingsDialog` 与既有公开属性名（测试与 `main_window` 依赖），避免连锁改动。

### 6.4 i18n

现有设置文案键形如 `settings.tab.*`。新增键按同命名空间添加：`settings.group.*`、`settings.page.<id>.title/subtitle`、`settings.components.*`。
项目要求多语言（zh / zh-TW / en / ja / ko 等，以 `scripts/i18n_parity.py` 的口径为准，待核语种清单）：新键必须五语齐，并用 `i18n_parity.py` 守卫；**禁止先放占位后补**（`ORDER_PREFLIGHT` #10）。

---

## 七、P3：安装包瘦身

> 本期改打包脚本，会影响发布。动手前须单独得到用户确认。

1. 从包内移除：`resources/bin/ollama/`（501 MB）、`resources/models/rmvpe.onnx`（345 MB）、`resources/bin/ffmpeg`（49 MB）、llama.cpp 整套（约 24 MB）。预计减约 **900 MB**。
2. 保留在包内：`swift_f0.onnx`（0.4 MB，作为默认音高后端，开箱即用）。
3. 现有 release 已有 `core` / `full` 两件（`05_Release/release_out_0.99.20261011`）：瘦身后 `core` 即新默认包；`full` 是否保留作离线安装包由用户决定。
4. 首次启动引导：检测缺失组件后，在状态栏或一次性提示条里提示「可在 设置 › 组件与模型 安装」，不弹模态框、不强制。
5. 需改文件（待核）：`AcouScope.spec`、`scripts/build_macos.sh`、`04_Buildkit/*`、`01_Builds/BUILD_MATRIX.md` 的体积描述。
6. 离线用户：提供「从本地文件安装」按钮（选择已下载的文件，校验 sha256 后落位），避免无网络环境无法使用。

---

## 八、测试计划

原则：无测试不修复；不编造输出；沿用 `QT_QPA_PLATFORM=offscreen`。

| 范围 | 内容 |
|---|---|
| 后端 | 注册表完整性（每个组件有 id/大小/来源）；`status` 各分支（用 `tmp_path` + monkeypatch 模拟 BUNDLED / INSTALLED / EXTERNAL / 缺失）；下载：`.part` → 校验 → `replace`；sha256 不符不落位；取消清理；磁盘不足拒绝；离线安装 |
| 下载 | 一律用本地 `http.server`（127.0.0.1）或注入 opener，**测试不得访问外网** |
| 界面 | 组件页每种状态渲染；点击安装触发线程且界面不阻塞；搜索命中并跳转；深浅主题；窄态折叠 |
| 回归 | 每期结束后逐文件跑全套（项目既有做法：全量一次跑会随机段错误，需逐文件，见 `scripts/run_tests_per_file.sh`） |
| 已知环境项 | `test_essay_writing_guard.py` 3 例因 `Essay_writing/` 缺失而失败，**不处理**；`test_engine_lifecycle.py::test_stale_entry_inside_app_dir_is_reaped` 在受限沙箱因 `ps` 被拦而失败，用户终端实测 16 例全过 |
| 基线 | 起点：4150 例收集；新增后在 FACTS 登记新基线 |

---

## 九、风险与对策

| 风险 | 对策 |
|---|---|
| ffmpeg 许可证（GPL 构建与分发方式） | 先核 `-buildconf`，在附录 A 记录；下载由用户触发，不随包分发，降低分发义务，但仍需在 `THIRD-PARTY-NOTICES.md` 登记（待用户确认是否改该文件） |
| 第三方下载地址失效 | 双源 + 本地文件安装兜底；地址与 sha256 集中在注册表一处，便于更新 |
| 拆 `settings_dialog.py` 破坏既有测试 | 保持类名、公开属性名、导入路径不变；逐页搬、逐页测 |
| 窄屏 / 主题回归 | 复用 H9 逻辑；新增深浅主题截图核对 |
| 瘦身包用户首次体验变差 | 默认保留 SwiftF0；引导提示；离线安装按钮 |
| 下载线程与界面销毁竞态（项目已有「全量长进程 SIGSEGV」历史，见 `main_window.py:2130` 注释） | 线程对象由页面持有，页面销毁前 `cancel + wait`；不在析构里碰 Qt 对象 |

---

## 十、工期拆分与交付物

| 步 | 交付 | 验收 |
|---|---|---|
| 0 | 附录 A 事实核实（地址、sha256、许可证） | 逐项给出命令与逐字结果 |
| 1a | `components.py` + 后端测试 | 新增测试全绿，旧测试不回退 |
| 1b | 组件页 UI（暂挂在现有设置作为第 7 页） | 离屏渲染测试 + 真机手动下载一次小文件（SwiftF0） |
| 1c | 缺失组件时的跳转提示（ffmpeg、模型） | 对应测试 |
| 2a | 新通用控件 + `SettingsNav` + 搜索 | 控件单测 |
| 2b | 逐页搬迁并套新外壳 | 每页相关测试全绿 |
| 2c | 「关于」页 + i18n 五语齐 | `i18n_parity.py` 通过 |
| 3a | 打包脚本改动（不动现有产物） | 构建机出包，体积实测 |
| 3b | 首次启动引导 + 离线安装 | 测试 + 真机冷启动验证 |

每步结束：先做 `backup:` 提交（项目铁律），再报告改动清单与 diff。

---

## 十一、待用户确认的决定

1. 平台范围：仅 macOS arm64（推荐，与本版发布一致），还是同时规划 Windows / Linux / Intel？
2. Ollama 是否也改为「按需下载」（省 501 MB，最大的一块）？
3. 是否保留 `full` 离线包？
4. 「关于」页是否纳入（截图里有；现有代码已有 `about_dialog.py`，可复用内容）？
5. 是否同意把 `settings_dialog.py` 按页拆文件（利于维护，但改动面大）？
6. ffmpeg 来源：沿用现包内同一份构建的重新托管，还是改用某官方静态构建？这取决于附录 A 的许可证核实结果。

---

## 附录 A：外部事实核实记录（2026-11-27 实测）

| 项 | 命令 / 来源 | 逐字结果 |
|---|---|---|
| 现包 ffmpeg 版本 | `resources/bin/ffmpeg -version` | `ffmpeg version 8.0 ... configuration: ... --enable-gpl --enable-libx264 --enable-libx265 ...`（GPL 构建） |
| 现包 ffmpeg sha256 | `shasum -a 256 resources/bin/ffmpeg` | `77d2c853f431318d55ec02676d9b2f185ebfdddb9f7677a251fbe453affe025a`，与 `scripts/fetch_ffmpeg.sh` 的 `FFMPEG_BIN_SHA256` 逐字一致 |
| ffmpeg 下载件 | `curl -sIL https://www.osxexperts.net/ffmpeg80arm.zip` | `HTTP/2 200`，`content-length: 22400365`；zip sha256 取 `fetch_ffmpeg.sh` 既有记录 `0d4efcaf…d7a95` |
| llama.cpp 资产 | `curl -sIL .../ggml-org/llama.cpp/releases/download/b10818/llama-b10818-bin-macos-arm64.tar.gz` | `HTTP/2 200`，`content-length: 11128108` |
| llama.cpp 下载件 sha256 | 下载后 `shasum -a 256` | `0eac0924b2b233a97caa9528422c0573f4ebe247add3e8927c46266acc6c8184`（官方未发布校验值，属首次实测） |
| llama.cpp 与现包是否同一版 | 解包后对比 `llama-server` | 与 `resources/bin/llama-server` 的 sha256 前缀 `d707b6db4c1397a73831` 相同，`--version` 为 `build 10818` |
| Ollama 下载件 | `curl -sIL .../ollama/ollama/releases/download/v0.33.3/ollama-darwin.tgz` | `HTTP/2 200`，`content-length: 159236337` |
| Ollama sha256 | 官方 `sha256sum.txt` 现读 | `342db03df80bb9db84ff64246031bd5f70c09b59ff52fa5cc9aaae3476cc4a9d  ./ollama-darwin.tgz`，与 `BUNDLE_INFO.txt` 一致 |
| RMVPE / SwiftF0 | 本机文件 sha256 | `5370e71a…660fd` / `fa91bb45…336a5`，与各自后端源码里的常量一致 |
| 语种覆盖 | `scripts/i18n_parity.py` | 五语为 en_US / zh_CN / zh_TW / ko_KR / ja_JP；ko、ja 仅覆盖 326/1256 条（既有欠账，见 `IM45_ko_ja_backlog_batches.md`）。**本次新增的 41 条五语齐全** |

结论：
- ffmpeg 为 GPL 构建，随包分发与用户触发下载在许可上都属 GPL 范畴，本项目 GPL-3.0-only 已在 `THIRD-PARTY-NOTICES.md` 登记 FFmpeg configure 行；改为下载后该登记仍有效，无需改动。
- 下载来源与现随包版本完全同一份，不引入新版本漂移。
- 本机的受限运行环境不能执行 `ps`，故 `test_engine_lifecycle` 的一条用例在此环境失败，在用户终端 16 例全过。
