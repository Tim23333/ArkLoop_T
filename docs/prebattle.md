# 战前资料查询

入口为 `tools/prebattle.py` 和只读 MCP 工具 `knowledge.lookup`。查询本地地图及 Timer 已生成的知识库，无需启动游戏、桌面助手、WS 或模拟器。工具不会生成知识库、下载资料、跟随文档链接或发送输入。

## 快速查格

在 ArkLoop 根目录用 PowerShell 执行以下命令。只看地图时不依赖 Timer。

~~~powershell
$py = '.\.venv\Scripts\python.exe'
& $py -B tools/prebattle.py stage 1-7 --map-only --tile D2 --tile E2
& $py -B tools/prebattle.py stage 0-1 --map-only --tile C9 --tile D3 --json
~~~

| 关卡 | 身份 | 尺寸 | 入口 | 目标 |
| --- | --- | --- | --- | --- |
| 1-7 暴君 | main_01-07 | 11 列 × 7 行 | B11、D11、F11 | D1 |
| 0-1 坍塌 | main_00-01 | 9 列 × 6 行 | C9 | D1 |

A1 在左下角，行字母向上，数字向右。Timer 的 gridRow、gridCol 从 0 开始。地图数组从左上角开始，mapRow = height − 1 − gridRow，mapCol = gridCol。

| 格子 | Timer 行列 | MAA 数组 | 静态地形 |
| --- | --- | --- | --- |
| 1-7 D2 | 3, 1 | [3][1] | 地面 |
| 1-7 E2 | 4, 1 | [2][1] | 高台 |
| 0-1 D3 | 3, 2 | [2][2] | 高台 |
| 0-1 C9 | 2, 8 | [3][8] | 入口 |

## 合并 Timer 资料

使用 `--kb-cli` 指定受信任的 Timer 知识库入口，或者通过运行环境传入 `ARKLOOP_KB_CLI`。命令行参数优先。以下示例中的变量是当前 PowerShell 会话内的普通变量。

~~~powershell
$kb = 'D:\Arknights\Arknights_timer\tools\knowledge\cli.py'
& $py -B tools/prebattle.py stage 1-7 --tile D2 --tile E2 --kb-cli $kb
& $py -B tools/prebattle.py stage 0-1 --tile D3 --json --kb-cli $kb
& $py -B tools/prebattle.py operator 风笛 --kb-cli $kb
& $py -B tools/prebattle.py enemy 源石虫 --kb-cli $kb
& $py -B tools/prebattle.py search 源石虫 --kb-cli $kb
~~~

同一入口支持 tile、device 和 guide。可以用 `tile tile_road` 查道路，用 `device 医疗探机` 查装置。条目重名时使用 search 获取 ID，随后按 ID 查询。查询仅调用指定 CLI 的 JSON 模式，知识库缺失、返回歧义、协议不符或地图身份不一致时均报错退出。显式添加 `--map-only` 才会跳过知识库。

CLI 的 JSON 保留完整文档。MCP 对超过 8000 个字符或 100 个链接的条目分页，按返回的 pages 使用 page 从 1 开始逐页读取，正文和链接分别拼接。

MCP 工具调用方无法指定脚本路径。它从进程环境获取 `ARKLOOP_KB_CLI`。以下参数可以直接查本地地图，查询资料时将 map_only 设为 false。

~~~json
{"kind":"stage","query":"1-7","tiles":["D2","E2"],"map_only":true}
~~~

JSON 输出为 arkloop/prebattle/v1。knowledge 保留 ark-kb/v1 的正文、版本及文档链接，单看地图时为 null。map 包含关卡身份、格号图、入口与目标、所选格的两套行列号和原始地形字段。非关卡条目的 map 为 null。rows 以行字母为键，每个字符对应从左往右的一格。地图中 S 表示入口，E 表示目标，B 表示兼有两种标记。G、H、*、. 分别表示地面、高台、两用和不可部署。检查具体格子时以 cells 中的 tileKey、buildableType、heightType、isStart、isEnd 为准。

## 数据范围与约束

- ArkLoop 使用 resource/map/overview.json、resource/level_code_mapping.json 和对应的地图文件。代码只在唯一匹配或普通关及其唯一 #f# 变体时取默认地图。其他同码关卡要求精确 stageId，不能直接把同码变体用作实机操作目标。
- 跨库合并逐项核对 stageId 与知识库 id、code、levelId、width、height 和 name。地图文件与本地索引也需一致。路径大小写保留。仅允许 mapStatus 为“双源格位一致”或“仅 ArkLoop 地图”，并核对 mapSha256。遇到地图冲突（本次索引包括 3-7）直接拒绝联动，不输出格号。仅本地地图模式未读取知识库，无法判断跨库冲突。只支持 ArkLoop 现有单字母行和 1 至 99 列的格号。
- 本次资源扫描有 4393 张地图和 2220 个代码键。按当前规则有 1937 个无需指定 stageId 的可查代码。277 个存在未消歧映射，4 个普通映射超出当前格号范围，2 个含首尾空白。按精确 stageId 扫描，4364 张图通过格号图构造，16 张地图有身份字段不匹配，其余 13 张超出格号范围。地图文件存在不代表知识库已有对应文档。
- 建议按关卡 ID 查地形与关卡机制，按角色、敌人 ID 核对技能、等级及分支信息。不要用静态地图推断费用、占位、禁止部署效果、技能就绪或实时敌人位置。对未核实的敌人属性和关卡特殊规则保留来源与版本。
