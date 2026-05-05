#!/usr/bin/env python3
"""
s_integrated_agent.py - 整合版自律编码智能体 (Autonomous Coding Agent)

"""

import json
import os
import subprocess
import threading
import time
import uuid
from pathlib import Path

from anthropic import Anthropic
from dotenv import load_dotenv

# ============ 基础配置 ============
load_dotenv(override=True)

if os.getenv("ANTHROPIC_BASE_URL"):
    os.environ.pop("ANTHROPIC_AUTH_TOKEN", None)

WORKDIR = Path.cwd()
client = Anthropic(base_url=os.getenv("ANTHROPIC_BASE_URL"))
MODEL = os.environ.get("MODEL_ID", "claude-3-5-sonnet-20241022")

TASKS_DIR = WORKDIR / ".tasks"
TRANSCRIPT_DIR = WORKDIR / ".transcripts"
MEMORY_DIR = WORKDIR / ".memory"

# 系统提示词：明确告知 Agent 它拥有的四大超能力
# SYSTEM = (
#     f"You are an autonomous coding agent working at {WORKDIR}.\n"
#     "1. Use 'task_...' tools to permanently plan and track your work (DAG dependencies).\n"
#     "2. Use 'background_run' for long-running commands (install, build, test) so you don't block.\n"
#     "3. Use 'compact' tool manually if your context gets too messy, though the system will auto-compact if you approach token limits.\n"
#     "4. Use 'memory_...' tools to save and retrieve important information across sessions."
# )


# ============ S07: 任务系统 (Task System) ============
class TaskManager:
    def __init__(self, tasks_dir: Path):
        self.dir = tasks_dir
        self.dir.mkdir(exist_ok=True)
        self._next_id = self._max_id() + 1

    def _max_id(self) -> int:
        ids = [int(f.stem.split("_")[1]) for f in self.dir.glob("task_*.json")]
        return max(ids) if ids else 0

    def _load(self, task_id: int) -> dict:
        path = self.dir / f"task_{task_id}.json"
        if not path.exists():
            raise ValueError(f"找不到任务 ID: {task_id}")
        return json.loads(path.read_text())

    def _save(self, task: dict):
        path = self.dir / f"task_{task['id']}.json"
        path.write_text(json.dumps(task, indent=2))

    def create(self, subject: str, description: str = "") -> str:
        task = {
            "id": self._next_id,
            "subject": subject,
            "description": description,
            "status": "pending",
            "blockedBy": [],
            "blocks": []
        }
        self._save(task)
        self._next_id += 1
        return json.dumps(task, indent=2)

    def get(self, task_id: int) -> str:
        return json.dumps(self._load(task_id), indent=2)

    def update(self, task_id: int, status: str = None, addBlockedBy: list = None, addBlocks: list = None) -> str:
        task = self._load(task_id)
        if status:
            task["status"] = status
            if status == "completed":
                self._clear_dependency(task_id) # 任务完成时，自动解除对他人的阻塞
        if addBlockedBy:
            task["blockedBy"] = list(set(task["blockedBy"] + addBlockedBy))
        if addBlocks:
            task["blocks"] = list(set(task["blocks"] + addBlocks))
            for b_id in addBlocks:
                try:
                    b_task = self._load(b_id)
                    if task_id not in b_task["blockedBy"]:
                        b_task["blockedBy"].append(task_id)
                        self._save(b_task)
                except ValueError:
                    pass
        self._save(task)
        return json.dumps(task, indent=2)

    def _clear_dependency(self, completed_id: int):
        for f in self.dir.glob("task_*.json"):
            t = json.loads(f.read_text())
            if completed_id in t.get("blockedBy", []):
                t["blockedBy"].remove(completed_id)
                self._save(t)

    def list_all(self) -> str:
        tasks = [json.loads(f.read_text()) for f in sorted(self.dir.glob("task_*.json"))]
        if not tasks: return "当前没有任务。"
        lines = []
        for t in tasks:
            marker = {"pending": "[ ]", "in_progress": "[>]", "completed": "[x]"}.get(t["status"], "[?]")
            blocked = f" (blocked by: {t['blockedBy']})" if t.get("blockedBy") else ""
            lines.append(f"{marker} #{t['id']}: {t['subject']}{blocked}")
        return "\n".join(lines)

TASKS = TaskManager(TASKS_DIR)


# ============ S08: 异步后台任务 (Background Tasks) ============
class BackgroundManager:
    def __init__(self):
        self.tasks = {}
        self._notification_queue = []
        self._lock = threading.Lock()

    def run(self, command: str) -> str:
        task_id = str(uuid.uuid4())[:8]
        self.tasks[task_id] = {"status": "running", "result": None, "command": command}
        # 抛入子线程执行
        threading.Thread(target=self._execute, args=(task_id, command), daemon=True).start()
        return f"后台任务 {task_id} 已启动: {command[:80]}"

    def _execute(self, task_id: str, command: str):
        try:
            r = subprocess.run(command, shell=True, cwd=WORKDIR, capture_output=True, text=True, timeout=300)
            output, status = (r.stdout + r.stderr).strip()[:50000], "completed"
        except subprocess.TimeoutExpired:
            output, status = "Error: Timeout (300s)", "timeout"
        except Exception as e:
            output, status = f"Error: {e}", "error"
        
        self.tasks[task_id].update({"status": status, "result": output or "(no output)"})
        # 结果推入通知队列
        with self._lock:
            self._notification_queue.append({
                "task_id": task_id, "status": status, "command": command[:80],
                "result": (output or "(no output)")[:500]
            })

    def check(self, task_id: str = None) -> str:
        if task_id:
            t = self.tasks.get(task_id)
            return f"[{t['status']}] {t['command'][:60]}\n{t.get('result') or '(running)'}" if t else f"未知任务 {task_id}"
        lines = [f"{tid}: [{t['status']}] {t['command'][:60]}" for tid, t in self.tasks.items()]
        return "\n".join(lines) if lines else "没有正在运行的后台任务。"

    def drain_notifications(self) -> list:
        """清空并返回所有待处理的通知"""
        with self._lock:
            notifs = list(self._notification_queue)
            self._notification_queue.clear()
        return notifs

BG = BackgroundManager()


# ============ S06: 上下文压缩 (Context Compact) ============
COMPACT_THRESHOLD = 50000  # Token 估算阈值
KEEP_RECENT_TOOLS = 2     # 微压缩时保留的最近工具结果数量

def estimate_tokens(messages: list) -> int:
    """粗略估算 Token 数量 (假设4个字符约为1个 Token)"""
    return len(str(messages)) // 4

def micro_compact(messages: list):
    """第 1 层压缩：静默地将老的工具执行结果替换为占位符"""
    tool_results = []
    for msg_idx, msg in enumerate(messages):
        if msg["role"] == "user" and isinstance(msg.get("content"), list):
            for part_idx, part in enumerate(msg["content"]):
                if isinstance(part, dict) and part.get("type") == "tool_result":
                    tool_results.append((msg_idx, part_idx, part))
    
    if len(tool_results) <= KEEP_RECENT_TOOLS: return
    
    # 建立映射以找出是哪个工具产生了这个结果
    tool_name_map = {b.id: b.name for m in messages if m["role"] == "assistant" and isinstance(m.get("content"), list) for b in m["content"] if getattr(b, "type", "") == "tool_use"}
    
    for _, _, result in tool_results[:-KEEP_RECENT_TOOLS]:
        if isinstance(result.get("content"), str) and len(result["content"]) > 50:
            name = tool_name_map.get(result.get("tool_use_id"), "unknown")
            result["content"] = f"[Previous: used {name}]"

# def auto_compact(messages: list) -> list:
#     """第 2 层压缩：调用 LLM 对对话进行总结，截断历史"""
#     TRANSCRIPT_DIR.mkdir(exist_ok=True)
#     t_path = TRANSCRIPT_DIR / f"transcript_{int(time.time())}.jsonl"
#     with open(t_path, "w") as f:
#         for m in messages: f.write(json.dumps(m, default=str) + "\n")
#     print(f"\033[90m[历史记录已退避保存至: {t_path}]\033[0m")
    
#     # 调用 LLM 生成摘要
#     resp = client.messages.create(
#         model=MODEL,
#         messages=[{"role": "user", "content": "Summarize this conversation for continuity. Include: 1) What was accomplished, 2) Current state, 3) Key decisions made.\n\n" + json.dumps(messages, default=str)[:80000]}],
#         max_tokens=2000,
#     )
#     # 用摘要替换漫长的历史
#     return [
#         {"role": "user", "content": f"[Conversation compressed. Log: {t_path}]\n\n{resp.content[0].text}"},
#         {"role": "assistant", "content": "Understood. I have the context from the summary. Continuing."}
#     ]


# ============ S09: 记忆系统 (Memory System) ============
class MemorySystem:
    """
    记忆系统：长期记忆 + 短期记忆 + 语义检索
    - 永久记忆 (permanent): 跨会话持久化，重要信息
    - 临时记忆 (temp): 当前会话内，随对话动态更新
    """
    def __init__(self, memory_dir: Path):
        self.dir = memory_dir
        self.dir.mkdir(exist_ok=True)
        self.permanent_file = self.dir / "permanent.jsonl"
        self.temp_file = self.dir / "temp.jsonl"
        # 初始化文件
        if not self.permanent_file.exists():
            self.permanent_file.write_text("")
        if not self.temp_file.exists():
            self.temp_file.write_text("")

    def _read_jsonl(self, file_path: Path) -> list:
        # 增加 encoding="utf-8"
        if not file_path.exists():
            return []
        
        try:
            content = file_path.read_text(encoding="utf-8").strip()
            if not content:
                return []
            return [json.loads(line) for line in content.split("\n") if line.strip()]
        except Exception as e:
            print(f"读取记忆文件失败: {e}")
            return []

    def _write_jsonl(self, file_path: Path, records: list):
        with open(file_path, "w", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    def add_permanent(self, content: str, tags: list = None, category: str = "general") -> str:
        """添加到永久记忆"""
        record = {
            "id": str(uuid.uuid4())[:12],
            "content": content,
            "tags": tags or [],
            "category": category,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S")
        }
        records = self._read_jsonl(self.permanent_file)
        records.append(record)
        self._write_jsonl(self.permanent_file, records)
        return f"[permanent] 记忆已保存 (id: {record['id']})"

    def add_temp(self, content: str, context: str = "") -> str:
        """添加到临时记忆（会话级）"""
        record = {
            "id": str(uuid.uuid4())[:12],
            "content": content,
            "context": context,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S")
        }
        records = self._read_jsonl(self.temp_file)
        records.append(record)
        self._write_jsonl(self.temp_file, records)
        return f"[temp] 记忆已保存 (id: {record['id']})"

    def update_temp(self, new_content: str) -> str:
        """更新临时记忆（替换整个临时记忆内容）"""
        records = self._read_jsonl(self.temp_file)
        if not records:
            return self.add_temp(new_content, "auto-updated")
        # 替换最后一条
        records[-1]["content"] = new_content
        records[-1]["timestamp"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self._write_jsonl(self.temp_file, records)
        return "[temp] 临时记忆已更新"

    def search(self, query: str, limit: int = 5, search_type: str = "all") -> str:
        """
        搜索记忆
        - keyword: 关键词精确匹配
        - semantic: 语义搜索（调用 LLM 相似度判断）
        - all: 搜索所有
        """
        if search_type == "keyword":
            # 关键词匹配
            p_records = [r for r in self._read_jsonl(self.permanent_file) if r.get("content") and query.lower() in r["content"].lower()]
            t_records = [r for r in self._read_jsonl(self.temp_file) if r.get("content") and query.lower() in r["content"].lower()]
        else:
            # 全部返回，由 LLM 做语义判断
            p_records = self._read_jsonl(self.permanent_file)[-20:]
            t_records = self._read_jsonl(self.temp_file)[-10:]

        results = []
        for r in p_records:
            if r.get("content"):
                results.append(f"[P][{r['id']}][{r.get('category', 'general')}] {r['content'][:200]}")
        for r in t_records:
            if r.get("content"):
                results.append(f"[T][{r['id']}] {r['content'][:200]}")

        if not results:
            return "未找到相关记忆。"
        return "\n".join(results[:limit])

    def semantic_search(self, query: str, limit: int = 5) -> str:
        """语义搜索 - 使用 LLM 判断相关性"""
        all_records = []
        for r in self._read_jsonl(self.permanent_file):
            if r.get("content"):
                all_records.append({"type": "permanent", "id": r["id"], "content": r["content"], "category": r.get("category", "")})
        for r in self._read_jsonl(self.temp_file):
            if r.get("content"):
                all_records.append({"type": "temp", "id": r["id"], "content": r["content"]})

        if not all_records:
            return "记忆库为空。"

        # 构建上下文让 LLM 判断相似度
        context = f"Query: {query}\n\n" + "\n".join(
            f"[{i}] {r['type'][:1].upper()}: {r['content'][:150]}" for i, r in enumerate(all_records[:20])
        )

        resp = client.messages.create(
            model=MODEL,
            messages=[{"role": "user", "content": f"Given the query, return the most relevant record indices (comma-separated) from the list below. Only return indices.\n\n{context}"}],
            max_tokens=200,
        )
        try:
            indices = [int(x.strip()) for x in resp.content[0].text.split(",") if x.strip().isdigit()]
            selected = [all_records[i] for i in indices if i < len(all_records)]
            return "\n".join(f"[{r['type'][:1].upper()}][{r['id']}] {r['content'][:200]}" for r in selected[:limit])
        except:
            return self.search(query, limit, "keyword")

    def list_all(self, memory_type: str = "all") -> str:
        """列出记忆"""
        lines = []
        if memory_type in ("all", "permanent"):
            for r in self._read_jsonl(self.permanent_file):
                if r.get("content"):
                    tags = f" [{','.join(r.get('tags', []))}]" if r.get("tags") else ""
                    lines.append(f"[P][{r['id']}][{r.get('category', 'general')}]{tags} {r['content'][:80]}")
        if memory_type in ("all", "temp"):
            for r in self._read_jsonl(self.temp_file):
                if r.get("content"):
                    lines.append(f"[T][{r['id']}] {r['content'][:80]}")
        return "\n".join(lines) if lines else "记忆库为空。"

    def get_recent_context(self, max_chars: int = 2000) -> str:
        """获取最近的记忆上下文，注入到 system prompt"""
        records = self._read_jsonl(self.temp_file)[-5:] + self._read_jsonl(self.permanent_file)[-10:]
        context = "Recent memories:\n"
        for r in records:
            if r.get("content"):
                context += f"- {r['content'][:150]}\n"
        return context[:max_chars] if len(context) > max_chars else context

    def clear_temp(self) -> str:
        """清空临时记忆"""
        self._write_jsonl(self.temp_file, [])
        return "[temp] 临时记忆已清空"


MEMORY = MemorySystem(MEMORY_DIR)


# ============ 基础文件与 Shell 工具 ============
def safe_path(p: str) -> Path:
    path = (WORKDIR / p).resolve()
    if not path.is_relative_to(WORKDIR): raise ValueError("警告: 路径逃逸出工作区！")
    return path

def run_bash(command: str) -> str:
    if any(d in command for d in ["rm -rf /", "sudo", "shutdown", "> /dev/"]): return "Error: Blocked"
    try:
        r = subprocess.run(command, shell=True, cwd=WORKDIR, capture_output=True, text=True, timeout=120)
        return (r.stdout + r.stderr).strip()[:50000] or "(no output)"
    except: return "Error: Timeout"

def run_read(path: str, limit: int = None) -> str:
    try:
        lines = safe_path(path).read_text().splitlines()
        if limit and limit < len(lines): lines = lines[:limit] + [f"... (省略了 {len(lines)-limit} 行)"]
        return "\n".join(lines)[:50000]
    except Exception as e: return f"Error: {e}"

def run_write(path: str, content: str) -> str:
    try:
        fp = safe_path(path); fp.parent.mkdir(parents=True, exist_ok=True); fp.write_text(content)
        return f"成功写入 {len(content)} 字节"
    except Exception as e: return f"Error: {e}"

def run_edit(path: str, old: str, new: str) -> str:
    try:
        fp = safe_path(path); c = fp.read_text()
        if old not in c: return "Error: 未能在文件中找到指定的待替换文本"
        fp.write_text(c.replace(old, new, 1)); return "编辑成功"
    except Exception as e: return f"Error: {e}"


# ============ 工具定义与路由 (Tool Dispatcher) ============
TOOL_HANDLERS = {
    "bash": lambda **kw: run_bash(kw["command"]),
    "read_file": lambda **kw: run_read(kw["path"], kw.get("limit")),
    "write_file": lambda **kw: run_write(kw["path"], kw["content"]),
    "edit_file": lambda **kw: run_edit(kw["path"], kw["old_text"], kw["new_text"]),
    "compact": lambda **kw: "手动触发了上下文压缩",
    "task_create": lambda **kw: TASKS.create(kw["subject"], kw.get("description", "")),
    "task_update": lambda **kw: TASKS.update(kw["task_id"], kw.get("status"), kw.get("addBlockedBy"), kw.get("addBlocks")),
    "task_list": lambda **kw: TASKS.list_all(),
    "task_get": lambda **kw: TASKS.get(kw["task_id"]),
    "background_run": lambda **kw: BG.run(kw["command"]),
    "check_background": lambda **kw: BG.check(kw.get("task_id")),
    # S09: 记忆系统工具
    "memory_save": lambda **kw: MEMORY.add_permanent(kw["content"], kw.get("tags"), kw.get("category", "general")),
    "memory_save_temp": lambda **kw: MEMORY.add_temp(kw["content"], kw.get("context", "")),
    "memory_search": lambda **kw: MEMORY.search(kw["query"], kw.get("limit", 5), kw.get("search_type", "all")),
    "memory_semantic": lambda **kw: MEMORY.semantic_search(kw["query"], kw.get("limit", 5)),
    "memory_list": lambda **kw: MEMORY.list_all(kw.get("memory_type", "all")),
    "memory_clear_temp": lambda **kw: MEMORY.clear_temp(),
}

TOOLS = [
    {"name": "bash", "description": "Run shell command (blocking)", "input_schema": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}},
    {"name": "read_file", "description": "Read file", "input_schema": {"type": "object", "properties": {"path": {"type": "string"}, "limit": {"type": "integer"}}, "required": ["path"]}},
    {"name": "write_file", "description": "Write file", "input_schema": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}},
    {"name": "edit_file", "description": "Edit file exact text", "input_schema": {"type": "object", "properties": {"path": {"type": "string"}, "old_text": {"type": "string"}, "new_text": {"type": "string"}}, "required": ["path", "old_text", "new_text"]}},
    {"name": "compact", "description": "Force context summarization if it gets too long", "input_schema": {"type": "object", "properties": {}}},
    {"name": "task_create", "description": "Create a tracked task", "input_schema": {"type": "object", "properties": {"subject": {"type": "string"}, "description": {"type": "string"}}, "required": ["subject"]}},
    {"name": "task_update", "description": "Update task status or dependencies", "input_schema": {"type": "object", "properties": {"task_id": {"type": "integer"}, "status": {"type": "string", "enum": ["pending", "in_progress", "completed"]}, "addBlockedBy": {"type": "array", "items": {"type": "integer"}}, "addBlocks": {"type": "array", "items": {"type": "integer"}}}, "required": ["task_id"]}},
    {"name": "task_list", "description": "List all tasks and status", "input_schema": {"type": "object", "properties": {}}},
    {"name": "task_get", "description": "Get detailed task info", "input_schema": {"type": "object", "properties": {"task_id": {"type": "integer"}}, "required": ["task_id"]}},
    {"name": "background_run", "description": "Run heavy command asynchronously", "input_schema": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}},
    {"name": "check_background", "description": "Check async tasks status", "input_schema": {"type": "object", "properties": {"task_id": {"type": "string"}}}},
    # S09: 记忆系统工具
    {"name": "memory_save", "description": "Save to permanent memory (long-term)", "input_schema": {"type": "object", "properties": {"content": {"type": "string"}, "tags": {"type": "array", "items": {"type": "string"}}, "category": {"type": "string"}}, "required": ["content"]}},
    {"name": "memory_save_temp", "description": "Save to temporary memory (session)", "input_schema": {"type": "object", "properties": {"content": {"type": "string"}, "context": {"type": "string"}}, "required": ["content"]}},
    {"name": "memory_search", "description": "Search memory (keyword or all)", "input_schema": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}, "search_type": {"type": "string", "enum": ["keyword", "all"]}}, "required": ["query"]}},
    {"name": "memory_semantic", "description": "Semantic search memory (LLM-based)", "input_schema": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}}, "required": ["query"]}},
    {"name": "memory_list", "description": "List all memories", "input_schema": {"type": "object", "properties": {"memory_type": {"type": "string", "enum": ["all", "permanent", "temp"]}}}},
    {"name": "memory_clear_temp", "description": "Clear temporary memory", "input_schema": {"type": "object", "properties": {}}},
]


# ============ Agent 主循环 ============
def agent_loop(messages: list):
    while True:
        # 1. 执行微压缩 (S06)
        micro_compact(messages)
        
        # 2. 检查是否触发自动摘要压缩 (S06)
        if estimate_tokens(messages) > COMPACT_THRESHOLD:
            print("\033[93m[自动防御触发: Token 数量接近上限，正在执行全局摘要压缩...]\033[0m")
            messages[:] = auto_compact(messages)

        # S09: 自动注入记忆上下文（仅在新会话开始时）
        if len(messages) == 1:
            memory_context = MEMORY.get_recent_context()
            if memory_context and memory_context != "Recent memories:\n":
                messages.append({"role": "user", "content": f"<memory-context>\n{memory_context}\n</memory-context>"})
                messages.append({"role": "assistant", "content": "我已加载了之前的记忆上下文。"})
                print("\033[90m[记忆上下文已注入]\033[0m")

        # 3. 提取后台异步任务的回执并静默注入 (S08)
        notifs = BG.drain_notifications()
        if notifs and messages:
            notif_text = "\n".join(f"[bg_task:{n['task_id']}] {n['status']} | Output: {n['result']}" for n in notifs)
            messages.append({"role": "user", "content": f"<background-results>\n{notif_text}\n</background-results>"})
            messages.append({"role": "assistant", "content": "已收到后台任务执行结果。"})

        # 4. LLM 核心推理
        response = client.messages.create(
            model=MODEL, system=SYSTEM, messages=messages, tools=TOOLS, max_tokens=8000
        )
        messages.append({"role": "assistant", "content": response.content})
        
        # 判断 Agent 是否打算调用工具，若没有，则将控制权交还给用户
        if response.stop_reason != "tool_use":
            return

        # 5. 执行工具及结果合并
        results = []
        manual_compact = False
        for block in response.content:
            if block.type == "tool_use":
                if block.name == "compact":
                    manual_compact = True
                    output = "正在压缩上下文..."
                else:
                    handler = TOOL_HANDLERS.get(block.name)
                    try:
                        output = handler(**block.input) if handler else f"未知的工具: {block.name}"
                    except Exception as e:
                        output = f"工具执行报错: {e}"
                
                print(f"\033[35m> [Tool Execution] {block.name}:\033[0m {str(output)[:150].replace(chr(10), ' ')}...")
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": str(output)})
        
        messages.append({"role": "user", "content": results})
        
        # 6. S06 补充机制：响应 LLM 的手动压缩请求
        if manual_compact:
            print("\033[93m[手动操作: Agent 主动请求执行了上下文摘要压缩]\033[0m")
            messages[:] = auto_compact(messages)


# ============ 程序入口 ============
if __name__ == "__main__":
    print("\033[92m=== 整合版自律智能体 (Integrated Autonomous Agent) 已启动 ===\033[0m")
    print("\033[90m记忆系统已启用: 使用 memory_save/memory_save_temp 保存信息\033[0m")

    history = []
    while True:
        try:
            query = input("\n\033[1;36mYou >> \033[0m")
        except (EOFError, KeyboardInterrupt):
            break
        if query.strip().lower() in ("q", "quit", "exit", ""):
            break

        history.append({"role": "user", "content": query})
        agent_loop(history)

        # S09: 会话结束时自动保存上下文到临时记忆
        if len(history) > 2:
            # 提取最近一轮的对话摘要
            last_user = next((m["content"] for m in history[-3:-1] if m["role"] == "user"), "")
            last_assistant = next((getattr(b, "text", "") for m in history[-2:] if isinstance(m.get("content"), list) for b in m["content"] if getattr(b, "type", "") == "text"), "")
            if last_user and last_assistant:
                MEMORY.add_temp(f"User: {last_user[:100]} | Assistant: {last_assistant[:150]}", "session-summary")

        # 打印 LLM 给用户的最终回复
        resp = history[-1].get("content", [])
        if isinstance(resp, list):
            for block in resp:
                if getattr(block, "type", "") == "text":
                    print(f"\n\033[1;32mAgent:\033[0m {block.text}")