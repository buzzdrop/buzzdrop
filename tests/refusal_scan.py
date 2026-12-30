"""Reads the JSON refusals out of the server's source (#579).

``RefusalScan`` follows a route's function through every function, class and
constant it names, and gives the codes written there with their statuses. What
it can't read raises ``Unreadable`` instead of passing unseen: a refusal in
another shape is either written in one it reads, or taught to it here.
tests/unit/test_refusal_codes.py holds tests/parity/refusals.json to what it
finds.
"""
import ast
from typing import NamedTuple

FIRST_ERROR_STATUS = 400
CODE = 'code'
STATUS = 'status'
# A dict with either key is a refusal's body.
REFUSAL_KEYS = {'error', CODE}
# Bodies that aren't JSON: a page.
PAGE_CALLS = {'render_template'}
HTTP_EXCEPTIONS = 'werkzeug.exceptions'


class Unreadable(AssertionError):
    """A refusal, or its code, in a shape the scan doesn't follow."""

    def __init__(self, node, advice):
        super().__init__(f'line {node.lineno}: {ast.unparse(node)}: {advice}')


class Refusal(NamedTuple):
    code: str
    status: int | None  # None: not written beside the code


class _Taker(NamedTuple):
    """A function or class that is given a code: its parameters, in order."""
    parameters: list
    defaults: dict


def _values_by_key(node):
    """A dict literal's values, by their constant keys."""
    return {key.value: value for key, value in zip(node.keys, node.values)
            if isinstance(key, ast.Constant)}


def _is_refusal_body(node):
    return isinstance(node, ast.Dict) and bool(REFUSAL_KEYS & set(_values_by_key(node)))


def _function_parameters(function):
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args]
    defaults = dict(zip([argument.arg for argument in reversed(positional)], reversed(arguments.defaults)))
    defaults.update({argument.arg: default for argument, default
                     in zip(arguments.kwonlyargs, arguments.kw_defaults) if default is not None})
    return [argument.arg for argument in [*positional, *arguments.kwonlyargs]], defaults


def _taker(node):
    """``node`` as a _Taker, or None when it is given no code."""
    if isinstance(node, ast.FunctionDef):
        parameters, defaults = _function_parameters(node)
    else:
        inits = [part for part in node.body if isinstance(part, ast.FunctionDef) and part.name == '__init__']
        if inits:
            parameters, defaults = _function_parameters(inits[0])
            parameters = parameters[1:]  # self
        else:
            fields = [part for part in node.body if isinstance(part, ast.AnnAssign)]
            parameters = [field.target.id for field in fields]
            defaults = {field.target.id: field.value for field in fields if field.value}
    return _Taker(parameters, defaults) if CODE in parameters else None


class RefusalScan:
    """The refusals in ``sources``, the text of each module by its name."""

    def __init__(self, sources):
        self.trees = {name: ast.parse(text) for name, text in sources.items()}
        self.definitions = {}
        self._parents = {}
        self._http_exceptions = set()
        for tree in self.trees.values():
            self._read(tree)
        self._takers = self._takers_in(self.definitions.values(), nested=False)

    def _read(self, tree):
        for parent in ast.walk(tree):
            for child in ast.iter_child_nodes(parent):
                self._parents[child] = parent
            if isinstance(parent, ast.ImportFrom) and parent.module == HTTP_EXCEPTIONS:
                self._http_exceptions |= {name.asname or name.name for name in parent.names}
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                self.definitions[node.name] = node
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name):
                        self.definitions[target.id] = node

    @staticmethod
    def _takers_in(nodes, nested=True):
        found = {}
        for top in nodes:
            for node in (ast.walk(top) if nested else [top]):
                if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and _taker(node):
                    found[node.name] = _taker(node)
        return found

    # --- What a route can answer ---------------------------------------------------

    def reached_from(self, name):
        """The definition ``name`` and all it names, however far down."""
        seen, waiting = {}, [name]
        while waiting:
            current = waiting.pop()
            if current in seen or current not in self.definitions:
                continue
            seen[current] = self.definitions[current]
            waiting += [part.id for part in ast.walk(seen[current]) if isinstance(part, ast.Name)]
        return seen

    def refusals_of(self, name):
        """Every Refusal the function ``name`` can answer with."""
        found, passed_on = set(), set()
        for node in self.reached_from(name).values():
            if self._constant_body(node):
                continue  # read where it is answered, beside its status
            refusals, statuses = self._refusals_in(node)
            found |= refusals
            passed_on |= statuses
        # An exception's code is written where it is raised and its status
        # where it is caught, as `exc.code`.
        return ({refusal for refusal in found if refusal.status is not None}
                | {Refusal(refusal.code, status) for refusal in found if refusal.status is None
                   for status in passed_on or {None}})

    def written_outside(self, names):
        """The dicts with an `error`, by line, that nothing in ``names`` reaches."""
        reached = {part for name in names for node in self.reached_from(name).values()
                   for part in ast.walk(node)}
        return [f'{module}:{part.lineno}: {ast.unparse(part)}'
                for module, tree in self.trees.items() for part in ast.walk(tree)
                if isinstance(part, ast.Dict) and 'error' in _values_by_key(part) and part not in reached]

    def _refusals_in(self, node):
        """The refusals written in ``node``, and the statuses it answers a
        code it was passed (`exc.code`) with."""
        self._refuse_unread_shapes(node)
        takers = {**self._takers, **self._takers_in([node])}
        found, passed_on = set(), set()
        for part in ast.walk(node):
            if _is_refusal_body(part):
                code, status = _values_by_key(part).get(CODE), self._status_beside(part)
                if code is None:
                    raise Unreadable(part, 'a refusal needs a `code`')
            elif isinstance(part, ast.Name) and self._constant_body(self.definitions.get(part.id)):
                if isinstance(self._parents[part], ast.Dict):
                    continue  # `{**_NOT_FOUND, 'code': …}`, read as the dict it is
                body = self._constant_body(self.definitions[part.id])
                code, status = _values_by_key(body).get(CODE), self._status_beside(part)
                if code is None:
                    raise Unreadable(body, 'a refusal needs a `code`')
            elif isinstance(part, ast.Call) and isinstance(part.func, ast.Name) and part.func.id in takers:
                taker = takers[part.func.id]
                code, status = self._argument(part, taker, CODE), self._argument(part, taker, STATUS)
                if code is None:
                    raise Unreadable(part, 'a refusal needs a `code`')
            else:
                continue
            status = status.value if isinstance(status, ast.Constant) else None
            found |= {Refusal(value, status) for value in self._codes(code)}
            if isinstance(code, ast.Attribute) and status is not None:
                passed_on.add(status)
        return found, passed_on

    @staticmethod
    def _constant_body(definition):
        """The refusal a constant such as _NOT_FOUND holds, if it is one."""
        value = getattr(definition, 'value', None)
        return value if _is_refusal_body(value) else None

    def _status_beside(self, body):
        """The status of `return body, status`."""
        answer = self._parents.get(body)
        return answer.elts[1] if isinstance(answer, ast.Tuple) and answer.elts[0] is body else None

    @staticmethod
    def _argument(call, taker, name):
        if name not in taker.parameters:
            return None
        for keyword in call.keywords:
            if keyword.arg == name:
                return keyword.value
        position = taker.parameters.index(name)
        if any(isinstance(argument, ast.Starred) for argument in call.args[:position + 1]):
            raise Unreadable(call, 'write its arguments out')
        return call.args[position] if position < len(call.args) else taker.defaults.get(name)

    # --- What a `code` can be --------------------------------------------------------

    def _codes(self, value):
        """The codes ``value`` can be; none for one passed on, which is read
        where it is written."""
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            return {value.value}
        if isinstance(value, ast.IfExp):
            return self._codes(value.body) | self._codes(value.orelse)
        if isinstance(value, ast.Attribute) and value.attr == CODE:
            return set()
        if isinstance(value, ast.Name):
            return self._codes_of_name(value)
        table = self._table_of(value)
        if table is not None:
            defaults = value.args[1:] if isinstance(value, ast.Call) else []
            return set().union(*map(self._codes, [*table.values, *defaults]))
        raise Unreadable(value, 'teach the scan to read this code')

    def _table_of(self, value):
        """The dict literal that `TABLE[key]` or `TABLE.get(key, default)` reads."""
        name = None
        if isinstance(value, ast.Subscript):
            name = value.value
        elif isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == 'get':
            name = value.func.value
        table = getattr(self.definitions.get(getattr(name, 'id', None)), 'value', None)
        return table if isinstance(table, ast.Dict) else None

    def _codes_of_name(self, name):
        scope = self._parents.get(name)
        while scope is not None:
            if isinstance(scope, ast.FunctionDef):
                if name.id in _function_parameters(scope)[0]:
                    return set()
                stored = [part for part in ast.walk(scope) if isinstance(part, ast.Name)
                          and part.id == name.id and isinstance(part.ctx, ast.Store)]
                if stored:
                    return set().union(*(self._codes(self._assigned_to(part)) for part in stored))
            scope = self._parents.get(scope)
        constant = getattr(self.definitions.get(name.id), 'value', None)
        if constant is None:
            raise Unreadable(name, 'teach the scan where this code comes from')
        return self._codes(constant)

    def _assigned_to(self, target):
        """The value an assignment gives ``target``, a name or one of a tuple's."""
        parent = self._parents[target]
        if isinstance(parent, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and parent.value is not None:
            return parent.value
        if isinstance(parent, ast.Tuple):
            assignment = self._parents[parent]
            if isinstance(assignment, ast.Assign) and isinstance(assignment.value, ast.Tuple):
                return assignment.value.elts[parent.elts.index(target)]
        raise Unreadable(parent, 'give the code in a plain assignment')

    # --- What isn't read ---------------------------------------------------------------

    def _refuse_unread_shapes(self, node):
        takers = {**self._takers, **self._takers_in([node])}
        for part in ast.walk(node):
            if isinstance(part, ast.Call):
                called = getattr(part.func, 'id', getattr(part.func, 'attr', None))
                if called == 'abort':
                    raise Unreadable(part, 'answer with a refusal that has a `code`')
                if called not in takers and REFUSAL_KEYS & {keyword.arg for keyword in part.keywords}:
                    raise Unreadable(part, 'write a refusal as a dict literal')
            elif isinstance(part, ast.Raise) and part.exc:
                raised = part.exc.func if isinstance(part.exc, ast.Call) else part.exc
                if getattr(raised, 'id', None) in self._http_exceptions:
                    raise Unreadable(part, 'answer with a refusal that has a `code`')
            elif isinstance(part, ast.Subscript) and isinstance(part.ctx, ast.Store):
                if getattr(part.slice, 'value', None) in REFUSAL_KEYS:
                    raise Unreadable(part, 'write a refusal as a dict literal')
            elif isinstance(part, ast.Return) and isinstance(part.value, ast.Tuple):
                self._refuse_unread_answer(part)

    def _refuse_unread_answer(self, answer):
        """`return body, status` has an error status only with a body the scan
        reads, or a page."""
        body, status = answer.value.elts[:2]
        number = status.value if isinstance(status, ast.Constant) else None
        is_error = isinstance(number, int) and number >= FIRST_ERROR_STATUS
        # A dict's status may be a variable: that is an answer too.
        is_answer = isinstance(body, ast.Dict) and not isinstance(status, ast.Constant)
        is_page = isinstance(body, ast.Call) and getattr(body.func, 'id', None) in PAGE_CALLS
        is_read = _is_refusal_body(body) or (
            isinstance(body, ast.Name) and self._constant_body(self.definitions.get(body.id)))
        if (is_error or is_answer) and not (is_page or is_read):
            raise Unreadable(answer, 'write a refusal as a dict literal with an `error` and a `code`')
