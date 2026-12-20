from datetime import date

from ..ai_platform.registry import prompt

RULES = prompt("kasiqa.chat")[0]


def system_prompt(module_path: str) -> str:
    scope = f"当前左侧选中模块：{module_path}" if module_path else "当前左侧选中范围：全部模块"
    return f"{RULES}\n\n## 当前上下文\n日期：{date.today().isoformat()}\n{scope}"
