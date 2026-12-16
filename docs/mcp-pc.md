# ArkLoop 本机 MCP 与演习验收

[推演闭环指南](forecast-loop.md) 记录新增的 simulation 工具、battle.metrics 和 battle.review。实时调度的七个新增接口和 PC 触控启动参数见 [实时控制指南](realtime-control.md)。下文记录原有同步接口与历史验收。

只读工具 `knowledge.lookup` 可在战前查询静态地图、干员、敌人和环境资料。见 [战前查阅](prebattle.md)。

## 连接

Windows v2.0.0 发布包自带 `ArkLoopMCP.exe` 与 `ArkLoopInputHelper.exe`。完整解压后打开 `ArkLoop.exe`，在顶部点击「MCP 接入说明」，把说明复制或另存后发给 AI。也可以直接发送 [通用说明](ArkLoop-MCP.md) 并告知解压路径。

使用源码工作区时，先安装 requirements.txt 与 requirements-mcp.txt，并在 ui 目录执行 npm run build。

~~~powershell
.\.venv\Scripts\python.exe scripts\arkloop_webview.py
~~~

桌面默认开启 MCP，指令经标准输入输出适配器和限本机当前 Windows 用户的命名管道传递。PC 端仅输入助手请求 UAC，桌面进程和 MCP 适配器保持普通权限。触控助手额外支持仅对已绑定的方舟主窗口使用 PrintWindow 截取客户区。助手不接受任意程序、任意键码或脚本。关闭 ArkLoop 或点击急停可终止助手。只有本地桌面可重新启用。启动时用 --no-mcp 禁用服务，--no-helper 可跳过输入助手。

源码模式如果尚未注册，MCP 客户端的 command 使用当前仓库 .venv/Scripts/python.exe 的绝对路径，args 填 scripts/arkloop_mcp.py 的绝对路径。桌面使用自动模式时优先 PC，其次 MuMu，绑定期间保持目标。若先开工具后开游戏，检查客户端标识后再开始操作。切换客户端设置后重启。

~~~powershell
.\.venv\Scripts\python.exe tools\mcp_probe.py list
.\.venv\Scripts\python.exe tools\mcp_probe.py game.status
.\.venv\Scripts\python.exe tools\mcp_probe.py game.observe --image debug/current.jpg
.\.venv\Scripts\python.exe tools\mcp_probe.py battle.observe --image debug/battle.jpg
~~~

截图坐标以 1280×720 画布为准。局部 region 为左、上、宽、高，输入仍使用整图坐标。一次输入使用唯一 request_id 和最近一次 observation_id。过期、图像变化、窗口位置变化或目标窗口改变均可能拒绝输入。输入失败应先观察，不重复点击。PC 版公告由 PlatformProcess.exe 拥有，校验与主窗口的归属、安装目录及客户区后再合成透明图层，输入也路由至公告窗口。

| 接口 | 作用 |
|---|---|
| game.status / observe / wait | 查询桌面控制、整页和区域截图、延迟或等待变化 |
| game.click / drag | 发送客户区点击与拖动。input_sent 只确认发出了输入 |
| game.shortcut | 当前战局内发送空格、F、E、Q 对应的固定功能键，返回图像和 Timer 信息 |
| game.stop | 中止 MCP 操作并撤销本次授权 |
| battle.observe | 返回截图、战局标识、各主题来源帧、编队、在场实体和部署事件摘要 |
| battle.pause / resume | 根据画面确认暂停图标，避免重复切换 |
| battle.deploy | 核对关卡，暂停后匹配卡片、投影格子、拖放和定向 |
| battle.skill / retreat | 核对单位，短暂恢复选中，暂停后按技能或撤退按钮，读取新事件 |
| simulation.compare | 在配置的离线 Rust 关卡内重放历史，从共同检查点分叉比较，不向实机写入 |

## Timer 与模拟器

微风的工具包 v4.1.0 选择 PC，打开本地 WS 服务。ArkLoop 订阅 /v2/game 的 battle、stage、characters、enemies、deploy。battle 请求 60 Hz。时钟有效性与连接分开判断，每个主题都有独立来源帧。心跳和历史值不能证明当前逻辑帧。地图的字母 A 是最底行，Timer 的 gridRow 从底部的 0 起算，MAA 地图数组从顶部的 0 起算。

按需运行 tools/record_timer.py --session 当前战局ID --output debug/trace.jsonl.gz --seconds 180。输出是 gzip 压缩的本地接收时刻和 Timer 原始公开消息。不要把缺失事件补成零。采集可能有跳帧、同帧重复、不同主题不同步，不能直接标记为完整的中间轨迹。

模拟器端使用 Ark_emulator 0.452.0 的 PyO3 扩展，安装到适配器所在的虚拟环境。环境变量 ARKLOOP_SIM_PACK 指向获准使用的单个可执行 BattlePack。工具调用方只能指定已加载的 stage_id，无法通过参数任意读取文件。

~~~json
{"stage_id":"beacon-crossing","seed":43,"history":[4],"alternatives":[0,1,7],"ticks":119}
~~~

此自建案例的时钟为 20 Hz。从第 1 刻同一检查点出发，三条分支分别得到 4 杀 1 漏、5 杀 0 漏和 0 杀 5 漏。结果 origin=simulation、client_verified=false。此案例验证推演接线，无法预测实机 1-7。

实机和推演的对接下一步以 0-1 为校准对象。保存关卡、版本、编队、实体 ID、动作请求和生效帧、HP、技能、移动、命中及结算。先重建同版本模型初态，再用 ark-sim/intermediate-trace/v1 和单独的时间映射契约比较首个偏差。未校准的轨迹不能用来覆盖模型检查点或宣称预测命中。

## PC 1-7 演习记录

2026-12-15 测试从登录后的弹窗开始，未测试账号登录。常规前台、后台窗口消息均未能稳定按给定坐标操作 Unity。早期版本通过短暂移动窗口对齐鼠标，完成关闭公告、进入终端、拖动章节、选中 1-7、演习编队与战斗测试。该方式干扰其他窗口，已从当前代码移除。以下是历史版本的实测，不能代表固定窗口模式通过。

| 现场 | Timer 和画面 |
|---|---|
| 风笛 D2 朝右 | 62 帧 SPAWN。暂停状态直接点干员无效。先恢复选中再暂停释放，技力 40 降至 0 |
| 极境 D3 朝右 | 366 帧部署。500 帧收到技能请求，530 帧确认暂停，出现 SKILL，技力 26 降至 0 |
| 极境撤退 | 530 帧请求，560 帧确认暂停，出现 WITHDRAW，单位从场上消失 |
| 新约能天使 E2 朝右 | Timer 返回 gridRow=4、gridCol=1，验证了非中心行的坐标转换 |

部分事件在暂停时 frame 为 null，恢复后才出现 timerCacheInterpolated。须分别保留暂停时钟、事件时间戳和事件帧来源。一次 MCP 调用内仍可能推进多个逻辑帧，尚未验证零误差定帧。

### 固定窗口模式

根据实测，普通 PostMessage、SendMessage 不能直接代替系统鼠标定位 Unity 游戏坐标。曾用窗口对齐验证上述流程。裁剪窗口内容仍有标题栏闪动；完全隐藏窗口再移动后，暂停按钮未响应。当前输入助手已移除所有位置、焦点、显隐、区域、系统指针操作。普通消息模式只能向指定游戏窗口发送消息，不会在失败时回退到移动窗口。触控模式另行启用，具体约束见下文。普通权限向本机 PC 客户端发送按键时，PostMessage 和 SendMessageTimeout 都返回错误 5。

桌面分开显示 MCP 授权和管理员助手连接状态。前者允许本机调用接口，后者仅表示助手已接通。两种消息方式都已在独立、不可见的 Win32 测试窗口上验证按键、拖动起止坐标和窗口位置。该测试不操作游戏。实机仍需在原窗口位置核对暂停图标与 Timer 帧是否同步变化，部署、技能和撤退则检查对应战局的新事件。

### 1-7 固定窗口复测

管理员助手连接后，在原窗口位置对同一次演习分别测试 PostMessage 和 SendMessageTimeout。空格按键和右上角暂停按钮的客户区坐标 (1217, 48) 均已发送。四次测试后，截图仍显示暂停，Timer 仍为第 1072 帧，未能恢复战斗。第一次测试期间方舟已在前台，采样未发现窗口位置变化。不能把助手连接、消息返回成功或画面少量像素变化视为操作生效。

Timer 在暂停时偶尔返回 isPaused=null。保留未知状态，不把它当成恢复成功。判断恢复时应重新获取同一场战斗的画面，并核对逻辑帧继续增长。

### 失焦和遮挡诊断

在 ArkLoop 之外运行以下只读命令，记录 Windows 前台归属、游戏窗口矩形、是否最小化、各点命中情况，以及本机 Timer 的战斗时钟。命令不会占用 MCP 最近一张截图的 observation_id。

~~~powershell
.\.venv\Scripts\python.exe -B tools/inspect_pc_background.py --seconds 30 --point 1217 48 --point 640 360 > debug/focus.jsonl
~~~

每行的 exposed 与 points 顺序相同，表示采样时该像素是否直接命中游戏客户区。结果只能描述取样点，无法保证之后的整条拖动路径仍然可用。timer=null 表示没有新鲜的 PC 时钟。比较帧数前先检查 session 和 epoch 一致。窗口在前台与游戏已经恢复是两个独立条件。

本机 1-7 演习中，切回方舟后观察到第 1072 帧继续推进到 2852 帧，击杀从 6/41 增至 23/41，耐久仍为 10。一次性前台按键探针此前已超时退出，没有发送系统按键。之后在后台再次观察到暂停。测试期间用户手动操作过暂停或恢复，不能把暂停归因于窗口失焦。

### PC 后台触控实测

[上游触控方案](https://github.com/MaaXYZ/MaaFramework/pull/1456)使用独立锚点接收主触点，游戏接收另一个触点。[上游实现](https://github.com/MaaXYZ/MaaFramework/blob/15d8636b42b766b5bc1d258fc67bab2ba60deb6c/source/MaaWin32ControlUnit/Input/AnchoredTouchInput.cpp)会在被遮挡时临时调整窗口层级和透明度。固定窗口模式不能直接启用这个行为。测试环境 maafw 5.11.1 未提供该枚举。

源码版使用 `scripts/arkloop_webview.py --pc-touch` 启动，或在桌面端关闭控制后选择「后台触控」并重新启用。在此模式下，game.status 应返回 helper=true 和 input=touch。保持游戏可见、不在前台，且不被其他窗口遮挡。MCP 调用 game.click 和 game.drag 时省略 method。该模式只针对 PC 游戏主窗口，公告和快捷键仍是独立入口。默认启动仍使用窗口消息。

已经在 1-7 演习实测一次后台继续。第 2852 帧游戏暂停，MCP 发送一次 battle.resume 后 Timer 记录到 3214 帧仍在推进，最终在第 4361 帧收到 finished。客户区截图显示两星。实测时 2471 次采样中没有一次观察到游戏获得前台、焦点改变或窗口移动，扩展样式由 0x100 临时变为 0x8000100 并还原。采样期间系统鼠标位置有变化，无法仅凭采样判断来源。独立 Win32 测试窗口已收到非主触点拖动，测试前后鼠标坐标与前台窗口相同。这次仅测了后台继续，后续部署验证见下方三星演习。

初次点击后 WGC 曾返回旧的暂停画面，导致恢复误报失败。当前触控模式先校验窗口归属、进程、尺寸和遮挡，再用 PrintWindow 的 PW_CLIENTONLY 与 PW_RENDERFULLCONTENT 标志读取主窗口客户区。失败时仅尝试读取同一游戏的无遮挡客户区。大面积黑边、遮挡、跨屏或位置变化会阻止操作。独立恢复操作若看到 Timer 明确未暂停且推进至少三帧，画面仍滞后时返回 timer_verified，不能据此直接点击下一步。部署、技能、撤退中的切换仍要求图标同步确认。

副屏可见且失焦时，助手只允许在直接命中原客户区的点上开始触控。遇到遮挡、最小化、公告或窗口变化就停止。先确认系统焦点、窗口矩形、层级和指针均未被操作改变，再按同一战局的截图、暂停状态、帧推进和新增事件验收。禁用自动重试，避免迟到的输入反向切换暂停。真正需要完全覆盖时仍能操作的场景可另测 [MuMu 原生触控](https://github.com/MaaXYZ/EmulatorExtras)，需单独启动对应客户端和 Timer 数据源，不能接手 PC 正在进行的演习。

### 客户区截图复测

已使用触控助手在 1918×1001 客户区拿到完整结算页。MCP 在后台退出上局结算、选择 1-7、选择演习，三步均取得页面变化。随后 Windows 锁屏，启动战斗前的窗口命中检查拒绝了输入。解锁后须重新调用 game.observe 核对当前页面，不得复用锁屏前的 observation_id。

### 1-7 三星演习复测

2026-12-15，PC 国服 1-7 暴君，Timer 确认 isPractice=true。解锁后重新核对编队页，通过 MCP 开始演习。游戏输入使用后台触控，未发送系统键鼠事件。下表使用请求帧和暂停确认帧。事件原始 frame 可能为空，不能将确认帧当作精确事件帧。

| 操作 | 请求帧 → 确认帧 | 回读 |
|---|---|---|
| 首次暂停和风笛 D2 朝右 | 62 → 73 | 第一次定向超时，确认方向选择框后单独用 game.drag 完成朝向。Timer 返回 SPAWN |
| 极境 D3 朝右 | 366 → 366 | battle.deploy 完成拖动、定向，确认 SPAWN |
| 极境技能 | 510 → 536 | 从暂停状态调用 battle.skill，技力 26 → 0，确认 SKILL |
| 极境撤退 | 809 → 834 | battle.retreat 确认 WITHDRAW，场上单位消失 |
| 赤刃明霄陈 D3、新约能天使 E2 | 834 → 834 | 两次独立部署，均朝右，分别确认 SPAWN |
| Mon3tr C2 朝上 | 1159 → 1159 | 确认 SPAWN，之后在场干员获得治疗 |
| 风笛技能 | 3457 → 3479 | 运行中选中、暂停、释放，技力 40 → 0，确认 SKILL |

第一次选择风笛朝向时触点超时，随后游戏曾处于前台，保护逻辑拒绝继续输入。修复为先添加临时不激活标记，等锚点窗口完成合成并验证命中后再开始触控，释放后还原。重新启动助手后继续同一局。监测期间 150247 次采样，窗口矩形变化 0 次，33 个受监测触控区间内未测到光标坐标变化。游戏曾有 46763 个前台样本，因此本局未证明窗口始终处于后台。

Timer 在第 4105 帧报告 finished，终局观察到 41 条已离场敌人记录，MCP 结算截图确认三星。转场时有一次全黑帧被拒绝，只重新观察，未重发输入。本地证据为 debug/pc-1-7-retry-result.jpg、debug/pc17-battle2-monitor.json、debug/pc-1-7-battle2-summary.json 和 debug/pc17-retry/actions.json。两段 Timer 文件合计覆盖第 73 至 4105 帧中的 3057 个不同逻辑帧，缺 976 帧，不可直接用作完整推演轨迹。

### 首局两星演习数据样本

当前本机 debug/pc-1-7-touch.jsonl.gz 记录了后台触控后的同一局演习。第 2852 到 4361 帧间，共 1100 个不同的 battle 来源帧，缺少 410 帧。最后一次采到存活的新约能天使在第 3574 帧、HP 为 1。41 条已离场的敌人记录中，40 条为 finish_2，1 条为 finish_1。后者为源石虫·α，第 4297 帧离场，最后位置约为 (0.063, 3.000)，接近蓝门。结合两星结算推测漏掉了这一只，不能仅凭编号把未校准的 finishReason 当成确定的结算原因。

本机保留 debug/pc-1-7-trace.jsonl.gz，记录同一演习从第 560 到 1072 帧的部分公开数据。使用 tools/summarize_timer.py debug/pc-1-7-trace.jsonl.gz --output debug/pc-1-7-summary.json 生成来源、哈希、去重帧数和事件摘要。513 个逻辑帧中只有 389 个不同的 battle 来源帧。阶段样本可用于对照，不能当作完整逐帧轨迹。
