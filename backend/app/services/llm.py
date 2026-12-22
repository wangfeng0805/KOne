"""模型客户端：对话(DeepSeek)、向量(本地 BGE / OpenAI)、视觉(OpenAI) 分开配置。"""
import base64
import logging
import threading
from contextlib import contextmanager

import numpy as np
from openai import OpenAI

from ..ai_platform import gateway, model_settings
from ..ai_platform.model_mode import current_mode
from ..config import settings
from . import ollama

log = logging.getLogger(__name__)
_local_lock = threading.Lock()
_local_st = None
_local_failed = False


def chat_client():
    # Resolve the actual client at the completion boundary, including each tool round.
    if current_mode() == "local":
        return ollama.LOCAL_ONLY
    if model_settings.snapshot().configured("chat") or (current_mode()=="hybrid" and settings.LOCAL_CHAT_MODEL):
        return gateway.MANAGED
    return None


@contextmanager
def cloud_client(provider, state):
    cid = "vision" if provider=="vision" else "chat"
    secret = state.secret(cid)
    if not secret or current_mode() == "local":
        raise RuntimeError("云端模型未配置或当前模式禁止访问")
    url = settings.VISION_BASE_URL if cid == "vision" else settings.CHAT_BASE_URL
    client = OpenAI(base_url=url, api_key=secret, timeout=settings.CHAT_TIMEOUT, max_retries=0)
    try:
        yield client
    finally:
        if hasattr(client,"close"):
            client.close()


def _embed_client():
    if current_mode()=="local":
        return None
    secret = model_settings.snapshot().secret("embed")
    if not secret:
        return None
    return OpenAI(base_url=settings.EMBED_BASE_URL, api_key=secret, timeout=60, max_retries=0)


def _get_local_embedder(*, offline_only=False):
    global _local_st, _local_failed
    offline_only = offline_only or current_mode() == "local"
    if _local_failed:
        return None
    if _local_st is not None:
        return _local_st
    with _local_lock:
        if _local_st is not None or _local_failed:
            return _local_st
        try:
            from sentence_transformers import SentenceTransformer
            try:
                _local_st = SentenceTransformer(settings.LOCAL_EMBED_MODEL, local_files_only=True)
            except Exception:  # noqa: BLE001 本地未缓存时再联网拉取
                if offline_only:
                    return None
                _local_st = SentenceTransformer(settings.LOCAL_EMBED_MODEL)
            log.info("Loaded local embedding model: %s", settings.LOCAL_EMBED_MODEL)
        except Exception as e:  # noqa: BLE001
            log.warning("local embedding unavailable (%s): %s", settings.LOCAL_EMBED_MODEL, e)
            _local_failed = True
            return None
    return _local_st


def local_embedder(*, offline_only: bool = False):
    return _get_local_embedder(offline_only=offline_only)


def active_embed_provider() -> str:
    provider = model_settings.embedding_provider(model_settings.snapshot(), current_mode())
    if provider == "local" and _get_local_embedder() is None:
        return "off"
    return provider


def embedding_enabled() -> bool:
    return active_embed_provider() != "off"


def embed_info() -> dict:
    prov = active_embed_provider()
    model = (settings.EMBED_MODEL if prov == "openai"
             else settings.LOCAL_EMBED_MODEL if prov == "local" else "")
    return {"enabled": prov != "off", "provider": prov, "model": model}


def embed(texts: list[str], is_query: bool = False) -> np.ndarray | None:
    """返回 L2 归一化后的 float32 矩阵；未启用或失败返回 None。"""
    if not texts:
        return None
    prov = active_embed_provider()
    if prov == "off":
        return None
    if prov == "local":
        model = _get_local_embedder()
        if model is None:
            return None
        name = settings.LOCAL_EMBED_MODEL.lower()
        prefix = ("为这个句子生成表示以用于检索相关文章："
                  if is_query and "bge" in name and "m3" not in name else "")
        inputs = [prefix + (t[:2000] or " ") for t in texts]
        with gateway.meter("local",settings.LOCAL_EMBED_MODEL,"platform.embedding","embedding.v1"):
            vecs = model.encode(inputs, batch_size=32, normalize_embeddings=True, show_progress_bar=False)
        return np.asarray(vecs, dtype=np.float32)

    client = _embed_client()
    if client is None:
        return None
    out = []
    try:
        for i in range(0, len(texts), 64):
            batch = [t[:6000] or " " for t in texts[i:i + 64]]
            if current_mode()=="local":
                return None
            with gateway.meter("cloud",settings.EMBED_MODEL,"platform.embedding","embedding.v1") as result:
                resp = client.embeddings.create(model=settings.EMBED_MODEL, input=batch)
                result.append(resp)
            out.extend(d.embedding for d in resp.data)
    except Exception as e:  # noqa: BLE001
        log.warning("openai embedding failed (%s)", type(e).__name__)
        return None
    finally:
        if hasattr(client, "close"):
            client.close()
    arr = np.asarray(out, dtype=np.float32)
    arr /= np.linalg.norm(arr, axis=1, keepdims=True) + 1e-8
    return arr


def vision_client():
    if current_mode()=="local":
        return ollama.LOCAL_ONLY
    state = model_settings.snapshot()
    if state.configured("vision") or (current_mode()=="hybrid" and settings.LOCAL_CHAT_MODEL):
        return gateway.MANAGED
    if state.configured("chat") and any(model_settings.choice(state,current_mode(),s).startswith("deepseek:")
                                        for s in model_settings.VISUAL):
        return gateway.MANAGED
    return None


def caption_image(path: str, mime: str) -> str:
    """用视觉模型为截图生成检索用描述；未配置则返回空串。"""
    try:
        client = vision_client()
        if client is None:
            return ""
        b64 = base64.b64encode(open(path, "rb").read()).decode()
        resp = gateway.complete(client, "kasiqa.vision", model=settings.VISION_MODEL, max_tokens=300, messages=[{
            "role": "user", "content": [
                {"type": "text", "text": "这是软件测试用例的附件截图。用中文 100 字以内描述：属于哪个页面/功能、"
                                         "可见的关键控件、字段、提示信息或报错。只输出描述。"},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}]}])
        return (resp.choices[0].message.content or "").strip()
    except Exception as e:  # noqa: BLE001
        log.warning("caption failed (%s)", type(e).__name__)
        return ""
