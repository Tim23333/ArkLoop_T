# ArkLoop 的推演、执行与偏差核验

## 当前边界

ArkLoop 可以从一个经核验、可重放的模型起点调用 Ark_Emulator，保存候选分支，按 AI 的明确选择向演习队列提交一条动作。Timer 负责提供实测证据。发生偏差时，先核实已经执行的动作，取得新历史，再预测。每次下发都需要单独调用 commit。

当前 1-7 的实测记录可用于核对时钟、干员和指令。该关卡仍缺可执行包、种子或随机状态、完整开局动作、模型时钟锚点和完整中途状态。插值帧与同帧多操作也不能直接展开为每刻一条的模型历史。ArkLoop 在这些条件未满足时保留原有实时指令和回执核验功能，不生成假想的实机预测。

## 本机配置

保留 [PC 触控与 Timer 连接](realtime-control.md) 的配置。MCP stdio 进程需设置以下环境变量。模型和文件路径均由本机配置，工具调用方不能通过 MCP 指定脚本路径。

| 变量 | 用途 |
| --- | --- |
| ARKLOOP_SIM_ROOT | 受信任的 Ark_emulator 源码目录，需包含 tools/battle_forecast.py 和 tools/forecast_replan.py |
| ARKLOOP_SIM_PACK | 本地可执行 BattlePack。现有 beacon-crossing.json 只能运行示例 |
| ARKLOOP_SIM_PREFIX | 由受信任的本地重建程序原子更新的 JSON 路径。仅实机推演需要，缺少时禁止下发预测分支 |

MCP 虚拟环境需安装与模型匹配的 ark-emulator 原生扩展。本轮测试使用 0.452.0。模型调用在隔离子进程内执行，完整报告保留在当前 MCP 连接，控制管道只接收已选动作与校验信息。一次性启动多次 mcp_probe.py 会丢失预测上下文，连续操作请使用同一个 MCP ClientSession。桌面持有的命令可以跨 MCP 连接查询。

## AI 的一次决策

1. 从 battle.state 获取战局与控制代次。若要停在将来的观测点，先用 battle.run_until 并查询结果。局内轮询不需要图片。
2. simulation.context 返回 session_id、generation、stage_id、plan_revision 所在的 source、当前帧、分主题来源帧、观测摘要、可选时钟序号与 missing。要求 PC 后台触控、演习、已暂停、队列空闲、有效时钟和同帧的干员、敌人与操作观测。missing 为空只表示观测条件满足，模型包和历史仍需另外核验。
3. 调用 simulation.plan，传入 candidates 与 horizon_ticks。每个分支只有一个目标动作。分支 ID 必须唯一。模型按最初的历史重建检查点，返回候选的终态摘要、forecast_id 和有效期。AI 可以根据击杀、漏怪、生命、费用和目标决定取舍。wait 仅用于对照。
4. 调用 simulation.commit，传 forecast_id、candidate_id 与 request_id。该接口拒绝过期、重复改选、跨局、已改动的计划和非演习。计划绑定的命令不能直接改期。未来动作另行提交 resume，执行后保持暂停。取消使用原有 battle.cancel。
5. 用 battle.commands 或 battle.events 跟踪命令。battle.review 可核对任意本局命令，并在能匹配同一事件时补充帧来源。错过窗口不自动补发。已发输入的不确定结果必须重新观察。动作后需要推进到对照点时，先完成动作核验，再单独使用 battle.run_until。
6. simulation.review 同时返回 execution 和 comparison。前者判断操作结果和暂停误差，后者按已校准指标寻找最早偏差。no_overlap 表示缺少可比样本。matched_samples 只覆盖参与比较的字段和帧。实测动作事件的插值帧不作为精确采样。
7. simulation.replan 传上一轮 forecast_id、更新后的 candidates 和 horizon_ticks。精确偏差使用模拟器的 forecast_replan 核验旧检查点、重放真实历史并检查新起点。若新起点无精确样本或仍有偏差，拒绝采纳。仅发生动作错帧时仍要求更新后的完整历史。新计划会替换旧报告，不自动下发任何分支。

以下是关卡包和完整历史就绪后的请求结构示意。示例值本身不能启动实机预测。

~~~json
{
  "horizon_ticks": 180,
  "candidates": [
    {"id": "wait", "target_frame": 1200, "action": {"kind": "wait"}},
    {"id": "deploy-east", "target_frame": 1200, "action": {
      "kind": "deploy", "operator": "新约能天使", "map_code": "1-7",
      "tile": "E2", "direction": "右", "slow_tile": "D2"
    }}
  ]
}
~~~

## 重建程序的输入合同

ARKLOOP_SIM_PREFIX 文件使用 arkloop/prefix/v1。此文件是本机信任边界。不能将未经验证的动作历史、缺失的模型刻或插值事件手工标成完整。若重建程序显式标记 prediction_allowed 或 reconstructible 为 false，规划接口拒绝使用该前缀。

| 字段 | 来源与要求 |
| --- | --- |
| schema、complete、frame_source | 分别为 arkloop/prefix/v1、true、exact |
| source、level_id、observation_sha256 | 与 simulation.context 的当前观测完全匹配。source.origin 仅接受 timer_v2 |
| start_frame | 当前已暂停的逻辑帧，模型刻必须与历史长度一致 |
| model、clock、seed、history | 遵循模拟器 ark-emulator/forecast-request/v1。模型身份、关卡编码、时钟映射、种子和从第零刻开始的完整历史都要可复核 |
| operator_ids | 从本局干员名到模型 unit_ids 的字典。技能及撤退同时提供格子和干员名 |
| metrics | 经校准可比的计数名列表，可含 credits、kills、leaks、integrity。缺失时不比较计数 |

模拟器包、源码与精确历史需要由实际关卡构建和标定流程提供。本库没有从任意暂停截图或局部实体记录还原世界的能力。验证脚本里的合成数据只在独立测试管道中使用。

## Timer 证据与实机记录

stage_global 以 10 Hz 订阅，使用每个字段自己的 fieldStates.sourceFrame。费用 currentCost、击败 killedEnemies、漏怪 missedEnemies、剩余生命 lifePoints 分别映射为 credits、kills、leaks、integrity。仅收纳有效的非负整数值。冲突字段、不完整字段和未来帧不参与当前比较。battle.metrics 按 session_id、generation 及不含边界的 after_frame 读取最近 4096 个观测帧，不能假定每帧都有消息。

可选的 clockSampleSeq 用于剔除重发，旧版采用递增的 sampledAt 区分样本，isPaused 与 timeScale 的 changeSeq 用于检测同帧状态翻转。real_play_time 只展示当前来源帧的有效独立读数。暂停证据仍来自时钟和必要的画面核对。前两次预选默认提前 10 帧，后续在同一战局内取最近 8 次确认延迟的最大值加 7 帧，限定在 10 到 18 帧之间。提前 5 帧暂停的目标不变。该自适应规则仍需新实机样本验证。

进入演习前可在仓库根执行以下只读记录命令。确认指定 PC 演习前最多在内存暂存 512 条消息，超时不写文件。最早实际收到的帧可能晚于第零帧。未改动已有的 --session 用法。

~~~powershell
.\.venv\Scripts\python.exe -B tools/record_timer.py --wait-practice 1-7 --arm-timeout 180 --seconds 600 --output debug/next-practice.jsonl.gz
~~~

## 复核命令

以下命令使用已安装扩展的环境。第一项在独立 Rust 世界里模拟一次部署未执行，第二项使用隔离的同用户测试管道、合成 Timer v2 和真实 MCP 调度队列，均无实机输入。

~~~powershell
$env:ARKLOOP_SIM_ROOT = 'E:\Ark_Emulator_data\Ark_emulator'
$env:ARKLOOP_SIM_PACK = Join-Path $env:ARKLOOP_SIM_ROOT 'packs/beacon-crossing.json'
.\.venv\Scripts\python.exe -B tools/mcp_probe.py simulation.rehearse
.\.venv\Scripts\python.exe -B tools/check_forecast_loop.py
~~~

本地结果保存在 debug/forecast-rehearse.json、debug/forecast-loop.json。模拟器的 tools.pc17_runtime 审计报告见 debug/forecast-pc17-audit.json，14 个局部可比帧仅用于诊断。
