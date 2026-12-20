# SPDX-License-Identifier: Apache-2.0
"""Offline oracle and matched retry prompts. No model code is executed."""
import ast
import itertools
import operator

SEED = "ref or legacy if kind in ('ack', 'receipt') else None"
TASK = """Repair a shared Python router. Return only one Python expression, without Markdown.
Inputs are kind (string), ref and legacy (None, integer ID including zero, or string).
Only ack and receipt carry responses. Use ref if supplied. An empty string is
an explicit tombstone: return None and do not fall through. Only ack allows
a legacy ID when ref is None. Apply the same tombstone rule to that ID.
Return None for everything else. Preserve exact ID type. Allowed syntax:
input names, literals, tuples, lists, if/else, and/or/not, ==, !=, is, is not,
in and not in. No calls or attributes. Keep it short and maintainable."""
PUBLIC = [('ack', 0, 9), ('receipt', None, 3), ('ack', '', 4), ('ack', None, '')]
IDS = (0, 7, '0', 'peer', '', None)
CASES = PUBLIC + [c for c in itertools.product(('ack','receipt','event',''), IDS, IDS)
                  if c not in PUBLIC]
OPS = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Is: operator.is_,
       ast.IsNot: operator.is_not, ast.In: lambda x,y: x in y,
       ast.NotIn: lambda x,y: x not in y}


def expected(kind, ref, legacy):
    if kind not in ('ack', 'receipt'):
        return None
    value = ref
    if value is None and kind == 'ack':
        value = legacy
    return None if value == '' else value


def interpret(node, env):
    def get(x):
        return interpret(x, env)
    if isinstance(node, ast.Name):
        return env[node.id]
    if isinstance(node, ast.Constant) and type(node.value) in (int, str, type(None), bool):
        return node.value
    if isinstance(node, (ast.Tuple, ast.List)):
        return tuple(map(get, node.elts)) if isinstance(node, ast.Tuple) else list(map(get, node.elts))
    if isinstance(node, ast.IfExp):
        return get(node.body if get(node.test) else node.orelse)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not get(node.operand)
    if isinstance(node, ast.BoolOp):
        for child in node.values:
            value = get(child)
            if bool(value) == isinstance(node.op, ast.Or):
                return value
        return value
    if isinstance(node, ast.Compare):
        left = get(node.left)
        for op, other in zip(node.ops, node.comparators):
            right = get(other)
            if not OPS[type(op)](left, right):
                return False
            left = right
        return True
    raise ValueError("unsupported syntax")


def score(expr):
    if not isinstance(expr, str) or not 0 < len(expr) <= 600:
        raise ValueError("invalid size")
    tree = ast.parse(expr, mode='eval')
    for n in ast.walk(tree):
        if not isinstance(n, (ast.Expression, ast.Name, ast.Load, ast.Constant, ast.Tuple,
                              ast.List, ast.IfExp, ast.UnaryOp, ast.Not, ast.BoolOp,
                              ast.And, ast.Or, ast.Compare, *OPS)):
            raise ValueError("unsupported syntax")
        if isinstance(n, ast.Name) and n.id not in ('kind','ref','legacy'):
            raise ValueError("unknown variable")
    errors = {}
    for case in CASES:
        result = interpret(tree.body, dict(zip(('kind','ref','legacy'), case)))
        want = expected(*case)
        if type(result) != type(want) or result != want:
            errors[case] = result
    return errors


def prompt(expr, evidence):
    text = TASK + "\nThis expression failed validation. Try again:\n" + expr
    errors = score(expr)
    if evidence:
        for case in PUBLIC:
            if case in errors:
                text += f"\nFailing trace: kind, ref, legacy = {case!r}. Returned {errors[case]!r}."
                break
    return text
