"""隔离测试使用的 gh 传输适配器，只连接夹具的本地 HTTPS 代理。"""

import sys
import os
import json
import http.client
import ssl
import urllib.parse
from pathlib import Path

root = Path(os.environ["RV_SCENE_ROOT"])
args = sys.argv[1:]
with (root / "gh-log").open("a", encoding="utf-8") as out:
    print(str(args)[:200], file=out)


def reply(value):
    """输出夹具响应后结束本次命令。"""
    print(value if isinstance(value, str) else json.dumps(value))
    sys.exit(0)


def argument_value(flag: str) -> str:
    """读取 gh 参数对应的值。"""
    return args[args.index(flag) + 1]


if args[:2] == ["auth", "status"]:
    reply(
        "github.com\n  ✓ Logged in to github.com account rv-bot (GH_TOKEN)\n  - Active account: true"
    )
if args[0] == "--version":
    reply("gh version 2.72.0")
create = args[:2] == ["pr", "create"]
if create:
    args = [
        "api",
        "-X",
        "POST",
        "repos/" + argument_value("--repo") + "/pulls",
        "-f",
        "title=" + argument_value("--title"),
        "-f",
        "head=" + argument_value("--head"),
        "-f",
        "base=" + argument_value("--base"),
        "-F",
        "body=@" + argument_value("--body-file"),
    ]
if args[0] != "api":
    sys.exit("Unsupported fixture transport: " + str(args)[:90])
method = (
    argument_value("-X")
    if "-X" in args
    else argument_value("--method")
    if "--method" in args
    else "GET"
)
endpoint = next(
    a for a in args[1:] if a.startswith(("repos/", "/", "user", "rate_limit", "graphql"))
)
fields = {}
for i, k in enumerate(args):
    if k in ["-f", "-F", "--field", "--raw-field"]:
        key, _, v = args[i + 1].partition("=")
        if k == "-F" and v.startswith("@"):
            v = Path(v[1:]).read_text(encoding="utf-8")
        if key.endswith("[]"):
            fields.setdefault(key[:-2], []).append(v)
        else:
            fields[key] = v
if "--input" in args:
    fields = json.loads(
        sys.stdin.read()
        if argument_value("--input") == "-"
        else Path(argument_value("--input")).read_text(encoding="utf-8")
    )
if fields and method == "GET":
    endpoint += ("&" if "?" in endpoint else "?") + urllib.parse.urlencode(fields, doseq=True)
proxy = urllib.parse.urlparse(os.environ["HTTPS_PROXY"])
assert proxy.hostname == "127.0.0.1"
conn = http.client.HTTPSConnection(
    "127.0.0.1", proxy.port, context=ssl.create_default_context(cafile=str(root / "forge-cert.pem"))
)
conn.set_tunnel("api.github.com")
conn.request(
    method,
    "/" + endpoint.lstrip("/"),
    None if method == "GET" else json.dumps(fields),
    {"Content-Type": "application/json"},
)
try:
    r = conn.getresponse()
except http.client.RemoteDisconnected:
    sys.exit("gh: connection reset by peer")
s = r.read().decode()
if r.status >= 400:
    sys.exit(f"gh: {s} (HTTP {r.status})")
if "--include" in args or "-i" in args:
    print(f"HTTP/2 {r.status} OK\r\n\r\n", end="")
if "--slurp" in args:
    s = "[" + s + "]"
if "--jq" in args or "-q" in args:
    import subprocess

    s = subprocess.check_output(
        ["jq", "-r", argument_value("--jq" if "--jq" in args else "-q")], input=s, text=True
    )
reply(json.loads(s)["html_url"] if create else s)
