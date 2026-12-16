# ArkLoop v2.0.0 · MCP 服务器接入说明

请把这份文档交给支持本机 MCP 的 AI。以下内容写给负责接入的 AI。

## 任务边界

请帮用户接入 ArkLoop，先完成只读自检，再报告结果。接入完成后请等待用户给出具体任务。修改客户端配置、启动程序、授权或操作游戏都需在用户许可范围内进行。只配置 arkloop 这一项，保留其他服务器和设置。没有本机工具权限时，请给用户对应客户端的配置片段，说明尚未验证。

## 接入本机服务器

使用 Windows 本机 stdio。客户端负责启动服务进程，标准输出专供 MCP 协议。无需 HTTP 地址、端口、令牌或额外 Python 环境。使用同一个 Windows 账户和普通权限。远程网页聊天或仅支持 HTTP 的客户端不能直接启动此服务。不要把命名管道或控制接口暴露到网络。

<!-- local-config -->
如果文档位于解压后的程序目录，应直接解析本文件同级的 ArkLoopMCP.exe，将下方两处示例换成它的绝对路径。只有无法访问程序目录时才向用户询问位置。保留整个文件夹和 _internal。路径含空格时仍将 command 作为一个字符串传入。按客户端选择一种格式。

支持 mcpServers 的客户端使用 JSON

~~~json
{
  "mcpServers": {
    "arkloop": {
      "command": "C:/Apps/ArkLoop/ArkLoopMCP.exe",
      "args": []
    }
  }
}
~~~

Codex 使用 TOML

~~~toml
[mcp_servers.arkloop]
command = "C:/Apps/ArkLoop/ArkLoopMCP.exe"
args = []
~~~
<!-- /local-config -->

已有同名服务器时先核对旧路径和参数，避免重复注册。按客户端要求重新加载 MCP 或重开会话。ArkLoop.exe 是桌面应用。ArkLoopInputHelper.exe 由桌面按需调用，严禁单独启动或注册为服务器。

## 只读验收

1. 完成 initialize 和 tools/list。v2.0.0 应返回 ArkLoop 及下列 30 个工具。客户端可能显示前缀。以实际 inputSchema 为准。
2. 调用 knowledge.lookup，参数为 {"kind":"stage","query":"1-7","map_only":true,"tiles":["D2"]}。无需游戏、桌面或 Timer。检查关卡身份与格号。A1 在左下角，字母向上，数字向右。
3. 实机功能需要桌面端。让用户完整解压后打开 ArkLoop.exe，确认顶部授权状态。桌面默认尝试开启控制，PC 输入助手可能触发 UAC，由用户确认。只运行一个桌面实例。调用 game.status，核对授权、目标客户端和输入方式。自动模式优先 PC，其次 MuMu 12。管道连接失败时检查桌面、当前账户、授权和 --no-mcp 参数，不要反复启动服务。
4. 分别报告 MCP 握手、离线地图、桌面连接与 Timer 局内数据的验证结果。未验证就标记未知。没有得到游戏操作任务时至此停止。切勿用点击、暂停或开始关卡测试连接。

## 获得游戏操作授权后

- 只操作用户指定的客户端与关卡。默认仅演习。禁止擅自消耗理智、源石、道具或更改账号。遇到公告、确认框、遮挡或目标不符时停止并复核。
- PC 默认使用窗口消息。需要后台触控时，可由用户在未授权状态选择「后台触控 · 无遮挡 · UAC」并「启用 MCP 控制」，或启动 ArkLoop.exe 时加 --pc-touch。保持游戏窗口可见、失焦且目标无遮挡。不得移动窗口、抢焦点或改用系统鼠标键盘。窗口消息发出不代表游戏已响应。
- 页面导航先 game.observe。game.click 与 game.drag 使用最新 observation_id 和新的唯一 request_id。坐标是 1280×720 画布绝对整数像素，左上为原点，x 为 0..1279，y 为 0..719。即使裁剪也不重置原点。用返回图或 game.wait 核验。game.shortcut 限指定 PC 局内快捷键。紧急情况用 game.stop 或桌面「急停并撤权」，只有用户可在桌面重新授权。
- 局内先读 battle.state。Ark_timer 的 WebSocket 默认 ws://127.0.0.1:8765/v2/game，仅负责状态数据。用当前 session_id、generation 和绝对 frame_count。缺帧、过期、暂停未知、代次改变时停止下发。技力、费用和单位优先看 Timer，必要时用 battle.observe 复核画面。暂停须验证游戏图标。
- 即时操作有 battle.pause、battle.resume、battle.deploy、battle.skill、battle.retreat。技能与撤退可能短暂恢复运行。部署需要 map_code、operator、tile 和 direction（左、右、上、下）。同一时刻只交给一个控制方。
- 预约使用 battle.submit，带 action、target_frame、practice_only=true，默认 after="hold"。未来预约不会自动恢复。需要从暂停运行到目标帧时使用 battle.run_until，先登记再恢复。可选 slow_operator 或 map_code 与 slow_tile 提前减速。倒数约 10 帧预选、5 帧尝试暂停步进，实际结果以回执为准。
- 用 battle.commands、battle.events 查询回执，battle.update 或 battle.cancel 前复核版本。用 battle.metrics 和 battle.review 核实效果。已入队、input_sent 或超时均不能视为成功。遇到 early_hold、missed、uncertain、同帧时钟变化等情况先复核实际帧和单位，禁止盲目重试或重复部署。
- 可选外部推演按 simulation.context → simulation.plan → simulation.commit → simulation.review → simulation.replan 使用。只有 commit 将选定分支入队。拒绝不完整、插值冒充精确或身份不符的历史。simulation.rehearse 是离线样例，simulation.compare 是模型比较，均不能证明实战结果。

## 头像识别

默认优先 GPU。内置 OpenCL 会优先检查独立显卡，再尝试其他可用 GPU。录制识别也可使用已安装的 CUDA Torch。驱动缺失、设备无法计算或识别出错时自动回退 CPU，无需下载依赖。用户明确选择的 CPU 设置会保留。按需查看 logs/arkloop.log 中的 AvatarMatcher 记录，不要自行安装驱动、重置用户设置或启动依赖安装器。

## 可选外部依赖

压缩包不含 Ark_timer、完整知识库或 Ark_Emulator。离线地图可直接使用。仅在用户已有可信本机依赖时给服务进程设置环境变量。打包版调用外部脚本还需 ARKLOOP_PYTHON 指向对应环境的 python.exe 绝对路径。

- 完整 knowledge.lookup 需要 ARKLOOP_KB_CLI 指向 Timer 的 tools/knowledge/cli.py。长文档按 page 读取，地图冲突或身份不符时不要使用格号。
- 推演需要 ARKLOOP_SIM_ROOT、ARKLOOP_SIM_PACK 和相应 Python 扩展，局中重建还需 ARKLOOP_SIM_PREFIX。simulation.compare 依赖源码环境中的 ark_emulator 扩展。缺失时明确报告功能不可用，禁止用样例替代实机。
