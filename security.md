# Security

## Threat model

build123d-mcp executes AI-generated Python code via `exec()`. The primary threat is **prompt injection**: malicious content in a file or web page that the user asks an AI to analyse causes the AI to call `execute()` with a payload intended to read files, exfiltrate data, run shell commands, or open network connections.

This is a local development tool. It is not designed for multi-tenant or production deployments.

---

## Defences

Three layers are applied to every `execute()` call.

### 1. AST inspection (pre-execution)

Before `exec()` is called, the code is parsed and the AST is walked. The check rejects:

- `import <module>` or `from <module> import ...` where the root module is not in the allowlist
- Direct calls to `eval`, `exec`, `compile`, `open`, `__import__`, `breakpoint`, `input`
- Direct calls to `getattr`, `vars` (prevent string-based dunder bypass)
- Any explicit access to a dunder attribute (name starts and ends with `__`)

**Import allowlist:** `IMPORT_ALLOWLIST` in `src/build123d_mcp/security.py`: the CAD libraries plus a subset of the standard library (including `random`, `io`, `contextlib` and `inspect`). Operators can extend it with `--allow-imports`.

This blocks common injection patterns before any code runs:
- Shell access: `import os`, `import subprocess`
- Filesystem: `import pathlib`, `import shutil`, `from os.path import ...`
- Network: `import socket`, `import urllib`, `import requests`, `import http`
- Code injection: `eval(...)`, `exec(...)`
- File I/O: `open(...)`
- Subclass traversal: `().__class__.__bases__[0].__subclasses__()`
- String-based dunder bypass: `getattr(obj, '__class__')`, `vars(obj)['__class__']`

**Note on dunder blocking:** Python's operator syntax (`+`, `-`, `with`, `for`, etc.) and context managers compile to bytecode operations, not explicit `ast.Attribute` nodes. Blocking dunder attribute access in the AST does not affect operator overloading or `with` statements used by build123d.

### 2. Restricted builtins (namespace-level)

The exec namespace's `__builtins__` is replaced with a filtered copy:

- `open`, `eval`, `exec`, `compile`, `breakpoint`, `input` are removed outright
- `getattr`, `vars` are removed (mirrors the AST-level block; defence-in-depth)
- `__import__` is replaced with an allowlisted wrapper that enforces the same import allowlist at the namespace level

This provides a second layer independent of AST inspection. If the AST check were somehow bypassed (e.g. by a future code path that skips it), the namespace-level restrictions still fire at runtime.

### 3. Execution timeout

Each `execute()` call has a wall-clock limit (default: 120 seconds; `--exec-timeout` or `BUILD123D_EXEC_TIMEOUT`). On Linux and macOS an alarm in the worker process interrupts the call and rolls the step back. If the worker does not respond in time, or on Windows, the server kills it, starts a new one and replays the earlier `execute()` steps. Either way the caller gets an `ExecutionTimeout` error.

This prevents denial-of-service via infinite loops or expensive computations.

---

## Known limitations

These are not fixed by the current implementation. They are documented so users can make an informed decision about deployment.

### Python sandbox escapes

The most common subclass-traversal patterns are now blocked by the AST dunder check and the removal of `getattr`/`vars` from builtins:

```python
# Blocked — ast.Attribute detects __class__, __bases__, __subclasses__
[c for c in ().__class__.__bases__[0].__subclasses__()
 if 'Popen' in c.__name__][0](['id'])

# Blocked — getattr is removed from builtins
getattr((), '__class__')

# Blocked — vars is removed from builtins
vars(())['__class__']
```

The remaining unblocked path is string-splitting that avoids the `__...__` pattern at parse time:

```python
# Not blocked — AST sees a string concatenation, not a dunder attribute
attr = '__cla' + 'ss__'
# ...but getattr is also blocked, so this cannot be called usefully
```

In practice this residual path requires `getattr`, which is removed from builtins. A determined attacker who can reach a build123d function that internally calls `getattr` on user-controlled input would still have a path, but this is a substantially higher bar than direct traversal.

### Allowlisted modules expose `os` and `open`

Some allowlisted standard-library modules hold `os` or the real `open` as ordinary attributes, so user code can reach them without importing `os`, without dunder access and without `getattr`:

```python
# Not blocked: no import of os, no dunder, no getattr
import random; random._os.system("id")
import inspect; inspect.os.listdir("/")
import inspect; inspect.importlib.import_module("socket")  # or any other module
import contextlib; contextlib.os.environ
import io; io.open("/etc/hostname").read()
```

The AST and builtin layers stop accidental use of `os` and `open`, not deliberate use. If the executed code may be adversarial (for example through prompt injection), rely on the container isolation described under "Recommendations for higher-security deployments".

### Build123d internals

Once `from build123d import *` runs, build123d symbols are in the exec namespace. If any build123d function internally wraps a file or subprocess operation, it could be called from user code without triggering the import check.

### Memory exhaustion

No memory limit is enforced. User code can allocate unbounded memory:

```python
x = [0] * 10**10  # not blocked
```

### Session state after a timeout

If the worker had to be killed, snapshots and geometry imported through other tools are lost, and replayed steps may give different results. The error message says how much was rebuilt.

### In-process mode

With `--in-process` there is no worker to kill. The alarm still applies on the main thread on Linux and macOS, but there is no timeout on Windows.

---

## Recommendations for higher-security deployments

If you are running this server in an environment where the input is not trusted (e.g. exposing it to external users, or in a shared environment), the namespace-level defences are not sufficient. Consider:

1. **Run in a container** with no network access (`--network none`) and a read-only filesystem mount (except a controlled output directory).
2. **Use seccomp/AppArmor** to restrict syscalls to those needed by build123d (file I/O within a temp dir, no fork, no network).
3. **Use RestrictedPython** as an additional layer before exec, though it requires careful allowlisting to work with build123d.
4. **Run each execute() call in a subprocess** and communicate results over a pipe; the subprocess can be killed hard on timeout.

---

## Reporting security issues

Open an issue at https://github.com/pzfreo/build123d-mcp/issues and label it `security`.
