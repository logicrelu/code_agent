# 整合版自律编码智能体 (Integrated Autonomous Coding Agent)

一个基于 Python 和 Anthropic API 的自主编程智能体，能够通过自然语言指令自主执行编码任务。

## 概述

本项目是一个**单文件 Python 脚本**，它使用大语言模型（通过 Anthropic 兼容 API）驱动一个自主 Agent，能够：

- 读取、写入、编辑文件
- 执行 Shell 命令
- 使用 DAG 任务系统规划和管理工作
- 在后台异步运行耗时命令
- 维护跨会话的永久记忆和会话级的临时记忆
- 自动压缩长对话以避免超出 Token 限制

## 环境要求

- Python 3.10+
- 依赖包：`anthropic`、`python-dotenv`

## 快速开始

### 1. 安装依赖

```bash
pip install anthropic python-dotenv
```

### 2. 配置环境变量

在项目根目录创建 `.env` 文件：

```ini
ANTHROPIC_API_KEY=your_api_key_here
MODEL_ID=your_model_id
ANTHROPIC_BASE_URL=https://api.your-provider.com/anthropic
```

参数说明：

| 变量名 | 说明 |
|--------|------|
| `ANTHROPIC_API_KEY` | API 密钥 |
| `MODEL_ID` | 使用的模型 ID（如 `claude-3-5-sonnet-20241022`） |
| `ANTHROPIC_BASE_URL` | （可选）兼容 Anthropic 的 API 端点地址 |

### 3. 启动

```bash
python integrated_agent.py
```

启动后进入交互式命令行，输入指令即可与 Agent 对话。

```
=== 整合版自律智能体 (Integrated Autonomous Agent) 已启动 ===
记忆系统已启用: 使用 memory_save/memory_save_temp 保存信息

You >> 帮我创建一个 Python 文件，实现冒泡排序算法
```

输入 `q`、`quit` 或 `exit` 可退出程序。

## 核心功能

### 1. 文件操作

Agent 具备完整的文件操作能力：

- **读取文件**：支持按行数限制读取
- **写入文件**：自动创建中间目录
- **编辑文件**：基于精确文本匹配的查找替换

所有文件操作都有路径安全检查，防止路径逃逸出工作目录。

### 2. 命令执行

- **阻塞执行**：直接运行 Shell 命令，120 秒超时
- **后台执行**：将耗时命令放入后台线程执行，300 秒超时
- 内置安全拦截：阻止 `rm -rf /`、`sudo`、`shutdown` 等危险命令

### 3. 任务系统 (DAG)

基于 DAG（有向无环图）的任务管理系统，支持：

- 创建任务并设置依赖关系
- 更新任务状态（pending / in_progress / completed）
- 任务完成后自动解除对后续任务的阻塞
- 查看所有任务及其状态

### 4. 记忆系统

两级记忆架构：

| 类型 | 存储位置 | 用途 |
|------|---------|------|
| 永久记忆 | `.memory/permanent.jsonl` | 跨会话持久化，保存重要信息 |
| 临时记忆 | `.memory/temp.jsonl` | 当前会话上下文，随对话动态更新 |

支持关键词搜索和基于 LLM 的语义搜索。新会话启动时自动注入最近记忆上下文。

### 5. 上下文压缩

当对话历史过长时自动触发压缩：

- **微压缩**：静默将旧的工具执行结果替换为占位符，保留最近 2 个结果
- **全局压缩**：Token 数超过 50000 时，将对话历史保存为档案并生成摘要

## 工具参考

Agent 向 LLM 暴露了以下工具：

### 基础工具

| 工具名 | 功能 |
|--------|------|
| `bash` | 执行 Shell 命令（阻塞，120s 超时） |
| `read_file` | 读取文件内容 |
| `write_file` | 写入文件 |
| `edit_file` | 编辑文件（精确文本替换） |
| `compact` | 手动触发上下文压缩 |

### 任务系统工具

| 工具名 | 功能 |
|--------|------|
| `task_create` | 创建新任务 |
| `task_update` | 更新任务状态和依赖 |
| `task_list` | 列出所有任务 |
| `task_get` | 获取任务详情 |

### 后台任务工具

| 工具名 | 功能 |
|--------|------|
| `background_run` | 在后台异步运行命令 |
| `check_background` | 检查后台任务状态 |

### 记忆系统工具

| 工具名 | 功能 |
|--------|------|
| `memory_save` | 保存到永久记忆 |
| `memory_save_temp` | 保存到临时记忆 |
| `memory_search` | 关键词搜索记忆 |
| `memory_semantic` | 基于 LLM 的语义搜索 |
| `memory_list` | 列出所有记忆 |
| `memory_clear_temp` | 清空临时记忆 |

## 项目结构

```
code_agent/
├── integrated_agent.py      # 主程序（单文件）
├── .env                     # 环境变量配置
├── .claude/                 # Claude Code CLI 配置
│   └── settings.local.json
├── .memory/                 # 记忆存储
│   ├── permanent.jsonl      # 永久记忆
│   └── temp.jsonl           # 临时记忆
├── .tasks/                  # 任务存储
├── .transcripts/            # 对话历史压缩档案
└── README.md                # 本文档
```

## 架构说明

整个项目为单文件架构，核心模块：

- **S07 - 任务系统** (`TaskManager`): DAG 任务规划与跟踪
- **S08 - 后台任务** (`BackgroundManager`): 异步命令执行与通知
- **S06 - 上下文压缩** (`micro_compact` / `auto_compact`): 双层上下文压缩
- **S09 - 记忆系统** (`MemorySystem`): 永久/临时记忆存储与检索
- **Agent 主循环** (`agent_loop`): 循环推理-执行-观察

## 安全机制

- 路径逃逸检测：所有文件操作会验证路径是否在工作目录内
- 命令黑名单：拦截 `rm -rf /`、`sudo`、`shutdown` 等危险命令
- 命令超时：阻塞命令 120s、后台命令 300s 自动超时
- 输出截断：所有命令输出截断至 50000 字符

## 配置

可通过 `.env` 文件或环境变量配置：

- `ANTHROPIC_API_KEY`：API 密钥（必填）
- `MODEL_ID`：模型 ID（可选，默认 `claude-3-5-sonnet-20241022`）
- `ANTHROPIC_BASE_URL`：API 端点地址（可选，用于兼容第三方服务商）

## 许可证

仅供个人学习和研究使用。
