"""LightRAG 封装引擎 —— 接收 Profile + KBConfig，领域无关。

迁移自 lightrag/src/rag_engine.py:AutosarRAGEngine，去掉所有 AUTOSAR 硬编码，
改为通过 profile 和 kb_config 参数注入领域配置。

核心能力：
- build(): 离线构建知识图谱（支持增量）
- query(): 在线问答（模型分档 + 多轮改写）
- load(): 加载已有图谱
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from pathlib import Path
from typing import Optional

import numpy as np
from openai import OpenAI

from .config import (
    KBConfig, get_llm_api_config, get_pg_config,
    EMBEDDING_MODEL_NAME, EMBEDDING_MODEL_SHORT_NAME,
    EMBEDDING_DIM, EMBEDDING_MAX_TOKENS, EMBEDDING_VDB_SUFFIX,
)
from .chunk import Chunk
from ..profiles.base import Profile

logger = logging.getLogger(__name__)


# ====================================================================
# 工具函数
# ====================================================================

def load_glossary(kb_config: KBConfig) -> str:
    """加载术语表（必选，见 NEW-DOMAIN-GUIDE.md §7.5）。返回 prompt 注入块，无则返回空串。

    glossary.json 缺失时不阻断构建（返回空串），但会打 warning 提醒——缺失会导致
    实体提取质量显著下降（LLM 无法识别领域缩写/专有名词）。
    """
    glossary_path = kb_config.glossary_path
    if not glossary_path.exists():
        logger.warning(
            f"glossary.json 不存在: {glossary_path}\n"
            "  → 实体提取质量会下降。请按 NEW-DOMAIN-GUIDE.md §7.5 准备此文件（必选）。"
        )
        return ""
    try:
        with open(glossary_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        block = data.get("glossary_block", "")
        if block:
            count = data.get("selected_count", 0)
            logger.info(f"Loaded glossary: {count} terms from {glossary_path.name}")
        return block
    except Exception as e:
        logger.warning(f"Failed to load glossary: {e}")
        return ""


# ====================================================================
# 引擎
# ====================================================================

class Engine:
    """GraphRAG 引擎实例（绑定一个知识库）。

    一个 Engine 实例 = 一个 Profile + 一个 KBConfig + 一个 LightRAG 实例。
    多知识库场景应创建多个 Engine 实例（API 层管理池）。
    """

    def __init__(self, profile: Profile, kb_config: KBConfig):
        # 注意：不使用 nest_asyncio。它在 Python 3.14 上 patch event loop 后
        # 会导致 asyncpg 的 `async with timeout()` 抛 "Timeout should be used
        # inside a task"。CLI/API 场景用原生 asyncio.run 即可，无需嵌套 loop。

        self.profile = profile
        self.kb_config = kb_config
        self.workspace = kb_config.workspace
        self.storage_dir = kb_config.storage_dir
        self._rag: Optional["LightRAG"] = None  # type: ignore
        self._embedder = None
        self._chunk_metadata: dict = {}
        self._loop = None
        self._token_usage_path = self.storage_dir / "token_usage.json"

        # 构建进度跟踪（供 API /v1/build/status 查询）
        self._build_status: dict = {
            "state": "idle",        # idle / parsing / building / done / error / cancelled
            "total": 0,
            "skipped": 0,
            "processing": 0,
            "elapsed": 0.0,
            "error": "",
            "started_at": None,
            "finished_at": None,
        }

        # 不再用 os.environ 设 workspace —— 改为 _create_rag 时显式传 workspace 参数。
        # 原因：os.environ 是进程级全局，多知识库并发时会互相覆盖导致串库。
        # LightRAG 1.4.16 的 LightRAG(workspace=...) 构造参数优先级高于环境变量。

    # ---- async 工具 ----

    def _run_async(self, coro):
        """运行协程，兼容 CLI 和 API 两种场景。

        - CLI（无 running loop）：用 asyncio.run（兼容 Python 3.14，不用 nest_asyncio）
        - API（FastAPI/uvicorn 已在 loop 内）：直接 run_until_complete
          （uvicorn 的 loop 可重入，安全）

        注意：不用 nest_asyncio，它在 Python 3.14 上会破坏 asyncpg 的 timeout 上下文。
        """
        try:
            loop = asyncio.get_running_loop()
            # 已在 loop 内（API 场景）：用 ensure_future + run_until_complete
            # uvicorn 的 loop 支持重入；如果调用方是 async，应直接 await 而非走这里
            return loop.run_until_complete(asyncio.ensure_future(coro))
        except RuntimeError:
            # 无 running loop（CLI 场景）：用 asyncio.run
            return asyncio.run(coro)

    # ---- 嵌入模型 ----

    def _get_embedder(self):
        """延迟加载 BGE-M3 嵌入模型（~2GB，首次加载约 30s）。"""
        if self._embedder is None:
            from sentence_transformers import SentenceTransformer
            logger.info(f"Loading embedding model: {EMBEDDING_MODEL_NAME}")
            self._embedder = SentenceTransformer(EMBEDDING_MODEL_NAME)
        return self._embedder

    def _make_embed_func(self):
        """创建独立的嵌入函数（避免 bound method 被 LightRAG deepcopy 出错）。"""
        model = self._get_embedder()

        async def embed_func(texts: list[str], **kwargs) -> np.ndarray:
            return model.encode(texts, normalize_embeddings=True)

        return embed_func

    # ---- LLM 调用 ----

    def _make_llm_func(self):
        """创建 LLM 调用函数（带重试 + 实体提取 prompt 注入 + token 统计）。

        迁移自 lightrag/src/rag_engine.py:_make_llm_func。
        """
        from lightrag.utils import EmbeddingFunc  # noqa: F401（确认依赖可用）

        api_cfg = get_llm_api_config()
        client = OpenAI(api_key=api_cfg["api_key"], base_url=api_cfg["base_url"])
        profile = self.profile
        kb_config = self.kb_config
        entity_types_str = ", ".join(profile.entity_types.keys())
        token_usage_path = self._token_usage_path
        token_lock = asyncio.Lock()

        async def _save_token_usage(prompt_tokens, completion_tokens, total_tokens):
            async with token_lock:
                try:
                    if token_usage_path.exists():
                        with open(token_usage_path, "r", encoding="utf-8") as f:
                            data = json.load(f)
                    else:
                        data = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "calls": 0}
                    data["prompt_tokens"] += prompt_tokens
                    data["completion_tokens"] += completion_tokens
                    data["total_tokens"] += total_tokens
                    data["calls"] += 1
                    tmp = token_usage_path.with_suffix(".tmp")
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump(data, f, ensure_ascii=False)
                    tmp.replace(token_usage_path)
                except Exception as e:
                    # token 统计是辅助功能，失败不能影响主流程
                    logger.warning(f"Failed to save token usage: {e}")

        async def llm_func(prompt: str, system_prompt: str = None, **kwargs) -> str:
            is_extraction = False

            # 检测是否为实体提取调用（多条件，比单一 magic string 健壮）
            if system_prompt:
                indicators = [
                    "Knowledge Graph Specialist" in system_prompt,
                    "entity" in system_prompt and "relation" in system_prompt,
                    "<|#|>" in prompt,
                ]
                if any(indicators):
                    is_extraction = True
                    # 注入领域定制提取 prompt
                    system_prompt = profile.extraction_system_prompt.format(
                        entity_types=entity_types_str,
                        tuple_delimiter="<|#|>",
                        completion_delimiter="<|COMPLETE|>",
                        examples="",
                    )
                    glossary_block = load_glossary(kb_config)
                    if glossary_block:
                        system_prompt += "\n" + glossary_block
                    prompt = re.sub(
                        r"\[[^\]]*organization[^\]]*\]",
                        "[" + entity_types_str + "]",
                        prompt,
                    )

            messages = []
            if system_prompt:
                messages.append({"role": "system", "content": system_prompt})
            messages.append({"role": "user", "content": prompt})

            # 选模型
            if is_extraction:
                ext_cfg = kb_config.models.get("extraction", {})
                model = ext_cfg.get("model", "deepseek-v4-flash")
                temperature = ext_cfg.get("temperature", 0.1)
                max_tokens = ext_cfg.get("max_tokens", 6144)
            else:
                # 非 extraction 的 LLM 调用（如 LightRAG 内部其他用途），用 flash
                flash_cfg = kb_config.models.get("answer_flash", {})
                model = flash_cfg.get("model", "deepseek-v4-flash")
                temperature = flash_cfg.get("temperature", 0.3)
                max_tokens = flash_cfg.get("max_tokens", 8192)

            # 重试
            last_error = None
            for attempt in range(3):
                try:
                    response = client.chat.completions.create(
                        model=model,
                        messages=messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                    )
                    if hasattr(response, "usage") and response.usage:
                        task = asyncio.create_task(_save_token_usage(
                            response.usage.prompt_tokens or 0,
                            response.usage.completion_tokens or 0,
                            response.usage.total_tokens or 0,
                        ))
                        # add_done_callback 确保异步异常被记录，不会静默丢失
                        def _log_task_failure(t):
                            if t.exception() and not t.cancelled():
                                logger.warning(f"Token usage task failed: {t.exception()}")
                        task.add_done_callback(_log_task_failure)
                    return response.choices[0].message.content
                except Exception as e:
                    last_error = e
                    logger.warning(f"LLM call attempt {attempt + 1}/3 failed: {e}")
                    if attempt < 2:
                        is_rate_limit = "429" in str(e) or "rate_limit" in str(e).lower()
                        if is_rate_limit:
                            delay = 30 + attempt * 15 + (time.time() % 10)
                        else:
                            delay = 2 ** attempt + (time.time() % 1)
                        await asyncio.sleep(delay)

            logger.error(f"LLM call failed after 3 attempts: {last_error}")
            raise last_error

        return llm_func

    # ---- LightRAG 实例 ----

    def _create_rag(self, max_parallel: int = 4):
        """创建 LightRAG 实例（PG 后端）。

        workspace 显式传入构造函数，不依赖 os.environ —— 这样多知识库并发时
        不会因环境变量被覆盖而串库（方案 B）。
        """
        from lightrag import LightRAG
        from lightrag.utils import EmbeddingFunc

        cosine_threshold = self.kb_config.retrieval.get("cosine_threshold", 0.2)
        rag = LightRAG(
            working_dir=str(self.storage_dir),
            workspace=self.workspace,  # ← 显式传，消除环境变量依赖
            llm_model_func=self._make_llm_func(),
            embedding_func=EmbeddingFunc(
                embedding_dim=EMBEDDING_DIM,
                max_token_size=EMBEDDING_MAX_TOKENS,
                func=self._make_embed_func(),
                model_name=EMBEDDING_MODEL_SHORT_NAME,
            ),
            kv_storage="PGKVStorage",
            vector_storage="PGVectorStorage",
            graph_storage="NetworkXStorage",
            doc_status_storage="PGDocStatusStorage",
            vector_db_storage_cls_kwargs={"cosine_better_than_threshold": cosine_threshold},
            entity_extract_max_gleaning=0,
            max_parallel_insert=max_parallel,
        )
        return rag

    async def _ensure_rag(self, max_parallel: int = 4):
        """确保 LightRAG 实例已初始化（懒加载，复用）。"""
        if self._rag is None:
            self._rag = self._create_rag(max_parallel)
            await self._rag.initialize_storages()
        return self._rag

    # ---- 构建 ----

    def get_build_status(self) -> dict:
        """获取构建进度（供 API /v1/build/status 查询）。"""
        return dict(self._build_status)

    async def abuild(self, chunks: list[Chunk], max_parallel: int = 8,
                     incremental: bool = True):
        """异步构建/增量构建知识图谱（不阻塞 event loop）。

        供 API server 的 /v1/build 接口调用：用 asyncio.create_task 在后台跑，
        不阻塞查询请求。进度写入 self._build_status。

        CLI 的 build() 内部也调本方法（通过 _run_async 包裹）。
        """
        import time as _time
        self._build_status.update({
            "state": "building", "total": len(chunks), "skipped": 0,
            "processing": 0, "elapsed": 0.0, "error": "",
            "started_at": _time.strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": None,
        })

        try:
            rag = await self._ensure_rag(max_parallel)

            target_chunks = chunks
            skipped = 0

            # 增量模式：查 doc_status 跳过已处理
            if incremental:
                import asyncpg
                pg = get_pg_config()
                conn = await asyncpg.connect(
                    host=pg["host"], port=pg["port"],
                    user=pg["user"], password=pg["password"],
                    database=pg["database"],
                )
                # 清除失败的记录（只保留 processed）
                await conn.execute(
                    "DELETE FROM lightrag_doc_status WHERE workspace=$1 AND status='failed'",
                    self.workspace,
                )
                existing = await conn.fetch(
                    "SELECT id FROM lightrag_doc_status WHERE workspace=$1 AND status='processed'",
                    self.workspace,
                )
                await conn.close()
                done_ids = {r["id"] for r in existing}
                target_chunks = [c for c in chunks if c.chunk_id not in done_ids]
                skipped = len(chunks) - len(target_chunks)

            total = len(target_chunks)
            self._build_status["skipped"] = skipped
            # total 语义修正：实际待处理总数（不含已 skip 的），使 total = skipped + processing 成立
            self._build_status["total"] = total
            if skipped > 0:
                logger.info(f"Incremental: skipping {skipped} already-processed chunks")
            if total == 0:
                logger.info("All chunks already processed. Nothing to build.")
                self._build_status.update({"state": "done", "processing": 0})
                return

            self._build_status["processing"] = total
            logger.info(f"Inserting {total} chunks (max_parallel={max_parallel})")
            t0 = time.perf_counter()
            await rag.ainsert(
                input=[c.content_for_rag for c in target_chunks],
                ids=[c.chunk_id for c in target_chunks],
            )
            elapsed = time.perf_counter() - t0
            speed = total / (elapsed / 3600) if elapsed > 0 else 0
            logger.info(f"Build complete: {total} chunks in {elapsed:.1f}s ({speed:.0f} chunks/h)")
            self._build_status.update({
                "state": "done", "elapsed": round(elapsed, 1),
                "processing": 0,
                "finished_at": _time.strftime("%Y-%m-%d %H:%M:%S"),
            })
        except asyncio.CancelledError:
            self._build_status.update({
                "state": "cancelled",
                "finished_at": _time.strftime("%Y-%m-%d %H:%M:%S"),
            })
            logger.info(f"Build cancelled for workspace {self.workspace}")
            raise
        except Exception as e:
            self._build_status.update({
                "state": "error", "error": str(e),
                "finished_at": _time.strftime("%Y-%m-%d %H:%M:%S"),
            })
            logger.error(f"Build failed: {e}", exc_info=True)
            raise

    def build(self, chunks: list[Chunk], max_parallel: int = 8, incremental: bool = True):
        """构建/增量构建知识图谱（同步，CLI 用）。

        内部通过 _run_async 调 abuild。API server 应直接用 abuild + create_task。
        """
        self._run_async(self.abuild(chunks, max_parallel, incremental))

    # ---- 查询 ----

    def load_chunk_metadata(self):
        """加载 chunk_metadata.json（查询预处理用）。"""
        metadata_path = self.storage_dir / "chunk_metadata.json"
        if metadata_path.exists():
            with open(metadata_path, "r", encoding="utf-8") as f:
                self._chunk_metadata = json.load(f)
            logger.info(f"Loaded {len(self._chunk_metadata)} chunk metadata entries")

    async def _reflect_and_search(self, context_parts: list, question: str) -> tuple:
        """Agentic 反思：判断已有 context 是否足够，不够则给出补查关键词。

        用 models.reflect 档位（独立配置）调 LLM。
        返回 (action, keyword)：
          action="enough" → 信息够了，keyword=None
          action="search" → 需要补查，keyword=检索关键词
        """
        reflect_cfg = self.kb_config.models.get("reflect", {})
        api_config = get_llm_api_config()
        client = OpenAI(api_key=api_config["api_key"], base_url=api_config["base_url"])

        # 拼接已有 context 摘要（每段前 500 字符，避免太长）
        context_summary = "\n---\n".join(c[:500] for c in context_parts if c)

        prompt = (
            f"已有信息:\n{context_summary}\n\n"
            f"用户问题: {question}\n\n"
            "判断: 当前已有信息是否足够完整回答用户问题？\n"
            "- 如果足够，只输出: ENOUGH\n"
            "- 如果不够，输出需要补充检索的关键词: SEARCH: 关键词"
        )

        api_kwargs = {
            "model": reflect_cfg.get("model", "deepseek-v4-flash"),
            "messages": [{"role": "user", "content": prompt}],
            "temperature": reflect_cfg.get("temperature", 0.1),
            "max_tokens": reflect_cfg.get("max_tokens", 100),
        }
        extra_kwargs = reflect_cfg.get("extra_kwargs", {})
        if extra_kwargs and isinstance(extra_kwargs, dict):
            api_kwargs.update(extra_kwargs)

        try:
            response = client.chat.completions.create(**api_kwargs)
            result = response.choices[0].message.content.strip()
        except Exception as e:
            logger.warning(f"Reflect call failed: {e}, treat as enough")
            return "enough", None

        # 解析 LLM 输出
        upper = result.upper()
        if "ENOUGH" in upper:
            return "enough", None
        if "SEARCH:" in upper:
            idx = upper.index("SEARCH:")
            keyword = result[idx + 7:].strip().split("\n")[0].strip()
            if keyword:
                return "search", keyword
        # 无法解析时默认结束（避免死循环）
        return "enough", None

    async def aquery(self, question: str, model_choice: str = "auto",
                top_k: int = None) -> dict:
        """异步查询（不阻塞 event loop，API server 用）。

        供 API server 的 /v1/chat/completions 直接 await。
        CLI 的 query() 内部通过 _run_async 调本方法。
        """
        rag = await self._ensure_rag()

        # 1. 预处理：术语表实体链接
        pre = self._preprocess_question(question)
        expansion = " ".join(pre["matched_modules"] + pre["matched_apis"])
        expanded_query = f"{question} {expansion}" if expansion else question

        # 2. LightRAG 检索（只要 context，不生成）
        from lightrag import QueryParam
        r_cfg = self.kb_config.retrieval
        param = QueryParam(
            mode=r_cfg.get("mode", "hybrid"),
            only_need_context=True,
            top_k=top_k or r_cfg.get("top_k", 20),
            enable_rerank=r_cfg.get("rerank", False),
        )
        context_result = await rag.aquery(expanded_query, param=param)

        if context_result is None:
            return {"answer": "无法检索到相关上下文。", "sources": [], "model_used": "none", "context": ""}

        # 2.5 Agentic 多轮检索（可选）：LLM 反思是否需要补查，最多 max_rounds 次
        if self.kb_config.agentic_enabled:
            context_parts = [context_result]
            for round_i in range(self.kb_config.agentic_max_rounds):
                action, keyword = await self._reflect_and_search(context_parts, question)
                logger.info(f"Agentic round {round_i + 1}: {action} {keyword or ''}")
                if action == "enough":
                    break
                # 补充检索
                more_context = await rag.aquery(keyword, param=param)
                if more_context:
                    context_parts.append(more_context)
                else:
                    break
            # 合并所有 context
            context_result = "\n\n=== 补充检索结果 ===\n\n".join(context_parts)

        # 3. 选模型 + 生成回答
        client, model, model_params = self._select_model(question, model_choice)

        system_prompt = (
            self.kb_config.answer.get("system_prompt")
            or self.profile.answer_system_prompt
        )
        matched_info = ", ".join(pre["matched_modules"] + pre["matched_apis"])
        a_cfg = self.kb_config.answer

        prompt = f"""Context:
{context_result}

关联实体: {matched_info}

回答规则:
1. 【强制】每条关键声明的句末必须标注来源，格式：[来源: chunk_id]
   例如：Com 模块负责信号的打包和解包 [来源: R25-11_CP_SWS_COM_7.1_p3]
   没有来源标注的声明视为不可信，用户会拒绝接受
2. 使用图谱中提取的关系来解释模块间依赖
3. 如果信息不足，明确说明
4. 如果涉及版本差异，请标注

用户问题:
{question}"""

        try:
            api_kwargs = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt},
                ],
                "temperature": model_params.get("temperature", a_cfg.get("temperature", 0.3)),
                "max_tokens": model_params.get("max_tokens", a_cfg.get("max_tokens", 4096)),
            }
            extra_kwargs = model_params.get("extra_kwargs", {})
            if extra_kwargs and isinstance(extra_kwargs, dict):
                api_kwargs.update(extra_kwargs)
            response = client.chat.completions.create(**api_kwargs)
            answer = response.choices[0].message.content
        except Exception as e:
            logger.error(f"Answer generation failed: {e}")
            answer = f"回答生成失败: {e}"

        return {
            "answer": answer,
            "sources": pre["matched_modules"] + pre["matched_apis"],
            "model_used": model,
            "context": str(context_result)[:2000],
        }

    def query(self, question: str, model_choice: str = "auto", top_k: int = None) -> dict:
        """同步查询（CLI 用）。内部通过 _run_async 调 aquery。

        Args:
            question: 用户问题
            model_choice: "auto" | "flash" | "pro"
            top_k: 检索条数（None 则用 config）

        Returns:
            {"answer": str, "sources": list, "model_used": str, "context": str}
        """
        return self._run_async(self.aquery(question, model_choice, top_k))

    def rewrite_query(self, history: list, question: str) -> str:
        """多轮对话：结合历史把追问改写为自包含问题。"""
        if not history:
            return question

        api_cfg = get_llm_api_config()
        client = OpenAI(api_key=api_cfg["api_key"], base_url=api_cfg["base_url"])
        flash_cfg = self.kb_config.models.get("answer_flash", {})
        model = flash_cfg.get("model", "deepseek-v4-flash")

        recent = history[-5:]
        history_text = "\n".join(
            f"用户: {h['question']}\n回答: {h['answer'][:300]}"
            for h in recent
        )

        prompt = f"""将以下用户追问改写为一个自包含的完整问题，使其脱离对话历史也能独立理解。

对话历史:
{history_text}

用户追问（可能含代词/省略）:
{question}

规则:
- 把"它"、"这个"、"上面提到的"等代词替换为具体实体名
- 补充历史中已建立的上下文
- 仅输出改写后的问题，不要任何解释

改写后的问题:"""

        try:
            response = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.1,
                max_tokens=256,
            )
            rewritten = response.choices[0].message.content.strip()
            if rewritten and len(rewritten) > 3:
                return rewritten
        except Exception as e:
            logger.warning(f"Query rewrite failed: {e}")

        return question

    # ---- 内部：查询预处理 + 模型选择 ----

    def _get_module_names(self) -> list[str]:
        """从 chunk_metadata 获取模块名列表（实体链接用）。"""
        if not self._chunk_metadata:
            return []
        modules = set()
        for meta in self._chunk_metadata.values():
            module = meta.get("module", "")
            if module:
                modules.add(module)
        # 别名
        for full, short in self.profile.module_aliases.items():
            if full in modules:
                modules.add(short)
            if short in modules:
                modules.add(full)
        return sorted(modules)

    def _preprocess_question(self, question: str) -> dict:
        """术语表实体链接：识别问题中的领域实体名。"""
        matched_modules = []
        for name in self._get_module_names():
            pattern = r"(?<![a-zA-Z0-9])" + re.escape(name) + r"(?![a-z])"
            if re.search(pattern, question, re.IGNORECASE):
                matched_modules.append(name)

        matched_apis = re.findall(r"[A-Z][a-zA-Z]+_[A-Z]\w+", question)
        matched_errors = re.findall(r"[A-Z]+_E_\w+", question)

        return {
            "matched_modules": matched_modules,
            "matched_apis": matched_apis,
            "matched_errors": matched_errors,
        }

    def _select_model(self, question: str, choice: str) -> tuple:
        """选择回答模型。返回 (client, model_name, model_params)。

        auto 模式：长问题(>50字) 或含推理关键词 → pro；否则 flash。
        """
        api_cfg = get_llm_api_config()
        client = OpenAI(api_key=api_key if (api_key := api_cfg["api_key"]) else "", base_url=api_cfg["base_url"])

        default_mode = self.kb_config.model_selection.get("default", "auto")
        choice = choice if choice != "auto" else default_mode

        pro_cfg = self.kb_config.models.get("answer_pro", {})
        flash_cfg = self.kb_config.models.get("answer_flash", {})

        if choice == "pro":
            return client, pro_cfg.get("model", "deepseek-v4-pro"), pro_cfg
        if choice == "flash":
            return client, flash_cfg.get("model", "deepseek-v4-flash"), flash_cfg

        # auto：启发式（短问题/查定义 → flash 快；长问题/要推理 → pro 深）
        # 条件 1：长问题（>50 字符）通常需要更深入分析
        if len(question) > 50:
            return client, pro_cfg.get("model", "deepseek-v4-pro"), pro_cfg
        # 条件 2：含推理关键词
        if re.search(
            r"(architecture|flow|how|why|explain|relation|path"
            r"|架构|流程|如何|为什么|关系|路径|链路)",
            question, re.IGNORECASE,
        ):
            return client, pro_cfg.get("model", "deepseek-v4-pro"), pro_cfg
        return client, flash_cfg.get("model", "deepseek-v4-flash"), flash_cfg
