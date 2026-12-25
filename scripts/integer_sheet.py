"""Small integer worksheet interpreter for the toolbox trial. No Python execution."""

import ast
import json
import operator
import sys

OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
       ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}


def calculate(text):
    if len(text.encode()) > 2048:
        raise ValueError("Sheet too long")
    tree = ast.parse(text)
    if not tree.body or not isinstance(tree.body[-1], ast.Expr):
        raise ValueError("End with an integer expression")
    values = {}

    def number(node):
        match node:
            case ast.Constant(value=n) if type(n) is int:
                result = n
            case ast.Name(id=name) if name in values:
                result = values[name]
            case ast.UnaryOp(op=ast.USub(), operand=x):
                result = -number(x)
            case ast.BinOp(left=x, op=op, right=y) if type(op) in OPS:
                result = OPS[type(op)](number(x), number(y))
            case ast.Compare(left=x, ops=[ast.Eq()], comparators=[y]):
                result = int(number(x) == number(y))
            case _:
                raise ValueError("Unsupported expression or unknown variable")
        if result.bit_length() > 128:
            raise ValueError("Integer too large")
        return result

    def assign(stmt):
        if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
            raise ValueError("Expected a plain assignment")
        values[stmt.targets[0].id] = number(stmt.value)

    loop_used = False
    for stmt in tree.body[:-1]:
        match stmt:
            case ast.For(target=ast.Name(id=var), body=body, orelse=[],
                         iter=ast.Call(func=ast.Name(id="range"), args=[a, b], keywords=[])) if not loop_used:
                loop_used = True
                start, stop = number(a), number(b)
                if stop - start > 100:
                    raise ValueError("At most 100 steps")
                for i in range(start, stop):
                    values[var] = i
                    for line in body:
                        assign(line)
            case _:
                assign(stmt)
    return number(tree.body[-1].value)


if __name__ == "__main__":
    try:
        print(json.dumps(dict(value=calculate(sys.stdin.read()))))
    except (ValueError, SyntaxError, ArithmeticError, RecursionError) as exc:
        print(json.dumps(dict(error=str(exc)[:160])))
