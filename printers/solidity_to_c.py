"""Esqueleto de la versión B (patrón visitor con traducción diferida).

Idea general:
- Wake llama a los visit_* en un orden no especificado y no devuelve valores.
- Fase 1 (visit_*): solo REGISTRAR los nodos.
- Fase 2 (print): traducir los nodos de MÁS profundo a MENOS profundo, así el
  texto de los hijos ya está listo (en un memo) cuando se traduce el padre.
- Fase 3 (print): ensamblar contratos y funciones en el buffer de cada archivo.
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Dict, List

import wake.ir as ir
from wake.printers import Printer, printer

FIXED_ARRAY_RE = re.compile(r"^(.+)\[(\d+)\]$")

INDENT = "  "
PLACEHOLDER = "<<_>>"
# Tipo de Solidity -> tipo de C.
TYPE_MAP = {
    "bool": "bool",
    "uint8": "uint8_t",
    "uint16": "uint16_t",
    "uint32": "uint32_t",
    "uint64": "uint64_t",
    "uint256": "uint64_t",
    "int8": "int8_t",
    "int16": "int16_t",
    "int32": "int32_t",
    "int64": "int64_t",
    "int256": "int64_t",
}

INCLUDES = [
    "#include <stdint.h>",
    "#include <stdbool.h>",
    "#include <stdio.h>",
    "#include <assert.h>",
    '#include "../includes/generic_array.h"\n',
]


def depth_of(node) -> int:
    # Profundidad del nodo en el árbol: cuántos .parent hay hasta llegar a la raíz
    # (parent is None). Sirve para ordenar de más profundo a menos profundo.
    d = 0
    while node.parent is not None:
        node = node.parent
        d += 1
    return d


class SolidityToCPrinter(Printer):
    _code: Dict[Path, List[str]]

    def __init__(self) -> None:
        #  - _code: buffer de líneas por archivo
        #  - _pending: lista de sentencias y expresiones registradas
        #  - _contracts: lista de contratos visitados
        #  - _functions: funciones agrupadas por contrato (clave: id del contrato)
        #  - _functions_sol_c: nombre correspondiente entre sol y traducción de c
        #  - _functions_definition: funciones que ya fueron definidas con anterioridad y debe concretarse declaracion
        #  - _memo: resultado de traducir cada nodo, clave id(nodo);
        #           expresiones -> str, sentencias -> List[str]
        self._code = defaultdict(list)
        self._current_file: Path | None = None
        self._pending: List = []
        self._contracts: List[ir.ContractDefinition] = []
        self._functions: Dict[int, List[ir.FunctionDefinition]] = defaultdict(list)
        self._functions_sol_c: Dict[str, str] = {}
        self._functions_definition: List = []
        self._memo: Dict[int, object] = {}
        self._type_decls: Dict[Path, Dict[str, None]] = defaultdict(dict)

    # ------------------------------------------------------------------
    # Fase 1: visit_* (solo registran)
    # ------------------------------------------------------------------
    def visit_source_unit(self, node: ir.SourceUnit):
        self._code[node.file]

    def visit_contract_definition(self, node: ir.ContractDefinition):
        # Registra el contrato en _contracts.
        self._contracts.append(node)

    def visit_function_definition(self, node: ir.FunctionDefinition):
        # Registra la función bajo su contrato (node.parent) si ese padre es un
        # ContractDefinition; ignora las funciones libres por ahora.
        parent = node.parent
        if isinstance(parent, ir.ContractDefinition):
            self._functions[id(parent)].append(node)
            self._functions_definition.append(node)
            self._functions_sol_c[node.name] = f"{parent.name}_{node.name}"

    def visit_block(self, node: ir.Block):
        self._pending.append(node)

    def visit_variable_declaration_statement(
        self, node: ir.VariableDeclarationStatement
    ):
        self._pending.append(node)

    def visit_expression_statement(self, node: ir.ExpressionStatement):
        self._pending.append(node)

    def visit_return(self, node: ir.Return):
        self._pending.append(node)

    def visit_if_statement(self, node: ir.IfStatement):
        self._pending.append(node)

    def visit_while_statement(self, node: ir.WhileStatement):
        self._pending.append(node)

    def visit_do_while_statement(self, node: ir.DoWhileStatement):
        self._pending.append(node)

    def visit_for_statement(self, node: ir.ForStatement):
        self._pending.append(node)

    def visit_placeholder_statement(self, node: ir.PlaceholderStatement):
        self._pending.append(node)

    def visit_struct_definition(self, node: ir.StructDefinition):
        self._pending.append(node)

    def visit_enum_definition(self, node: ir.EnumDefinition):
        self._pending.append(node)

    def visit_break(self, node: ir.Break):
        self._pending.append(node)

    def visit_continue(self, node: ir.Continue):
        self._pending.append(node)

    def visit_literal(self, node: ir.Literal):
        self._pending.append(node)

    def visit_identifier(self, node: ir.Identifier):
        self._pending.append(node)

    def visit_tuple_expression(self, node: ir.TupleExpression):
        self._pending.append(node)

    def visit_function_call(self, node: ir.FunctionCall):
        self._pending.append(node)

    def visit_assignment(self, node: ir.Assignment):
        self._pending.append(node)

    def visit_binary_operation(self, node: ir.BinaryOperation):
        self._pending.append(node)

    def visit_unary_operation(self, node: ir.UnaryOperation):
        self._pending.append(node)

    # Funciones auxiliares que manipulan el código ya traducido

    def _txt(self, node) -> str:
        return self._memo.get(
            id(node), f"/* TODO expr {type(node).__name__}: {node.source} */"
        )

    def _lines(self, node) -> List[str]:
        return self._memo.get(
            id(node), [f"/* TODO stmt {type(node).__name__}: {node.source} */"]
        )

    def _c_type(self, sol_type: str) -> str:
        for suffix in (" memory", " storage ref", " storage pointer", " calldata"):
            if sol_type.endswith(suffix):
                sol_type = sol_type[: -len(suffix)]
                break

        if sol_type.endswith("[]"):
            elem = self._c_type(sol_type[:-2])
            self._type_decls[self._current_file][f"DEFINE_GENERIC_ARRAY({elem})"] = None
            return f"{elem}_Array"

        m = FIXED_ARRAY_RE.match(sol_type)
        if m:
            elem = self._c_type(m.group(1))
            size = m.group(2)
            self._type_decls[self._current_file][
                f"DEFINE_FIXED_ARRAY({elem}, {size})"
            ] = None
            return f"{elem}_Fixed_{size}"

        if sol_type in TYPE_MAP:
            return TYPE_MAP[sol_type]
        if sol_type.startswith("enum "):
            return sol_type[len("enum ") :].replace(".", "_")
        if sol_type.startswith("struct "):
            return sol_type[len("struct ") :].replace(".", "_")

        return f"/* {sol_type} */ int64_t"

    def _decl(self, v: ir.VariableDeclaration) -> str:
        ptr = "*" if self._is_ptr_c(v) else ""
        return f"{self._c_type(v.type_string)} {ptr}{v.name}"

    def _return_owner(self, v: ir.VariableDeclaration):
        plist = v.parent
        fn = plist.parent if plist is not None else None
        if isinstance(fn, ir.FunctionDefinition) and plist is fn.return_parameters:
            return fn
        return None

    def _enclosing_function(self, node):
        # Función O modificador que contiene al nodo (None si no hay ninguno)
        while node is not None and not isinstance(
            node, (ir.FunctionDefinition, ir.ModifierDefinition)
        ):
            node = node.parent
        return node

    def _c_ret_type(self, node: ir.FunctionDefinition) -> str:
        rets = node.return_parameters.parameters
        if len(rets) == 0:
            return "void"
        if len(rets) == 1:
            return self._c_type(rets[0].type_string)
        return f"ret_{node.parent.name}_{node.name}"

    def _zero(self, node: ir.FunctionDefinition) -> str:
        n = len(node.return_parameters.parameters)
        if n == 1:
            return "0"
        if n >= 2:
            return "{0}"
        return ""  # void: no hay valor

    def _modifier_invocations(
        self, node: ir.FunctionDefinition
    ) -> list[ir.ModifierInvocation]:
        # Solo modificadores reales (no constructores base)
        return [
            m
            for m in node.modifiers
            if m.kind == ir.enums.ModifierInvocationKind.MODIFIER_INVOCATION
        ]

    def _has_modifier(self, node: ir.FunctionDefinition) -> bool:
        return len(self._modifier_invocations(node)) > 0

    def _modifier_def(self, inv: ir.ModifierInvocation):
        d = inv.modifier_name.referenced_declaration
        return d if isinstance(d, ir.ModifierDefinition) else None

    def _mod_param_name(self, mod_name: str, param_name: str) -> str:
        return f"_mod_{mod_name}_{param_name}"

    def _param_decl(self, p: ir.VariableDeclaration, i: int) -> str:
        ptr = "*" if self._is_ptr_c(p) else ""
        return f"{self._c_type(p.type_string)} {ptr}{p.name or f'_p{i}'}"

    def _header(self, node: ir.FunctionDefinition, c_name: str) -> str:
        contract = node.parent
        params = [f"{contract.name} *self"] + [
            self._param_decl(p, i) for i, p in enumerate(node.parameters.parameters)
        ]
        return f"{self._c_ret_type(node)} {c_name}({', '.join(params)})"

    def _always_returns(self, node) -> bool:
        if isinstance(node, ir.Return):
            return True
        if isinstance(node, ir.Block):
            return any(self._always_returns(s) for s in node.statements)
        if isinstance(node, ir.IfStatement):
            return (
                node.false_body is not None
                and self._always_returns(node.true_body)
                and self._always_returns(node.false_body)
            )
        return False

    def _tuple_assign(self, assign: ir.Assignment) -> List[str]:
        targets = []
        for c in assign.left_expression.components:
            if c is None:
                targets.append(None)
            elif isinstance(c, ir.Identifier) and self._ptr_c(c):
                # Reapunta un puntero local storage
                targets.append((self._txt(c), c.type_string, True))
            else:
                # Copia al destino (estado, memory, o slot como mat[0])
                targets.append((self._as_val(c), c.type_string, False))
        return self._tuple_distribute(targets, assign.right_expression, assign.source)

    def _tuple_distribute(self, targets, rgt, source: str) -> List[str]:
        """Evalúa el lado derecho completo y luego reparte a los destinos.
        Devuelve UNA LÍNEA POR ELEMENTO, ya con la indentación interna del bloque,
        para que el padre pueda indentar todo con INDENT + línea."""
        # (x, y) = (y, x)   |   (x, y) = (2, 3)
        if (
            isinstance(rgt, ir.TupleExpression)
            and not rgt.is_inline_array
            and len(targets) > 1
            and len(rgt.components) == len(targets)
        ):
            body: List[str] = []
            for i, (t, src) in enumerate(zip(targets, rgt.components)):
                if src is None:
                    continue
                if t is None:
                    body.append(f"(void)({self._txt(src)});")  # se evalúa, no se guarda
                else:
                    _, typ, wants_ptr = t
                    if wants_ptr:
                        body.append(
                            f"{self._c_type(typ)} *_t{i} = {self._as_ptr(src)};"
                        )
                    else:
                        body.append(f"{self._c_type(typ)} _t{i} = {self._as_val(src)};")
            for i, t in enumerate(targets):
                if t is not None:
                    body.append(f"{t[0]} = _t{i};")
            return ["{"] + [INDENT + l for l in body] + ["}"]

        # (a, b) = f(...)
        if isinstance(rgt, ir.FunctionCall):
            fn = rgt.function_called

            # Solo funciones de contrato llamadas por nombre (llamada interna)
            if (
                not isinstance(fn, ir.FunctionDefinition)
                or not isinstance(fn.parent, ir.ContractDefinition)
                or fn.kind != ir.enums.FunctionKind.FUNCTION
                or not isinstance(rgt.expression, ir.Identifier)
            ):
                return [f"/* TODO tupla = llamada no soportada: {source} */"]

            rets = fn.return_parameters.parameters
            if len(rets) < 2 or len(rets) != len(targets):
                return [f"/* TODO tupla: cantidad de retornos no coincide: {source} */"]

            fname = f"{fn.parent.name}_{fn.name}"  # igual que en _tr_FunctionDefinition
            ret_type = self._c_ret_type(fn)
            args = ", ".join(["self"] + self._ret_args(fn, rgt))

            body = [f"{ret_type} _r = {fname}({args});"]
            for i, (t, r) in enumerate(zip(targets, rets)):
                if t is not None:
                    var, _, wants_ptr = t
                    field = f"_r.{self._ret_name(r, i)}"
                    if not wants_ptr and self._is_ptr_c(r):
                        body.append(f"{var} = *({field});")
                    else:
                        body.append(f"{var} = {field};")
            return ["{"] + [INDENT + l for l in body] + ["}"]

        return [f"/* TODO tupla: {source} */"]

    # Traducción de expresiones, sentencias y definiciones
    # Se traduce todo lo que queda pendiente, ya sea en pending, contracts o functions
    def _tr_Literal(self, node: ir.Literal) -> str:
        return node.source

    def _tr_Identifier(self, node: ir.Identifier) -> str:
        ref = node.referenced_declaration
        if isinstance(ref, ir.VariableDeclaration):
            if ref.is_state_variable:
                return f"self->{node.name}"
            # Parámetro de modificador -> nombre con prefijo (único por modificador)
            plist = ref.parent
            owner = plist.parent if plist is not None else None
            if isinstance(plist, ir.ParameterList) and isinstance(
                owner, ir.ModifierDefinition
            ):
                return self._mod_param_name(owner.name, ref.name)
            fn = self._return_owner(ref)
            if fn is not None and len(fn.return_parameters.parameters) >= 2:
                return f"_ret.{node.name}"
        elif isinstance(ref, ir.FunctionDefinition):
            return self._functions_sol_c.get(node.name, node.name)
        return node.name

    def _tr_PlaceholderStatement(self, node: ir.PlaceholderStatement) -> List[str]:
        return [PLACEHOLDER]

    def _tr_StructDefinition(self, node: ir.StructDefinition) -> List[str]:
        out = []

        struct_name = self._canonical_name_c(node)
        out.append(f"typedef struct {struct_name} {{")
        for member in node.members:
            out.append(
                f"{INDENT}{self._c_type(member.type_string)} {self._canonical_name_c(member)};"
            )
        out.append(f"}} {struct_name};\n")

        return out

    def _tr_EnumDefinition(self, node: ir.EnumDefinition) -> List[str]:
        out = []

        enum_name = self._canonical_name_c(node)
        out.append(f"typedef enum {enum_name} {{")
        for value in node.values:
            out.append(f"{INDENT}{self._canonical_name_c(value)},")
        out.append(f"}} {enum_name};\n")

        return out

    def _canonical_name_c(self, node) -> str:
        return node.canonical_name.replace(".", "_")

    def _is_ptr_c(self, node: ir.VariableDeclaration) -> bool:
        return (
            not node.is_state_variable
            and node.data_location == ir.enums.DataLocation.STORAGE
        )

    def _ptr_c(self, node: ir.ExpressionAbc):
        if (
            isinstance(node, ir.TupleExpression)
            and len(node.components) == 1
            and not node.is_inline_array
            and node.components[0] is not None
        ):
            return self._ptr_c(node.components[0])

        if isinstance(node, ir.Identifier):
            ref = node.referenced_declaration
            if isinstance(ref, ir.VariableDeclaration):
                return self._is_ptr_c(ref)

        if isinstance(node, ir.FunctionCall):
            fn = node.function_called
            ret = (
                fn.return_parameters.parameters
                if isinstance(fn, ir.FunctionDefinition)
                else None
            )
            if ret and len(ret) == 1:
                return self._is_ptr_c(ret[0])

        return False

    def _as_ptr(self, node: ir.ExpressionAbc) -> str:
        txt = self._txt(node)
        return txt if self._ptr_c(node) else f"&({txt})"

    def _as_val(self, node: ir.ExpressionAbc) -> str:
        txt = self._txt(node)
        return f"(*({txt}))" if self._ptr_c(node) else txt

    def _ret_args(self, fn: ir.FunctionDefinition, call: ir.FunctionCall):
        args = []
        for param, arg in zip(fn.parameters.parameters, call.arguments):
            if self._is_ptr_c(param):
                args.append(self._as_ptr(arg))
            else:
                args.append(self._as_val(arg))

        return args

    def _tr_Assignment(self, node: ir.Assignment) -> str:
        # Detectar asignación de tuplas: (a, b) = ...
        left = node.left_expression
        right = node.right_expression

        if isinstance(left, ir.TupleExpression):
            # Una asignación de tupla produce varias líneas: la resuelve la sentencia
            # (_tr_ExpressionStatement), no la expresión.
            return (
                f"/* TODO asignación de tupla fuera de una sentencia: {node.source} */"
            )

        if isinstance(left, ir.Identifier) and self._ptr_c(left):
            return f"{self._txt(left)} {node.operator.value} {self._as_ptr(right)}"
        else:
            return f"{self._as_val(left)} {node.operator.value} {self._as_val(right)}"

    def _tr_FunctionCall(self, node: ir.FunctionCall) -> str:
        if node.kind != ir.enums.FunctionCallKind.FUNCTION_CALL:
            # TYPE_CONVERSION, STRUCT_CONSTRUCTOR_CALL: pendiente
            return f"/* TODO {node.kind.value}: {node.source} */"

        # Funciones integradas: se distinguen por el tipo del callee
        callee_type = node.expression.type
        if isinstance(callee_type, ir.types.Function):
            match callee_type.kind:
                case ir.enums.FunctionTypeKind.ASSERT:
                    return f"assert({self._as_val(node.arguments[0])})"
                case ir.enums.FunctionTypeKind.REQUIRE:
                    return f"__CPROVER_assume({self._as_val(node.arguments[0])})"

        fn = node.function_called
        if isinstance(fn, ir.FunctionDefinition) and isinstance(
            node.expression, ir.Identifier
        ):
            args = self._ret_args(fn, node)
            return f"{self._txt(node.expression)}({', '.join(['self'] + args)})"

        # Todo lo demás (externas, eventos, bajo nivel...): visible en el .c
        return f"/* TODO llamada: {node.source} */"

    def _tr_TupleExpression(self, node: ir.TupleExpression) -> str:
        if node.is_inline_array:  # [1, 2, 3]
            items = ", ".join(self._txt(c) for c in node.components)
            return f"{{{items}}}"
        if len(node.components) == 1:  # (a + b)
            return f"({self._txt(node.components[0])})"
        return f"/* TODO tupla: {node.source} */"  # 2+: lo interpreta la sentencia

    def _tr_BinaryOperation(self, node: ir.BinaryOperation) -> str:
        left = self._txt(node.left_expression)
        right = self._txt(node.right_expression)
        if node.operator == ir.enums.BinaryOpOperator.EXP:
            return f"ipow({left}, {right})"
        return f"{left} {node.operator.value} {right}"

    def _tr_UnaryOperation(self, node: ir.UnaryOperation) -> str:
        sub_expr = self._txt(node.sub_expression)
        match node.operator:
            case ir.enums.UnaryOpOperator.DELETE:
                return f"TODO {node.operator.value}"
            case ir.enums.UnaryOpOperator.TILDE:
                return f"TODO {node.operator.value}"
        if not node.prefix:
            return f"{sub_expr}{node.operator.value}"
        return f"{node.operator.value}{sub_expr}"

    def _tr_ExpressionStatement(self, node: ir.ExpressionStatement) -> List[str]:
        expr = node.expression
        if isinstance(expr, ir.Assignment) and isinstance(
            expr.left_expression, ir.TupleExpression
        ):
            return self._tuple_assign(expr)
        return [f"{self._txt(expr)};"]

    def _tr_VariableDeclarationStatement(
        self, node: ir.VariableDeclarationStatement
    ) -> List[str]:
        decls = [d for d in node.declarations if d is not None]
        if len(node.declarations) == 1 and decls:
            line = self._decl(decls[0])
            if node.initial_value is not None:
                if self._is_ptr_c(decls[0]):
                    line += f" = {self._as_ptr(node.initial_value)}"
                else:
                    line += f" = {self._as_val(node.initial_value)}"
            return [line + ";"]
        # Tupla: se declaran todas las variables (las dejamos visibles después) y el
        # reparto va en un bloque { } aparte, que solo aísla los temporales.
        out = [f"{self._decl(d)};" for d in decls]
        if node.initial_value is not None:
            targets = [
                None if d is None else (d.name, d.type_string, self._is_ptr_c(d))
                for d in node.declarations
            ]
            out += self._tuple_distribute(targets, node.initial_value, node.source)
        return out

    def _tr_Return(self, node: ir.Return) -> List[str]:
        fn = self._enclosing_function(node)
        if not isinstance(fn, ir.FunctionDefinition):
            # return dentro de un modificador (o fuera de todo): pendiente
            return [f"/* TODO return dentro de un modificador: {node.source} */"]

        rets = fn.return_parameters.parameters
        ret_type = self._c_ret_type(fn)

        if len(rets) == 0:
            return ["return;"]

        if node.expression is None:  # "return;"
            if len(rets) >= 2:
                return ["return _ret;"]
            return [f"return {rets[0].name or '0'};"]

        if len(rets) == 1:  # "return x;"
            return [f"return {self._txt(node.expression)};"]

        exprs = node.expression.components  # "return (a, b);"
        fields = []
        for i, (r, e) in enumerate(zip(rets, exprs)):
            if self._is_ptr_c(r):
                fields.append(f".{self._ret_name(r, i)} = {self._as_ptr(e)}")
            else:
                fields.append(f".{self._ret_name(r, i)} = {self._as_val(e)}")
        return [f"return ({ret_type}){{ {', '.join(fields)} }};"]

    def _tr_IfStatement(self, node: ir.IfStatement) -> List[str]:
        out: List[str] = [f"if ({self._txt(node.condition)}) {{"]
        out += [INDENT + l for l in self._lines(node.true_body)]
        if node.false_body is not None:
            out.append("} else {")
            out += [INDENT + l for l in self._lines(node.false_body)]
        out.append("}\n")
        return out

    def _tr_WhileStatement(self, node: ir.WhileStatement) -> List[str]:
        out: List[str] = [f"while ({self._txt(node.condition)}) {{"]
        out += [INDENT + l for l in self._lines(node.body)]
        out.append("}\n")
        return out

    def _tr_DoWhileStatement(self, node: ir.DoWhileStatement) -> List[str]:
        out: List[str] = ["do {"]
        out += [INDENT + l for l in self._lines(node.body)]
        out.append(f"}} while ({self._txt(node.condition)});\n")
        return out

    def _inline(self, node) -> str:
        # Sentencia en una línea, sin ';' final (para la cabecera del for).
        if node is None:
            return ""
        return " ".join(self._lines(node)).rstrip(";")

    def _tr_ForStatement(self, node: ir.ForStatement) -> List[str]:
        init = self._inline(node.initialization_expression)
        cond = self._txt(node.condition) if node.condition is not None else ""
        step = self._inline(node.loop_expression)

        out: List[str] = [f"for ({init}; {cond}; {step}) {{"]
        if node.body is not None:
            out += [INDENT + l for l in self._lines(node.body)]
        out.append("}")
        return out

    def _tr_Break(self, node: ir.Break) -> List[str]:
        return ["break;"]

    def _tr_Continue(self, node: ir.Continue) -> List[str]:
        return ["continue;"]

    def _tr_Block(self, node: ir.Block) -> List[str]:
        out: List[str] = []
        for s in node.statements:
            out.extend(self._lines(s))
        return out

    def _tr_ContractDefinition(self, node: ir.ContractDefinition) -> List[str]:
        out = [f"typedef struct {node.name} {{"]
        out += [f"{INDENT}{self._decl(v)};" for v in node.declared_variables]
        out.append(f"}} {node.name};\n")
        return out

    def _ret_name(self, r: ir.VariableDeclaration, i: int) -> str:
        return r.name if r.name else f"_{i}"

    def _tr_FunctionDefinition(self, node: ir.FunctionDefinition) -> List[str]:
        contract = node.parent
        if node.kind != ir.enums.FunctionKind.FUNCTION:
            return []
        if not isinstance(contract, ir.ContractDefinition):
            return []

        public_name = f"{contract.name}_{node.name}"
        if not self._has_modifier(node):
            return self._build_body(node, public_name)

        body_name = f"{public_name}_body"
        return self._build_body(node, body_name) + self._build_wrapper(
            node, public_name, body_name
        )

    def _build_body(self, node: ir.FunctionDefinition, c_name: str) -> List[str]:
        rets = node.return_parameters.parameters
        ret_type = self._c_ret_type(node)
        out: List[str] = [f"{self._header(node, c_name)} "]

        ensures = self._extract_precondition(node)
        out.append("\n".join(ensures))
        out.append("{")
        # Prólogo: retornos con nombre = locales con valor por defecto
        if len(rets) == 1 and rets[0].name:
            out.append(f"{INDENT}{ret_type} {rets[0].name} = {self._zero(node)};")
        elif len(rets) >= 2:
            out.append(f"{INDENT}{ret_type} _ret = {self._zero(node)};")

        if node.implemented and node.body is not None:
            out += [INDENT + l for l in self._lines(node.body)]
            falls_through = not self._always_returns(node.body)
        else:
            falls_through = True

        # Epílogo: si el cuerpo termina sin return, se devuelve lo acumulado
        if falls_through:
            if len(rets) == 1 and rets[0].name:
                out.append(f"{INDENT}return {rets[0].name};")
            elif len(rets) >= 2:
                out.append(f"{INDENT}return _ret;")

        out.append("}\n")
        return out

    def _extract_precondition(self, node: ir.FunctionDefinition):
        ensures = []
        if not node.implemented:
            return ensures

        # Obtener nombres de variables visibles(Parametros y variables de estado)
        visible_vars = self._extract_visible_vars(node)

        # 1. Revisar modifiers
        for inv in self._modifier_invocations(node):
            mdef = self._modifier_def(inv)
            if mdef is not None and mdef.implemented:
                ensures.extend(
                    self._ensures_extraction(mdef.body.statements, visible_vars)
                )

        # 2. Revisar primeras sentencias del cuerpo de la funcion
        ensures.extend(self._ensures_extraction(node.body.statements, visible_vars))
        return ensures

    def _extract_visible_vars(self, node: ir.FunctionDefinition) -> set[str]:
        visible_vars: set[str] = set()

        contract = node.parent

        for state_var in contract.declared_variables:
            visible_vars.add(state_var.name)

        for param in node.parameters.parameters:
            visible_vars.add(param.name)

        return visible_vars

    def _ensures_extraction(
        self, statements: tuple[ir.StatementAbc, ...], visible_vars: set[str]
    ) -> list[str]:
        ensures = []

        for statement in statements:
            if not isinstance(statement, ir.ExpressionStatement):
                break

            expr = statement.expression
            if not isinstance(expr, ir.FunctionCall):
                break

            callee_type = expr.expression.type
            if not (
                isinstance(callee_type, ir.types.Function)
                and callee_type.kind == ir.enums.FunctionTypeKind.REQUIRE
            ):
                break

            condition = expr.arguments[0]
            if self._uses_only_visible_vars(condition, visible_vars):
                cond_c = self._txt(condition)
                ensures.append(f"__CPROVER_ensures({cond_c})")

        return ensures

    def _uses_only_visible_vars(
        self, condition: ir.ExpressionAbc, visible_vars: set[str]
    ) -> bool:
        if isinstance(condition, ir.Literal):
            return True
        elif isinstance(condition, ir.Identifier):
            return condition.name in visible_vars
        elif isinstance(condition, ir.BinaryOperation):
            return self._uses_only_visible_vars(
                condition.left_expression, visible_vars
            ) and self._uses_only_visible_vars(condition.right_expression, visible_vars)
        elif isinstance(condition, ir.Conditional):
            return (
                self._uses_only_visible_vars(condition.condition, visible_vars)
                and self._uses_only_visible_vars(
                    condition.true_expression, visible_vars
                )
                and self._uses_only_visible_vars(
                    condition.false_expression, visible_vars
                )
            )
        return False

    def _build_wrapper(
        self, node: ir.FunctionDefinition, public_name: str, body_name: str
    ) -> List[str]:
        is_void = len(node.return_parameters.parameters) == 0

        fwd = ["self"] + [
            p.name or f"_p{i}" for i, p in enumerate(node.parameters.parameters)
        ]
        call = f"{body_name}({', '.join(fwd)})"
        current: List[str] = [f"{call};" if is_void else f"_res = {call};"]

        # De atrás hacia adelante: el último modificador envuelve al cuerpo,
        # el penúltimo envuelve al anterior, etc.
        for inv in reversed(self._modifier_invocations(node)):
            mdef = self._modifier_def(inv)
            if mdef is None:
                current = [
                    f"/* TODO modificador no resuelto: {inv.source} */"
                ] + current
                continue

            # Parámetros del modificador = locales, evaluados al entrar (posicional).
            # inv.arguments es Optional: sin paréntesis (onlyOwner) puede ser None.
            args = inv.arguments or ()
            prelude = [
                f"{self._c_type(p.type_string)} {self._mod_param_name(mdef.name, p.name)} = {self._txt(a)};"
                for p, a in zip(mdef.parameters.parameters, args)
            ]

            # Sustituir cada marcador por lo construido hasta ahora, en su propio { }
            # (si no hay marcador, el cuerpo no se ejecuta: no es un error)
            mod_lines: List[str] = []
            body_lines = self._lines(mdef.body) if mdef.body is not None else []
            for line in body_lines:
                if line.strip() == PLACEHOLDER:
                    pad = line[: len(line) - len(line.lstrip())]
                    mod_lines.append(f"{pad}{{")
                    mod_lines += [f"{pad}{INDENT}{l}" for l in current]
                    mod_lines.append(f"{pad}}}")
                else:
                    mod_lines.append(line)

            # Todo el modificador en su propio bloque: aísla sus parámetros y locales
            current = ["{"] + [INDENT + l for l in prelude + mod_lines] + ["}"]

        # Cabecera, _res, el cuerpo ya envuelto y el return final
        out: List[str] = [f"{self._header(node, public_name)} {{"]
        if not is_void:
            out.append(f"{INDENT}{self._c_ret_type(node)} _res = {self._zero(node)};")
        out += [INDENT + l for l in current]
        if not is_void:
            out.append(f"{INDENT}return _res;")
        out.append("}\n")
        return out

    def _funct_decl(self, node: ir.FunctionDefinition) -> List[str]:
        # Prototipos (y el struct de retorno) que van ANTES de las definiciones.
        contract = node.parent
        if node.kind != ir.enums.FunctionKind.FUNCTION:
            return []
        if not isinstance(contract, ir.ContractDefinition):
            return []

        public_name = f"{contract.name}_{node.name}"
        rets = node.return_parameters.parameters
        func_decl: List[str] = []

        # El struct de retorno se define UNA sola vez: cuerpo y envoltorio lo comparten
        if len(rets) >= 2:
            ret_type = self._c_ret_type(node)
            func_decl.append(f"typedef struct {ret_type} {{")
            for i, r in enumerate(rets):
                if self._is_ptr_c(r):
                    func_decl.append(
                        f"{INDENT}{self._c_type(r.type_string)} *{self._ret_name(r, i)};"
                    )
                else:
                    func_decl.append(
                        f"{INDENT}{self._c_type(r.type_string)} {self._ret_name(r, i)};"
                    )
            func_decl.append(f"}} {ret_type};\n")

        # Prototipo público (si hay modificadores, es el del envoltorio)
        func_decl.append(f"{self._header(node, public_name)};\n")

        # Con modificadores, el cuerpo vive aparte con sufijo _body
        if self._has_modifier(node):
            body_name = f"{public_name}_body"
            func_decl.append(f"{self._header(node, body_name)};\n")
        return func_decl

    def print(self) -> None:
        # Fase 2: de más profundo a menos profundo

        for node in sorted(self._pending, key=depth_of, reverse=True):
            self._current_file = node.source_unit.file
            self._memo[id(node)] = getattr(self, f"_tr_{type(node).__name__}")(node)

        enums = [n for n in self._pending if isinstance(n, ir.EnumDefinition)]

        structs = [n for n in self._pending if isinstance(n, ir.StructDefinition)]

        for enum in enums:
            if isinstance(enum.parent, ir.SourceUnit):
                self._code[enum.source_unit.file].extend(self._lines(enum))

        for struct in structs:
            if isinstance(struct.parent, ir.SourceUnit):
                self._code[struct.source_unit.file].extend(self._lines(struct))

        for contract in self._contracts:
            self._current_file = contract.source_unit.file
            lines = self._code[contract.source_unit.file]
            for enum in enums:
                if enum.parent is contract:
                    lines.extend(self._lines(enum))
            for struct in structs:
                if struct.parent is contract:
                    lines.extend(self._lines(struct))
            lines.extend(self._tr_ContractDefinition(contract))
            for fn in self._functions[id(contract)]:
                lines.extend(self._funct_decl(fn))
            for fn in self._functions[id(contract)]:
                lines.extend(self._tr_FunctionDefinition(fn))

        output_dir = Path("output_c")
        output_dir.mkdir(parents=True, exist_ok=True)
        for sol_path, lines in self._code.items():
            macros = list(self._type_decls[sol_path])
            full_code = INCLUDES + macros + ([""] if macros else []) + lines
            c_file_path = output_dir / f"{sol_path.stem}.c"
            c_file_path.write_text("\n".join(full_code), encoding="utf-8")
            self.console.print(
                f"[green]Archivo generado con éxito:[/green] {c_file_path}"
            )

    @printer.command(name="solidity-to-c")
    def cli(self) -> None:
        # Define el nombre del comando: wake print solidity-to-c
        pass
