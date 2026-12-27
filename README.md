# Python Symbol MCP

让编程助手只读需要的函数。这个 Python 标准库实现的 stdio MCP 服务解析 AST，不导入或执行目标文件。另附 [NamiAgent 集成](assistant.py) 与可复现的离线对照实验。

## 快速试用

在仓库根目录运行，建议用 Python 3.11 或更新版本。前两条命令不需要安装依赖。

```sh
python -X utf8 -m unittest -v test_reader
python -X utf8 -c "import code_reader as r; print(r.inspect_source('code_reader.py', 'schema'))"
```

使用 MCP 客户端时，把启动命令设为 Python 解释器，依次传入 `-X`、`utf8`、`code_reader.py 的绝对路径`、`允许读取的目录绝对路径`。启动后服务通过标准输入输出收发 JSON-RPC，不提供网络端口。

| 工具 | 参数示例 | 返回 |
| --- | --- | --- |
| `find_symbol` | `{"name":"Session.save"}` | 跨文件匹配定义，返回路径、定义行号和名称 |
| `list_symbols` | `{"path":"code_reader.py"}` | 顶层函数及类方法名称 |
| `read_symbol` | `{"path":"code_reader.py","name":"schema"}` | 相对路径、起止行、包含装饰器的定义 |

只知道函数名时，先用 `find_symbol` 找到路径。比如在仓库根目录执行以下命令，不需要模型或其他依赖。

```sh
python -X utf8 -c "import code_reader as r; print(r.find_symbol('inspect_source'))"
```

支持按方法名查找多个类的同名方法，也可以指定类名消除歧义。默认最多扫描 300 个 Python 文件、返回 20 项，跳过隐藏目录、虚拟环境、符号链接和无法解析的源码。搜索按确定的目录顺序进行，每次从磁盘重新解析，适合小型工作区。

## 为什么分两步读取

NamiAgent 第 11 课会截断超过 4,000 字符的单次工具结果。目标函数在文件中间时，整文件读取可能拿不到完整实现。先列举符号再读取定义，需要额外一次工具调用，但可以减少无关文本。

| 读取策略 | 完整返回的函数 | 工具返回总字符数 |
| --- | ---: | ---: |
| 读取整个文件 | 57 / 61 | 205,258 |
| 列出符号，再按名称读取 | 61 / 61 | 35,143 |

在固定版本的 13 个 Python 文件上对 61 个顶层函数逐个回放。每次将 AST 提取的目标定义与工具实际返回内容做包含性比对，第二组计入每次列举符号的开销。**总字符数减少 82.9%**。离线客户端预先给定工具及目标名称，实验未测量模型选工具的成功率、Token 费用或响应耗时。

## 复现对照实验

```sh
git clone --recurse-submodules https://github.com/Halcyon0804/python-symbol-mcp.git
cd python-symbol-mcp
python -m pip install -r requirements.txt
python -X utf8 assistant.py
```

已克隆的仓库可用 `git submodule update --init` 获取依赖。默认离线运行，仅使用 OpenAI SDK 消息类型。设置环境变量 `API_KEY` 后，`python -X utf8 assistant.py --ask "agent.py 中 run 如何调用工具？"` 可选用在线模型，默认使用上游 DeepSeek 接口，会向服务商发送提示和选中的源码，可能产生费用。

## 边界与来源

- 只读取根目录内不超过 2 MB 的 Python 文件。文件应来自受信任的代码库，避免把含凭据的目录开放给模型。
- 支持同步函数、异步函数和直接定义的类方法。同名定义取最后一项，暂不解析嵌套函数或动态绑定。特别长的函数仍受客户端长度限制。
- [NamiAgent](https://github.com/aa1143/NamiAgent/tree/13cdae0ac62571fc4e6e320d31651a01353de489/lessons/lesson-11) 是上游开源教学项目，作为固定版本子模块引用，遵循其 [MIT 许可](https://github.com/aa1143/NamiAgent/blob/13cdae0ac62571fc4e6e320d31651a01353de489/LICENSE)。本仓库提供符号工具、集成脚本及对照测试。
