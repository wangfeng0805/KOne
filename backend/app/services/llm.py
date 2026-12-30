"""场景模型通过网关选路，向量模型沿用独立的索引与凭据。"""
import base64
import logging
import threading
from contextlib import contextmanager

import numpy as np
from openai import OpenAI

from ..ai_platform import data_safety, gateway, model_settings
from ..ai_platform.model_mode import current_mode
from ..config import settings
from . import ollama

log = logging.getLogger(__name__)
_local_lock = threading.Lock()
_local_st = None
_local_failed = False


def route_ready(state, route):
    provider, _, model = route.partition(":")
    if provider == "local":
        return bool(model)
    if provider not in {"openai", "vision", model_settings.chat_provider()}:
        return False
    return state.configured(model_settings.credential_for(provider))


def managed_routes(state, mode, scene):
    # Preserve the local fallback for uncustomized hybrid text scenes only.
    if (mode == "hybrid" and settings.LOCAL_CHAT_MODEL and not state.configured("chat")
            and scene not in model_settings.VISUAL and scene not in state.choices.get(mode, {})):
        return ["local:" + settings.LOCAL_CHAT_MODEL]
    return model_settings.routes(state, mode, scene)


def _scene_ready(state, mode, scene):
    return any(route_ready(state, r) for r in managed_routes(state, mode, scene))


def scene_client(client, scene):
    """Preserve each scene's no-model fallback, even if a different scene has a key."""
    if client is not gateway.MANAGED:
        return client
    mode = current_mode()
    if mode == "local":
        return ollama.LOCAL_ONLY
    state = model_settings.snapshot()
    # Without overrides, the default scenes of each modality share the same
    # credentials (and the same local-only fallback if the chat key is absent).
    if not state.choices.get(mode):
        return client
    return client if _scene_ready(state, mode, scene) else None


def _client(*, visual):
    # A handle may serve multiple scenes. Resolve the specific credential at
    # completion time, including each tool round and any key rotation.
    mode = current_mode()
    if mode == "local":
        return ollama.LOCAL_ONLY
    state = model_settings.snapshot()
    for scene in model_settings.SCENES:
        if (scene in model_settings.VISUAL) != visual:
            continue
        if scene == "guide.image" and mode == "hybrid":
            continue  # Guide screenshots in hybrid mode use LOCAL_ONLY directly.
        if _scene_ready(state, mode, scene):
            return gateway.MANAGED
    return None


def chat_client():
    return _client(visual=False)


def vision_client():
    return _client(visual=True)


@contextmanager
def cloud_client(provider, state):
    if not data_safety.cloud_enabled() or provider not in {"openai", "vision", model_settings.chat_provider()}:
        raise RuntimeError("当前模式不允许使用此模型")
    cid = model_settings.credential_for(provider)
    secret = state.secret(cid)
    if not secret:
        raise RuntimeError("云端模型未配置或当前模式禁止访问")
    # Also check older saved values and environment keys before building a client.
    error = model_settings.credential_error(cid, secret)
    if error:
        raise RuntimeError(error)
    url = {"openai": model_settings.OPENAI_BASE_URL, "chat": settings.CHAT_BASE_URL,
           "vision": settings.VISION_BASE_URL}[cid]
    client = OpenAI(base_url=url, api_key=secret, timeout=settings.CHAT_TIMEOUT, max_retries=0)
    try:
        yield client
    finally:
        if hasattr(client,"close"):
            client.close()


def _embed_client():
    if not data_safety.cloud_enabled():
        return None
    secret = model_settings.snapshot().secret("embed")
    if not secret:
        return None
    return OpenAI(base_url=settings.EMBED_BASE_URL, api_key=secret, timeout=60, max_retries=0)


def _get_local_embedder(*, offline_only=False):
    global _local_st, _local_failed
    offline_only = offline_only or not data_safety.cloud_enabled()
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
            log.warning("local embedding unavailable (%s)", type(e).__name__)
            _local_failed = True
            return None
    return _local_st


def local_embedder(*, offline_only: bool = False):
    return _get_local_embedder(offline_only=offline_only)


def active_embed_provider() -> str:
    provider = model_settings.embedding_provider(model_settings.snapshot(), current_mode())
    if provider == "openai" and not data_safety.cloud_enabled():
        return "off"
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
    filtered = data_safety.redact_batch(texts)
    if filtered != texts:
        data_safety.audit(gateway.current_actor(), "redacted", "input_redacted")
    if prov == "local":
        model = _get_local_embedder()
        if model is None:
            return None
        name = settings.LOCAL_EMBED_MODEL.lower()
        prefix = ("为这个句子生成表示以用于检索相关文章："
                  if is_query and "bge" in name and "m3" not in name else "")
        inputs = [prefix + (t[:2000] or " ") for t in filtered]
        with gateway.meter("local",settings.LOCAL_EMBED_MODEL,"platform.embedding","embedding.v1"):
            vecs = model.encode(inputs, batch_size=32, normalize_embeddings=True, show_progress_bar=False)
        return np.asarray(vecs, dtype=np.float32)

    refs = data_safety.references(texts, gateway.current_evidence())
    if not data_safety.permitted(refs, gateway.current_actor()):
        data_safety.audit(gateway.current_actor(), "blocked", "cloud_denied")
        return None
    client = _embed_client()
    if client is None:
        return None
    out = []
    try:
        for i in range(0, len(texts), 64):
            batch = [t[:6000] or " " for t in filtered[i:i + 64]]
            if not data_safety.permitted(refs, gateway.current_actor()):
                data_safety.audit(gateway.current_actor(), "blocked", "cloud_denied")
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


def caption_image(path: str, mime: str) -> str:
    """用视觉模型为截图生成检索用描述；未配置则返回空串。"""
    try:
        client = scene_client(vision_client(), "kasiqa.vision")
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
