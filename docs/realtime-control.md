# ArkLoop 实时控制指南

PC 源码版以战斗控制台为入口。AI 负责选择战术和改计划，ArkLoop 负责在本机等待 Timer、执行触控、记录实际结果。录制和回放保留在独立工作区，实时控制无需轴文件。

[AI 推演与偏差核验](forecast-loop.md) 介绍预测分支、重建输入、实测字段与重新规划。

## 连接 PC

按 [MCP 连接说明](mcp-pc.md) 安装依赖并构建前端。启动 Timer v2 和方舟，把游戏客户区留在可见、未遮挡且失焦的位置。在仓库根目录执行以下命令。只给限定在方舟客户区的输入助手确认 UAC。

~~~powershell
.\.venv\Scripts\python.exe scripts\arkloop_webview.py --pc-touch
~~~

MCP 客户端通过 stdio 启动同一环境的 Python 和 scripts/arkloop_mcp.py。桌面常驻进程持有队列，重新连接 stdio 可以继续查询。普通消息模式无法调度 PC 触控。通过 game.status 核对 enabled、helper 为 true 且 input 为 touch。急停会撤销控制并使旧命令失效。不要在录制、回放或队列执行期间混用另一条输入路径。

## 推荐调用顺序

1. 读 `battle.state`。确认 clock_valid、state、stage.code、stage.isPractice、foreground、session_id 和 generation。切换战局、窗口、时钟代次或重新授权后重新读取。示例只用于 1-7 演习。
2. 通过 `battle.submit` 提交以下参数。将两个占位值替换为刚读到的值。每次变更使用新 request_id，同一请求网络重试时保留相同 ID 和参数。返回 queued 只代表入队。
3. 若当前已经暂停，确认入队后另发一条即时 `battle.submit`，action 设为 `{"kind":"resume"}`，省略 target_frame。普通预约不会自行开始游戏。只希望恢复并停在指定帧时，可单独用 `battle.run_until`，它允许从暂停恢复一次，直接接收 target_frame、map_code 和 slow_tile 等参数。
4. 用 `battle.commands` 按 command_id 查结果，或用 `battle.events` 增量读调度事件。保留返回的 cursor，历史截断后重读队列。游戏内事件在 `battle.state.battle_events` 中。
5. 修改尚未开始的目标帧用 `battle.update`，取消用 `battle.cancel`。两者都带当前 session_id、generation、新 request_id、command_id 和该命令的 expected_revision。取消无法撤回已发出的触控。

~~~json
{
  "session_id": "<session_id>",
  "generation": "<generation>",
  "request_id": "practice-deploy-1200-01",
  "target_frame": 1200,
  "practice_only": true,
  "action": {
    "kind": "deploy",
    "map_code": "1-7",
    "operator": "新约能天使",
    "tile": "E2",
    "direction": "右",
    "slow_tile": "D2"
  }
}
~~~

可选动作为 pause、resume、deploy、skill、retreat。技能和撤退用 map_code 与 tile 定位，可附 operator 核实身份。部署方向为上、下、左、右。省略目标帧表示立即执行。暂停和部署可指定场上 slow_tile 或场下 slow_operator，二选一。默认仅限演习，early_frames 与 late_frames 均为 0。默认 after 为 hold，需要在非暂停动作核验成功后自动继续时可传 resume。

## 第 1200 帧附近发生什么

- 默认计划在第 1190 帧选中干员，同一战局有两次有效减速延迟读数后可以自适应提前至目标前 10 到 18 帧，等待 Timer 报告 0.2 倍速。只在能够识别的格子或卡片上操作。倍率只能说明进入慢速状态。
- 从第 1195 帧尝试暂停。每次恢复再暂停后，重新读取逻辑帧。一次切换可能前进零帧或多帧。没有新证据时停止连续切换。实际轨迹见 slow_trigger_frame、slow_confirmed_frame、pause_trigger_frame 和 step_frames。
- 减速后到达部署目标帧时进入 settling。自暂停确认起至少等待 1.7 秒，要求连续 6 个可区分、时间倍率为零且帧一致的同帧暂停样本。此阶段不触控、不抓图。帧号变化立即中止，4 秒内仍不稳定则放弃部署。耗时和样本数见 settle_ms、settle_samples。
- 只有暂停帧落在允许范围内才提交动作。confirmed_frame 和 frame_error 描述暂停落点。动作核验另看 event、event_frame、event_frame_source、timing。即使 completed，若 timing 为 unverified 或 estimated，仍不能断言动作发生在该精确帧。timerCacheExact 表示 Timer 缓存匹配，不能用它推定暂停切换时刻。
- missed 包括提前停住和越过窗口。uncertain 可能已经发送输入。failed、invalidated 或取消后也要重新观察。先核对战斗事件、单位与队列，再决定下一条指令。异常可能使后续预约失效，禁止盲目重放。

## 数据和截图

局内时间、帧号、暂停、倍率读 battle，技力读 characters 中的 sp 或 skill.current_sp。skill.ready 为 false 或 skill.casting 为 true 时，即使技力条已满也不发送技能按钮。缺失值保持未知。stage_frame、characters_frame、enemies_frame 和 deploy_frame 分别标记来源帧，更新频率不同。不可把这些数据当作同一帧的完整世界状态。

正常轮询只读 battle.state、battle.commands 和 battle.events，不截图。预选定位、开始和结束核对、手势及状态冲突仍可用画面。确认减速后，中间的暂停按钮切换可用新鲜一致的 Timer 读数，记录 clock_guard。触控仍需通过窗口和遮挡检查。坐标输入前另取 game.observe 的 observation_id。

Ark_Emulator 的 ARKLOOP_FORECAST.md 描述离线候选推演。当前真实战局的完整中途还原、自动采纳推演方案和组合动作原子提交仍未实现。模拟结果不能替代 Timer 的实际观测。

## 验证范围

离线集成用模拟 Timer 经 MCP 调度，覆盖 1190 预选、1195 暂停、1196 至 1200 逐次确认、部署核验及改期和取消。PC 端曾在同一套后台触控链路上完成 [1-7 三星演习](mcp-pc.md)，该次使用同步指令。新调度器首次实测预约 366，356 帧预选，363 帧确认慢速，365 帧提前停住。366 至 388 的 23 个逻辑帧都收到过 0.2 倍速样本。预约 560 的一次恢复测试确认停在 561。365、388、557 和 561 帧均观测到先慢速、再缺少暂停和倍率字段、随后明确暂停的情况。这些结果不能证明实机单帧精度。

### 2026-12-15 PC 1-7 实时预约验收

在同一局演习完成，结算三星，Timer 最后报告第 3974 帧 finished。后台触控监测期间没有观察到窗口移动或方舟获得前台。保留游戏在可见且未遮挡的副屏。以下各行按暂停落点记录，不能作为游戏内部事件的独立精确帧证明。

| 目标帧 | 暂停落点 | 核验结果 |
| --- | --- | --- |
| 850 | 850 | 第 840 帧预选极境，846 帧确认减速。步进 848、849、850，撤退成功。同帧另发赤刃明霄陈部署成功。 |
| 1200 | 1200 | 早期预约因恢复核验异常失效。1160 帧重建预约，命中目标后因时钟样本问题中断。复查单位与事件，在暂停帧重新部署新约能天使成功。 |
| 1350 | 1350 | Mon3tr 首次部署中断，复核后同帧重发成功。 |
| 1550 | 1550 | 风笛技能一次执行，Timer 报告 SKILL，技力从 40 降到 0。 |
| 1800 | 1800 | 同帧出现暂停和倍率波动，未确认黍上场。放弃本次部署。 |
| 2050 | 2050 | 先预约暂停，再等待读数稳定并提交黍的部署。两步验证通过。 |
| 2300 | 2300 | 加入 settling 后第一次预约，6 个有效读数，等待 1719 毫秒，琴柳 E3 向右，单次部署成功。 |
| 2600 | 2601 | 2590 帧选中场下予愿安洁莉娜，2595 帧确认减速，最后一步从 2599 到 2601。严格窗口拒绝部署。 |
| 2616 | 2616 | 另发新预约，步进 2612、2613、2615、2616。7 个有效读数，等待 1938 毫秒，莫菲丝 B3 向右，单次部署成功。 |

上述单次部署指一条带目标帧的 deploy 命令。开始时处于暂停的战局另行提交 resume。暂停期间动作事件的 frame 可能为空，恢复后观察到 timerCacheInterpolated。重复收到同一帧的消息不能证明底层每次都独立采样。暂停状态与倍率可能同源，仍需核对最终画面。

本地证据保存在 debug/pc17-acceptance.json、debug/pc17-runtime-result.jpg 与 debug/pc17-runtime-end.jsonl.gz。后段数据从第 561 帧开始，前段另见 debug/pc17-runtime-clock.jsonl.gz。调试数据只保留在本机。

### 新版 Timer 实机回执复核与最终输入保护

本次仅离线回放 PC 1-7 第三场的两个决策点。完整实机录制与原 ArkLoop 桌面是独立的 WS 消费方，接收时刻可能不同。下面的样本数和时长分开报告，未重建触控过程。回放工具固定暂停图标的前提，单独检验 Timer 对输入的拦截。

| 目标 | 原回执 | 离线复核 |
| --- | --- | --- |
| 2600 | 2595 触发暂停，2598 提前停住 | 2595 的时钟序号 7758 仍为 1 倍。2596 才观察到 0.2 倍，不能倒推为更早的有效预选。返回 early_hold、slow_unconfirmed 和 -2，等待重新决策。 |
| 2660 | 8 个样本，1969 毫秒达到稳定条件，随后拦截 | 录制流在第 7 个样本、1735 毫秒满足稳定条件。两者都早于 2625 毫秒的状态翻转。序号 8109、8110 的接收间隔 78 毫秒，暂停变化号 97→98→99，倍率变化号 108→109→110。帧和 realPlayTime 不变。返回 needs_observation，不继续拖动。 |

触发拦截后，clock_evidence 记录 trigger、confirmed、anchor、last_verified、before、blocked 和可获得的 after。每份样本带战局、时钟来源、连接代次、采样策略代次、逻辑帧、倍率、实际游玩时间和采样序号。字段只有在对应阶段发生且可核实时才存在。received 使用进程的单调时钟，不与其他进程的绝对时间直接相减。

- 优先使用 meta.clockSampleSeq 区分采样。旧版使用递增 sampledAt，同时要求接收时间推进。两者都没有时不能凭同一快照的重复送达累积稳定计数。
- 时钟代次、策略代次、来源或逻辑帧发生变化时中止。暂停或倍率变化序号即使只显示中途发生过翻转，也会让稳定计数重新开始。进入最终动作后，再有变化则直接拦截。realPlayTime 增长表示额外的运行证据，不换算成逻辑帧。
- pause_signal_changed 会在输入链退出后最多再观察 350 毫秒。只有同帧、同代次、实际游玩时间未变、两个状态变化号分别递增两次且有独立采样证据时才标记 same_frame_transient。该标记只用于诊断，不撤销拦截，不自动重发。没有足够的前后证据时保留未知状态。
- 850 帧撤退与部署是两条独立操作。核对操作标识、时间戳、动作、干员、格子和朝向，只对唯一匹配的缺帧回执补充证据。timerCacheExact 是计时器缓存匹配。timerCacheInterpolated 始终作为估算，未知来源或空帧不能升级为精确事件。即使观察到了动作效果，仍须单独确认其时刻。

离线复核命令需要包含 PC17.md、原始压缩流、两份命令、核验结果及变化表的本地证据目录。工具会先核对特定录制的 SHA-256，结果写到标准输出。

~~~powershell
.\.venv\Scripts\python.exe -B tools/check_pc17_pause.py $EvidenceDirectory
~~~
