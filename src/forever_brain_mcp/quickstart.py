"""Render local stdio config and optionally install a verified, offline bundle."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig

CLIENTS = ("claude-desktop", "cursor", "antigravity", "hermes", "codex", "openclaw")


def snippet(client: str, command: Path, vault: Path) -> str:
    """No client expands a tilde or invokes a shell to interpret our paths."""
    cmd, directory = str(command), str(vault)
    if any(not v.isprintable() for v in (cmd, directory)):
        raise ValueError("use printable characters in the executable and vault paths")
    quote = lambda s: json.dumps(s, ensure_ascii=False)
    if client == "codex":
        return (f"[mcp_servers.forever-brain]\ncommand = {quote(cmd)}\n\n"
                f"[mcp_servers.forever-brain.env]\nFOREVER_BRAIN_DIR = {quote(directory)}")
    if client == "hermes":
        return (f"mcp_servers:\n  forever-brain:\n    command: {quote(cmd)}\n"
                f"    env:\n      FOREVER_BRAIN_DIR: {quote(directory)}")
    if client in CLIENTS:
        entry = {"command": cmd, "args": [], "env": {"FOREVER_BRAIN_DIR": directory}}
        return json.dumps({"mcpServers": {"forever-brain": entry}}, indent=2, ensure_ascii=False)
    raise ValueError("unknown MCP client")


# pip's options restrict candidate discovery to local wheels. Also reject any
# network operations in its Python process, including a wheel's direct URL.
_LOCAL_PIP = """
import runpy, sys
def offline(event, args):
    if event in ('socket.getaddrinfo', 'socket.connect', 'socket.gethostbyname',
                 'socket.gethostbyaddr', 'socket.sendto', 'socket.sendmsg'):
        raise PermissionError('offline installer: network access is disabled')
sys.addaudithook(offline)
sys.argv[0] = 'pip'
runpy.run_module('pip', run_name='__main__')
"""


def install(bundle: Path, wheelhouse: Path, prefix: Path) -> None:
    """Install into a *new* venv at its final location to keep entry points valid."""
    dist = bundle / "dist"
    candidates = sorted(dist.glob("forever_brain_mcp-0.3.0-py3-none-any.whl"))
    if len(candidates) != 1:
        raise ValueError("expected exactly one 0.3.0 release wheel in the bundle's dist directory")
    if not wheelhouse.is_dir():
        raise ValueError("local wheelhouse missing (supply --wheelhouse with compatible wheels)")
    if os.path.lexists(prefix):
        raise ValueError("install prefix already exists. Use the installed quickstart or choose a new prefix")
    prefix.parent.mkdir(parents=True, exist_ok=True)
    prefix.mkdir(mode=0o700)  # Exclusive, even in a race with another installer.
    try:
        # No inherited package sources, proxies, user startup hooks or installs.
        env = {k: v for k, v in os.environ.items()
               if not k.upper().startswith(("PIP_", "PYTHON"))}
        env.update(PIP_CONFIG_FILE=os.devnull, PIP_NO_INDEX="1",
                   PIP_DISABLE_PIP_VERSION_CHECK="1", PYTHONNOUSERSITE="1")
        subprocess.run([sys.executable, "-I", "-B", "-m", "venv", str(prefix)],
                       env=env, stdout=sys.stderr, check=True)
        subprocess.run([str(prefix / "bin" / "python"), "-I", "-B", "-c", _LOCAL_PIP,
                        "--isolated", "--disable-pip-version-check", "--no-cache-dir",
                        "install", "--no-index", "--no-input", "--only-binary=:all:",
                        "--find-links", wheelhouse.as_uri(), str(candidates[0])],
                       env=env, stdout=sys.stderr, check=True)
        if not os.access(prefix / "bin" / "forever-brain-mcp", os.X_OK):
            raise ValueError("installed wheel has no executable forever-brain-mcp")
    except BaseException:
        shutil.rmtree(prefix)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="forever-brain-quickstart",
                                     description="Print a local MCP config. No vault or client config is opened.")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--dry-run", action="store_true", help="preview only (default)")
    action.add_argument("--apply", action="store_true", help="install offline into a new venv")
    parser.add_argument("--client", "--target", choices=(*CLIENTS, "all"), default="claude-desktop",
                        help="emit a ready-to-paste snippet (default: claude-desktop)")
    parser.add_argument("--prefix", type=Path, help="new venv location (or existing venv for a preview)")
    parser.add_argument("--vault", type=Path, help="vault path for the snippet; created by the server on first use")
    parser.add_argument("--bundle", type=Path, help="release folder containing dist/ and wheelhouse/")
    parser.add_argument("--wheelhouse", type=Path, help="alternate local folder of platform-compatible wheels")
    opts = parser.parse_args(argv)
    if sys.version_info < (3, 11) or os.name != "posix":
        parser.error("use Python 3.11+ on a POSIX host")
    base = Path.home() / ".local" / "share" / "forever-brain-030"
    try:
        absolute = lambda p: Path(os.path.abspath(p.expanduser()))
        vault = absolute(opts.vault or base / "vault")
        prefix = absolute(opts.prefix or base / "venv")
        if opts.prefix is None and opts.bundle is None and not opts.apply:
            command = Path(sysconfig.get_path("scripts")) / "forever-brain-mcp"
        else:
            command = prefix / "bin" / "forever-brain-mcp"
        clients = CLIENTS if opts.client == "all" else (opts.client,)
        output = [(name, snippet(name, command, vault)) for name in clients]
        if opts.apply:
            if opts.bundle is None:
                raise ValueError("supply --bundle RELEASE_DIRECTORY or run its install.sh")
            # Never create/delete installer files inside the selected vault.
            p, v = prefix.resolve(), vault.resolve()
            if p == v or p in v.parents or v in p.parents:
                raise ValueError("prefix and vault must be separate directories")
            bundle = absolute(opts.bundle)
            old_mask = os.umask(0o077)
            try:
                install(bundle, absolute(opts.wheelhouse or bundle / "wheelhouse"), prefix)
            finally:
                os.umask(old_mask)
            print("Installed offline. Paste the snippet into your client to connect.", file=sys.stderr)
        else:
            print("Preview only. No files changed.", file=sys.stderr)
        for name, result in output:
            if len(output) > 1:
                print(f"--- {name} ---")
            print(result)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        # An external tool may include implementation details in its arguments.
        message = (f"dependency installation failed (exit {exc.returncode}). Check the Python version "
                   "and local wheelhouse for this platform." if isinstance(exc, subprocess.CalledProcessError)
                   else str(exc))
        parser.exit(2, f"{parser.prog}: {message}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
