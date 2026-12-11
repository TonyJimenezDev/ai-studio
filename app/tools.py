"""Tools the model can call. Each persona chooses which ones it may use."""
import ast
import asyncio
import math
import operator
from datetime import datetime

from . import documents, images, store
from .config import WORKSPACE_DIR


def _fn(name, description, props=None, required=None):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": props or {}, "required": required or []},
        },
    }


# ---------------------------------------------------------------- implementations

def remember(fact: str) -> str:
    fact = (fact or "").strip()
    if not fact:
        return "Nothing to remember."
    existing = {m["text"].lower() for m in store.list_memories()}
    if fact.lower() in existing:
        return "Already remembered."
    store.add_memory(fact)
    return f"Saved to memory: {fact}"


def current_datetime() -> str:
    return datetime.now().strftime("%A, %B %d, %Y, %I:%M %p")


_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
    ast.USub: operator.neg, ast.UAdd: operator.pos,
}
_NAMES = {k: getattr(math, k) for k in (
    "sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "log", "log10", "log2", "exp",
    "floor", "ceil", "factorial", "radians", "degrees", "pi", "e")}
_NAMES.update(abs=abs, round=round, min=min, max=max)


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("exponent too large")
        return _OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Name) and node.id in _NAMES:
        return _NAMES[node.id]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _NAMES:
        return _NAMES[node.func.id](*[_eval(a) for a in node.args])
    raise ValueError("unsupported expression")


def calculator(expression: str) -> str:
    try:
        expr = expression.replace("^", "**")
        return f"{expression} = {_eval(ast.parse(expr, mode='eval'))}"
    except Exception as e:
        return f"Could not calculate '{expression}': {e}"


def search_documents(query: str) -> str:
    hits = documents.search(query)
    if not hits:
        return "No relevant passages found in the user's documents."
    return "\n\n".join(f"[{h['doc']}] (relevance {h['score']})\n{h['text']}" for h in hits)


def _ws_path(rel: str):
    p = (WORKSPACE_DIR / (rel or "")).resolve()
    if not p.is_relative_to(WORKSPACE_DIR.resolve()):
        raise ValueError("Path is outside the workspace folder.")
    return p


def list_workspace(path: str = "") -> str:
    try:
        base = _ws_path(path)
        if not base.exists():
            return f"'{path}' does not exist."
        items = []
        for f in sorted(base.rglob("*")):
            if len(items) >= 300:
                items.append("... (truncated)")
                break
            rel = f.relative_to(WORKSPACE_DIR).as_posix()
            items.append(rel + ("/" if f.is_dir() else f"  ({f.stat().st_size} bytes)"))
        return "\n".join(items) or "The workspace is empty."
    except Exception as e:
        return f"Error: {e}"


def read_file(path: str) -> str:
    try:
        p = _ws_path(path)
        if not p.is_file():
            return f"'{path}' is not a file in the workspace."
        text = p.read_text(encoding="utf-8", errors="replace")
        return text if len(text) <= 60000 else text[:60000] + "\n... (truncated)"
    except Exception as e:
        return f"Error: {e}"


def write_file(path: str, content: str) -> str:
    try:
        p = _ws_path(path)
        if p == WORKSPACE_DIR.resolve():
            return "Error: give a file name."
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"Wrote {len(content)} characters to workspace/{p.relative_to(WORKSPACE_DIR.resolve()).as_posix()}"
    except Exception as e:
        return f"Error: {e}"


# ---------------------------------------------------------------- registry

TOOLS = {
    "remember": (
        _fn("remember", "Save a short, lasting fact about the user to long-term memory "
            "(e.g. 'User's name is Sam', 'User's sister is called Ana', 'User is learning guitar').",
            {"fact": {"type": "string", "description": "The fact, written as one short sentence."}}, ["fact"]),
        remember, "Remember things you tell them (automatic memory)"),
    "current_datetime": (
        _fn("current_datetime", "Get the current local date and time."),
        current_datetime, "Check the date and time"),
    "calculator": (
        _fn("calculator", "Evaluate a math expression exactly, e.g. '17.5 * 3 + sqrt(2)'.",
            {"expression": {"type": "string"}}, ["expression"]),
        calculator, "Do exact math"),
    "search_documents": (
        _fn("search_documents", "Search the user's personal documents (PDFs, notes, Word files, code) "
            "by meaning and return the most relevant passages with their file names.",
            {"query": {"type": "string", "description": "What to look for."}}, ["query"]),
        search_documents, "Search your documents folder"),
    "list_workspace": (
        _fn("list_workspace", "List files in the user's workspace folder (or a subfolder of it).",
            {"path": {"type": "string", "description": "Subfolder, or empty for the whole workspace."}}),
        list_workspace, "See files in the workspace folder"),
    "read_file": (
        _fn("read_file", "Read a text file from the user's workspace folder.",
            {"path": {"type": "string", "description": "Path relative to the workspace folder."}}, ["path"]),
        read_file, "Read files in the workspace folder"),
    "write_file": (
        _fn("write_file", "Create or overwrite a text file in the user's workspace folder.",
            {"path": {"type": "string", "description": "Path relative to the workspace folder."},
             "content": {"type": "string", "description": "Full file contents."}}, ["path", "content"]),
        write_file, "Create/overwrite files in the workspace folder"),
    "generate_image": (
        _fn("generate_image", "Make a picture from a detailed English description and show it to the user in the "
            "chat. Takes about a minute. Only when the user asks for a picture, image, drawing or reference.",
            {"description": {"type": "string", "description": "Detailed visual description: subject, clothing and "
                             "details, pose, setting, lighting, framing, style."},
             "shape": {"type": "string", "enum": ["square", "portrait", "landscape", "wide"],
                       "description": "portrait for a standing person, landscape/wide for scenes, else square."}},
            ["description"]),
        lambda **kw: images.chat_tool(**kw), "Make pictures (FLUX, about a minute each; personal use only)"),
}


def specs(names: list[str]) -> list[dict]:
    return [TOOLS[n][0] for n in names if n in TOOLS]


def catalog() -> list[dict]:
    return [{"name": n, "description": t[2]} for n, t in TOOLS.items()]


async def execute(name: str, args, allowed: list[str]) -> str:
    if name not in TOOLS or name not in allowed:
        return f"Tool '{name}' is not available."
    if not isinstance(args, dict):
        args = {}
    func = TOOLS[name][1]
    try:
        return await asyncio.to_thread(func, **args)
    except TypeError as e:
        return f"Bad arguments for {name}: {e}"
    except Exception as e:
        return f"Tool {name} failed: {e}"
