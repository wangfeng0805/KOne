"""Single-process model policy. Publish an immutable snapshot only after SQL commit."""
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import threading
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from sqlalchemy import JSON, String, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from ..config import settings
from ..db import Base
from ..services import ollama
from ..services.audit import record
from .model_mode import MODES

SCENES = {
    "kasiqa.coverage": "测试点提取", "kasiqa.analyze": "需求分析", "kasiqa.generate": "用例生成",
    "kasiqa.chat": "小卡对话", "kasiqa.resolve": "规则澄清", "kasiqa.review": "用例自检",
    "kasiqa.repair": "草稿修复", "kasiqa.vision": "附件图片识别", "product.answer": "产品问答",
    "guide.answer": "操作指引问答", "guide.image": "操作指引截图",
}
VISUAL = {"guide.image", "kasiqa.vision"}
PREFER_LOCAL = {"kasiqa.coverage", "kasiqa.vision", "product.answer", "guide.answer"}
CREDENTIALS = ("chat", "vision", "embed")
LOCAL_NAMES = {"qwen3.8:27b-q4_K_M": "Qwen3.8 27B", "qwen3:8b": "Qwen3 8B"}
_lock = threading.Lock()


class Policy(Base):
    __tablename__ = "ai_model_policy"
    id: Mapped[int] = mapped_column(primary_key=True)
    revision: Mapped[int]
    mode: Mapped[str] = mapped_column(String(12))
    choices: Mapped[dict] = mapped_column(JSON)
    sealed: Mapped[dict] = mapped_column(JSON)


@dataclass(frozen=True)
class State:
    revision: int = 0
    mode: str = "hybrid"
    choices: dict = field(default_factory=dict)
    sealed: dict = field(default_factory=dict, repr=False)

    def configured(self, cid):
        return bool(self.sealed[cid]) if cid in self.sealed else bool(_env(cid))

    def secret(self, cid):
        if cid not in self.sealed:
            return _env(cid)
        if not self.sealed[cid]:
            return ""
        try:
            return _cipher(False).decrypt(self.sealed[cid].encode()).decode()
        except (ValueError, OSError, InvalidToken):
            raise RuntimeError("模型密钥不可用，请联系管理员检查密钥文件") from None


_state = State()


def snapshot():
    return _state


def load(db):
    global _state
    row = db.get(Policy, 1, populate_existing=True)
    _state = State(row.revision, row.mode, row.choices, row.sealed) if row else State()


def _env(cid):
    return getattr(settings, cid.upper() + "_API_KEY")


def _host(cid):
    return urlsplit(getattr(settings, cid.upper() + "_BASE_URL")).hostname or ""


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


def _cloud_default(scene):
    image = scene in VISUAL
    provider = "vision" if image else chat_provider()
    try:
        config = json.loads(settings.AI_TASK_MODELS_JSON)
        custom = config.get(scene) or (config.get("kasiqa.chat") if scene in
                                       {"kasiqa.generate", "kasiqa.analyze"} else None)
    except (ValueError, AttributeError):
        custom = None
    model = settings.VISION_MODEL if image else settings.CHAT_MODEL
    if isinstance(custom, str) and custom.strip():
        model = custom.strip()
    if provider=="deepseek" and model=="deepseek-chat":
        model="deepseek-flash"
    return f"{provider}:{model}"


def _local_allowed(scene, model):
    return model and "cloud" not in model.lower() and (scene not in VISUAL or model != "qwen3:8b")


def choice(state, mode, scene):
    override = state.choices.get(mode, {}).get(scene)
    if override:
        return override
    if mode == "local" or (scene == "guide.image" and mode == "hybrid"):
        return "local:" + settings.LOCAL_CHAT_MODEL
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
        return "openai" if mode != "local" and state.configured("embed") else "off"
    return "local"


def _options(state, scene, installed):
    items = {}
    def add(identifier, label, ready, reason):
        items[identifier] = dict(id=identifier, label=label, provider=identifier.partition(":")[0],
                                 available=bool(ready), reason="" if ready else reason)

    local = settings.LOCAL_CHAT_MODEL
    if state.mode != "cloud":
        if state.mode == "hybrid" and local and scene in PREFER_LOCAL:
            primary = LOCAL_NAMES.get(local, local)
            ready = local in installed or state.configured("vision" if scene in VISUAL else "chat")
            add("auto", f"自动 · {primary} 优先", ready, "本地模型和云端密钥不可用")
            items["auto"]["provider"] = "local"
        for model in dict.fromkeys((local, *LOCAL_NAMES)):
            if _local_allowed(scene, model):
                add("local:" + model, LOCAL_NAMES.get(model, model), model in installed, "本机未就绪")
    if state.mode != "local" and not (scene == "guide.image" and state.mode=="hybrid"):
        default = _cloud_default(scene)
        cid = "vision" if scene in VISUAL else "chat"
        add(default, default.partition(":")[2], state.configured(cid), "未配置密钥")
        if chat_provider() == "deepseek":
            add("deepseek:deepseek-flash", "DeepSeek Flash", state.configured("chat"), "未配置密钥")
            if scene not in VISUAL:
                add("deepseek:deepseek-v4-pro", "DeepSeek V4 Pro", state.configured("chat"), "未配置密钥")
    return items


def public(state, inventory):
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
              "vision":"云端视觉", "embed":"云端向量"}
    keys = [dict(id=k,label=labels[k],host=_host(k),configured=state.configured(k),
                 source=("saved" if k in state.sealed else "env") if state.configured(k) else "none")
            for k in CREDENTIALS]
    provider = embedding_provider(state, state.mode)
    embed = {"local":settings.LOCAL_EMBED_MODEL,"openai":settings.EMBED_MODEL,"off":""}[provider]
    return dict(revision=state.revision, mode=state.mode, scenes=scenes, credentials=keys,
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
    if fields == {"scene","model"} and isinstance(body["scene"],str) and body["scene"] in SCENES and isinstance(body["model"],str):
        return "scene"
    if fields == {"credential","key"} and body["credential"] in CREDENTIALS:
        key = body["key"]
        if key is None or (isinstance(key,str) and 1 <= len(key) <= 4096 and
                           key.isascii() and key.isprintable() and " " not in key):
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
        if action == "mode":
            mode = body["mode"]
            summary = f"平台默认模式 {state.mode} → {mode}"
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
