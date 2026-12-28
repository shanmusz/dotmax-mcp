"""Build and run the loopback DOTMAX gateway with a private photo inbox."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
from urllib.parse import urlsplit

parser = argparse.ArgumentParser()
parser.add_argument("--source", type=Path, help="Go mcp-server directory to build")
parser.add_argument("--config", type=Path, help="DOTMAX application configuration JSON")
args = parser.parse_args()
os.umask(0o077)
root = Path(__file__).resolve().parents[1] / ".local-dotmax"
root.mkdir(exist_ok=True)
inbox = root / "photos"
inbox.mkdir(exist_ok=True)
binary = root / "dotmax-mcp"
settings = root / "settings.json"
if args.source:
    build = ["go", "build", "-trimpath"]
    if (args.source / "internal/server/VERSION").is_file():
        revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=args.source,
                                  capture_output=True, text=True)
        if revision.returncode == 0:
            build += ["-ldflags", "-X dotmax/mcp/internal/server.GitSHA=" + revision.stdout.strip()]
    else:
        # Older source trees predate the embedded VERSION file.
        version = json.loads((root.parent / ".claude-plugin/plugin.json").read_text())["version"]
        build += ["-ldflags", "-X dotmax/mcp/internal/server.ServerVersion=" + version]
    subprocess.run(build + ["-o", binary, "./cmd/dotmax-mcp"],
                   cwd=args.source, check=True)
if args.config:
    config = json.loads(args.config.read_text())
    values = {}
    for key, name, suffix in [("DOTMAX_AUTH_URL", "AUTH_BASE_URL", "/auth"),
                               ("DOTMAX_API_URL", "BIZ_BASE_URL", "/guangxue")]:
        url = urlsplit(config[key])
        if url.scheme != "https" or not url.hostname or url.path.rstrip("/") not in ("", suffix):
            parser.error(f"Invalid {key}")
        values[name] = f"https://{url.netloc}{suffix}"
    values["AUTH_PLATFORM_ID"] = config["DOTMAX_CLIENT_ID"]
    values["AUTH_TENANT_ID"] = config["DOTMAX_TENANT_ID"]
    settings.write_text(json.dumps(values))
if not binary.is_file() or not settings.is_file():
    parser.error("Provide --source and --config on first launch")
key = root / "signing.key"
if not key.exists():
    with key.open("x") as output:
        output.write(secrets.token_hex(32))
env = dict(json.loads(settings.read_text()), PORT="18734",
           PUBLIC_BASE_URL="http://127.0.0.1:18734", STATE_FILE=str(root / "state.enc"),
           SIGNING_SECRET=key.read_text())
os.execve(binary, [str(binary), "-local-photos", str(inbox)], env)
