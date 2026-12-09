"""Adapters for documented provider CLI and API surfaces."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


PROVIDERS = {
    "qoder-cn": ("Qoder CN", "qoderclicn", True),
    "workbuddy": ("WorkBuddy AI", "codebuddy", True),
    "claude": ("Claude Code", "claude", True),
    "doubao": ("豆包", None, False),
    "hermes": ("Hermes Agent", "hermes", False),
    "opencode": ("OpenCode", "opencode", True),
    "codex": ("Codex CLI", "codex", True),
}
MODEL_LIST_COMMANDS = {"opencode": "models", "workbuddy": "--help"}


def valid_model_id(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/@+#=\-]{0,159}", value) is not None


def can_review(spec):
    return PROVIDERS[spec["provider"]][2] if "provider" in spec else spec.get("can_review", True)


def can_execute(spec):
    return spec.get("can_execute", False) if "provider" in spec else spec.get("can_execute", True)


def provider_info():
    items = [{key: item[key] for key in ("id", "label", "available", "review", "detected", "source", "model_required")}
             for item in scan_providers().values()]
    detected = bool(shutil.which("agy") or shutil.which("antigravity"))
    items.append({"id": "antigravity", "label": "Antigravity", "available": False, "review": False,
                  "detected": detected, "source": "已检测到 CLI · 暂停接入" if detected else "暂停接入"})
    for item in items:
        item["model_list"] = item["available"] and item["id"] in MODEL_LIST_COMMANDS
    return items


def list_models(provider):
    argv = scan_providers()[provider]["argv"]
    if not argv:
        raise ValueError("未找到该 Agent 的 CLI。")
    try:
        result = subprocess.run([*argv, MODEL_LIST_COMMANDS[provider]], stdin=subprocess.DEVNULL,
                                capture_output=True, encoding="utf-8", errors="replace", timeout=12)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("读取模型列表失败，可以继续手填模型 ID。") from None
    if result.returncode:
        raise ValueError("CLI 未能列出模型，可以继续手填模型 ID。")

    if provider == "workbuddy":
        match = re.search(r"^\s*--model\s+<model>[^\r\n]*?Currently supported:\s*\(([^)]+)\)",
                          result.stdout, re.MULTILINE)
        candidates = match[1].split(",") if match else []
    else:
        candidates = [line for line in result.stdout.splitlines() if "/" in line]
    models = [item.strip() for item in candidates]
    return list(dict.fromkeys(model for model in models if valid_model_id(model)))


def installed_desktops():
    if os.name != "nt":
        return {}
    import winreg

    prefixes = (("workbuddy ai", "workbuddy"), ("qoder cn", "qoder-cn"), ("豆包", "doubao"), ("workbuddy", "workbuddy"))
    directories = {}
    uninstall = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive, view in [(winreg.HKEY_CURRENT_USER, 0), (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
                       (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY)]:
        try:
            with winreg.OpenKey(hive, uninstall, access=winreg.KEY_READ | view) as root:
                for index in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, index)) as key:
                            name = winreg.QueryValueEx(key, "DisplayName")[0].casefold()
                            provider = next((item for prefix, item in prefixes if name.startswith(prefix)), None)
                            if not provider:
                                continue
                            try:
                                location = winreg.QueryValueEx(key, "InstallLocation")[0]
                            except OSError:
                                location = ""
                            if not location:
                                icon = winreg.QueryValueEx(key, "DisplayIcon")[0]
                                location = Path(re.sub(r",\s*-?\d+$", "", icon).strip('"')).parent
                            base = Path(os.path.expandvars(str(location).strip('"')))
                            if base.is_absolute():
                                directories.setdefault(provider, []).append(base)
                    except (OSError, AttributeError, TypeError):
                        continue
        except OSError:
            continue
    return directories


def registered_windows_path():
    if os.name != "nt":
        return ""
    import winreg

    locations = ((winreg.HKEY_CURRENT_USER, "Environment"),
                 (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"))
    directories = []
    for hive, location in locations:
        try:
            with winreg.OpenKey(hive, location) as key:
                value, _ = winreg.QueryValueEx(key, "Path")
        except OSError:
            continue
        if isinstance(value, str):
            for part in os.path.expandvars(value).split(os.pathsep):
                directory = part.strip().strip('"')
                if Path(directory).is_absolute():
                    directories.append(directory)
    return os.pathsep.join(directories)


def scan_providers():
    desktop = installed_desktops()
    result = {}
    for provider, (label, command, review) in PROVIDERS.items():
        roots = desktop.get(provider, [])
        argv = default_cli(provider, command, roots) if command else []
        ready = bool(argv) if command else bool(os.getenv("ARK_API_KEY"))
        source = "命令行" if ready else "缺少命令行"
        if provider == "workbuddy" and len(argv) > 1:
            source = "桌面端自带 CLI"
        elif provider == "doubao":
            source = ("火山方舟已配置 · 可添加模型" if ready else "需要火山方舟 API 配置")
        elif not ready and roots:
            source = "已安装桌面端，缺少官方 CLI"
        result[provider] = {"id": provider, "label": label, "available": ready, "argv": argv,
                            "review": review, "detected": bool(ready or roots), "source": source,
                            "model_required": provider == "doubao" and ready and not os.getenv("ARK_MODEL_ID")}
    return result


def default_cli(provider, command, roots):
    executable = shutil.which(command + ".exe") or shutil.which(command)
    if not executable:
        new_path = registered_windows_path()
        if new_path:
            executable = shutil.which(command + ".exe", path=new_path) or shutil.which(command, path=new_path)
    if executable:
        if provider == "opencode" and Path(executable).suffix.lower() == ".cmd":
            native = Path(executable).parent / "node_modules" / "@opencode" / "cli" / "bin" / "opencode.exe"
            if native.is_file():
                return [str(native)]
        return [executable]
    if provider == "qoder-cn":
        for parent in [Path.home() / ".local", Path.home() / ".qoder-cn", *roots]:
            candidate = parent / "bin" / "qoderclicn.exe"
            if candidate.is_file():
                return [str(candidate)]
    if provider == "codex" and os.name == "nt":
        local = os.getenv("LOCALAPPDATA")
        if local:
            binaries = list((Path(local) / "OpenAI" / "Codex" / "bin").glob("*/codex.exe"))
            if binaries:
                return [str(max(binaries, key=lambda path: path.stat().st_mtime_ns))]
    if provider == "workbuddy":
        node = shutil.which("node")
        if node:
            for root in roots:
                builds = root / "versions"
                versions = sorted(builds.glob("*"), key=lambda path: tuple(map(int, re.findall(r"\d+", path.name))),
                                  reverse=True)
                for base in [root, *versions]:
                    script = base / "resources" / "app.asar.unpacked" / "cli" / "dist" / "codebuddy-lite-wb.mjs"
                    if script.is_file():
                        return [node, str(script)]
    return []


def validate_provider(spec):
    provider = spec.get("provider")
    if not isinstance(provider, str) or provider not in PROVIDERS:
        raise ValueError("Unknown provider. Choose: " + ", ".join(PROVIDERS))
    if provider in ("doubao", "hermes") and spec.get("can_execute"):
        raise ValueError(f"{provider} is available for discussion and voting")
    if "model" in spec and not valid_model_id(spec["model"]):
        raise ValueError("Use a valid provider model ID")
    if "can_execute" in spec and type(spec["can_execute"]) is not bool:
        raise ValueError("can_execute must be a boolean")
    if "command" in spec:
        command = spec["command"]
        if not isinstance(command, list) or not command or not all(
            isinstance(item, str) and item for item in command
        ):
            raise ValueError("command must be a nonempty array of executable and arguments")


def cli_command(spec):
    fallback = PROVIDERS[spec["provider"]][1]
    if "command" in spec:
        return spec["command"]
    return default_cli(spec["provider"], fallback, installed_desktops().get(spec["provider"], [])) or [fallback]


def doubao_reply(spec, prompt, timeout):
    key = os.getenv("ARK_API_KEY")
    model = spec.get("model") or os.getenv("ARK_MODEL_ID")
    if not key or not model:
        raise ValueError("Configure ARK_API_KEY and ARK_MODEL_ID for Volcengine Ark")
    body = {"model": model, "messages": [{"role": "user", "content": prompt}], "stream": False}
    request = Request(
        "https://ark.cn-beijing.volces.com/api/v3/chat/completions",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            result = json.load(response)["choices"][0]["message"]["content"]
    except HTTPError as error:
        descriptions = {
            401: "火山方舟鉴权失败，请检查 ARK_API_KEY",
            403: "火山方舟拒绝访问，请检查账户的模型权限",
            404: "火山方舟模型不可用，请检查模型 ID 或 Endpoint ID",
            429: "火山方舟请求被限流，请检查服务额度后稍后重试",
        }
        raise ValueError(descriptions.get(error.code, f"火山方舟返回 HTTP {error.code}")) from None
    except (URLError, KeyError, IndexError, TypeError, json.JSONDecodeError):
        raise ValueError("Volcengine Ark did not return a usable response") from None
    if not isinstance(result, str):
        raise ValueError("Volcengine Ark did not return text")
    return result


def opencode_text_parts(stdout):
    parts = []
    for line in stdout.splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        if event.get("type") == "error":
            raise ValueError(cli_failure(event))
        if event.get("type") == "text":
            parts.append(event["part"]["text"])
    if not parts:
        raise ValueError("OpenCode returned no message text")
    return parts


def codex_result(stdout):
    answer = None
    for line in stdout.splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        item = event.get("item") or {}
        if event.get("type") == "item.completed" and item.get("type") == "agent_message":
            answer = item.get("text")
        if event.get("type") == "turn.failed":
            raise ValueError(cli_failure(event))
    if not isinstance(answer, str):
        raise ValueError("Codex did not return a final message")
    return answer


def public_delta(event, kind):
    if kind == "codex" and event.get("type") == "item.completed":
        item = event.get("item")
        if isinstance(item, dict) and item.get("type") == "agent_message":
            message = item.get("text")
            if isinstance(message, str) and message.strip():
                return message + "\n\n"
    if kind == "opencode" and event.get("type") == "text":
        return (event.get("part") or {}).get("text")
    if kind != "stream-json" or event.get("type") != "stream_event":
        return None
    inner = event.get("event") or {}
    delta = inner.get("delta") or {}
    if inner.get("type") == "content_block_delta" and delta.get("type") == "text_delta":
        return delta.get("text")
    return None


def cli_reply(spec, phase, prompt, cwd, timeout, on_text=None):
    provider = spec["provider"]
    argv = cli_command(spec)
    model = ["--model", spec["model"]] if spec.get("model") else []
    execute = phase == "execute"
    tools = "Read,Glob,Grep,Edit,Write" if execute else "Read,Glob,Grep"
    mode = "acceptEdits" if execute else "plan"
    if provider == "claude":
        args = ["-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
                "--safe-mode", "--strict-mcp-config",
                "--no-session-persistence", "--tools", tools, "--permission-mode", mode]
    elif provider == "workbuddy":
        args = ["-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages", "--strict-mcp-config",
                "--no-session-persistence", "--tools", tools, "--permission-mode", mode]
    elif provider == "qoder-cn":
        mode = "accept_edits" if execute else "plan"
        args = ["-p", "-o", "stream-json", "--strict-mcp-config", "--allowed-tools", tools,
                "--no-session-persistence", "--permission-mode", mode]
    elif provider == "hermes":
        args = ["chat", "--query-file", "-", "--oneshot", "--quiet", "--toolsets", "web"]
    elif provider == "codex":
        sandbox = "workspace-write" if execute else "read-only"
        args = ["-a", "never", "exec", "--sandbox", sandbox, "--json", "--ephemeral", "--skip-git-repo-check"]
    else:
        # The documented --file interface avoids exposing task text in process arguments.
        with tempfile.TemporaryDirectory(prefix="accord-prompt-") as directory:
            path = Path(directory) / "request.json"
            path.write_text(prompt, encoding="utf-8")
            permissions = {"*": "deny", "read": "allow", "glob": "allow", "grep": "allow"}
            if execute:
                permissions["edit"] = "allow"
            env = dict(os.environ)
            env["OPENCODE_CONFIG_CONTENT"] = json.dumps({"permission": permissions})
            args = ["run", "--format", "json", "--archived", "--file", str(path), "--",
                    "Process the attached JSON request and return the requested JSON response."]
            result = run_cli(argv + args[:4] + model + args[4:], b"", cwd, timeout, env, "opencode", on_text)
            return result, "opencode"

    output = {"hermes": "text", "codex": "codex"}.get(provider, "stream-json")
    if provider == "codex":
        model = model + ["-"]
    return run_cli(argv + args + model, prompt.encode("utf-8"), cwd, timeout, kind=output, on_text=on_text), output


def provider_diagnostic(detail):
    # Raw error output stays private. Only a fixed description is returned to the journal.
    content = detail.lower()
    if re.search(
        r"not logged|login required|please log ?in|sign in|unauthori[sz]ed|auth(?:entication)?[_ -]?error"
        r"|authentication.{0,60}user not found|token[_ -]expired|invalid[_ -]token|invalid[_ -]api[_ -]key"
        r"|\b(?:providerautherror|authenticationerror|authenticationfailed)\b"
        r'|"status(?:_?code)?"\s*:\s*401\b'
        r"|account.*login|未登录|请先登录|登录失效", content
    ):
        return "CLI 报告登录或鉴权失败，请检查客户端的 CLI 登录状态"
    checks = [
        (("model_not_found", "modelnotfound", "invalid_model", "model not found", "unknown model", "模型不存在"),
         "CLI 报告模型不可用，请检查当前模型 ID 和账户权限"),
        (("insufficient_quota", "billing_error", "quota exceeded", "额度不足"), "CLI 报告账户额度或计费异常"),
        (("rate_limit", "ratelimiterror", "too many requests", "限流"), "CLI 报告请求被限流"),
        (("econnrefused", "etimedout", "enotfound", "network error", "网络错误"), "CLI 报告网络连接失败"),
    ]
    for needles, message in checks:
        if any(needle in content for needle in needles):
            return message
    return None


def cli_failure(event):
    return (provider_diagnostic(json.dumps(event, ensure_ascii=False))
            or "CLI 返回错误事件，未报告可识别的登录、模型或网络错误")


def cli_exit_error(code, detail):
    return ValueError(provider_diagnostic(detail) or f"Provider CLI exited with code {code}; check login and CLI version")


def run_cli(argv, prompt, cwd, timeout, env=None, kind=None, on_text=None):
    if on_text and kind in ("stream-json", "opencode", "codex"):
        return read_live(argv, prompt, cwd, timeout, env, kind, on_text)
    result = subprocess.run(argv, input=prompt, capture_output=True, cwd=cwd, timeout=timeout, env=env)
    if result.returncode:
        detail = result.stderr[-24_000:] + b"\n" + result.stdout[-24_000:]
        raise cli_exit_error(result.returncode, detail.decode("utf-8", errors="replace"))
    return result.stdout.decode("utf-8-sig")


def read_live(argv, prompt, cwd, timeout, env, kind, on_text):
    with tempfile.TemporaryFile() as stderr, subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
                          cwd=cwd, env=env) as process:
        messages = Queue()
        lines = []

        def send():
            try:
                with process.stdin:
                    process.stdin.write(prompt)
            except OSError:
                pass

        def receive():
            try:
                for line in process.stdout:
                    messages.put(line)
            finally:
                messages.put(None)

        Thread(target=send, daemon=True).start()
        Thread(target=receive, daemon=True).start()
        deadline = time.monotonic() + timeout
        try:
            while True:
                line = messages.get(timeout=max(0, deadline - time.monotonic()))
                if line is None:
                    break
                decoded = line.decode("utf-8-sig")
                lines.append(decoded)
                try:
                    event = json.loads(decoded)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    delta = public_delta(event, kind)
                    if isinstance(delta, str) and delta:
                        on_text(delta)
            if process.wait(timeout=max(0, deadline - time.monotonic())):
                size = stderr.seek(0, os.SEEK_END)
                stderr.seek(max(0, size - 24_000))
                diagnostics = stderr.read().decode("utf-8", errors="replace")
                raise cli_exit_error(process.returncode, diagnostics + "\n" + "".join(lines)[-24_000:])
        except BaseException as error:
            if process.poll() is None:
                process.kill()
            if isinstance(error, Empty):
                raise subprocess.TimeoutExpired(argv, timeout) from None
            raise
        return "".join(lines)
