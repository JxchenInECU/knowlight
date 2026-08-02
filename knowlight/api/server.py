"""OpenAI 兼容的 Web API —— 通过 model 字段选择知识库。

设计：
- /v1/models 列出所有可用知识库（扫描 knowledge_bases/）
- /v1/chat/completions 的 model 字段 = 知识库名（如 "autosar_r25_11"）
- 每个知识库一个 Engine 实例，懒加载、复用（不重复加载 BGE-M3）
- 预留跨库：model="kb1,kb2" 暂返回 501

兼容 Open WebUI：把它当作 OpenAI API 接入即可。
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
import uuid
from contextlib import asynccontextmanager
import uuid
from pathlib import Path
from typing import Optional

# 确保 knowlight 包可 import
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from knowlight.core.config import load_kb_config, list_knowledge_bases_with_status, KBConfig
from knowlight.profiles import load_profile
from knowlight.core.engine import Engine

logger = logging.getLogger("knowlight.api")
logging.basicConfig(level=logging.INFO)

# 禁用代理
for _k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
    os.environ[_k] = ""
os.environ["no_proxy"] = "*"
os.environ["PYTHONIOENCODING"] = "utf-8"


# ====================================================================
# 引擎池：每个知识库一个 Engine 实例（懒加载，BGE-M3 跨库复用）
# ====================================================================

_engines: dict[str, Engine] = {}
_shared_embedder = None    # 跨知识库复用的 BGE-M3 实例（4.3GB，只加载一次）
_build_tasks: dict[str, asyncio.Task] = {}   # kb_name → 后台构建任务


def _get_shared_embedder():
    """获取跨知识库共享的 BGE-M3 实例（懒加载，只加载一次）。

    多个 Engine 复用同一个 embedder，避免每个知识库各加载一份 4.3GB 模型。
    """
    global _shared_embedder
    if _shared_embedder is None:
        from knowlight.core.config import EMBEDDING_MODEL_NAME
        from sentence_transformers import SentenceTransformer
        logger.info(f"Loading shared embedding model: {EMBEDDING_MODEL_NAME}")
        _shared_embedder = SentenceTransformer(EMBEDDING_MODEL_NAME)
        logger.info("Shared embedding model ready.")
    return _shared_embedder


def get_engine(kb_name: str, for_build: bool = False) -> Engine:
    """获取或创建指定知识库的引擎实例（复用）。

    Args:
        kb_name: 知识库名
        for_build: 保留参数兼容现有调用方，但不再影响 embedder 注入逻辑。
                   历史问题（ISSUES #86）：原逻辑首次查询不注入共享 embedder，
                   导致 engine 自己加载私有 BGE-M3，与后续构建的共享实例并存（两份 8.6GB）。
    """
    if kb_name in _engines:
        return _engines[kb_name]

    kb_config = load_kb_config(kb_name)
    profile = load_profile(kb_config.profile)
    logger.info(f"Initializing engine for '{kb_name}' (profile={profile.name})...")
    engine = Engine(profile, kb_config)
    engine.load_chunk_metadata()
    # 总是注入共享 embedder（ISSUES #86 修复）。
    # 不论查询还是构建，都用同一个 BGE-M3 实例，避免多份 4.3GB 共存。
    # 首次调用时 _get_shared_embedder() 会加载一次（约 30s），之后所有 engine 复用。
    engine._embedder = _get_shared_embedder()
    _engines[kb_name] = engine
    logger.info(f"Engine ready for '{kb_name}'.")
    return engine


# ====================================================================
# FastAPI
# ====================================================================

@asynccontextmanager
async def lifespan(app):
    """应用生命周期：启动时预加载默认知识库（可选，避免首请求等 30s）。"""
    default_kb = os.getenv("DEFAULT_KB", "")
    if default_kb:
        try:
            logger.info(f"Pre-loading default KB: {default_kb}")
            get_engine(default_kb)
            logger.info("Default KB pre-loaded.")
        except Exception as e:
            logger.warning(f"Failed to pre-load '{default_kb}': {e}")
    yield


app = FastAPI(title="knowlight API", description="领域可插拔的 GraphRAG 知识库",
              lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
)


# ====================================================================
# 请求/响应模型
# ====================================================================

class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    model: str = "autosar_r25_11"    # model 字段 = 知识库名
    messages: list[ChatMessage]
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    stream: Optional[bool] = False


class BuildRequest(BaseModel):
    """构建请求。通过 API 触发知识库构建（后台异步，不阻塞查询）。"""
    kb: str                          # 知识库名
    full: bool = False               # 全量重建（清空 doc_status）
    max_parallel: int = 8            # 并行度


# ====================================================================
# 路由
# ====================================================================

@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/v1/models")
async def list_models():
    """列出所有可用知识库（OpenAI 兼容格式）。

    只返回 profile 已注册的知识库，未启用的占位（如 iso26262）不暴露给前端。
    """
    kbs = list_knowledge_bases_with_status()
    return {
        "object": "list",
        "data": [
            {
                "id": k["name"],
                "object": "model",
                "owned_by": "knowlight",
            }
            for k in kbs if k["available"]
        ],
    }


@app.post("/v1/chat/completions")
async def chat_completions(req: ChatRequest):
    """OpenAI 兼容的聊天接口。model 字段选择知识库。"""
    kb_name = req.model

    # 预留跨库查询
    if "," in kb_name:
        raise HTTPException(
            501,
            "跨库查询尚未实现。请指定单个知识库，如 model='autosar_r25_11'。",
        )

    # 取最后一条用户消息 + 提取对话历史（供追问改写用）
    user_msgs = [m.content for m in req.messages if m.role == "user"]
    assistant_msgs = [m.content for m in req.messages if m.role == "assistant"]
    user_msg = user_msgs[-1] if user_msgs else ""

    # 构造 history：最后一条 user 之前的 Q+A 配对（rewrite_query 最多取最近 5 轮）
    history = []
    for i in range(len(user_msgs) - 1):  # 排除最后一条（当前问题）
        q = user_msgs[i]
        a = assistant_msgs[i] if i < len(assistant_msgs) else ""
        history.append({"question": q, "answer": a})

    if not user_msg:
        raise HTTPException(400, "No user message found")

    logger.info(f"Query [{kb_name}]: {user_msg[:80]}...")
    t0 = time.time()

    try:
        engine = get_engine(kb_name)

        # 多轮追问：有历史时先改写（把代词替换为具体实体名）
        if history:
            rewritten = await asyncio.to_thread(engine.rewrite_query, history, user_msg)
            if rewritten != user_msg:
                logger.info(f"Rewritten: {user_msg[:50]} -> {rewritten[:50]}")
                user_msg = rewritten

        result = await engine.aquery(user_msg, model_choice="auto")
        answer = result["answer"]
        sources = result.get("sources", [])
        model_used = result.get("model_used", kb_name)
        elapsed = time.time() - t0
        logger.info(f"Answer ({elapsed:.1f}s, model={model_used}): {answer[:80]}...")
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    except KeyError as e:
        raise HTTPException(400, f"Profile 未注册: {e}")
    except Exception as e:
        logger.error(f"Query failed: {e}", exc_info=True)
        raise HTTPException(500, f"Query failed: {e}")

    # 来源信息追加到回答末尾
    if sources:
        source_text = "\n\n---\n📎 **来源**: " + ", ".join(sources[:10])
        answer += source_text

    chat_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
    return {
        "id": chat_id,
        "object": "chat.completion",
        "model": model_used,
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": answer},
            "finish_reason": "stop",
        }],
        "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }


# ====================================================================
# 构建接口（后台异步，不阻塞查询；BGE-M3 跨库复用）
# ====================================================================

@app.post("/v1/build")
async def start_build(req: BuildRequest):
    """启动知识库构建（后台异步）。

    在 API 进程内触发构建，BGE-M3 复用已加载实例（不额外占 4.3GB）。
    构建期间其它知识库的查询不受影响。
    返回 202 Accepted + task 信息，用 /v1/build/status 查进度。
    """
    kb_name = req.kb

    # 检查是否已在构建
    existing = _build_tasks.get(kb_name)
    if existing and not existing.done():
        return {
            "kb": kb_name,
            "status": "already_running",
            "message": f"知识库 '{kb_name}' 已在构建中，用 /v1/build/status 查进度",
        }

    try:
        # 获取/创建引擎（for_build=True 确保加载 BGE-M3）
        engine = get_engine(kb_name, for_build=True)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    except KeyError as e:
        raise HTTPException(400, f"Profile 未注册: {e}")

    # 解析 PDF 得到 chunks（同步操作，但较快）
    from knowlight.core.parser import parse_pdf

    profile = engine.profile
    version = engine.kb_config.version
    doc_dir = engine.kb_config.doc_dir

    # 全量模式：清空 doc_status
    if req.full:
        import asyncpg
        from knowlight.core.config import get_pg_config
        pg = get_pg_config()

        async def _clear():
            conn = await asyncpg.connect(
                host=pg["host"], port=pg["port"],
                user=pg["user"], password=pg["password"],
                database=pg["database"],
            )
            await conn.execute(
                "DELETE FROM lightrag_doc_status WHERE workspace=$1",
                engine.workspace,
            )
            await conn.close()
        await _clear()
        logger.info(f"Cleared doc_status for workspace '{engine.workspace}' (full rebuild)")

    # 解析所有 PDF
    chunks = []
    if doc_dir.exists():
        for f in sorted(doc_dir.rglob("*.pdf")):
            if profile.parse_filename(f, version) is not None:
                try:
                    chunks.extend(parse_pdf(f, profile, version, toc_strategy="fallback"))
                except Exception as e:
                    logger.warning(f"Parse failed {f.name}: {e}")
    logger.info(f"Parsed {len(chunks)} chunks from {doc_dir}")

    if not chunks:
        raise HTTPException(400, f"未解析出任何 chunk。检查 doc_dir 和 PDF 文件。")

    # 创建后台构建任务（不阻塞当前请求）
    task = asyncio.create_task(
        engine.abuild(chunks, max_parallel=req.max_parallel, incremental=not req.full)
    )
    _build_tasks[kb_name] = task

    # 任务完成的回调（清理引用 + 记日志）
    def _on_done(t: asyncio.Task):
        if t.exception() and not t.cancelled():
            logger.error(f"Build task for '{kb_name}' failed: {t.exception()}")
        else:
            logger.info(f"Build task for '{kb_name}' completed.")
    task.add_done_callback(_on_done)

    logger.info(f"Build started for '{kb_name}' ({len(chunks)} chunks, full={req.full})")
    return {
        "kb": kb_name,
        "status": "started",
        "total_chunks": len(chunks),
        "full_rebuild": req.full,
        "message": "构建已启动，用 GET /v1/build/status?kb=<name> 查进度",
    }


@app.get("/v1/build/status")
async def build_status(kb: str):
    """查询构建进度。"""
    engine = _engines.get(kb)
    if engine is None:
        raise HTTPException(404, f"知识库 '{kb}' 未加载（未构建过）")

    status = engine.get_build_status()
    task = _build_tasks.get(kb)
    task_running = task is not None and not task.done()

    return {
        "kb": kb,
        "state": status["state"],
        "total": status["total"],
        "skipped": status["skipped"],
        "remaining": status["processing"],
        "elapsed_sec": status["elapsed"],
        "started_at": status["started_at"],
        "finished_at": status["finished_at"],
        "error": status["error"],
        "task_running": task_running,
    }


@app.post("/v1/build/cancel")
async def cancel_build(kb: str):
    """取消正在进行的构建。"""
    task = _build_tasks.get(kb)
    if task is None or task.done():
        return {"kb": kb, "status": "not_running", "message": "没有正在运行的构建任务"}

    task.cancel()
    return {"kb": kb, "status": "cancelled", "message": "已发送取消信号"}


def run(host: str = "0.0.0.0", port: int = 8000):
    """启动 API 服务。"""
    import uvicorn
    uvicorn.run(app, host=host, port=port, workers=1)


if __name__ == "__main__":
    run()
