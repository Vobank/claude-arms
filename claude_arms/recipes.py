"""Recipes: a recorded sequence of the model's own arms actions, replayable by structure.

``record_recipe`` starts a recording; while it runs, every successful tool call of the MODEL that acts structurally is
appended as a step (:class:`Recording`). The human's own mouse and keyboard are never recorded: only tool calls reach
this code. A step names its target by structure, never by pixels or per-process ids:

* a window by program (``process``) and a title *pattern*;
* an element by control type, automation id, a name pattern and its ancestor path (:func:`claude_arms.uia.path_label`
  of each ancestor below the window);
* typed text as a template with ``{param}`` placeholders (``{{`` / ``}}`` are literal braces).

Patterns are case-insensitive and whole-string; ``*`` matches any run of characters, ``\\*`` and ``\\\\`` are a literal
star and backslash (:func:`match_pattern`, :func:`escape_pattern`).

Actions that only exist as pixels (``click``, ``move``, ``drag``, ``scroll``), a change of target, input stopped
part-way, and anything that looks like a secret make the recording *unsavable* (:attr:`Recording.problems`):
``stop_recipe`` then saves nothing, so a stored recipe never has a hole in it and never holds a secret.

Recipes are JSON files in ``<state dir>/recipes`` (per user), bounded in size and number, validated strictly on save and
again on every load (:func:`validate`). Replaying them is :meth:`claude_arms.tools.Session.t_run_recipe`: every step is
re-resolved and then executed through the ordinary tool methods with all their checks.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import keys as K
from . import uia
from .backends.base import BUTTONS
from .safety import looks_secret
from .world.sandbox import is_link, open_plain_file

FORMAT = "claude-arms-recipe/1"
MAX_STEPS = 100            # steps per recipe
MAX_FILE = 128 * 1024      # bytes per recipe file
MAX_RECIPES = 200          # recipes per user
MAX_PARAMS = 10
MAX_PARAM_VALUE = 500
MIN_EXAMPLE = 3            # a shorter example value would turn too many words into placeholders
MAX_PATTERN = 400
MAX_KEYS = 500
MAX_TOTAL_WAIT_MS = 300000
TYPING = ("type_text", "press_keys")   # steps that act on whatever is in front: they carry a context
STEP_TOOLS = ("focus_window", "click_element", "type_text", "press_keys", "wait")

_NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_PARAM_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,31}")
_TOKEN_RE = re.compile(r"\{\{|\}\}|\{([A-Za-z_][A-Za-z0-9_]{0,31})\}|[{}]")


class RecipeError(ValueError):
    """A recipe, a name, a parameter or a pattern is invalid (reported to the model as a tool error)."""


# --- names, patterns, templates -------------------------------------------------------------------------------------

def check_name(name: Any) -> str:
    """The recipe name as stored (lower case): 1-64 of a-z 0-9 _ -, starting with a letter or digit."""
    if not isinstance(name, str) or not _NAME_RE.fullmatch(name.strip().lower()):
        raise RecipeError("name must be 1-64 characters a-z, 0-9, _ and -, starting with a letter or digit")
    return name.strip().lower()


def escape_pattern(text: str) -> str:
    """``text`` as a pattern that matches exactly it."""
    return text.replace("\\", "\\\\").replace("*", "\\*")


def _tokens(pattern: str) -> List[Optional[str]]:
    """The pattern as case-folded characters, None for a ``*``."""
    out: List[Optional[str]] = []
    i = 0
    while i < len(pattern):
        c = pattern[i]
        if c == "\\" and i + 1 < len(pattern):
            out += list(pattern[i + 1].casefold())
            i += 2
            continue
        if c == "*":
            if not out or out[-1] is not None:
                out.append(None)
        else:
            out += list(c.casefold())
        i += 1
    return out


def match_pattern(pattern: str, text: str) -> bool:
    """Whether ``text`` matches ``pattern`` as a whole (case-insensitive; ``*`` = any run of characters). A linear
    two-pointer match (no regular expression: a hand-edited pattern cannot make it backtrack for long)."""
    toks, t = _tokens(pattern), (text or "").casefold()
    p = i = 0
    star, mark = -1, 0
    while i < len(t):
        if p < len(toks) and toks[p] is not None and toks[p] == t[i]:
            p += 1
            i += 1
        elif p < len(toks) and toks[p] is None:
            star, mark = p, i
            p += 1
        elif star >= 0:
            p = star + 1
            mark += 1
            i = mark
        else:
            return False
    while p < len(toks) and toks[p] is None:
        p += 1
    return p == len(toks)


def placeholders(template: str) -> List[str]:
    """The ``{param}`` names used in ``template`` (in order, without repeats); RecipeError on a stray brace."""
    names: List[str] = []
    for m in _TOKEN_RE.finditer(template):
        tok = m.group(0)
        if tok in ("{{", "}}"):
            continue
        if m.group(1) is None:
            raise RecipeError("a lone %r in a text template (write {{ or }} for a literal brace)" % tok)
        if m.group(1) not in names:
            names.append(m.group(1))
    return names


def render(template: str, params: Dict[str, str]) -> str:
    """``template`` with every ``{param}`` replaced by its value and ``{{`` / ``}}`` by a brace."""
    def sub(m) -> str:
        tok = m.group(0)
        if tok == "{{":
            return "{"
        if tok == "}}":
            return "}"
        if m.group(1) is None:
            raise RecipeError("a lone %r in a text template" % tok)
        if m.group(1) not in params:
            raise RecipeError("parameter %r has no value" % m.group(1))
        return params[m.group(1)]
    return _TOKEN_RE.sub(sub, template)


def templatize(text: str, examples: Dict[str, str]) -> Tuple[str, List[str]]:
    """``text`` as a template: braces doubled, and every occurrence of an example value as a whole token (not inside
    a longer word: "ab" does not touch "table") replaced by its ``{param}``, longest values first, in one pass so a
    placeholder is never rewritten again. Returns (template, names used)."""
    out = text.replace("{", "{{").replace("}", "}}")
    items = [(n, v.replace("{", "{{").replace("}", "}}")) for n, v in
             sorted(examples.items(), key=lambda kv: -len(kv[1])) if v]
    if not items:
        return out, []
    by_value = {v: n for n, v in items}
    rx = re.compile(r"(?<!\w)(?:%s)(?!\w)" % "|".join(re.escape(v) for _, v in items))
    used: List[str] = []

    def sub(m) -> str:
        name = by_value[m.group(0)]
        if name not in used:
            used.append(name)
        return "{%s}" % name
    return rx.sub(sub, out), used


def check_params(params: Any, what: str = "params") -> Dict[str, str]:
    """A parameter dict (name -> string value), validated."""
    if params is None:
        return {}
    if not isinstance(params, dict):
        raise RecipeError("%s must be an object of name -> text" % what)
    if len(params) > MAX_PARAMS:
        raise RecipeError("at most %d parameters" % MAX_PARAMS)
    out: Dict[str, str] = {}
    for k, v in params.items():
        if not isinstance(k, str) or not _PARAM_RE.fullmatch(k):
            raise RecipeError("parameter names are 1-32 letters, digits and _ (not starting with a digit)")
        if not isinstance(v, str) or len(v) > MAX_PARAM_VALUE:
            raise RecipeError("parameter %r must be a text of at most %d characters" % (k, MAX_PARAM_VALUE))
        out[k] = v
    return out


# --- validation -----------------------------------------------------------------------------------------------------

def _str(d: Dict, key: str, max_len: int, required: bool = True, empty: bool = False) -> str:
    v = d.get(key, None if required else "")
    if not isinstance(v, str) or len(v) > max_len or (not empty and v == ""):
        raise RecipeError("%s must be a %stext of at most %d characters" % (key, "" if empty else "non-empty ",
                                                                           max_len))
    return v


def _keys_only(d: Dict, allowed: Iterable[str], where: str) -> None:
    extra = set(d) - set(allowed)
    if extra:
        raise RecipeError("%s has unknown field(s): %s" % (where, ", ".join(sorted(map(str, extra)))[:200]))


def _window(w: Any, where: str) -> Dict[str, str]:
    if not isinstance(w, dict):
        raise RecipeError("%s: window must be an object" % where)
    _keys_only(w, ("process", "title"), where + " window")
    return {"process": _str(w, "process", 260), "title": _str(w, "title", MAX_PATTERN)}


def _context(c: Any, where: str) -> Dict[str, str]:
    """The foreground window a typing step was recorded in: its program and its title (a template: ``{param}``
    placeholders, ``{{`` / ``}}`` literal braces; compared whole, case-insensitively, after rendering)."""
    if not isinstance(c, dict):
        raise RecipeError("%s: a typing step needs the window it was recorded in (context)" % where)
    _keys_only(c, ("process", "title"), where + " context")
    title = _str(c, "title", MAX_PATTERN, empty=True)
    placeholders(title)
    return {"process": _str(c, "process", 260), "title": title}


def _step(s: Any, i: int) -> Dict:
    where = "step %d" % i
    if not isinstance(s, dict):
        raise RecipeError("%s must be an object" % where)
    do = s.get("do")
    if do not in STEP_TOOLS:
        raise RecipeError("%s: do must be one of %s" % (where, ", ".join(STEP_TOOLS)))
    if do == "focus_window":
        _keys_only(s, ("do", "window"), where)
        return {"do": do, "window": _window(s.get("window"), where)}
    if do == "click_element":
        _keys_only(s, ("do", "window", "element", "button", "double", "modifiers"), where)
        e = s.get("element")
        if not isinstance(e, dict):
            raise RecipeError("%s: element must be an object" % where)
        _keys_only(e, ("type", "automation_id", "name", "path"), where + " element")
        ctype = uia.canonical_control_type(e.get("type"))
        if ctype is None:
            raise RecipeError("%s: element type must be a UI Automation control type" % where)
        path = e.get("path")
        if not isinstance(path, list) or uia.valid_path(path) != path:
            raise RecipeError("%s: element path must be a list of at most %d labels" % (where, uia.MAX_DEPTH))
        if len(path) >= uia.MAX_DEPTH:
            raise RecipeError("%s: element path too deep" % where)
        if not _str(e, "automation_id", uia.NAME_LIMIT, False, True) and _tokens(_str(e, "name", MAX_PATTERN,
                                                                                         empty=True)) in ([], [None]):
            raise RecipeError("%s: an element with no automation id must be named (name \"*\" could be any element)"
                              % where)
        button = s.get("button", "left")
        if button not in BUTTONS:
            raise RecipeError("%s: button must be left, right or middle" % where)
        double = s.get("double", False)
        if not isinstance(double, bool):
            raise RecipeError("%s: double must be true or false" % where)
        mods = _str(s, "modifiers", 40, required=False, empty=True)
        return {"do": do, "window": _window(s.get("window"), where),
                "element": {"type": ctype, "automation_id": _str(e, "automation_id", uia.NAME_LIMIT, False, True),
                            "name": _str(e, "name", MAX_PATTERN, empty=True), "path": list(path)},
                "button": button, "double": double, "modifiers": mods}
    if do == "type_text":
        _keys_only(s, ("do", "text", "context"), where)
        text = _str(s, "text", K.MAX_TEXT)
        placeholders(text)
        return {"do": do, "text": text, "context": _context(s.get("context"), where)}
    if do == "press_keys":
        _keys_only(s, ("do", "keys", "context"), where)
        keys = _str(s, "keys", MAX_KEYS)
        try:
            K.parse_keys(keys)
        except K.KeySpecError as e:
            raise RecipeError("%s: %s" % (where, e))
        return {"do": do, "keys": keys, "context": _context(s.get("context"), where)}
    _keys_only(s, ("do", "ms"), where)
    ms = s.get("ms")
    if isinstance(ms, bool) or not isinstance(ms, int) or not 0 <= ms <= 60000:
        raise RecipeError("%s: ms must be an integer 0..60000" % where)
    return {"do": do, "ms": ms}


def _strings(v: Any) -> Iterable[str]:
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for k, x in v.items():
            yield str(k)
            yield from _strings(x)
    elif isinstance(v, list):
        for x in v:
            yield from _strings(x)


def secret_in(recipe: Any) -> Optional[str]:
    """A reason if any text anywhere in ``recipe`` looks like a credential (:func:`claude_arms.safety.looks_secret`)."""
    for s in _strings(recipe):
        reason = looks_secret(s)
        if reason:
            return reason
    return None


def validate(recipe: Any) -> Dict:
    """The recipe in canonical form, or RecipeError: known fields only, every step well-formed, 1..MAX_STEPS steps,
    the placeholders used are exactly the declared parameters, waits bounded in total, no secret-looking text."""
    if not isinstance(recipe, dict):
        raise RecipeError("a recipe must be a JSON object")
    _keys_only(recipe, ("format", "name", "created", "recorded_on", "params", "steps"), "the recipe")
    if recipe.get("format") != FORMAT:
        raise RecipeError("unknown recipe format (expected %s)" % FORMAT)
    name = check_name(recipe.get("name"))
    created = _str(recipe, "created", 40, required=False, empty=True)
    on = recipe.get("recorded_on")
    if on not in ("world", "host"):
        raise RecipeError("recorded_on must be world or host")
    params = recipe.get("params", [])
    if (not isinstance(params, list) or len(params) > MAX_PARAMS
            or not all(isinstance(p, str) and _PARAM_RE.fullmatch(p) for p in params)
            or len(set(params)) != len(params)):
        raise RecipeError("params must be a list of at most %d distinct parameter names" % MAX_PARAMS)
    steps = recipe.get("steps")
    if not isinstance(steps, list) or not 1 <= len(steps) <= MAX_STEPS:
        raise RecipeError("a recipe has 1..%d steps" % MAX_STEPS)
    out = [_step(s, i) for i, s in enumerate(steps, 1)]
    used: List[str] = []
    for s in out:
        for t in ([s["text"]] if s["do"] == "type_text" else []) + ([s["context"]["title"]] if "context" in s else []):
            used += [p for p in placeholders(t) if p not in used]
    if sorted(used) != sorted(params):
        raise RecipeError("params must list exactly the placeholders the texts use (%s)" % ", ".join(used))
    if sum(s.get("ms", 0) for s in out) > MAX_TOTAL_WAIT_MS:
        raise RecipeError("the waits of a recipe add up to at most %d s" % (MAX_TOTAL_WAIT_MS // 1000))
    canon = {"format": FORMAT, "name": name, "created": created, "recorded_on": on, "params": list(params),
             "steps": out}
    reason = secret_in(canon)
    if reason:
        raise RecipeError("the recipe contains text that looks like a secret (%s)" % reason)
    if len(dump(canon)) > MAX_FILE:
        raise RecipeError("the recipe is too big (more than %d KB)" % (MAX_FILE // 1024))
    return canon


def dump(recipe: Dict) -> bytes:
    return json.dumps(recipe, ensure_ascii=False, indent=1).encode("utf-8")


# --- the store ------------------------------------------------------------------------------------------------------

class Store:
    """Recipe files in one folder (``<state dir>/recipes``), one ``<name>.json`` each."""

    def __init__(self, folder: str) -> None:
        self.folder = folder

    def path(self, name: str) -> str:
        return os.path.join(self.folder, check_name(name) + ".json")

    def _check_folder(self) -> None:
        if is_link(self.folder):
            raise RecipeError("the recipe folder is a link (symlink or junction); it is not used")

    def check_not_link(self, name: str) -> None:
        """RecipeError if the folder or the file of ``name`` is a link (record_recipe asks before recording)."""
        self._check_folder()
        if is_link(self.path(name)):
            raise RecipeError("the recipe file %r is a link; it is not replaced" % check_name(name))

    def exists(self, name: str) -> bool:
        p = self.path(name)
        return os.path.isfile(p) and not is_link(p)

    def names(self) -> List[str]:
        self._check_folder()
        try:
            files = os.listdir(self.folder)
        except FileNotFoundError:
            return []
        except OSError as e:
            raise RecipeError("the recipe folder cannot be read (%s)" % e.strerror)
        out = []
        for f in files:
            stem, ext = os.path.splitext(f)
            if ext.lower() == ".json" and _NAME_RE.fullmatch(stem):
                out.append(stem)
        return sorted(out)

    def load(self, name: str) -> Dict:
        self._check_folder()
        p = self.path(name)
        if is_link(p):
            raise RecipeError("the recipe file %r is a link; it is not used" % check_name(name))
        try:
            with open_plain_file(p) as f:
                data = f.read(MAX_FILE + 1)
        except FileNotFoundError:
            raise RecipeError("no recipe named %r (list_recipes shows the saved ones)" % check_name(name))
        except OSError as e:
            raise RecipeError("the recipe %r cannot be read (%s)" % (check_name(name), e.strerror or e))
        if len(data) > MAX_FILE:
            raise RecipeError("the recipe file %r is too big; it is not used" % check_name(name))
        try:
            recipe = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise RecipeError("the recipe file %r is not valid JSON; it is not used" % check_name(name))
        try:
            canon = validate(recipe)
        except (TypeError, ValueError, KeyError, AttributeError, RecursionError) as e:
            if isinstance(e, RecipeError):
                raise
            raise RecipeError("the recipe file %r is malformed; it is not used" % check_name(name))
        if canon["name"] != check_name(name):
            raise RecipeError("the recipe file %r names another recipe; it is not used" % check_name(name))
        return canon

    def save(self, recipe: Dict, overwrite: bool) -> str:
        canon = validate(recipe)
        self._check_folder()
        p = self.path(canon["name"])
        if is_link(p):
            raise RecipeError("the recipe file %r is a link; it is not replaced" % canon["name"])
        if os.path.exists(p) and not overwrite:
            raise RecipeError("a recipe named %r exists already (record with overwrite: true to replace it)"
                              % canon["name"])
        if not os.path.exists(p) and len(self.names()) >= MAX_RECIPES:
            raise RecipeError("there are %d recipes already (the limit); the user can delete some in %s"
                              % (MAX_RECIPES, self.folder))
        os.makedirs(self.folder, exist_ok=True)
        self._check_folder()
        tmp = "%s.%s.tmp" % (p, uuid.uuid4().hex)
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(dump(canon))
            if is_link(p):
                raise RecipeError("the recipe file %r is a link; it is not replaced" % canon["name"])
            os.replace(tmp, p)
        except BaseException:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
        return p


# --- the recording --------------------------------------------------------------------------------------------------

def now_text() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


class Recording:
    """What is being recorded: the name, the example parameter values, the target it was started on, the steps so far
    and the reasons it cannot be saved (``problems``)."""

    def __init__(self, name: str, examples: Dict[str, str], target: str, overwrite: bool) -> None:
        self.name, self.examples, self.target, self.overwrite = name, examples, target, overwrite
        self.steps: List[Dict] = []
        self.problems: List[str] = []
        self.used: List[str] = []
        self.password_focus = False  # the last element clicked in the recording was a password field

    def problem(self, reason: str) -> None:
        if reason not in self.problems and len(self.problems) < 20:
            self.problems.append(reason)

    def add(self, step: Dict) -> None:
        if len(self.steps) >= MAX_STEPS:
            self.problem("more than %d steps" % MAX_STEPS)
            return
        if step["do"] in TYPING:
            step = dict(step)
            used: List[str] = []
            if step["do"] == "type_text":
                step["text"], used = templatize(step["text"], self.examples)
            title, more = templatize(step["context"]["title"], self.examples)
            step["context"] = dict(step["context"], title=title)
            self.used += [u for u in used + more if u not in self.used]
        self.steps.append(step)

    def recipe(self) -> Dict:
        return {"format": FORMAT, "name": self.name, "created": now_text(), "recorded_on": self.target,
                "params": list(self.used), "steps": list(self.steps)}


def describe(step: Dict, clean) -> str:
    """One step for the model, its texts cleaned with ``clean(text, max_len)``."""
    do = step["do"]
    if do == "focus_window":
        w = step["window"]
        return "focus_window %s title %r" % (clean(w["process"], 60), clean(w["title"], 80))
    if do == "click_element":
        w, e = step["window"], step["element"]
        how = "%s%s-click" % ("double " if step.get("double") else "", step.get("button", "left"))
        return "%s %s%s %r (path %s) in %s title %r" % (
            how, e["type"], "#" + clean(e["automation_id"], 60) if e["automation_id"] else "", clean(e["name"], 80),
            "/".join(clean(p, 40) for p in e["path"]) or "-", clean(w["process"], 60), clean(w["title"], 80))
    if do == "type_text":
        return "type_text %r" % clean(step["text"], 80)
    if do == "press_keys":
        return "press_keys %s" % clean(step["keys"], 80)
    return "wait %d ms" % step["ms"]
