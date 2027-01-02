"""Read the English setup, tour and Your data sources for the Help release check.

The guide build has no desktop dependencies. Inspect the declarations as data, without
importing the app, constructing windows or substituting any real settings or paths.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

UI = Path(__file__).resolve().parents[2] / "src/beatneat/ui"


def _module(name: str) -> ast.Module:
    path = UI / f"{name}.py"
    return ast.parse(path.read_text("utf8"), filename=str(path))


def _text(node: ast.AST) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    raise ValueError(f"Expected literal English in Help: {ast.unparse(node)}")


def _section(title: str, *paragraphs: str) -> str:
    return "\n\n".join((f"# {title}", *paragraphs)) + "\n"


def _messages(source: ast.AST) -> list[str]:
    """Keep references in reading order, including variants for diagnostics and platforms."""
    refs = [
        n
        for n in ast.walk(source)
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "words"
    ]
    return [ref.attr for ref in sorted(refs, key=lambda n: (n.lineno, n.col_offset))]


def _setup() -> dict[str, str]:
    setup = _module("first_run")
    pages: dict[str, list[str]] = {}
    expected = {"welcome", "folders", "identification", "plex", "assistant", "summary"}
    for node in ast.walk(setup):
        if (
            isinstance(node, ast.FunctionDef)
            and node.name.endswith("_page")
            and node.name not in {"_page", "_show_page"}
        ):
            key = node.name.removeprefix("_").removesuffix("_page")
            pages[key] = _messages(node)
    if pages.keys() != expected or not all(pages.values()):
        raise ValueError(f"Check setup pages and messages: {sorted(expected ^ pages.keys())}")

    # Associate shared controls and callback messages with the relevant setup page.
    pages["assistant"].extend(_messages(_module("first_run_assistant")))
    assigned = {name for names in pages.values() for name in names}
    for name in _messages(setup):
        if name in assigned:
            continue
        if name.startswith(("SETUP_CONNECT", "SETUP_DOWNLOAD", "SETUP_FPCALC", "SETUP_ACOUSTID")):
            group = "identification"
        elif name.startswith("SETUP_FOLDER_"):
            group = "folders"
        elif name.startswith("SETUP_PLEX_"):
            group = "plex"
        elif name.startswith(("STEP_", "CLOSE")) or name in {"SETUP", "SETUP_TITLE", "START"}:
            group = "welcome"
        else:
            group = "summary"
        pages[group].append(name)

    english = {}
    wanted = {name for names in pages.values() for name in names}
    # A page's text can stand in any of these files.
    for node in (
        *_module("messages_tools_shared").body,
        *_module("review_messages").body,
        *_module("messages_pages").body,
    ):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            call = node.value
            name = ast.unparse(node.targets[0])
            if name not in wanted:
                continue
            if isinstance(call.func, ast.Name) and call.func.id in {"Message", "DurationMessage"}:
                english[name] = [
                    _text(call.args[1]),
                    *(_text(kw.value) for kw in call.keywords if kw.arg == "plural"),
                ]

    notices = [
        _text(arg)
        for fn in ast.walk(_module("guidance"))
        if isinstance(fn, ast.FunctionDef) and fn.name == "show_first_run"
        for call in ast.walk(fn)
        if isinstance(call, ast.Call) and ast.unparse(call.func) == "notice"
        for arg in call.args[:2]
    ]
    result = {}
    for key, names in pages.items():
        parts = [line for name in dict.fromkeys(names) for line in english[name]]
        if key == "welcome":
            parts.extend(notices)
        result["app.first-run." + key] = _section(*parts)
    return result


def _control_text(node: ast.AST) -> Iterator[str]:
    if isinstance(node, ast.IfExp):
        yield from _control_text(node.body)
        yield from _control_text(node.orelse)
    elif isinstance(node, ast.JoinedStr):
        yield "".join(
            "{" + ast.unparse(n.value) + "}" if isinstance(n, ast.FormattedValue) else _text(n)
            for n in node.values
        )
    elif ast.unparse(node) not in {"step.title", "step.body", "step.displayed_body()", "tool_tip"}:
        yield _text(node)


def _tour_controls() -> Iterator[str]:
    for call in ast.walk(_module("tour")):
        if not isinstance(call, ast.Call) or not call.args:
            continue
        name = ast.unparse(call.func).split(".")[-1]
        if name == "_button":
            yield _text(call.args[0])
            yield _text(call.args[3])
        elif name in {"QLabel", "QCheckBox", "setText", "setToolTip", "setAccessibleName"}:
            # Skip steps read per stop and the tooltip already read at each _button call.
            yield from _control_text(call.args[0])


def _tour_body(node: ast.AST) -> str:
    """Read the same English declaration as the tour without importing Qt."""
    match node:
        case ast.Attribute(ast.Attribute(ast.Name(module), name), "text") if module in (
            "messages_pages",
            "messages_help_routes",
        ):
            (source,) = (
                item.value.args[1]
                for item in _module(module).body
                if isinstance(item, ast.Assign)
                and ast.unparse(item.targets[0]) == name
                and isinstance(item.value, ast.Call)
                and ast.unparse(item.value.func) == "Message"
            )
            return _text(source)
        case _:
            return _text(node)


def _tour() -> dict[str, str]:
    source = _module("tour_steps")
    example = [
        _text(n.value)
        for n in source.body
        if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]).startswith("SAMPLE_MESSAGE_")
    ]
    definitions = [
        n.value
        for n in source.body
        if isinstance(n, ast.AnnAssign) and ast.unparse(n.target) == "TOUR_STEPS"
    ]
    if (
        len(definitions) != 1
        or not isinstance(definitions[0], ast.Tuple)
        or not definitions[0].elts
    ):
        raise ValueError("Expected the active TOUR_STEPS tuple")
    result: dict[str, str] = {}
    for step in definitions[0].elts:
        if not isinstance(step, ast.Call) or ast.unparse(step.func) != "TourStep":
            raise ValueError("Unexpected item in TOUR_STEPS")
        key, _, title = map(_text, step.args[:3])
        body = _tour_body(step.args[3])
        if "app.tour." + key in result:
            raise ValueError(f"Duplicate tour stop {key}")
        extras = [] if result else list(dict.fromkeys(_tour_controls()))
        if any(k.arg == "sample_message" and ast.literal_eval(k.value) for k in step.keywords):
            extras.extend(example)
        result["app.tour." + key] = _section(title, body, *extras)
    return result


def _data_block(block: ast.Call) -> str:
    kind = ast.unparse(block.func)
    if kind == "DocTable":
        labels, rows = map(ast.literal_eval, block.args)
        return "\n".join(
            "| " + " | ".join(row) + " |" for row in (labels, ["---"] * len(labels), *rows)
        )
    args = list(map(_text, block.args))
    match kind:
        case "DocHeading":
            anchor = _text(next(k.value for k in block.keywords if k.arg == "anchor"))
            return f'<a id="{anchor}"></a>\n\n**{args[0]}**'
        case "DocCallout":
            tone, title, text = args
            return f'<blockquote class="{tone}"><strong>{title}</strong><p>{text}</p></blockquote>'
        case "DocText":
            return args[0]
        case "bullets":
            return "\n".join("- " + text for text in args)
        case "steps":
            return "\n".join(f"{i}. {text}" for i, text in enumerate(args, 1))
        case "SettingsLink":
            tab, control, label = args
            return f"[{label}](settings/{tab}/{control})"
        case _:
            raise ValueError(f"Unknown Your data block {kind}")


def _your_data() -> str:
    (section,) = (
        node
        for node in ast.walk(_module("documentation_your_data"))
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "DocumentationSection"
    )
    parts = [_text(section.args[3]), *ast.literal_eval(section.args[4])]
    for field in section.keywords:
        if field.arg not in {"blocks", "settings_links"} or not isinstance(field.value, ast.Tuple):
            raise ValueError(f"Unknown Your data field {field.arg}")
        parts.extend(_data_block(block) for block in field.value.elts)
    return _section(_text(section.args[1]), *parts)


def program_pages() -> dict[str, dict[str, str]]:
    """Return the required in-app sections, separate from the offline guide articles."""
    return {
        "app/first-run": _setup(),
        "app/tour": _tour(),
        "app/your-data": {"app.your-data": _your_data()},
    }
