"""隔离协调协议样例：SQLite 记账，Git bare 引用执行条件更新。"""

from __future__ import annotations

import json
import socket
import sqlite3
import subprocess
import threading
import time
from contextlib import suppress
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4


class _DropResponse(Exception):
    """样例在实际更新 Git 后模拟连接断开。"""


class IsolatedAuthorityServer(ThreadingHTTPServer):
    """为写入完成后中断客户端提供可控的隔离同步点。"""

    def __init__(self, handler: type[BaseHTTPRequestHandler]) -> None:
        super().__init__(("127.0.0.1", 0), handler)
        self.drop_started = threading.Event()
        self.drop_release = threading.Event()


class IsolatedAuthority:
    """仅供测试的托管边界，不代表真实 GitHub 保护或权限。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.db = root / "authority.db"
        self.lock = threading.RLock()
        with sqlite3.connect(self.db) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS store (id INTEGER PRIMARY KEY, value TEXT)"
            )
            connection.execute(
                "INSERT OR IGNORE INTO store VALUES (1, ?)",
                (json.dumps({"plans": {}, "reservations": {}, "ordinary": {}, "generation": 0}),),
            )

    def _git(self, name: str, *arguments: str, input_text: str | None = None) -> str:
        return subprocess.run(
            ["git", "--git-dir", str(self.root / f"{name}.git"), *arguments],
            input=input_text,
            text=True,
            capture_output=True,
            check=True,
        ).stdout.strip()

    def _fixture(self) -> dict:
        return json.loads((self.root / "state.json").read_text(encoding="utf-8"))

    def _now(self) -> float:
        return time.time() + self._fixture().get("clock_offset_seconds", 0)

    def _assessment(self, payload: dict) -> dict:
        candidate = payload["candidate"]
        fixture = self._fixture()
        assessments = []
        for index in payload["indices"]:
            member = candidate["members"][index]
            name = member["repo_id"]
            if name not in {"alpha", "beta", "gamma"} or member["repository"] != f"example/{name}":
                raise ValueError("unregistered fixture member")
            state = fixture[name]
            head, base = self._git(
                name, "rev-parse", "refs/heads/topic", "refs/heads/main"
            ).splitlines()
            matches = (
                member["head"] == head and member["base_head"] == base and member["base"] == "main"
            )
            changed = self._git(name, "diff", "--name-only", f"{base}...{head}").splitlines()
            verified = (
                subprocess.run(
                    [
                        "git",
                        "--git-dir",
                        str(self.root / f"{name}.git"),
                        "diff",
                        "--check",
                        f"{base}...{head}",
                    ],
                    capture_output=True,
                    check=False,
                ).returncode
                == 0
            )
            assessments.append(
                {
                    **member,
                    "evidence": {
                        "effective_permission": bool(matches and state["push"]),
                        "review_and_protection": bool(
                            matches
                            and state["review"]
                            and state["branch_protected"]
                            and state["checks"]
                        )
                        if state["review"] is not None
                        else None,
                        "local_verification": bool(matches and verified),
                        "final_forbidden_scan": bool(
                            matches and all(path != ".env" for path in changed)
                        ),
                    },
                }
            )
        return {
            "plan_digest": candidate["digest"],
            "policy_version": fixture["policy_version"],
            "compatibility_verified": fixture["compatible"],
            "writer_control": {
                "exclusive_writer": fixture["exclusive_writer"],
                "legacy_clients_fenced": fixture["legacy_clients_fenced"],
                "native_auto_merge_disabled": fixture["native_auto_merge_disabled"],
            },
            "members": assessments,
        }

    @staticmethod
    def _key(member: dict) -> str:
        return f"{member['repository_node_id']}#{member['pr']}"

    def _release_owned_reservations(self, store: dict, plan: dict, plan_id: str) -> None:
        """仅解除仍由本计划持有的成员，保留其他计划的预留。"""
        for step in plan["steps"]:
            key = self._key(step["member"])
            if store["reservations"].get(key) == plan_id:
                del store["reservations"][key]

    @staticmethod
    def _status(plan: dict, plan_id: str) -> dict:
        return {
            "plan_id": plan_id,
            "plan_digest": plan["candidate"]["digest"],
            "policy_version": plan["policy_version"],
            "approval_id": plan["approval_id"],
            "approved_by": plan["approved_by"],
            "generation": plan["generation"],
            "state": plan["state"],
            "steps": plan["steps"],
        }

    def _all_eligible(self, plan_id: str, candidate: dict, indices: list[int], policy: str) -> bool:
        assessment = self._assessment(
            {"plan_id": plan_id, "candidate": candidate, "indices": indices}
        )
        return (
            assessment["policy_version"] == policy
            and assessment["compatibility_verified"] is True
            and all(assessment["writer_control"].values())
            and all(all(member["evidence"].values()) for member in assessment["members"])
        )

    def handle(self, operation: str, payload: dict) -> dict:
        """在持久事务内串行化预约与条件写入。"""
        dropped = False
        with self.lock, sqlite3.connect(self.db) as connection:
            connection.execute("BEGIN IMMEDIATE")
            store = json.loads(
                connection.execute("SELECT value FROM store WHERE id=1").fetchone()[0]
            )
            result, dropped = self._handle_locked(store, operation, payload)
            connection.execute("UPDATE store SET value=? WHERE id=1", (json.dumps(store),))
        fault = self._fixture().get("drop_control_response")
        if fault in {"acquire", "intent"} and operation == fault:
            dropped = True
        elif (
            fault == "first-reconcile"
            and operation == "reconcile"
            and len(result.get("steps", [])) >= 2
            and result["steps"][0]["state"] == "merged"
            and result["steps"][1]["state"] == "pending"
        ):
            dropped = True
        with (self.root / "authority-requests.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(
                json.dumps(
                    {
                        "operation": operation,
                        "plan_id": payload.get("plan_id"),
                        "index": payload.get("index"),
                        "repository": payload.get("repository"),
                        "issue": payload.get("issue"),
                        "pr": payload.get("pr"),
                        "state": result.get("state"),
                    }
                )
                + "\n"
            )
        if dropped:
            raise _DropResponse
        return {"version": 1, "authority_id": "fixture-authority", **result}

    def _handle_locked(self, store: dict, operation: str, payload: dict) -> tuple[dict, bool]:
        if operation == "assess":
            return self._assessment(payload), False
        if operation.startswith("ordinary_"):
            return self._ordinary(store, operation, payload), False
        plan_id = payload["plan_id"]
        if operation == "approve":
            candidate = payload["candidate"]
            preview = payload["preview"]
            indices = list(range(len(candidate["members"])))
            policy = payload["policy_version"]
            canonical = {
                key: preview[key] for key in ("members", "compatibility", "group_blockers")
            }
            digest = sha256(
                json.dumps(
                    canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ).encode("utf-8")
            ).hexdigest()
            if (
                plan_id in store["plans"]
                or digest != candidate["digest"]
                or preview["digest"] != digest
                or preview["compatibility"] != candidate["compatibility"]
                or len(preview["members"]) != len(candidate["members"])
                or any(
                    any(observed.get(key) != value for key, value in member.items())
                    for observed, member in zip(
                        preview["members"], candidate["members"], strict=True
                    )
                )
                or not self._all_eligible(plan_id, candidate, indices, policy)
            ):
                raise ValueError("approval conflict or eligibility changed")
            store["plans"][plan_id] = {
                "candidate": candidate,
                "preview": payload["preview"],
                "policy_version": policy,
                "state": "approved",
                "owner": None,
                "generation": 0,
                "approval_id": uuid4().hex,
                "approved_by": "fixture-operator",
                "steps": [
                    {"member": member, "state": "pending"} for member in candidate["members"]
                ],
            }
            return {
                "plan_id": plan_id,
                "plan_digest": candidate["digest"],
                "policy_version": policy,
                "state": "approved",
                "approval_id": store["plans"][plan_id]["approval_id"],
                "approved_by": "fixture-operator",
            }, False
        plan = store["plans"].get(plan_id)
        if plan is None:
            if operation == "status":
                return {"plan_id": plan_id, "state": "not_found"}, False
            raise ValueError("unknown plan")
        if operation == "status":
            return self._status(plan, plan_id), False
        if operation == "snapshot":
            return {
                "plan_id": plan_id,
                "plan_digest": plan["candidate"]["digest"],
                "preview": plan["preview"],
            }, False
        if operation == "reconcile":
            owner = plan["owner"]
            if owner is not None and self._now() < owner["expires_at"]:
                same_owner = all(payload.get(key) == owner[key] for key in ("lease", "generation"))
                if not same_owner and any(
                    step["state"] in {"intent", "unknown"} for step in plan["steps"]
                ):
                    raise ValueError("active owner has an unresolved operation")
            self._reconcile(store, plan, plan_id)
            return self._status(plan, plan_id), False
        if operation == "cancel":
            if payload.get("plan_digest") != plan["candidate"]["digest"]:
                raise ValueError("digest mismatch")
            if any(step["state"] in {"intent", "unknown"} for step in plan["steps"]):
                raise ValueError("operation unknown")
            for step in plan["steps"]:
                if step["state"] not in {"merged", "external"}:
                    step["state"] = "cancelled"
            self._release_owned_reservations(store, plan, plan_id)
            plan["state"] = "cancelled"
            plan["owner"] = None
            return self._status(plan, plan_id), False
        if operation == "acquire":
            return self._acquire(store, plan, plan_id, payload), False
        if operation in {"intent", "merge"}:
            return self._step(store, plan, plan_id, operation, payload)
        raise ValueError("unknown operation")

    def _acquire(self, store: dict, plan: dict, plan_id: str, payload: dict) -> dict:
        if (
            payload.get("plan_digest") != plan["candidate"]["digest"]
            or payload.get("approval_id") != plan["approval_id"]
            or payload.get("policy_version") != plan["policy_version"]
        ):
            raise ValueError("digest mismatch")
        if plan["state"] in {"completed", "cancelled"}:
            raise ValueError("plan is closed")
        if plan["state"] != "approved" and not payload.get("resume"):
            raise ValueError("resume required")
        previous_owner = plan["owner"]
        if previous_owner is not None:
            if self._now() < previous_owner["expires_at"]:
                raise ValueError("an active or uncertain coordinator already owns this plan")
            self._reconcile(store, plan, plan_id)
            if any(step["state"] in {"intent", "unknown", "external"} for step in plan["steps"]):
                raise ValueError("previous owner or remote result cannot be reconciled")
            if plan["state"] == "completed":
                raise ValueError("plan is closed")
            plan["owner"] = None
        pending = [index for index, step in enumerate(plan["steps"]) if step["state"] != "merged"]
        if not self._all_eligible(plan_id, plan["candidate"], pending, plan["policy_version"]):
            raise ValueError("eligibility changed")
        for index in pending:
            key = self._key(plan["steps"][index]["member"])
            if key in store["ordinary"] or store["reservations"].get(key) not in (None, plan_id):
                raise ValueError("member already reserved")
        for index in pending:
            store["reservations"][self._key(plan["steps"][index]["member"])] = plan_id
        store["generation"] += 1
        owner = {
            "owner_id": payload["owner_id"],
            "lease": uuid4().hex,
            "generation": store["generation"],
            "expires_at": self._now() + self._fixture().get("lease_seconds", 120),
        }
        plan.update(owner=owner, state="active", generation=store["generation"])
        return {
            "plan_id": plan_id,
            "plan_digest": plan["candidate"]["digest"],
            "approval_id": plan["approval_id"],
            "policy_version": plan["policy_version"],
            "reserved_members": [
                {
                    "repository_node_id": plan["steps"][index]["member"]["repository_node_id"],
                    "pr": plan["steps"][index]["member"]["pr"],
                }
                for index in pending
            ],
            "lease_durable": True,
            "previous_owners_fenced": True,
            **owner,
        }

    def _step(
        self, store: dict, plan: dict, plan_id: str, operation: str, payload: dict
    ) -> tuple[dict, bool]:
        owner = plan["owner"]
        if (
            owner is None
            or plan["state"] != "active"
            or self._now() >= owner["expires_at"]
            or any(payload.get(key) != owner[key] for key in ("lease", "generation"))
        ):
            raise ValueError("stale fence")
        index = payload["index"]
        if type(index) is not int or not 0 <= index < len(plan["steps"]):
            raise ValueError("invalid step index")
        step = plan["steps"][index]
        member = step["member"]
        if any(previous["state"] != "merged" for previous in plan["steps"][:index]):
            raise ValueError("out of order")
        if (
            payload.get("expected_head") != member["head"]
            or payload.get("expected_base") != member["base_head"]
        ):
            raise ValueError("version mismatch")
        remaining = [
            position for position, record in enumerate(plan["steps"]) if record["state"] != "merged"
        ]
        if any(
            store["reservations"].get(self._key(plan["steps"][position]["member"])) != plan_id
            or self._key(plan["steps"][position]["member"]) in store["ordinary"]
            for position in remaining
        ):
            raise ValueError("member reservation is missing or owned by another writer")
        if not self._all_eligible(plan_id, plan["candidate"], remaining, plan["policy_version"]):
            raise ValueError("eligibility changed")
        if operation == "intent":
            if step["state"] not in {"pending", "failed"}:
                raise ValueError("unresolved previous intent")
            step.update(state="intent", attempt_id=payload["attempt_id"])
            return {"state": "intent", "attempt_id": payload["attempt_id"]}, False
        if step["state"] != "intent" or step["attempt_id"] != payload["attempt_id"]:
            raise ValueError("intent mismatch")
        name = member["repo_id"]
        fixture = self._fixture()
        if fixture[name].get("fail_merge"):
            step.update(
                state="failed",
                confirmed_not_applied=True,
                observed_head=member["head"],
                observed_merged=False,
                target_branch=member["base"],
            )
            plan.update(state="stopped", owner=None)
            return {"state": "failed", "attempt_id": payload["attempt_id"]}, False
        commands = (
            "start\n"
            f"update refs/heads/main {member['head']} {member['base_head']}\n"
            f"create refs/kc/receipts/{payload['attempt_id']} {member['head']}\n"
            "prepare\ncommit\n"
        )
        self._git(name, "update-ref", "--stdin", input_text=commands)
        step["state"] = "unknown"
        if fixture[name].get("drop_response"):
            plan.update(state="stopped", owner=None)
            return {}, True
        return {"state": "accepted", "attempt_id": payload["attempt_id"]}, False

    def _reconcile(self, store: dict, plan: dict, plan_id: str) -> None:
        for step in plan["steps"]:
            if step["state"] in {"pending", "failed"}:
                member = step["member"]
                observed_base = self._git(member["repo_id"], "rev-parse", "refs/heads/main")
                if observed_base == member["head"]:
                    step.update(
                        state="external",
                        merge_sha=observed_base,
                        target_branch=member["base"],
                        attribution="unverified",
                    )
                    plan.update(state="stopped", owner=None)
                continue
            if step["state"] not in {"intent", "unknown"}:
                continue
            member = step["member"]
            name = member["repo_id"]
            attempt = step["attempt_id"]
            ref = f"refs/kc/receipts/{attempt}"
            receipt = subprocess.run(
                ["git", "--git-dir", str(self.root / f"{name}.git"), "rev-parse", "--verify", ref],
                capture_output=True,
                text=True,
                check=False,
            )
            base = self._git(name, "rev-parse", "refs/heads/main")
            head = self._git(name, "rev-parse", "refs/heads/topic")
            if (
                receipt.returncode == 0
                and receipt.stdout.strip() == member["head"]
                and base == member["head"]
            ):
                step.update(
                    state="merged",
                    merge_sha=base,
                    target_branch=member["base"],
                    merged_head=member["head"],
                    attribution="coordinator",
                )
            elif receipt.returncode != 0 and base == member["base_head"] and head == member["head"]:
                step.update(
                    state="failed",
                    confirmed_not_applied=True,
                    observed_head=head,
                    observed_merged=False,
                    target_branch=member["base"],
                )
                plan.update(state="stopped", owner=None)
            elif receipt.returncode != 0 and base == member["head"] and head == member["head"]:
                step.update(
                    state="external",
                    merge_sha=base,
                    target_branch=member["base"],
                    attribution="unverified",
                )
                plan.update(state="stopped", owner=None)
            else:
                step["state"] = "unknown"
                plan.update(state="stopped", owner=None)
        if all(step["state"] == "merged" for step in plan["steps"]):
            plan.update(state="completed", owner=None)
            self._release_owned_reservations(store, plan, plan_id)

    def _ordinary(self, store: dict, operation: str, payload: dict) -> dict:
        repository, node, issue, pr = (
            payload["repository"],
            payload["repository_node_id"],
            payload["issue"],
            payload["pr"],
        )
        if repository != node:
            raise ValueError("fixture repository node mismatch")
        key = f"{node}#{pr}"
        if operation == "ordinary_acquire":
            identity = {
                "repository": repository,
                "repository_node_id": node,
                "issue": issue,
                "pr": pr,
            }
            if repository not in {"example/alpha", "example/beta", "example/gamma"}:
                return {**identity, "state": "unmanaged", "repository_managed": False}
            if key in store["reservations"] or key in store["ordinary"]:
                return {**identity, "state": "reserved"}
            store["generation"] += 1
            lease = {
                "owner_id": payload["owner_id"],
                "lease": uuid4().hex,
                "generation": store["generation"],
            }
            store["ordinary"][key] = lease
            return {
                **identity,
                **lease,
                "state": "acquired",
                "durable_until_release": True,
                "legacy_clients_fenced": True,
            }
        lease = store["ordinary"].get(key)
        if lease is None or any(
            payload.get(key) != lease[key] for key in ("owner_id", "lease", "generation")
        ):
            raise ValueError("ordinary lease mismatch")
        del store["ordinary"][key]
        return {
            "state": "released",
            "owner_id": payload["owner_id"],
            "repository_node_id": node,
            "pr": pr,
            "generation": payload["generation"],
        }


def start_isolated_authority(root: Path) -> tuple[IsolatedAuthorityServer, threading.Thread]:
    """启动使用隔离仓库的短时本机协议替身。"""
    authority = IsolatedAuthority(root)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.headers.get("Authorization") != "Bearer fixture-token":
                self.send_error(403)
                return
            try:
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                result = authority.handle(self.path.rsplit("/", 1)[-1], payload)
            except _DropResponse:
                if (
                    self.path.endswith("/merge")
                    and payload.get("index") == 1
                    and authority._fixture().get("hold_dropped_response") is True
                ):
                    server.drop_started.set()
                    server.drop_release.wait(timeout=15)
                with suppress(OSError):
                    self.connection.shutdown(socket.SHUT_RDWR)
                    self.connection.close()
                return
            except (KeyError, ValueError, subprocess.CalledProcessError):
                with (root / "authority-requests.jsonl").open("a", encoding="utf-8") as stream:
                    stream.write(
                        json.dumps({"operation": self.path.rsplit("/", 1)[-1], "rejected": True})
                        + "\n"
                    )
                self.send_error(409)
                return
            encoded = json.dumps(result).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, *args):
            return

    server = IsolatedAuthorityServer(Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread
