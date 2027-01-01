"""Single-process model policy. Publish an immutable snapshot only after SQL commit."""
from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
import threading
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from ..config import settings
from ..models import ModelPolicy
from ..services import ollama
from ..services.audit import record
from .model_mode import CLOUD_MODES, MODES

# Backward-compatible alias for tests referencing model_settings.Policy
Policy = ModelPolicy

SCENES = {
    "kasiqa.coverage": "测试点提取", "kasiqa.analyze": "需求分析", "kasiqa.generate": "用例生成",
    "kasiqa.chat": "小卡对话", "kasiqa.resolve": "规则澄清", "kasiqa.review": "用例自检",
    "kasiqa.repair": "草稿修复", "kasiqa.vision": "附件图片识别", "product.answer": "产品问答",
    "workspace.intent": "首页意图识别", "workspace.methods": "首页工作方法", "product.review": "PRD 智能评审",
    "guide.answer": "操作指引问答", "guide.image": "操作指引截图",
}
VISUAL = {"guide.image", "kasiqa.vision"}
INTERACTIVE = {"workspace.intent", "workspace.methods", "product.answer"}
PREFER_LOCAL = {"workspace.intent", "workspace.methods", "kasiqa.coverage", "kasiqa.vision", "product.answer", "product.review", "guide.answer"}
CREDENTIALS = ("chat", "vision", "embed", "openai")
OPENAI_BASE_URL = "https://api.openai.com/v1"
LUNA = "openai:gpt-6-luna"
TERRA = "openai:gpt-6.1-terra"
SOL = "openai:gpt-6.2-sol"
FLASH = "deepseek:deepseek-flash"
OPENAI_MODELS = {
    LUNA: "GPT-6 Luna", TERRA: "GPT-6.1 Terra", SOL: "GPT-6.2 Sol",
    "openai:gpt-6.3-astra": "GPT-6.3 Astra", "openai:gpt-5.4": "GPT-5.4",
    "openai:gpt-5.4-mini": "GPT-5.4 mini",
}
# Unset scenes and reset use OpenAI only. A saved per-scene choice always wins.
CHATGPT_DEFAULTS = {
    "kasiqa.coverage": SOL, "kasiqa.analyze": SOL, "kasiqa.generate": TERRA,
    "kasiqa.chat": LUNA, "kasiqa.resolve": SOL, "kasiqa.review": SOL,
    "kasiqa.repair": LUNA, "kasiqa.vision": TERRA, "product.answer": LUNA,
    "workspace.intent": LUNA, "workspace.methods": LUNA, "product.review": SOL, "guide.answer": LUNA, "guide.image": TERRA,
}
# Using a second provider requires explicitly confirming the mixed preset.
RECOMMENDED = {**CHATGPT_DEFAULTS, "kasiqa.chat": FLASH, "workspace.intent": FLASH}
LOCAL_NAMES = {"qwen3.8:27b-q4_K_M": "Qwen3.8 27B", "qwen3:8b": "Qwen3 8B"}
_lock = threading.Lock()


class CredentialUnavailable(RuntimeError):
    """Saved credentials cannot be decrypted with the current data directory."""


@dataclass(frozen=True)
class State:
    revision: int = 0
    mode: str = "hybrid"
    choices: dict = field(default_factory=dict)
    sealed: dict = field(default_factory=dict, repr=False)

    def configured(self, cid):
        return bool(self.sealed[cid]) if cid in self.sealed else bool(_env(cid))

    def readable(self, cid):
        try:
            return bool(self.secret(cid))
        except CredentialUnavailable:
            return False

    def secret(self, cid):
        if cid not in self.sealed:
            return _env(cid)
        if not self.sealed[cid]:
            return ""
        try:
            return _cipher(False).decrypt(self.sealed[cid].encode()).decode()
        except (ValueError, OSError, InvalidToken):
            raise CredentialUnavailable("模型密钥不可用，解密失败，请管理员检查数据目录中的密钥文件") from None


_state = State()


def snapshot():
    return _state


def load(db):
    global _state
    row = db.get(Policy, 1, populate_existing=True)
    _state = State(row.revision, row.mode, row.choices, row.sealed) if row else State()
    for cid in CREDENTIALS:
        if _state.configured(cid) and not _state.readable(cid):
            logging.getLogger(__name__).error("模型密钥解密失败 (%s)，请检查 DATA_DIR/model-secrets.key 及权限", cid)


def _env(cid):
    return getattr(settings, cid.upper() + "_API_KEY")


def _host(cid):
    url = OPENAI_BASE_URL if cid == "openai" else getattr(settings, cid.upper() + "_BASE_URL")
    return urlsplit(url).hostname or ""


def credential_for(provider):
    return {"openai": "openai", "vision": "vision", "deepseek": "chat", "cloud": "chat"}[provider]


def _cipher(create):
    path = Path(settings.DATA_DIR) / "model-secrets.key"
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "wb") as out:
                out.write(Fernet.generate_key())
                out.flush()
                os.fsync(out.fileno())
    if path.is_symlink() or (os.name == "posix" and path.stat().st_mode & 0o077):
        raise ValueError("密钥文件权限异常")
    return Fernet(path.read_bytes())


def chat_provider():
    return "deepseek" if _host("chat") == "api.deepseek.com" else "cloud"


def credential_error(cid, key):
    # Check only unambiguous provider prefixes. Custom compatible endpoints
    # may legitimately use OpenAI credentials, and both vendors use "sk-".
    if (cid == "chat" and key and key.startswith(("sk-proj-", "sk-svcacct-"))
            and chat_provider() == "deepseek"):
        return "请在 OpenAI 栏配置 OpenAI 密钥，DeepSeek 需要单独的密钥"
    return ""


def recommendation_error(state):
    """Validate both destinations before offering or writing the entire preset."""
    if not state.configured("openai"):
        return "请先在「云端密钥」添加 OpenAI 密钥"
    if chat_provider() != "deepseek":
        return "推荐搭配需要 DeepSeek 官方接口。当前使用自定义对话服务，可逐项选择模型。"
    try:
        state.secret("openai")
        key = state.secret("chat")
    except RuntimeError as exc:
        return str(exc)
    if not key:
        return "请先在「云端密钥」添加 DeepSeek 密钥，或单独选择各场景的模型。"
    return credential_error("chat", key)


def _custom_model(scene):
    try:
        config = json.loads(settings.AI_TASK_MODELS_JSON)
        custom = config.get(scene) or (config.get("kasiqa.chat") if scene in
                                       {"kasiqa.generate", "kasiqa.analyze"} else None)
    except (ValueError, AttributeError):
        custom = None
    return custom.strip() if isinstance(custom, str) else ""


def _cloud_default(scene):
    image = scene in VISUAL
    provider = "vision" if image else chat_provider()
    model = _custom_model(scene) or (settings.VISION_MODEL if image else settings.CHAT_MODEL)
    if provider=="deepseek" and model=="deepseek-chat":
        model="deepseek-flash"
    return f"{provider}:{model}"


def _local_allowed(scene, model):
    return model and "cloud" not in model.lower() and (scene not in VISUAL or model != "qwen3:8b")


def choice(state, mode, scene):
    override = state.choices.get(mode, {}).get(scene)
    if override:
        return override
    if mode == "chatgpt":
        return CHATGPT_DEFAULTS[scene]
    if mode == "local" or (scene == "guide.image" and mode == "hybrid"):
        return "local:" + settings.LOCAL_CHAT_MODEL
    if (mode == "hybrid" and scene in INTERACTIVE and settings.AI_ALLOW_CLOUD_DATA
            and chat_provider() == "deepseek" and state.configured("chat")):
        return _cloud_default(scene) if _custom_model(scene) else FLASH
    if mode == "hybrid" and settings.LOCAL_CHAT_MODEL and scene in PREFER_LOCAL:
        return "auto"
    return _cloud_default(scene)


def routes(state, mode, scene):
    selected = choice(state, mode, scene)
    if selected == "auto":
        return ["local:" + settings.LOCAL_CHAT_MODEL, _cloud_default(scene)]
    return [selected]


def embedding_provider(state, mode):
    # Never switch an existing vector space just because an administrator edited a key.
    provider = (settings.EMBED_PROVIDER or "auto").lower()
    if provider == "off":
        return "off"
    if provider == "openai" or (provider == "auto" and settings.EMBED_API_KEY):
        # A remote index must stay in its own embedding space, even when cloud access is disabled.
        return "openai" if settings.AI_ALLOW_CLOUD_DATA and mode != "local" and state.configured("embed") else "off"
    return "local"


def _options(state, scene, installed):
    items = {}
    def add(identifier, label, ready, reason):
        items[identifier] = dict(id=identifier, label=label, provider=identifier.partition(":")[0],
                                 available=bool(ready), reason="" if ready else reason)

    local = settings.LOCAL_CHAT_MODEL
    if state.mode not in CLOUD_MODES:
        if state.mode == "hybrid" and local and scene in PREFER_LOCAL:
            primary = LOCAL_NAMES.get(local, local)
            ready = local in installed or state.configured("vision" if scene in VISUAL else "chat")
            add("auto", f"自动 · {primary} 优先", ready, "本地模型和云端密钥不可用")
            items["auto"]["provider"] = "local"
        for model in dict.fromkeys((local, *LOCAL_NAMES)):
            if _local_allowed(scene, model):
                add("local:" + model, LOCAL_NAMES.get(model, model), model in installed, "本机未就绪")
    if state.mode != "local" and not (scene == "guide.image" and state.mode=="hybrid"):
        for identifier, label in OPENAI_MODELS.items():
            add(identifier, label, state.configured("openai"), "未配置 OpenAI 密钥")
        default = _cloud_default(scene)
        cid = credential_for(default.partition(":")[0])
        add(default, default.partition(":")[2], state.configured(cid), "未配置密钥")
        if chat_provider() == "deepseek":
            add(FLASH, "DeepSeek Flash", state.configured("chat"), "未配置密钥")
            if scene not in VISUAL:
                add("deepseek:deepseek-v4-pro", "DeepSeek V4 Pro", state.configured("chat"), "未配置密钥")
    return items


def public(state, inventory):
    from . import billing, model_evaluation

    installed = inventory or []
    scenes = []
    for key,label in SCENES.items():
        selected = choice(state, state.mode, key)
        options = _options(state,key,installed)
        if selected not in options:
            options[selected] = dict(id=selected, label="原配置已不可用", provider="off",
                                     available=False, reason="请重新选择")
        scenes.append(dict(key=key, label=label, model=selected, options=list(options.values()),
                           resolved=routes(state,state.mode,key)[0].partition(":")[2]))
    labels = {"chat":"DeepSeek" if chat_provider()=="deepseek" else "云端对话",
              "vision":"云端视觉", "embed":"云端向量", "openai":"OpenAI"}
    keys = [dict(id=k,label=labels[k],host=_host(k),configured=state.configured(k),readable=state.readable(k),
                 source=("saved" if k in state.sealed else "env") if state.configured(k) else "none")
            for k in CREDENTIALS]
    provider = embedding_provider(state, state.mode)
    embed = {"local":settings.LOCAL_EMBED_MODEL,"openai":settings.EMBED_MODEL,"off":""}[provider]
    return dict(revision=state.revision, mode=state.mode, scenes=scenes, credentials=keys,
                chatgpt_defaults=CHATGPT_DEFAULTS.copy(),
                recommended=RECOMMENDED.copy(), recommendation_error=recommendation_error(state),
                eval_samples=model_evaluation.samples(),
                usd_cny_rate=settings.AI_USD_CNY_RATE, openai_rates=billing.openai_rates(),
                cloud_data_allowed=settings.AI_ALLOW_CLOUD_DATA,
                cloud_images_allowed=settings.AI_ALLOW_CLOUD_DATA and settings.AI_ALLOW_CLOUD_IMAGES,
                ollama=dict(online=inventory is not None,models=installed),
                embedding=dict(provider=provider,model=embed))


def _validate(body):
    # Never include the body in validation errors, including malformed credentials.
    invalid = HTTPException(422, "请确认修改并检查模型配置或密钥格式")
    if not isinstance(body,dict) or type(body.get("revision")) is not int or body.get("confirmed") is not True:
        raise invalid
    fields = body.keys() - {"confirmed", "revision"}
    if fields == {"mode"} and body["mode"] in MODES:
        return "mode"
    if fields == {"reset_chatgpt"} and body["reset_chatgpt"] is True:
        return "reset_chatgpt"
    if fields in ({"apply_recommended"}, {"apply_recommended", "recommended"}) and body["apply_recommended"] is True:
        return "apply_recommended"
    if fields == {"scene","model"} and isinstance(body["scene"],str) and body["scene"] in SCENES and isinstance(body["model"],str):
        return "scene"
    if fields == {"credential","key"} and body["credential"] in CREDENTIALS:
        key = body["key"]
        if key is None or (isinstance(key,str) and 1 <= len(key) <= 4096 and
                           key.isascii() and key.isprintable() and " " not in key):
            error = credential_error(body["credential"], key)
            if error:
                raise HTTPException(422, error)
            return "credential"
    raise invalid


def save(db, actor, body, secure):
    global _state
    action = _validate(body)
    if action == "credential" and not secure:
        raise HTTPException(403, "仅允许在本机或通过 HTTPS 修改密钥")
    inventory = ollama.installed()
    with _lock:
        state = snapshot()
        stale = HTTPException(409,"配置已被其他管理员更新，请刷新后重试")
        if body["revision"] != state.revision:
            raise stale
        mode = state.mode
        choices, sealed = state.choices.copy(), state.sealed.copy()
        preset = action in ("reset_chatgpt", "apply_recommended")
        if preset and mode != "chatgpt":
            raise HTTPException(422, "仅可在 ChatGPT 模式下应用或重置搭配")
        if (body.get("mode") == "chatgpt" or preset) and not state.configured("openai"):
            raise HTTPException(422, "请先在「云端密钥」添加 OpenAI 密钥")
        if action == "mode":
            mode = body["mode"]
            summary = f"平台默认模式 {state.mode} → {mode}"
        elif action == "apply_recommended":
            # A deploy can change the preset without changing the DB revision.
            # Never send data to a provider absent from the administrator's preview.
            if body.get("recommended") != RECOMMENDED:
                raise HTTPException(409, "推荐搭配已更新，请刷新页面后重新核对模型和服务商")
            error = recommendation_error(state)
            if error:
                raise HTTPException(422, error)
            choices[mode] = RECOMMENDED.copy()
            summary = "ChatGPT 模式应用推荐搭配（5 个 Sol、3 个 Terra、4 个 Luna，小卡对话和首页意图识别使用 DeepSeek Flash）"
        elif action == "reset_chatgpt":
            choices.pop("chatgpt", None)
            summary = "ChatGPT 模式恢复分场景默认模型（5 个 Sol、3 个 Terra、6 个 Luna）"
        elif action == "scene":
            key, model = body["scene"], body["model"]
            option = _options(state,key,inventory or []).get(model)
            if not option or not option["available"]:
                raise HTTPException(422, "当前模式不支持该模型，或模型未就绪")
            choices[mode] = {**choices.get(mode,{}),key:model}
            summary = f"{mode} · {SCENES[key]} · {choice(state,mode,key)} → {model}"
        else:
            cid, key = body["credential"], body["key"]
            try:
                sealed[cid] = _cipher(not any(sealed.values())).encrypt(key.encode()).decode() if key else None
            except (OSError, ValueError):
                raise HTTPException(503,"无法安全保存密钥，请检查密钥文件及其权限") from None
            summary = cid + (" 密钥已更新" if key else " 密钥已清除")
        new = State(state.revision+1,mode,choices,sealed)
        values = dict(revision=new.revision,mode=mode,choices=choices,sealed=sealed)
        try:
            if not state.revision:
                db.add(Policy(id=1,**values))
            elif db.execute(update(Policy).where(Policy.id==1,Policy.revision==state.revision)
                            .values(**values)).rowcount != 1:
                db.rollback()
                raise stale
            record(db,actor,"修改模型配置","平台模型",summary)
            db.commit()
        except IntegrityError:
            db.rollback()
            raise stale from None
        _state = new
    return public(new, inventory)
