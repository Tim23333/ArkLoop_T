<!-- markdownlint-disable MD033 MD041 -->
<div align="center">

<img src="./makima.jpg" alt="ArkLoop" width="160" />

# ArkLoop

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white" />
  <img alt="Platform" src="https://img.shields.io/badge/platform-Windows-blue" />
  <img alt="MaaFramework" src="https://img.shields.io/badge/MaaFramework-powered-7C3AED" />
  <img alt="PyWebview" src="https://img.shields.io/badge/UI-PyWebview%20%2B%20React-3B82F6" />
  <br>
  <a href="./LICENSE"><img alt="License" src="https://img.shields.io/github/license/Coodist/ArkLoop" /></a>
  <a href="https://github.com/Coodist/ArkLoop/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/Coodist/ArkLoop?style=social" /></a>
</p>

明日方舟实时战斗控制台，自动模式优先 PC 国服客户端，其次 MuMu 12<br>
通过 MCP 读取战局、预约动作和核对结果，保留录制与回放工具<br>
<a href="https://github.com/Coodist/ArkLoop" target="_blank"><b>🔗 本项目 GitHub 仓库</b></a><br>
如果这个项目对你有帮助，欢迎在仓库右上角点个 Star ⭐

</div>

---

> 📖 **详细使用说明请查看 [HOWTOUSE.md](./HOWTOUSE.md)**
>
> 本篇 README 只包含项目概览、开发构建与鸣谢信息。

## 功能

- **战前查阅**  [离线查询关卡和格子](docs/prebattle.md)，可合并 Timer 本地知识库中的环境、干员及敌人文档。无需启动游戏或模拟器。

- **AI 决策与核验**  支持从可重建的模型起点比较候选分支、下发演习指令、按 Timer 观测核验偏差并重新推演。使用条件与实机限制见 [推演闭环指南](docs/forecast-loop.md)。

- **实时控制台**  默认显示画面、Timer 状态、指令队列和执行结果。可直接下发暂停、部署、技能与撤退指令。
- **按帧执行**  支持预约、改期、取消和查询。目标前尝试预选减速和暂停步进，回报实际帧和误差。见 [实时控制指南](docs/realtime-control.md)。

- **录制轴**：在 MuMu12 中实时录制部署 / 技能 / 撤退操作，自动生成时间轴
- **执行轴**：加载已有时间轴，按帧级精度自动复刻操作
- **续录轴**：执行或暂停后可继续录制，方便分段摸索
- **轴编辑**：可视化时间轴编辑器，支持新建、编辑、删除、拖动操作节点
- **截图辅助**：选中轴并进图后可截取带坐标标注的游戏画面
- **循环凹图**：配合断点与重试逻辑反复执行同一轴

## 客户端和时间源

- 启动后自动预览游戏，优先绑定 PC 国服，找不到 PC 客户端时尝试 MuMu 12。也可在设置中指定客户端。PC 使用 FramePool 捕获游戏客户区，合并同一安装目录的公告层。
- 源码版默认开启本机 MCP。PC 启动时请求 Windows 输入助手的 UAC 确认，保留桌面急停。使用 `--no-mcp` 可只打开桌面端。PC 默认只向指定游戏窗口发消息。窗口在副屏可见且失焦时可用 `--pc-touch` 试用后台触控，不移动游戏窗口或系统指针。实测范围及限制见 [PC 后台触控](docs/mcp-pc.md#pc-后台触控实测)。
- [MCP 使用、实测和三项目对接](docs/mcp-pc.md) 记录工具列表、测试边界和配置。
- 在微风的工具包 v4.1.0 中选择同一客户端，在运行设置中开启本地 WS 服务和对应采集。发布 battle 的 connected、clockSource、fixedFrame 和 gameTime。isPaused 可选，画面仍负责暂停确认。
- 新配置默认连接 `ws://127.0.0.1:8765/v2/game`。已有配置保留原地址，可在设置中点「填入微风的工具包 v2 地址」再保存。非 v2 路径仍按旧版扁平消息处理。测试连接会立即保存地址。
- [实时战斗控制改造方案](docs/realtime-battle-runtime.md) 根据 1-7 演习分析 AI 实时指令、预约暂停和部署。当前实现与后续计划以实时控制指南为准。
- [全流程 AI 控制初期设计](docs/ai-control-plan.md) 保留最初的 MCP 接口和验收计划。

## 快速开始

```powershell
# 克隆仓库
git clone https://github.com/Coodist/ArkLoop.git
cd ArkLoop

# 安装 Python 依赖
.venv\Scripts\python -m pip install -r requirements.txt

# （可选）GPU 加速头像模板匹配 —— 需 NVIDIA 显卡
# 不装则用 CPU 匹配（结果一致，仅速度差异）。装后 EXE 体积会从 ~540MB 涨到 ~4.9GB。
# .venv\Scripts\python -m pip install -r requirements-gpu.txt

# 构建前端
cd ui
npm install
npm run build
cd ..

# 运行桌面端
.venv\Scripts\python scripts\arkloop_webview.py
```

打包为独立 EXE：

```powershell
powershell -ExecutionPolicy Bypass -File build_arkloop.ps1
```

输出位置：

```text
dist\ArkLoop\ArkLoop.exe
```

## 项目结构

```text
scripts/                正式入口
  arkloop_webview.py    PyWebview + React 桌面端主入口
src/                    核心逻辑
  desktop/              PyWebview API 服务：配置、时间轴、资源、状态发布
  mumu/                 MuMu 模拟器连接、截图、输入注入
  frame/                实时帧源
  logic/                坐标投影、游戏输入、WebSocket 时间源
  axis/                 时间轴调度、PlaybackController、JSON 加载
  maa/                  MAA 识别相关配置与节点
recorder/               实时录制后端与动作识别
ui/                     React + Vite + Tailwind 时间轴编辑器
test_scripts/           开发调试脚本
tools/                  资源同步与预处理脚本
resource/               游戏数据：头像、地图、干员/关卡映射表
timelines/              用户时间轴（运行时生成，已 gitignore）
```

## 日志

运行 `ArkLoop.exe` 或 `scripts\arkloop_webview.py` 时，日志会输出到伴随的黑色命令行窗口中。调试截图与 ROI 图片默认写入 `debug/` 目录（已 gitignore）。

## 鸣谢

### 依赖

- [MaaFramework](https://github.com/MaaXYZ/MaaFramework) — 图像识别自动化框架
- [PyWebview](https://pywebview.flowrl.com/) — 桌面 WebView 容器
- [React](https://react.dev/) / [Vite](https://vitejs.dev/) / [Tailwind CSS](https://tailwindcss.com/) — 前端编辑器
- [Python](https://www.python.org/) / [OpenCV](https://opencv.org/) / [NumPy](https://numpy.org/) / [Pillow](https://python-pillow.org/)

### 参考项目

- [yuanyan3060/Arknights-Tile-Pos](https://github.com/yuanyan3060/Arknights-Tile-Pos) — 地图坐标数据
- [yuanyan3060/ArknightsGameResource](https://github.com/yuanyan3060/ArknightsGameResource) — 干员头像等游戏资源
- [Windsland52/ArknightsAutoOperator](https://github.com/Windsland52/ArknightsAutoOperator) — 帧级自动操作参考
- [MaaAssistantArknights](https://github.com/MaaAssistantArknights/MaaAssistantArknights) — 地图数据（`Arknights-Tile-Pos`）与粗流程参照
- [prts-plus](https://github.com/jue-ce-zhe/prts-plus) — 帧级自动操作的执行器算法（action / 投影 / 配置）
