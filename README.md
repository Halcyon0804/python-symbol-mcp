# Python Symbol MCP

审查一批 Python 改动时，我想先知道哪些函数变了，再决定要读哪几段实现。整文件交给 NamiAgent 有个具体问题：它只保留单次工具输出的前 4,000 个字符，排在后面的函数可能连签名都看不到。

[changes.py](changes.py) 比较 Git 版本中的函数定义，[code_reader.py](code_reader.py) 把查找和读取做成 MCP 工具。两者都用标准库，解析时不导入目标模块。[离线对照实验](#为什么分两步读取) · [测试记录](https://github.com/Halcyon0804/python-symbol-mcp/actions/workflows/tests.yml)

## 先看上一次提交改了什么

准备好 Python 3.11+ 和 Git。下面这组命令不需要模型或 API Key。

```sh
git clone https://github.com/Halcyon0804/python-symbol-mcp.git
cd python-symbol-mcp
python -X utf8 changes.py --last-commit
python -X utf8 -c "import code_reader as r; print(r.inspect_source('changes.py', 'compare'))"
python -X utf8 -m unittest -v test_reader
```

第一条 Python 命令比较 HEAD 和它的第一个父提交。下一条按名称读取比较逻辑本身，返回路径、行号和函数体。想检查自己的项目，把目录传给脚本：

```sh
python -X utf8 changes.py ../my-project
python -X utf8 changes.py ../my-project --json
```

默认比较 HEAD 和工作区最终内容，包含已暂存的新增文件，忽略未跟踪文件。比如在现有的 `Store.save` 上加一个装饰器，可能看到 `modified store.py:8-16 Store.save`。只在文件开头插一行注释，后面的函数不会逐个报变更。

- 新增和修改显示新行号，删除显示旧行号。JSON 中的 `before` 和 `after` 可用于定位两侧范围。改名按删除和新增处理。
- 比较对象是顶层函数和类的直接方法。嵌套函数的改动计入外层函数。模块常量、导入、注释等仍需对照 `git diff` 检查。
- 最多检查 50 个已跟踪的 Python 文件。遇到重复定义、解析失败或超出大小限制时会标明文件；`--json` 保留本次扫描的全部记录。需要 Git 历史，单提交的浅克隆不能使用 `--last-commit`。

## 在 MCP 客户端里使用

使用 MCP 客户端时，把启动命令设为 Python 解释器，依次传入 `-X`、`utf8`、`code_reader.py 的绝对路径`、`允许读取的目录绝对路径`。启动后服务通过标准输入输出收发 JSON-RPC，不提供网络端口。

| 工具 | 参数示例 | 返回 |
| --- | --- | --- |
| `changed_symbols` | `{}` | 已跟踪文件相对 HEAD 的变更类型、名称和行号，不返回代码 |
| `find_symbol` | `{"name":"Session.save"}` | 跨文件匹配定义，返回路径、定义行号和名称 |
| `list_symbols` | `{"path":"code_reader.py"}` | 顶层函数及类方法名称 |
| `read_symbol` | `{"path":"code_reader.py","name":"schema"}` | 相对路径、起止行、包含装饰器的定义 |

只知道函数名时，先用 `find_symbol` 找到路径。比如在仓库根目录执行以下命令，不需要模型或其他依赖。

```sh
python -X utf8 -c "import code_reader as r; print(r.find_symbol('inspect_source'))"
```

支持按方法名查找多个类的同名方法，也可以指定类名消除歧义。默认最多扫描 300 个 Python 文件、返回 20 项，跳过隐藏目录、虚拟环境、符号链接和无法解析的源码。搜索按确定的目录顺序进行，每次从磁盘重新解析，适合小型工作区。

## 人工确认与审计

下面几条命令用到仓库固定版本的 NamiAgent。第一次运行时，在虚拟环境里安装依赖。演示会启动 MCP 子进程，无需 API Key。

```sh
git submodule update --init
python -m pip install -r requirements.txt
python -X utf8 assistant.py --review 2> review.log
```

先看到 `Session.save` 所在的文件和行号。输入 `y` 可以查看实现，直接回车则停止在定位结果。再运行一次，选择另一种处理方式，对比日志中的 `decision` 和 `status`。

| 请求 | 客户端行为 | 审计结果示例 |
| --- | --- | --- |
| 查路径、列符号、看变更清单 | 直接调用 | `automatic / ok` |
| 返回函数体 | 展示路径和名称，单次批准后调用 | `approved / ok` |
| 拒绝、无交互终端或读取参数不完整 | 不向服务端发送读取请求 | `deny / blocked` |
| 批准后服务端拒绝越界路径 | 返回错误，不放宽目录范围 | `approved / error` |

[授权逻辑](review.py) 位于客户端，`--ask` 和 `--review` 共用。审计事件只含时间、进程序号、工具名、决策和状态，不包含问题、路径、符号名或源码。事件写入标准错误，进程异常时同一通道还可能出现诊断信息。

直接连接 MCP 服务的其他客户端需自行控制授权。服务端始终限制读取范围。按名称搜索会在本机解析文件，人工确认控制的是函数体能否返回。默认对照实验只回放固定的公开样本，不触发交互。这里没有操作系统级沙箱。

## 为什么分两步读取

NamiAgent 第 11 课会截断超过 4,000 字符的单次工具结果。目标函数在文件中间时，整文件读取可能拿不到完整实现。先列举符号再读取定义，需要额外一次工具调用，但可以减少无关文本。

| 读取策略 | 完整返回的函数 | 工具返回总字符数 |
| --- | ---: | ---: |
| 读取整个文件 | 57 / 61 | 205,258 |
| 列出符号，再按名称读取 | 61 / 61 | 35,143 |

在固定版本的 13 个 Python 文件上对 61 个顶层函数逐个回放。每次将 AST 提取的目标定义与工具实际返回内容做包含性比对，第二组计入每次列举符号的开销。**总字符数减少 82.9%**。离线客户端预先给定工具及目标名称，实验未测量模型选工具的成功率、Token 费用或响应耗时。

## 复现对照实验

```sh
python -X utf8 assistant.py
```

先按上面的步骤安装子模块和依赖。对照实验固定使用教学仓库，离线运行。

## 可选：让模型解释工作区改动

只对可信且允许外发的代码使用。设置 `API_KEY` 后，以下命令会调用上游默认的 DeepSeek 接口，可能产生费用。提问、相对路径、行号和符号名称会随工具结果发送，函数体需要你在终端逐次同意。不要在提示里粘贴密钥或机密代码。

```sh
python -X utf8 assistant.py --workspace ../my-project --ask "列出未提交的函数变更，指出需要补哪些回归测试。"
```

模型只能申请查看当前实现。没有旧函数体时，不能据此断言行为发生了什么变化。

## 边界与来源

- 只读取根目录内不超过 2 MB 的 Python 文件。文件应来自受信任的代码库，避免把含凭据的目录开放给模型。
- 支持同步函数、异步函数和直接定义的类方法。同名定义取最后一项，暂不解析嵌套函数或动态绑定。特别长的函数仍受客户端长度限制。
- [NamiAgent](https://github.com/aa1143/NamiAgent/tree/13cdae0ac62571fc4e6e320d31651a01353de489/lessons/lesson-11) 是上游开源教学项目，作为固定版本子模块引用，遵循其 [MIT 许可](https://github.com/aa1143/NamiAgent/blob/13cdae0ac62571fc4e6e320d31651a01353de489/LICENSE)。本仓库提供符号工具、集成脚本及对照测试。
