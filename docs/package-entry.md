# ArkLoop · 请先读这里

**给用户**　完整解压后，把包含 ArkLoop.exe 的整个文件夹作为工作目录交给支持本机 MCP 的 AI。告诉它「帮我接入 ArkLoop，先做只读检查」即可。无需手填路径或安装 Python。

**给 AI**　这是 Windows x64 便携版。请先读取同目录的 [ArkLoop-MCP.md](./ArkLoop-MCP.md)，按其中的范围和步骤接入。无需源码仓库，也无需在网上搜索安装包。

1. 以本文件所在目录为程序根目录。如果打开的是上一级目录，进入同时包含 ArkLoop.exe、ArkLoopMCP.exe 和 _internal 的 ArkLoop 子目录。若有多份副本，确认用户指定的那一份。
2. 将本目录下 ArkLoopMCP.exe 解析为绝对路径作为 stdio 的 command，args 为空数组。路径可含空格和中文。以下 PowerShell 在程序目录运行即可打印对应 JSON，命令只读，不修改配置。

~~~powershell
$exe = (Resolve-Path -LiteralPath '.\ArkLoopMCP.exe' -ErrorAction Stop).Path
@{mcpServers = @{arkloop = @{command = $exe; args = @()}}} | ConvertTo-Json -Depth 4
~~~

3. 按当前 AI 客户端的配置格式接入。先检查已有同名配置，只在用户授权下合并。先做 MCP 握手、列出工具和 1-7 离线地图查询。只有进入实机任务时才需要 ArkLoop.exe、桌面控制授权和局内 Timer。不要用点击、部署或打开关卡验证连接。
4. 默认自动选择 GPU，驱动不可用时自动回退 CPU。无需预装 CUDA。ArkLoopInputHelper.exe 由桌面管理，ArkLoopDependencyInstaller.exe 仅用于可选依赖。不要在初次接入时运行这两个程序。

如果只能阅读文件，不能在用户电脑执行命令，请说明限制，提供适配当前客户端的配置，并将未验证项目标为未知。
