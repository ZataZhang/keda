"""显式启用的协调服务进程入口。"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from backend.api.coordinated_authority_http import CoordinatedAuthorityHTTPServer
from backend.core.shared.models.coordinated_authority import CoordinatedAuthorityDisabled
from backend.core.use_cases.coordinated_authority_factory import (
    create_coordinated_authority_server,
    load_coordinated_authority_server_settings,
)


def main() -> int:
    """读取独立机器配置并绑定回环地址，未配置时不启动。"""
    parser = argparse.ArgumentParser(
        description="Run the explicitly configured coordination service."
    )
    parser.add_argument(
        "--config", type=Path, required=True, help="Absolute path to private machine TOML."
    )
    arguments = parser.parse_args()
    try:
        settings = load_coordinated_authority_server_settings(arguments.config)
        service, client_token = create_coordinated_authority_server(settings)
        server = CoordinatedAuthorityHTTPServer(
            ("127.0.0.1", settings.listen_port), service, settings.authority_id, client_token
        )
    except CoordinatedAuthorityDisabled:
        print("Coordination authority is disabled.", file=sys.stderr)
        return 2
    except (OSError, ValueError, RuntimeError):
        print(
            "Coordination authority configuration or credentials are unavailable.", file=sys.stderr
        )
        return 2
    print(f"coordinated authority listening on 127.0.0.1:{server.server_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
