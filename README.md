# STS2 AI Spectator

让远程大模型在 Steam 版《杀戮尖塔 2》里打一局，你在原版游戏窗口观战。模型能读到手牌、能量、敌方意图和当前可选动作。C# 模组把动作交给游戏引擎，出牌、伤害、奖励与地图移动都在屏幕上正常结算。

**已实测 Windows x64 · Steam 游戏 v0.111.1 · Python 3.13 · DeepSeek Flash。** 建议使用 Python 3.10 或更新版本。控制器只依赖 Python 标准库。下方安装方法使用已编译好的模组，玩家只需要准备游戏、Python 和自己的模型 API 密钥。

[下载 Windows 安装包](https://github.com/mayeer-sqrtyzzhifu/sts2-ai-spectator/releases/latest) · [源代码](https://github.com/mayeer-sqrtyzzhifu/sts2-ai-spectator)

## 五分钟开始观战

1. 在 Releases 页下载 **`sts2-ai-spectator-v0.1.0-windows.zip`**，解压到一个可写目录。保留这个目录，Python 控制器在这里运行。
2. 退出游戏。在 Steam 库右键《Slay the Spire 2》，选择 **管理 → 浏览本地文件**。把解压包里的整个 **`mods/STS2_MCP` 文件夹**复制到游戏目录的 `mods` 下。最终结构见下方。如果已经装过同名上游模组，先把原文件夹移到游戏目录之外备份，两者共用同一模组 ID。
3. 从 Steam 启动游戏。在首次模组提示中同意加载，按提示重启。进入一个**没有进行中存档**的单人档案，停在主菜单。建议为观战选一个独立档案。
4. 在**刚才解压的目录**打开 PowerShell，运行 `python spectate.py --check`。看到 `Connected: menu main` 就表示模组和控制器已经连通。这一步只访问本机游戏。
5. 在同一个窗口运行 `python spectate.py`。使用默认 DeepSeek 配置时，按终端提示输入 API 密钥，输入内容隐藏。切回游戏即可观战。按 **Ctrl+C** 停止 AI，游戏保留在当前画面。

```text
Slay the Spire 2/
├── SlayTheSpire2.exe
└── mods/
    └── STS2_MCP/
        ├── STS2_MCP.dll
        └── STS2_MCP.json
```

## 模型和费用

默认请求发送到 `https://api.deepseek.com/chat/completions`，默认模型 ID 为 `deepseek-flash`。密钥由 Python 控制器使用，可在启动时输入，也可通过 `GAME_AGENT_API_KEY` 环境变量提供。其他支持 Chat Completions 的服务使用以下配置，将示例替换为供应商提供的实际值。Base URL 填到 API 根路径，需要 `/v1` 的服务保留该段。

```powershell
$env:GAME_AGENT_BASE_URL = 'https://your-provider.example/v1'
$env:GAME_AGENT_MODEL = 'your-model-id'
python spectate.py --max-calls 40
```

| 选项 | 用途 |
|---|---|
| `--check` | 读取当前游戏阶段，检查模组是否连通。无需 API 密钥 |
| `--max-calls 40` | 本次最多调用模型 40 次。默认 350 次；实际费用按供应商的 token 用量计 |
| `--thinking` | 使用供应商默认推理设置。连接 DeepSeek 官方端点时，控制器默认关闭思考以缩短出牌等待 |

只有一个可执行动作时由控制器直接执行；有多个选择时，模型返回候选动作序号。控制器再次读取局面，确认一致才提交。每次动作后约等 1.5 秒，方便观战。实时状态、发出的动作、游戏回执和供应商返回的 token 用量保存在控制器旁的 `runs/live-*.jsonl`。模型供应商会收到当前游戏局面及候选动作。

## 可以看哪些操作

实测的可见流程包括新开单人局、选路线、出牌与指定目标、结束回合、领取奖励、选卡和商店操作。控制器也实现了药水、事件、休息和部分选牌界面的动作映射。特殊事件、小游戏以及所有角色和卡牌组合仍有覆盖缺口。连续约 35 秒没有可执行动作时，控制器会报告当前界面并停止；遇到问题可附上游戏版本、界面名称和对应的最后几步日志。

游戏内桥接通过本机 `127.0.0.1:15526` 工作。Python 控制器面向单人游戏，每次启动最多操控一局。游戏关闭、模型服务报错或达到调用上限后，可以在终端查看原因。

## 常见问题

| 现象 | 处理方法 |
|---|---|
| `Connection refused` 或 WinError 10061 | 确认游戏已启动，DLL 和 JSON 在同一层目录。首次同意加载模组后重启游戏，再运行 `--check` |
| 游戏提示已有进行中的存档 | 在主菜单切换到空闲档案，或者自行处理原有存档后重试 |
| API 返回 401、403 或 404 | 检查密钥所属服务、Base URL、模型 ID 和账户权限。不要将密钥贴进 issue 或日志 |
| Steam 更新后无法读取状态或出牌 | 先确认游戏版本。当前验证范围为 v0.111.1，新版本可能需要重新编译或适配引擎接口 |
| 想卸载 | 退出游戏，将 `mods/STS2_MCP` 移出游戏目录。若之前备份了上游模组，可移回原位置 |

## 从源码构建

在 Windows 安装 .NET 9 SDK、Python 与 Steam 游戏，然后从仓库根目录运行。将示例路径换成 Steam「浏览本地文件」显示的路径。

```powershell
python package_release.py 'D:\SteamLibrary\steamapps\common\Slay the Spire 2'
python -m unittest discover -v
```

`dist/` 会生成玩家用 ZIP 及其 SHA-256 校验文件。构建程序从本机游戏目录引用程序集，发行包包含本项目桥接 DLL、模组清单、Python 控制器及说明。下载后可运行 `Get-FileHash .\sts2-ai-spectator-v0.1.0-windows.zip -Algorithm SHA256`，与同一 Release 的 `.sha256` 对比。

## 仓库里的实验工具

| 路径 | 用途 |
|---|---|
| `mod/` | 与 Godot 游戏进程交互的 C# 桥接源码 |
| `spectate.py`、`provider.py` | Steam 窗口观战控制器及远程模型客户端 |
| `prepare.py`、`spire.py`、`run.py` | 可选的无画面引擎实验、逐步日志和回放 |
| `rsi.py`、`campaign.py`、`event_memory.py` | 在不同种子上评估候选技能、完整对局及事件分支。实验技能目前用于无画面入口 |

无画面实验的首次构建需要 Git 和 .NET 9 SDK。先运行 `python prepare.py '<游戏目录>'`，再运行 `python run.py play --policy baseline --seed DEMO01 --until first-battle --max-steps 80`。研究设计见仓库内的 `RSI-research.md`。

## 致谢

游戏内桥接基于 Yikun Ji（Kunologist）的 STS2MCP 0.4.0，本项目对接 v0.111.1 的战斗阶段与商店接口，限制为本机单人路由，并提供独立的远程模型玩家。上游许可随源码和安装包分发。可选无画面实验使用 wuhao21 的 sts2-cli。此项目为社区模组。《Slay the Spire 2》由 Mega Crit 开发。[第三方来源与许可](THIRD_PARTY.md)
