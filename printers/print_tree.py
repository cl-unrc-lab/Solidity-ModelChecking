from __future__ import annotations

import inspect
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple, Type

import rich_click as click
from rich.markup import escape
from rich.table import Table
from rich.tree import Tree

import wake.ir as ir
import wake.ir.types as ir_types
from wake.cli import SolidityName
from wake.printers import Printer, printer
from wake.utils import is_relative_to

# Properties already represented in tree structure / node header or massive raw payloads
_ALWAYS_EXCLUDED_PROPS: Set[str] = {
    "parent",
    "children",
    "source_unit",
    "source",
    "byte_location",
    "ast_tree_depth",
    "ast_node_id",
    "file_source",
    "ast_node",
    "compilation_info",
}

# Properties pointing up to enclosing ancestor nodes (cyclic unless formatted as ref)
_BACKREF_PROPS: Set[str] = {
    "statement",
    "declaration",
    "inline_assembly",
}

# Opt-in expensive or very verbose properties
_EXPENSIVE_PROPS: Set[str] = {
    "cfg",
    "references",
}

_CATEGORY_STYLES: Dict[str, str] = {
    "meta": "bold blue",
    "declarations": "bold cyan",
    "statements": "bold yellow",
    "expressions": "green",
    "type_names": "magenta",
    "yul": "bold red",
    "other": "white",
}

_MERMAID_CLASS_DEFS: Dict[str, str] = {
    "meta": "fill:#dbeafe,stroke:#2563eb,color:#1e3a8a",
    "declarations": "fill:#cffafe,stroke:#0891b2,color:#164e63",
    "statements": "fill:#fef9c3,stroke:#ca8a04,color:#713f12",
    "expressions": "fill:#dcfce7,stroke:#16a34a,color:#14532d",
    "type_names": "fill:#fae8ff,stroke:#c026d3,color:#701a75",
    "yul": "fill:#fee2e2,stroke:#dc2626,color:#7f1d1d",
    "hole": "fill:#f3f4f6,stroke:#9ca3af,stroke-dasharray: 4 4,color:#4b5563",
    "other": "fill:#f3f4f6,stroke:#6b7280,color:#1f2937",
}


def _mermaid_escape(text: str) -> str:
    """Escape text for safe inclusion inside double-quoted Mermaid flowchart labels."""
    return (
        text.replace("&", "&amp;")
        .replace('"', "&quot;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\r\n", " ")
        .replace("\n", " ")
        .replace("\r", " ")
    )


def _mermaid_edge_escape(text: str) -> str:
    return _mermaid_escape(text).replace("|", "/")


def discover_ir_catalog() -> Dict[str, Set[Type[ir.IrAbc]]]:
    """Programmatically discover all concrete IrAbc subclasses grouped by category."""
    catalog: Dict[str, Set[Type[ir.IrAbc]]] = defaultdict(set)
    stack: List[Type[ir.IrAbc]] = list(ir.IrAbc.__subclasses__())
    seen: Set[Type[ir.IrAbc]] = set()

    while stack:
        cls = stack.pop()
        if cls in seen:
            continue
        seen.add(cls)
        stack.extend(cls.__subclasses__())
        if cls.__name__.endswith("Abc") or inspect.isabstract(cls):
            continue
        parts = cls.__module__.split(".")
        category = (
            parts[2] if len(parts) >= 3 and parts[:2] == ["wake", "ir"] else "other"
        )
        catalog[category].add(cls)

    return dict(catalog)


@lru_cache(maxsize=256)
def _node_category(cls: Type[ir.IrAbc]) -> str:
    parts = cls.__module__.split(".")
    if len(parts) >= 3 and parts[:2] == ["wake", "ir"]:
        return parts[2]
    return "other"


@lru_cache(maxsize=256)
def _node_abc_bases(cls: Type[ir.IrAbc]) -> Tuple[str, ...]:
    return tuple(
        base.__name__
        for base in cls.__mro__[1:]
        if base is not object and base.__name__.endswith("Abc")
    )


@lru_cache(maxsize=256)
def _discover_class_properties(
    cls: Type[ir.IrAbc],
) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
    """Return (own_properties, inherited_properties) for an IR node class."""
    own: List[str] = []
    inherited: List[str] = []
    seen: Set[str] = set()

    for idx, base in enumerate(cls.__mro__):
        if base is object:
            break
        for name, descriptor in base.__dict__.items():
            if name.startswith("_") or name in seen:
                continue
            if isinstance(descriptor, property):
                seen.add(name)
                if idx == 0:
                    own.append(name)
                else:
                    inherited.append(name)

    return tuple(sorted(own)), tuple(sorted(inherited))


@lru_cache(maxsize=64)
def _discover_type_properties(cls: Type[ir_types.TypeAbc]) -> Tuple[str, ...]:
    props: List[str] = []
    seen: Set[str] = set()
    for base in cls.__mro__:
        if base is object:
            break
        for name, descriptor in base.__dict__.items():
            if name.startswith("_") or name in seen or name == "abi_type":
                continue
            if isinstance(descriptor, property):
                seen.add(name)
                props.append(name)
    return tuple(sorted(props))


def _safe_getattr(obj: Any, prop_name: str) -> Tuple[bool, Any]:
    try:
        return True, getattr(obj, prop_name)
    except Exception as exc:
        return False, f"<ERROR {type(exc).__name__}: {exc}>"


def _safe_source(node: ir.IrAbc) -> str:
    try:
        return node.source
    except UnicodeDecodeError:
        raw = getattr(node, "_source", b"")
        if isinstance(raw, (bytes, bytearray)):
            return raw.decode("utf-8", errors="replace")
        return ""
    except Exception:
        return ""


def _safe_line_col(
    source_unit: ir.SourceUnit, byte_offset: int
) -> Optional[Tuple[int, int]]:
    try:
        file_source = source_unit.file_source
        if not file_source or byte_offset < 0 or byte_offset > len(file_source):
            return None
        return source_unit.get_line_col_from_byte_offset(byte_offset)
    except Exception:
        return None


def _truncate_text(text: str, max_len: int) -> Tuple[str, bool]:
    clean = (
        text.replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", "↵")
        .replace("\t", " ")
    )
    if max_len > 0 and len(clean) > max_len:
        return clean[:max_len] + "...", True
    return clean, False


def _node_ref_dict(node: ir.IrAbc) -> Dict[str, Any]:
    ast_id = node.ast_node_id if isinstance(node, ir.SolidityAbc) else None
    name: Optional[str] = None
    canonical_name: Optional[str] = None

    if isinstance(node, ir.DeclarationAbc):
        ok_n, val_n = _safe_getattr(node, "name")
        if ok_n and isinstance(val_n, str):
            name = val_n
        ok_c, val_c = _safe_getattr(node, "canonical_name")
        if ok_c and isinstance(val_c, str):
            canonical_name = val_c
    elif hasattr(node, "name"):
        ok_n, val_n = _safe_getattr(node, "name")
        if ok_n and isinstance(val_n, str):
            name = val_n

    loc_str: Optional[str] = None
    try:
        su = node.source_unit
        start, _ = node.byte_location
        lc = _safe_line_col(su, start)
        if lc is not None:
            loc_str = f"{su.file.name}:{lc[0]}:{lc[1]}"
        else:
            loc_str = su.file.name
    except Exception:
        pass

    return {
        "ref_class": type(node).__name__,
        "ast_node_id": ast_id,
        "name": name,
        "canonical_name": canonical_name,
        "location": loc_str,
    }


def _node_ref_str(ref: Dict[str, Any]) -> str:
    parts = [ref["ref_class"]]
    label = ref.get("canonical_name") or ref.get("name")
    if label:
        parts.append(f"'{label}'")
    meta: List[str] = []
    if ref.get("ast_node_id") is not None:
        meta.append(f"#{ref['ast_node_id']}")
    if ref.get("location"):
        meta.append(ref["location"])
    if meta:
        parts.append(f"({', '.join(meta)})")
    return " ".join(parts)


def _format_ir_type(
    t: ir_types.TypeAbc, *, depth: int = 0, max_depth: int = 6
) -> Tuple[str, Dict[str, Any]]:
    """Safely format a wake.ir.types.TypeAbc without calling nonexistent type_string or crashing on abi_type."""
    cls_name = type(t).__name__
    if depth >= max_depth:
        return f"{cls_name}(...)", {"type_class": cls_name, "truncated": True}

    abi_type: Optional[str] = None
    try:
        abi_type = t.abi_type
    except NotImplementedError:
        abi_type = None
    except Exception:
        abi_type = None

    props_json: Dict[str, Any] = {}
    summary_parts: List[str] = []

    for prop_name in _discover_type_properties(type(t)):
        ok, val = _safe_getattr(t, prop_name)
        if not ok:
            props_json[prop_name] = val
            continue

        if isinstance(val, ir_types.TypeAbc):
            sub_str, sub_json = _format_ir_type(val, depth=depth + 1, max_depth=max_depth)
            props_json[prop_name] = sub_json
            summary_parts.append(f"{prop_name}={sub_str}")
        elif isinstance(val, ir.IrAbc):
            ref = _node_ref_dict(val)
            props_json[prop_name] = ref
            summary_parts.append(f"{prop_name}->{_node_ref_str(ref)}")
        elif isinstance(val, Enum):
            props_json[prop_name] = val.value
            summary_parts.append(f"{prop_name}={val.value}")
        elif isinstance(val, (tuple, list)):
            items_s: List[str] = []
            items_j: List[Any] = []
            for item in val:
                if isinstance(item, ir_types.TypeAbc):
                    s, j = _format_ir_type(item, depth=depth + 1, max_depth=max_depth)
                    items_s.append(s)
                    items_j.append(j)
                elif isinstance(item, ir.IrAbc):
                    r = _node_ref_dict(item)
                    items_s.append(_node_ref_str(r))
                    items_j.append(r)
                else:
                    items_s.append(repr(item))
                    items_j.append(item if isinstance(item, (str, int, float, bool, type(None))) else str(item))
            props_json[prop_name] = items_j
            if items_s:
                summary_parts.append(f"{prop_name}=[{', '.join(items_s)}]")
        elif isinstance(val, (bytes, bytearray)):
            hex_s = "0x" + bytes(val).hex()
            props_json[prop_name] = hex_s
            summary_parts.append(f"{prop_name}={hex_s}")
        elif isinstance(val, Path):
            props_json[prop_name] = str(val)
        elif isinstance(val, (str, int, float, bool)) or val is None:
            props_json[prop_name] = val
            if val is not None and val is not False:
                summary_parts.append(f"{prop_name}={val}")
        else:
            props_json[prop_name] = str(val)

    data: Dict[str, Any] = {
        "type_class": cls_name,
        "abi_type": abi_type,
        "properties": props_json,
    }
    if abi_type and not summary_parts:
        text = f"{cls_name}({abi_type})"
    elif summary_parts:
        text = f"{cls_name}({', '.join(summary_parts)})"
    else:
        text = cls_name
    return text, data


def _format_cfg_summary(cfg: Any) -> Tuple[str, Dict[str, Any]]:
    graph = cfg.graph
    nodes = list(graph.nodes)
    edges = list(graph.edges)
    unreachable: List[int] = []
    for n in nodes:
        try:
            if not cfg.is_reachable(cfg.start_node, n):
                unreachable.append(n.id)
        except Exception:
            pass
    data = {
        "nodes": len(nodes),
        "edges": len(edges),
        "start_node_id": cfg.start_node.id,
        "success_end_node_id": cfg.success_end_node.id,
        "revert_end_node_id": cfg.revert_end_node.id,
        "unreachable_node_ids": sorted(unreachable),
    }
    text = (
        f"CFG(nodes={data['nodes']}, edges={data['edges']}, "
        f"unreachable={len(unreachable)})"
    )
    return text, data


def _sort_key_for_any(item: Any) -> Tuple[str, str, int]:
    if isinstance(item, ir.IrAbc):
        ast_id = item.ast_node_id if isinstance(item, ir.SolidityAbc) else -1
        return (type(item).__name__, str(item.byte_location), ast_id)
    if isinstance(item, dict):
        return (
            str(item.get("ref_class", "")),
            str(item.get("location", "")),
            int(item.get("ast_node_id") or -1),
        )
    return (type(item).__name__, str(item), 0)


def _serialize_value(
    val: Any, *, truncate: int, depth: int = 0, max_depth: int = 4
) -> Tuple[str, Any]:
    """Serialize any IR property value into (cli_text, json_value) without recursive IR expansion."""
    if val is None:
        return "None", None
    if isinstance(val, Enum):
        enum_cls = type(val).__name__
        cli_s = f"{enum_cls}.{val.name}({val.value!r})"
        json_v = {"enum": enum_cls, "name": val.name, "value": val.value}
        return cli_s, json_v
    if isinstance(val, bool):
        return str(val), val
    if isinstance(val, (int, float)):
        return str(val), val
    if isinstance(val, str):
        short, _ = _truncate_text(val, truncate)
        return repr(short), short if truncate > 0 else val
    if isinstance(val, (bytes, bytearray)):
        hex_s = "0x" + bytes(val).hex()
        short, _ = _truncate_text(hex_s, truncate)
        return short, hex_s
    if isinstance(val, Path):
        return str(val), str(val)
    if isinstance(val, ir.IrAbc):
        ref = _node_ref_dict(val)
        return f"->{_node_ref_str(ref)}", ref
    if isinstance(val, ir_types.TypeAbc):
        return _format_ir_type(val)
    if isinstance(val, ir.ExternalReference):
        ok_r, ref_decl = _safe_getattr(val, "referenced_declaration")
        ref_val = _node_ref_dict(ref_decl) if ok_r and isinstance(ref_decl, ir.IrAbc) else ref_decl
        suffix_val = val.suffix.value if val.suffix is not None else None
        data = {
            "kind": "ExternalReference",
            "referenced_declaration": ref_val,
            "suffix": suffix_val,
            "value_size": val.value_size,
            "byte_location": list(val.byte_location),
        }
        ref_txt = _node_ref_str(ref_val) if isinstance(ref_val, dict) else str(ref_val)
        suffix_txt = f".{suffix_val}" if suffix_val else ""
        return f"ExtRef({ref_txt}{suffix_txt}, size={val.value_size})", data
    if isinstance(val, ir.IdentifierPathPart):
        ok_r, ref_decl = _safe_getattr(val, "referenced_declaration")
        ref_val = _node_ref_dict(ref_decl) if ok_r and isinstance(ref_decl, ir.IrAbc) else ref_decl
        data = {
            "kind": "IdentifierPathPart",
            "name": val.name,
            "byte_location": list(val.byte_location),
            "referenced_declaration": ref_val,
        }
        ref_txt = _node_ref_str(ref_val) if isinstance(ref_val, dict) else str(ref_val)
        return f"Part('{val.name}'->{ref_txt})", data
    # SymbolAlias in ImportDirective.symbol_aliases
    if hasattr(val, "foreign") and hasattr(val, "local") and not isinstance(val, dict):
        f_cli, f_json = _serialize_value(val.foreign, truncate=truncate, depth=depth + 1, max_depth=max_depth)
        local = val.local
        data = {"kind": "SymbolAlias", "foreign": f_json, "local": local}
        cli_s = f"{f_cli} as {local}" if local else f_cli
        return cli_s, data
    if isinstance(val, (tuple, list, set, frozenset)):
        if depth >= max_depth:
            return f"[{len(val)} items]", f"<{len(val)} items>"
        items: Sequence[Any]
        if isinstance(val, (set, frozenset)):
            items = sorted(val, key=_sort_key_for_any)
        else:
            items = list(val)
        cli_items: List[str] = []
        json_items: List[Any] = []
        for item in items:
            c, j = _serialize_value(item, truncate=truncate, depth=depth + 1, max_depth=max_depth)
            cli_items.append(c)
            json_items.append(j)
        if len(cli_items) > 6:
            cli_s = f"[{', '.join(cli_items[:6])}, ... (+{len(cli_items) - 6})]"
        else:
            cli_s = f"[{', '.join(cli_items)}]"
        return cli_s, json_items

    text = str(val)
    short, _ = _truncate_text(text, truncate)
    return short, short if truncate > 0 else text


def _is_empty_value(val: Any) -> bool:
    return val is None or (isinstance(val, (tuple, list, set, frozenset, dict)) and len(val) == 0)


@dataclass
class _TreeNode:
    ir_node: Optional[ir.IrAbc]
    edge_role: str
    depth: int
    is_hole: bool = False
    ir_class: str = ""
    category: str = "other"
    ir_bases: Tuple[str, ...] = ()
    ast_node_id: Optional[int] = None
    byte_location: Optional[Tuple[int, int]] = None
    start_lc: Optional[Tuple[int, int]] = None
    end_lc: Optional[Tuple[int, int]] = None
    source_snippet: Optional[str] = None
    source_byte_len: int = 0
    source_truncated: bool = False
    header_label: str = ""
    header_type: Optional[str] = None
    cli_attrs: List[Tuple[str, str, bool]] = field(default_factory=list)  # (key, text, is_error)
    json_attrs: Dict[str, Any] = field(default_factory=dict)
    type_details: Optional[Dict[str, Any]] = None
    property_errors: Dict[str, str] = field(default_factory=dict)
    children: List["_TreeNode"] = field(default_factory=list)


class PrintTreePrinter(Printer):
    _output_format: str
    _mermaid_direction: str
    _output_path: Optional[Path]
    _max_depth: Optional[int]
    _only_types: Set[str]
    _exclude_types: Set[str]
    _contracts: Set[str]
    _functions: Set[str]
    _target_files: Tuple[str, ...]
    _target_paths: Tuple[Path, ...]
    _show_source: bool
    _truncate: int
    _compact: bool
    _verbose: bool
    _order: str
    _include_imports: bool
    _show_cfg: bool
    _show_refs: bool
    _show_backrefs: bool
    _stats: bool

    def __init__(self) -> None:
        self._output_format = "tree"
        self._mermaid_direction = "TD"
        self._output_path = None
        self._max_depth = None
        self._only_types = set()
        self._exclude_types = set()
        self._contracts = set()
        self._functions = set()
        self._target_files = ()
        self._target_paths = ()
        self._show_source = True
        self._truncate = 60
        self._compact = False
        self._verbose = False
        self._order = "source"
        self._include_imports = False
        self._show_cfg = False
        self._show_refs = False
        self._show_backrefs = False
        self._stats = False

        self._source_units: Dict[Path, ir.SourceUnit] = {}
        self._visited_by_file: Dict[Path, Dict[int, ir.IrAbc]] = defaultdict(dict)
        self._visited_class_counts: Counter[str] = Counter()

    @property
    def visit_mode(self):
        if self._include_imports or self._target_paths or self._target_files:
            return "all"
        return "paths"

    def visit_source_unit(self, node: ir.SourceUnit) -> None:
        self._source_units[node.file] = node

    def visit_ir_abc(self, node: ir.IrAbc) -> None:
        self._visited_by_file[node.source_unit.file][id(node)] = node
        self._visited_class_counts[type(node).__name__] += 1

    # ------------------------------------------------------------------
    # Source unit selection & filtering helpers
    # ------------------------------------------------------------------
    def _resolve_target_path(self, raw_path: Path) -> Path:
        expanded = raw_path.expanduser()
        if expanded.is_absolute():
            return expanded.resolve()
        cwd_candidate = (Path.cwd() / expanded).resolve()
        if cwd_candidate.exists():
            return cwd_candidate
        root_candidate = (self.config.project_root_path / expanded).resolve()
        if root_candidate.exists():
            return root_candidate
        return cwd_candidate

    def _matches_target_file(self, su: ir.SourceUnit, target: str) -> bool:
        norm_target = target.strip().replace("\\", "/").lstrip("./").lower()
        if not norm_target:
            return False
        file_name = su.file.name.lower()
        file_stem = su.file.stem.lower()
        su_name = su.source_unit_name.replace("\\", "/").lower()
        file_posix = su.file.as_posix().lower()

        if norm_target in (file_name, file_stem, su_name):
            return True
        if "/" in norm_target and (
            su_name.endswith("/" + norm_target) or file_posix.endswith("/" + norm_target)
        ):
            return True
        return False

    def _collect_imported_paths(self, seed_units: Sequence[ir.SourceUnit]) -> Set[Path]:
        """Collect transitive imported file paths via imports_graph (edges: imported -> importing)."""
        seed_names: Set[str] = set()
        for su in seed_units:
            seed_names.update(su.source_unit_names)

        imported_paths: Set[Path] = {su.file for su in seed_units}
        visited_nodes: Set[str] = set(seed_names)
        stack: List[str] = [n for n in seed_names if n in self.imports_graph]

        while stack:
            cur = stack.pop()
            for pred in self.imports_graph.predecessors(cur):
                if pred not in visited_nodes:
                    visited_nodes.add(pred)
                    stack.append(pred)
                    p = self.imports_graph.nodes[pred].get("path")
                    if isinstance(p, Path):
                        imported_paths.add(p)

        return imported_paths

    def _select_source_units(self) -> Tuple[List[ir.SourceUnit], List[str]]:
        warnings: List[str] = []
        all_units = sorted(self._source_units.values(), key=lambda su: str(su.file))

        resolved_opt_paths: List[Path] = []
        for raw_path in self._target_paths:
            resolved = self._resolve_target_path(raw_path)
            resolved_opt_paths.append(resolved)
            if not resolved.exists():
                warnings.append(
                    f"La ruta especificada con --path '{raw_path}' (resuelta a '{resolved}') no existe."
                )

        effective_paths: List[Path] = [*self.paths, *resolved_opt_paths]

        # Warn if any requested path falls under solc exclude_paths
        exclude_paths = self.config.compiler.solc.exclude_paths
        for req_path in effective_paths:
            if any(is_relative_to(req_path, ex) for ex in exclude_paths):
                warnings.append(
                    f"La ruta '{req_path}' está dentro de exclude_paths de Wake y no fue compilada "
                    f"(para incluirla: wake print --no-artifacts --exclude-path venv print-tree --path {req_path})."
                )

        # Warn if imports_graph contains files absent from build.source_units (e.g. compilation error)
        built_paths = set(self.build.source_units.keys())
        for _, data in self.imports_graph.nodes(data=True):
            p = data.get("path")
            if isinstance(p, Path) and p not in built_paths:
                warnings.append(
                    f"El archivo '{p}' figura en imports_graph pero no produjo IR en build.source_units."
                )

        has_scope_filter = bool(effective_paths or self._target_files)
        if not has_scope_filter:
            return all_units, warnings

        selected = all_units
        if effective_paths:
            selected = [
                su
                for su in selected
                if any(
                    su.file == req or is_relative_to(su.file, req)
                    for req in effective_paths
                )
            ]

        if self._target_files:
            selected = [
                su
                for su in selected
                if any(self._matches_target_file(su, f) for f in self._target_files)
            ]

        if self._include_imports and selected:
            imported_paths = self._collect_imported_paths(selected)
            selected = [su for su in all_units if su.file in imported_paths]

        if not selected and all_units:
            available = ", ".join(su.source_unit_name for su in all_units)
            warnings.append(
                f"Ningún archivo compilado coincidió con los filtros indicados. Disponibles: {available}"
            )

        return selected, warnings

    def _matches_contract(self, node: ir.IrAbc) -> bool:
        if not self._contracts:
            return True
        return (
            isinstance(node, ir.ContractDefinition)
            and node.name.lower() in self._contracts
        )

    def _matches_function(self, node: ir.IrAbc) -> bool:
        if not self._functions:
            return True
        if not isinstance(node, (ir.FunctionDefinition, ir.ModifierDefinition)):
            return False
        if node.name.lower() in self._functions:
            return True
        ok, cname = _safe_getattr(node, "canonical_name")
        return ok and isinstance(cname, str) and cname.lower() in self._functions

    # ------------------------------------------------------------------
    # Child role inference, sorting, and hole detection
    # ------------------------------------------------------------------
    def _inspect_children_and_roles(
        self, node: ir.IrAbc
    ) -> Tuple[List[Tuple[Optional[ir.IrAbc], str, bool]], Set[str]]:
        """Return ordered list of (child_or_none, edge_role, is_hole) and set of structural property names."""
        direct_children = list(node.children)
        direct_ids = {id(c) for c in direct_children}

        role_map: Dict[int, str] = {}
        structural_props: Set[str] = set()

        own_props, inherited_props = _discover_class_properties(type(node))
        for prop_name in (*own_props, *inherited_props):
            if (
                prop_name in _ALWAYS_EXCLUDED_PROPS
                or prop_name in _BACKREF_PROPS
                or prop_name in _EXPENSIVE_PROPS
            ):
                continue
            ok, val = _safe_getattr(node, prop_name)
            if not ok or val is None:
                continue
            if isinstance(val, ir.IrAbc):
                if id(val) in direct_ids:
                    role_map.setdefault(id(val), prop_name)
                    structural_props.add(prop_name)
            elif isinstance(val, (tuple, list)):
                matched_any = False
                for idx, item in enumerate(val):
                    if isinstance(item, ir.IrAbc) and id(item) in direct_ids:
                        role_map.setdefault(id(item), prop_name)
                        matched_any = True
                if matched_any:
                    structural_props.add(prop_name)

        # Handle explicit tuple holes (None entries in TupleExpression.components or VariableDeclarationStatement.declarations)
        if isinstance(node, ir.TupleExpression) and any(
            c is None for c in node.components
        ):
            structural_props.add("components")
            ordered: List[Tuple[Optional[ir.IrAbc], str, bool]] = []
            for idx, comp in enumerate(node.components):
                if comp is None:
                    ordered.append((None, f"components[{idx}]", True))
                else:
                    ordered.append((comp, f"components[{idx}]", False))
            return ordered, structural_props

        if isinstance(node, ir.VariableDeclarationStatement) and any(
            d is None for d in node.declarations
        ):
            structural_props.add("declarations")
            ordered = []
            for idx, decl in enumerate(node.declarations):
                if decl is None:
                    ordered.append((None, f"declarations[{idx}]", True))
                else:
                    ordered.append((decl, f"declarations[{idx}]", False))
            if node.initial_value is not None:
                ordered.append((node.initial_value, "initial_value", False))
            return ordered, structural_props

        # Standard ordering: by byte_location (--order source) or native node.children (--order ir)
        indexed = list(enumerate(direct_children))
        if self._order == "source":
            def _sort_key(pair: Tuple[int, ir.IrAbc]) -> Tuple[int, int, int, int]:
                orig_idx, child = pair
                start, end = child.byte_location
                # StructuredDocumentation precedes its parent declaration in source; keep first under parent
                doc_rank = -1 if isinstance(child, ir.StructuredDocumentation) else 0
                return (doc_rank, start, end, orig_idx)

            indexed.sort(key=_sort_key)

        result = [
            (child, role_map.get(id(child), "child"), False) for _, child in indexed
        ]
        return result, structural_props

    # ------------------------------------------------------------------
    # Reflection-based node population
    # ------------------------------------------------------------------
    def _populate_node_data(
        self, wrapper: _TreeNode, structural_props: Set[str]
    ) -> None:
        node = wrapper.ir_node
        if node is None:
            wrapper.ir_class = "<None>"
            wrapper.category = "other"
            return

        cls = type(node)
        wrapper.ir_class = cls.__name__
        wrapper.category = _node_category(cls)
        wrapper.ir_bases = _node_abc_bases(cls)
        wrapper.ast_node_id = (
            node.ast_node_id if isinstance(node, ir.SolidityAbc) else None
        )

        # Location
        try:
            start, end = node.byte_location
            wrapper.byte_location = (start, end)
            su = node.source_unit
            wrapper.start_lc = _safe_line_col(su, start)
            wrapper.end_lc = _safe_line_col(su, end)
        except Exception:
            pass

        # Source snippet
        raw_src = _safe_source(node)
        wrapper.source_byte_len = len(raw_src.encode("utf-8", errors="replace"))
        if self._show_source:
            snippet, truncated = _truncate_text(raw_src, self._truncate)
            wrapper.source_snippet = snippet
            wrapper.source_truncated = truncated

        # Header label & type
        if isinstance(node, ir.SourceUnit):
            wrapper.header_label = node.source_unit_name
        elif isinstance(node, ir.DeclarationAbc):
            ok_n, val_n = _safe_getattr(node, "name")
            if ok_n and isinstance(val_n, str) and val_n:
                wrapper.header_label = val_n
        elif isinstance(node, (ir.Identifier, ir.IdentifierPath, ir.YulIdentifier, ir.YulTypedName, ir.YulFunctionDefinition)):
            ok_n, val_n = _safe_getattr(node, "name")
            if ok_n and isinstance(val_n, str) and val_n:
                wrapper.header_label = val_n
        elif isinstance(node, ir.MemberAccess):
            wrapper.header_label = f".{node.member_name}"
        elif isinstance(node, ir.ElementaryTypeName):
            wrapper.header_label = node.name
        elif isinstance(node, ir.Literal):
            ok_v, val_v = _safe_getattr(node, "value")
            if ok_v and val_v is not None:
                short_v, _ = _truncate_text(str(val_v), min(self._truncate or 30, 30))
                wrapper.header_label = repr(short_v)

        if isinstance(node, (ir.ExpressionAbc, ir.TypeNameAbc, ir.VariableDeclaration)):
            ok_ts, ts = _safe_getattr(node, "type_string")
            if ok_ts and isinstance(ts, str):
                wrapper.header_type = ts

        # Reflection over public properties (own first, then inherited)
        own_props, inherited_props = _discover_class_properties(cls)
        for prop_name in (*own_props, *inherited_props):
            if prop_name in _ALWAYS_EXCLUDED_PROPS or prop_name in structural_props:
                continue
            if prop_name in _BACKREF_PROPS and not self._show_backrefs:
                continue
            if prop_name == "cfg" and not self._show_cfg:
                continue
            if prop_name == "references" and not self._show_refs:
                continue

            # Guard cfg on unimplemented functions/modifiers
            if prop_name == "cfg" and isinstance(
                node, (ir.FunctionDefinition, ir.ModifierDefinition)
            ):
                if not node.implemented:
                    if self._verbose or self._output_format == "json":
                        wrapper.json_attrs["cfg"] = None
                        if self._verbose:
                            wrapper.cli_attrs.append(("cfg", "None (unimplemented)", False))
                    continue

            ok, val = _safe_getattr(node, prop_name)
            if not ok:
                wrapper.property_errors[prop_name] = str(val)
                wrapper.cli_attrs.append((prop_name, str(val), True))
                wrapper.json_attrs[prop_name] = None
                continue

            if prop_name == "cfg":
                try:
                    cli_s, json_v = _format_cfg_summary(val)
                except Exception as exc:
                    err = f"<ERROR {type(exc).__name__}: {exc}>"
                    wrapper.property_errors[prop_name] = err
                    wrapper.cli_attrs.append((prop_name, err, True))
                    continue
                wrapper.cli_attrs.append((prop_name, cli_s, False))
                wrapper.json_attrs[prop_name] = json_v
                continue

            if prop_name == "type" and isinstance(val, ir_types.TypeAbc):
                cli_s, json_v = _format_ir_type(val)
                wrapper.type_details = json_v
                wrapper.json_attrs[prop_name] = json_v
                if self._verbose:
                    wrapper.cli_attrs.append((prop_name, cli_s, False))
                continue

            cli_s, json_v = _serialize_value(val, truncate=self._truncate)
            wrapper.json_attrs[prop_name] = json_v

            if not self._verbose and _is_empty_value(val):
                # Keep explicit None for ModifierInvocation.arguments / InheritanceSpecifier.arguments
                if not (
                    prop_name == "arguments"
                    and isinstance(node, (ir.ModifierInvocation, ir.InheritanceSpecifier))
                ):
                    continue
            # Avoid duplicating header name/type_string in non-verbose CLI line
            if not self._verbose and prop_name == "type_string" and wrapper.header_type:
                continue
            if not self._verbose and prop_name == "name" and wrapper.header_label == val:
                continue

            wrapper.cli_attrs.append((prop_name, cli_s, False))

    # ------------------------------------------------------------------
    # Iterative tree construction & filtering (explicit stacks, no recursion)
    # ------------------------------------------------------------------
    def _build_tree_iterative(
        self, source_unit: ir.SourceUnit
    ) -> Tuple[_TreeNode, Set[int]]:
        root = _TreeNode(ir_node=source_unit, edge_role="root", depth=0)
        walked_ids: Set[int] = {id(source_unit)}
        seen_ids: Set[int] = {id(source_unit)}

        # Stack items: (TreeNode, inside_contract_scope, inside_function_scope)
        init_in_contract = not bool(self._contracts)
        init_in_function = not bool(self._functions)
        stack: List[Tuple[_TreeNode, bool, bool]] = [
            (root, init_in_contract, init_in_function)
        ]

        while stack:
            current, in_contract, in_function = stack.pop()
            node = current.ir_node
            if node is None:
                continue

            children_spec, structural_props = self._inspect_children_and_roles(node)
            self._populate_node_data(current, structural_props)

            if self._max_depth is not None and current.depth >= self._max_depth:
                continue

            child_wrappers: List[Tuple[_TreeNode, bool, bool]] = []
            for child, role, is_hole in children_spec:
                if is_hole or child is None:
                    hole = _TreeNode(
                        ir_node=None,
                        edge_role=role,
                        depth=current.depth + 1,
                        is_hole=True,
                        ir_class="<None (hole)>",
                    )
                    current.children.append(hole)
                    continue

                if type(child).__name__.lower() in self._exclude_types:
                    continue

                if id(child) in seen_ids:
                    continue

                # Contract filter: at SourceUnit level only descend into matching ContractDefinitions
                next_in_contract = in_contract
                if not in_contract:
                    if isinstance(child, ir.ContractDefinition):
                        if not self._matches_contract(child):
                            continue
                        next_in_contract = True
                    else:
                        continue

                # Function/modifier filter: descend into ContractDefinition containers and matching Function/Modifier
                next_in_function = in_function
                if not in_function:
                    if isinstance(child, (ir.FunctionDefinition, ir.ModifierDefinition)):
                        if not self._matches_function(child):
                            continue
                        next_in_function = True
                    elif isinstance(child, ir.ContractDefinition):
                        next_in_function = False
                    else:
                        continue

                seen_ids.add(id(child))
                walked_ids.add(id(child))
                wrapper = _TreeNode(
                    ir_node=child,
                    edge_role=role,
                    depth=current.depth + 1,
                )
                current.children.append(wrapper)
                child_wrappers.append((wrapper, next_in_contract, next_in_function))

            # Push in reverse order for pre-order traversal
            for item in reversed(child_wrappers):
                stack.append(item)

        # If --function filter was active, prune ContractDefinitions with no matched functions
        if self._functions:
            self._prune_empty_containers_iterative(root)

        # If --only filter was active, prune branches that do not contain any matching class
        if self._only_types:
            self._prune_by_only_types_iterative(root)

        return root, walked_ids

    def _prune_empty_containers_iterative(self, root: _TreeNode) -> None:
        """Remove ContractDefinition branches that contain no matched Function/Modifier (iterative post-order)."""
        stack: List[Tuple[_TreeNode, bool]] = [(root, False)]
        keep_map: Dict[int, bool] = {}

        while stack:
            node, visited = stack.pop()
            if not visited:
                stack.append((node, True))
                for ch in node.children:
                    stack.append((ch, False))
            else:
                node.children = [ch for ch in node.children if keep_map.get(id(ch), True)]
                if node.ir_node is not None and isinstance(
                    node.ir_node, ir.ContractDefinition
                ):
                    keep_map[id(node)] = len(node.children) > 0
                else:
                    keep_map[id(node)] = True

    def _prune_by_only_types_iterative(self, root: _TreeNode) -> None:
        """Keep only branches that contain at least one node matching --only (iterative post-order)."""
        stack: List[Tuple[_TreeNode, bool]] = [(root, False)]
        keep_map: Dict[int, bool] = {}

        while stack:
            node, visited = stack.pop()
            if not visited:
                stack.append((node, True))
                for ch in node.children:
                    stack.append((ch, False))
            else:
                node.children = [ch for ch in node.children if keep_map.get(id(ch), False)]
                self_matches = (
                    not node.is_hole and node.ir_class.lower() in self._only_types
                )
                keep_map[id(node)] = self_matches or len(node.children) > 0

    def _count_tree_nodes_iterative(self, root: _TreeNode) -> Tuple[int, Counter[str]]:
        total = 0
        counts: Counter[str] = Counter()
        stack: List[_TreeNode] = [root]
        while stack:
            cur = stack.pop()
            if not cur.is_hole and cur.ir_node is not None:
                total += 1
                counts[cur.ir_class] += 1
            for ch in cur.children:
                stack.append(ch)
        return total, counts

    # ------------------------------------------------------------------
    # Rich CLI rendering (iterative stack-based)
    # ------------------------------------------------------------------
    def _format_rich_label(self, node: _TreeNode) -> str:
        if node.is_hole:
            return f"[dim][{escape(node.edge_role)}] <None (hole)>[/dim]"

        style = _CATEGORY_STYLES.get(node.category, "white")
        role_prefix = (
            f"[dim]\\[{escape(node.edge_role)}][/dim] "
            if node.edge_role != "root"
            else ""
        )

        cls_text = escape(node.ir_class)
        if node.ir_node is not None:
            try:
                link = self.generate_link(node.ir_node)
                cls_part = f"[{style}][link={link}]{cls_text}[/link][/{style}]"
            except Exception:
                cls_part = f"[{style}]{cls_text}[/{style}]"
        else:
            cls_part = f"[{style}]{cls_text}[/{style}]"

        id_part = (
            f" [bright_black]#{node.ast_node_id}[/bright_black]"
            if node.ast_node_id is not None
            else " [bright_black]#yul[/bright_black]"
        )

        loc_part = ""
        if node.start_lc is not None and node.end_lc is not None:
            loc_part = (
                f" [bright_black]L{node.start_lc[0]}:{node.start_lc[1]}"
                f"-L{node.end_lc[0]}:{node.end_lc[1]}[/bright_black]"
            )
        elif node.byte_location is not None:
            loc_part = f" [bright_black]@{node.byte_location[0]}:{node.byte_location[1]}[/bright_black]"

        name_part = (
            f" [bold white]{escape(node.header_label)}[/bold white]"
            if node.header_label
            else ""
        )
        type_part = (
            f" [magenta]: {escape(node.header_type)}[/magenta]"
            if node.header_type
            else ""
        )

        header = f"{role_prefix}{cls_part}{id_part}{loc_part}{name_part}{type_part}"
        if self._compact:
            return header

        attr_parts: List[str] = []
        for k, v, is_err in node.cli_attrs:
            if is_err:
                attr_parts.append(f"[bold red]{escape(k)}={escape(v)}[/bold red]")
            else:
                attr_parts.append(f"[dim]{escape(k)}=[/dim]{escape(v)}")

        if self._show_source and node.source_snippet is not None:
            attr_parts.append(f"[dim]src=[/dim][italic]\"{escape(node.source_snippet)}\"[/italic]")

        if not attr_parts:
            return header

        if self._verbose:
            detail_lines = "\n".join(f"  {p}" for p in attr_parts)
            return f"{header}\n{detail_lines}"

        return f"{header}\n  " + " [dim]·[/dim] ".join(attr_parts)

    def _render_rich_tree_iterative(self, root: _TreeNode) -> Tree:
        rich_root = Tree(self._format_rich_label(root))
        stack: List[Tuple[_TreeNode, Tree]] = [(root, rich_root)]

        while stack:
            cur_node, cur_tree = stack.pop()
            child_pairs: List[Tuple[_TreeNode, Tree]] = []
            for child in cur_node.children:
                branch = cur_tree.add(self._format_rich_label(child))
                child_pairs.append((child, branch))
            for pair in reversed(child_pairs):
                stack.append(pair)

        return rich_root

    # ------------------------------------------------------------------
    # JSON serialization (iterative stack-based)
    # ------------------------------------------------------------------
    def _tree_to_json_iterative(self, root: _TreeNode) -> Dict[str, Any]:
        def _make_dict(n: _TreeNode) -> Dict[str, Any]:
            if n.is_hole:
                return {
                    "ir_class": None,
                    "is_hole": True,
                    "edge_role": n.edge_role,
                    "depth": n.depth,
                }
            loc: Dict[str, Any] = {
                "byte_location": list(n.byte_location) if n.byte_location else None,
                "start": {"line": n.start_lc[0], "col": n.start_lc[1]} if n.start_lc else None,
                "end": {"line": n.end_lc[0], "col": n.end_lc[1]} if n.end_lc else None,
            }
            payload: Dict[str, Any] = {
                "ir_class": n.ir_class,
                "category": n.category,
                "ir_bases": list(n.ir_bases),
                "ast_node_id": n.ast_node_id,
                "depth": n.depth,
                "edge_role": n.edge_role,
                "location": loc,
                "source_snippet": n.source_snippet,
                "source_byte_len": n.source_byte_len,
                "source_truncated": n.source_truncated,
                "attributes": n.json_attrs,
                "type_details": n.type_details,
                "property_errors": n.property_errors,
                "children": [],
            }
            return payload

        root_dict = _make_dict(root)
        stack: List[Tuple[_TreeNode, Dict[str, Any]]] = [(root, root_dict)]

        while stack:
            cur_node, cur_dict = stack.pop()
            pairs: List[Tuple[_TreeNode, Dict[str, Any]]] = []
            for ch in cur_node.children:
                ch_dict = _make_dict(ch)
                cur_dict["children"].append(ch_dict)
                pairs.append((ch, ch_dict))
            for pair in reversed(pairs):
                stack.append(pair)

        return root_dict

    # ------------------------------------------------------------------
    # Mermaid flowchart rendering (iterative stack-based)
    # ------------------------------------------------------------------
    def _format_mermaid_label(self, node: _TreeNode) -> str:
        if node.is_hole:
            return _mermaid_escape("<None (hole)>")

        id_part = f" #{node.ast_node_id}" if node.ast_node_id is not None else " #yul"
        header = f"{node.ir_class}{id_part}"
        if node.header_label:
            header += f" {node.header_label}"
        if node.header_type:
            header += f" : {node.header_type}"

        lines: List[str] = [_mermaid_escape(header)]

        if node.start_lc is not None and node.end_lc is not None:
            lines.append(
                f"L{node.start_lc[0]}:{node.start_lc[1]}-L{node.end_lc[0]}:{node.end_lc[1]}"
            )

        if self._compact:
            return "<br/>".join(lines)

        if self._verbose:
            for k, v, _ in node.cli_attrs:
                lines.append(_mermaid_escape(f"{k}={v}"))
        elif node.cli_attrs:
            # Show compact attributes wrapped in short lines to keep Mermaid boxes readable
            max_attrs = 4
            shown = node.cli_attrs[:max_attrs]
            for k, v, _ in shown:
                short_v, _ = _truncate_text(v, min(self._truncate or 40, 40))
                lines.append(_mermaid_escape(f"{k}={short_v}"))
            if len(node.cli_attrs) > max_attrs:
                lines.append(f"... (+{len(node.cli_attrs) - max_attrs} attrs)")

        if self._show_source and node.source_snippet is not None:
            short_src, _ = _truncate_text(
                node.source_snippet, min(self._truncate or 40, 40)
            )
            lines.append(_mermaid_escape(f'src="{short_src}"'))

        return "<br/>".join(lines)

    def _render_mermaid_iterative(
        self, rendered_units: List[Tuple[ir.SourceUnit, _TreeNode, Dict[str, Any]]]
    ) -> Tuple[str, int]:
        """Translate one or more IR trees to a valid Mermaid flowchart using explicit stacks."""
        lines: List[str] = [f"flowchart {self._mermaid_direction}"]
        category_nodes: Dict[str, List[str]] = defaultdict(list)
        node_counter = 0
        use_subgraphs = len(rendered_units) > 1

        for su_idx, (su, root, _) in enumerate(rendered_units):
            indent = "    " if use_subgraphs else "  "
            if use_subgraphs:
                su_label = _mermaid_escape(su.source_unit_name)
                lines.append(f'  subgraph su_{su_idx} ["{su_label}"]')

            # Stack items: (_TreeNode, parent_mermaid_id_or_None)
            stack: List[Tuple[_TreeNode, Optional[str]]] = [(root, None)]
            while stack:
                cur, parent_mid = stack.pop()
                mid = f"n{node_counter}"
                node_counter += 1

                label = self._format_mermaid_label(cur)
                if cur.is_hole:
                    lines.append(f'{indent}{mid}(["{label}"])')
                    category_nodes["hole"].append(mid)
                else:
                    lines.append(f'{indent}{mid}["{label}"]')
                    cat = cur.category if cur.category in _MERMAID_CLASS_DEFS else "other"
                    category_nodes[cat].append(mid)

                if parent_mid is not None:
                    edge_label = _mermaid_edge_escape(cur.edge_role)
                    lines.append(f'{indent}{parent_mid} -->|"{edge_label}"| {mid}')

                for ch in reversed(cur.children):
                    stack.append((ch, mid))

            if use_subgraphs:
                lines.append("  end")

        if category_nodes:
            lines.append("")
            for cat in sorted(category_nodes.keys()):
                style = _MERMAID_CLASS_DEFS.get(cat, _MERMAID_CLASS_DEFS["other"])
                lines.append(f"  classDef {cat} {style}")
            for cat in sorted(category_nodes.keys()):
                ids_csv = ",".join(category_nodes[cat])
                lines.append(f"  class {ids_csv} {cat}")

        return "\n".join(lines), node_counter

    # ------------------------------------------------------------------
    # Stats table
    # ------------------------------------------------------------------
    def _print_stats_table(
        self,
        catalog: Dict[str, Set[Type[ir.IrAbc]]],
        observed_counts: Counter[str],
        total_visited: int,
        total_printed: int,
        missing_from_children: int,
    ) -> None:
        all_concrete = {cls.__name__ for classes in catalog.values() for cls in classes}
        table = Table(title="Resumen de nodos IR (print-tree)")
        table.add_column("Categoría", style="bold")
        table.add_column("Clase IR")
        table.add_column("Cantidad", justify="right")

        for category in sorted(catalog.keys()):
            style = _CATEGORY_STYLES.get(category, "white")
            for cls in sorted(catalog[category], key=lambda c: c.__name__):
                cnt = observed_counts.get(cls.__name__, 0)
                if cnt > 0:
                    table.add_row(
                        f"[{style}]{category}[/{style}]", cls.__name__, str(cnt)
                    )

        self.console.print(table)
        self.console.print(
            f"[bold]Clases IR observadas:[/bold] {len(observed_counts)} / {len(all_concrete)}  |  "
            f"[bold]Nodos impresos:[/bold] {total_printed}  |  "
            f"[bold]Nodos visitados (visit_ir_abc):[/bold] {total_visited}  |  "
            f"[bold]Omitidos por children:[/bold] {missing_from_children}"
        )

    # ------------------------------------------------------------------
    # Main print entry point
    # ------------------------------------------------------------------
    def print(self) -> None:
        catalog = discover_ir_catalog()
        all_concrete_names = sorted(
            cls.__name__ for classes in catalog.values() for cls in classes
        )
        selected_units, warnings = self._select_source_units()

        is_filtered = bool(
            self._contracts
            or self._functions
            or self._only_types
            or self._exclude_types
            or self._max_depth is not None
        )

        rendered_units: List[Tuple[ir.SourceUnit, _TreeNode, Dict[str, Any]]] = []
        total_visited = 0
        total_printed = 0
        total_missing = 0
        observed_counts: Counter[str] = Counter()

        for su in selected_units:
            root, walked_ids = self._build_tree_iterative(su)
            printed_count, unit_counts = self._count_tree_nodes_iterative(root)
            visited_map = self._visited_by_file.get(su.file, {})
            visited_ids = set(visited_map.keys())

            missing_refs: List[Dict[str, Any]] = []
            if not is_filtered:
                missing_ids = visited_ids - walked_ids
                for mid in missing_ids:
                    missing_refs.append(_node_ref_dict(visited_map[mid]))
                total_missing += len(missing_ids)

            integrity = {
                "visited_count": len(visited_ids),
                "walked_count": len(walked_ids),
                "printed_count": printed_count,
                "filtered": is_filtered,
                "missing_from_children": missing_refs,
            }
            total_visited += len(visited_ids)
            total_printed += printed_count
            observed_counts.update(unit_counts)
            rendered_units.append((su, root, integrity))

        if self._output_format == "json":
            solc_versions = sorted(
                {
                    str(v)
                    for v in self.build_info.target_solidity_versions.values()
                    if v is not None
                }
            )
            payload: Dict[str, Any] = {
                "schema_version": "1.0",
                "metadata": {
                    "wake_version": self.build_info.wake_version,
                    "solc_versions": solc_versions,
                    "total_ir_concrete_classes": len(all_concrete_names),
                    "order": self._order,
                    "truncate": self._truncate,
                    "filters": {
                        "paths": [str(p) for p in self.paths],
                        "target_paths": [str(p) for p in self._target_paths],
                        "files": list(self._target_files),
                        "contracts": sorted(self._contracts),
                        "functions": sorted(self._functions),
                        "max_depth": self._max_depth,
                        "only": sorted(self._only_types),
                        "exclude": sorted(self._exclude_types),
                        "include_imports": self._include_imports,
                    },
                },
                "warnings": warnings,
                "source_units": [
                    {
                        "file": str(su.file),
                        "source_unit_name": su.source_unit_name,
                        "integrity": integrity,
                        "root": self._tree_to_json_iterative(root),
                    }
                    for su, root, integrity in rendered_units
                ],
            }
            if self._stats:
                missing_classes = [
                    c for c in all_concrete_names if c not in observed_counts
                ]
                payload["stats"] = {
                    "total_concrete_classes": len(all_concrete_names),
                    "observed_class_count": len(observed_counts),
                    "observed_classes": dict(sorted(observed_counts.items())),
                    "missing_classes": missing_classes,
                    "total_visited": total_visited,
                    "total_printed": total_printed,
                    "total_missing_from_children": total_missing,
                }

            json_text = json.dumps(payload, indent=2, ensure_ascii=False)
            if self._output_path is not None:
                self._output_path.parent.mkdir(parents=True, exist_ok=True)
                self._output_path.write_text(json_text + "\n", encoding="utf-8")
                self.console.print(
                    f"[green]JSON generado con éxito:[/green] {self._output_path}"
                )
            else:
                sys.stdout.write(json_text + "\n")
                sys.stdout.flush()
            return

        if self._output_format == "mermaid":
            mermaid_text, total_mmd_nodes = self._render_mermaid_iterative(
                rendered_units
            )
            header_comments: List[str] = []
            for w in warnings:
                header_comments.append(f"%% Aviso: {w}")
            if total_mmd_nodes > 300:
                header_comments.append(
                    f"%% Aviso: el diagrama contiene {total_mmd_nodes} nodos; "
                    "algunos visores Mermaid limitan maxTextSize (usa -f, -c, --max-depth o --compact)."
                )
            if self._stats:
                header_comments.append(
                    f"%% Stats: clases={len(observed_counts)}/{len(all_concrete_names)}, "
                    f"impresos={total_printed}, visitados={total_visited}, omitidos={total_missing}"
                )

            full_mermaid = (
                "\n".join(header_comments) + "\n" + mermaid_text
                if header_comments
                else mermaid_text
            )

            if self._output_path is not None:
                self._output_path.parent.mkdir(parents=True, exist_ok=True)
                if self._output_path.suffix.lower() == ".md":
                    content = f"```mermaid\n{full_mermaid}\n```\n"
                else:
                    content = full_mermaid + "\n"
                self._output_path.write_text(content, encoding="utf-8")
                self.console.print(
                    f"[green]Mermaid generado con éxito:[/green] {self._output_path} ({total_mmd_nodes} nodos)"
                )
                if total_mmd_nodes > 300:
                    self.console.print(
                        f"[yellow]Aviso:[/yellow] {total_mmd_nodes} nodos pueden superar el límite visual de algunos renderizadores Mermaid; "
                        "podés acotarlo con `-f`, `-c`, `--max-depth` o `--compact`."
                    )
            else:
                sys.stdout.write(full_mermaid + "\n")
                sys.stdout.flush()
            return

        # Rich CLI output (default)
        for w in warnings:
            self.console.print(f"[yellow]Aviso:[/yellow] {escape(w)}")

        if not rendered_units:
            self.console.print("[yellow]No se encontraron SourceUnits para imprimir.[/yellow]")
            return

        for su, root, integrity in rendered_units:
            tree = self._render_rich_tree_iterative(root)
            self.console.print(tree)
            if integrity["missing_from_children"]:
                self.console.print(
                    f"[bold red]Advertencia de integridad ({su.source_unit_name}):[/bold red] "
                    f"{len(integrity['missing_from_children'])} nodo(s) visitados no alcanzados vía children."
                )

        if self._stats:
            self._print_stats_table(
                catalog, observed_counts, total_visited, total_printed, total_missing
            )

    @printer.command(name="print-tree")
    @click.option(
        "--format",
        "output_format",
        type=click.Choice(["tree", "json", "mermaid"], case_sensitive=False),
        default="tree",
        help="Formato de salida: árbol Rich en CLI (default), JSON o Mermaid.",
    )
    @click.option(
        "--mermaid-direction",
        type=click.Choice(["TD", "TB", "LR", "RL", "BT"], case_sensitive=False),
        default="TD",
        help="Dirección del diagrama Mermaid cuando --format mermaid (TD, TB, LR, RL, BT).",
    )
    @click.option(
        "-o",
        "--output",
        "output_path",
        type=click.Path(dir_okay=False, path_type=Path),
        default=None,
        help="Archivo de salida para JSON o Mermaid (si termina en .md envuelve en bloque ```mermaid).",
    )
    @click.option(
        "--max-depth",
        type=click.IntRange(min=0),
        default=None,
        help="Profundidad máxima del árbol a mostrar.",
    )
    @click.option(
        "--only",
        "only_types",
        multiple=True,
        type=str,
        help="Mostrar solo ramas que contengan estas clases IR (ej. FunctionCall).",
    )
    @click.option(
        "--exclude",
        "exclude_types",
        multiple=True,
        type=str,
        help="Omitir estas clases IR y sus subárboles (ej. StructuredDocumentation).",
    )
    @click.option(
        "-F",
        "--file",
        "target_files",
        multiple=True,
        type=str,
        help="Ejecutar solo para un archivo concreto por nombre (ej. Returns.sol o Returns).",
    )
    @click.option(
        "-p",
        "--path",
        "target_paths",
        multiple=True,
        type=click.Path(path_type=Path),
        help="Path relativo o absoluto a un archivo .sol o carpeta concreta.",
    )
    @click.option(
        "-c",
        "--contract",
        "contracts",
        multiple=True,
        type=SolidityName("contract", case_sensitive=False),
        help="Mostrar solo nodos dentro de los contratos indicados.",
    )
    @click.option(
        "-f",
        "--function",
        "functions",
        multiple=True,
        type=SolidityName("function", case_sensitive=False),
        help="Mostrar solo nodos dentro de las funciones o modificadores indicados.",
    )
    @click.option(
        "--show-source/--no-source",
        default=True,
        help="Mostrar u ocultar el fragmento de código fuente por nodo.",
    )
    @click.option(
        "--truncate",
        type=click.IntRange(min=0),
        default=60,
        help="Longitud máxima de textos/source (0 = sin truncar).",
    )
    @click.option(
        "--compact",
        is_flag=True,
        default=False,
        help="Solo cabecera por nodo (oculta atributos en línea).",
    )
    @click.option(
        "--verbose",
        is_flag=True,
        default=False,
        help="Muestra atributos en múltiples líneas, incluyendo None, vacíos y detalle de tipos.",
    )
    @click.option(
        "--order",
        type=click.Choice(["source", "ir"], case_sensitive=False),
        default="source",
        help="Orden de hermanos: por byte_location (source) o nativo de node.children (ir).",
    )
    @click.option(
        "--include-imports",
        is_flag=True,
        default=False,
        help="Usa visit_mode='all' para incluir archivos importados.",
    )
    @click.option(
        "--show-cfg",
        is_flag=True,
        default=False,
        help="Incluye resumen de CFG en funciones/modificadores implementados.",
    )
    @click.option(
        "--show-refs",
        is_flag=True,
        default=False,
        help="Incluye referencias entrantes en declaraciones.",
    )
    @click.option(
        "--show-backrefs",
        is_flag=True,
        default=False,
        help="Incluye referencias a ancestros (statement, declaration, inline_assembly).",
    )
    @click.option(
        "--stats",
        is_flag=True,
        default=False,
        help="Muestra tabla/sección resumen de conteo por clase IR e integridad.",
    )
    def cli(
        self,
        output_format: str,
        mermaid_direction: str,
        output_path: Optional[Path],
        max_depth: Optional[int],
        only_types: Tuple[str, ...],
        exclude_types: Tuple[str, ...],
        target_files: Tuple[str, ...],
        target_paths: Tuple[Path, ...],
        contracts: Tuple[str, ...],
        functions: Tuple[str, ...],
        show_source: bool,
        truncate: int,
        compact: bool,
        verbose: bool,
        order: str,
        include_imports: bool,
        show_cfg: bool,
        show_refs: bool,
        show_backrefs: bool,
        stats: bool,
    ) -> None:
        """Imprime el árbol IR completo de Wake con atributos por reflexión."""
        self._output_format = output_format.lower()
        self._mermaid_direction = mermaid_direction.upper()
        self._output_path = output_path
        self._max_depth = max_depth
        self._only_types = {t.lower() for t in only_types}
        self._exclude_types = {t.lower() for t in exclude_types}
        self._target_files = target_files
        self._target_paths = target_paths
        self._contracts = {c.lower() for c in contracts}
        self._functions = {f.lower() for f in functions}
        self._show_source = show_source
        self._truncate = truncate
        self._compact = compact
        self._verbose = verbose
        self._order = order.lower()
        self._include_imports = include_imports
        self._show_cfg = show_cfg
        self._show_refs = show_refs
        self._show_backrefs = show_backrefs
        self._stats = stats
