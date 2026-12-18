"""Real native MissionStore/ingress interop; isolated synthetic DBs, no network.

Each case runs in a clean child because native settings/DBs are import-time
singletons. Only the transport and operator clients are local test adapters;
native control dispatch, policy parsing, HMAC ingress, durable jobs, source
receipts, outbound provenance and the gateway outbox are the production code.
No native job is executed and no model client is invoked.
"""
from __future__ import annotations

import asyncio
import contextlib
import copy
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
NATIVE = Path(os.environ.get("OPENDOT_TEST_SOURCE", REPO.parent / "OpenDot"))
COORDINATOR = Path(os.environ.get("OPENDOT_COORDINATION_SCRIPT",
                                REPO / "integrations/opendot/coordination.py"))
GATEWAY = Path(os.environ.get("OPENDOT_SHARED_TRANSPORT_SCRIPT",
                            REPO / "integrations/opendot/shared_slack_transport.py"))
TEAM, CHANNEL, OWNER = "TINTEROP", "CINTEROP", "UOWNER"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def write(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps(value))
    path.chmod(0o600)


class World:
    """Eight physically separate native DBs and an actual transport metadata DB."""

    def __init__(self, root):
        import httpx
        from fastapi import FastAPI
        from opendot import gatekeeper, noosphere, noosphere_control, runtime, tools
        from opendot.channels import slack
        from opendot.channels import slack_transport as transport
        from opendot.config import settings
        from opendot.db import DB

        self.root, self.httpx = root, httpx
        self.noosphere, self.control, self.runtime = noosphere, noosphere_control, runtime
        self.slack, self.transport, self.settings = slack, transport, settings
        self.co = load("coordination_actual_native", COORDINATOR)
        self.gw = load("gateway_actual_native", GATEWAY)
        self.databases, self.channels, self.keys, self.policies = {}, {}, {}, {}
        self.native_posts, self.slack_posts, self.outputs, self.calls = [], [], {}, []
        self.patches = contextlib.ExitStack()
        self.patches.enter_context(mock.patch.object(runtime, "spawn", lambda coroutine: coroutine.close()))
        self.patches.enter_context(mock.patch.object(runtime.bus, "emit", lambda *a, **k: None))
        self.patches.enter_context(mock.patch.object(runtime, "llm_for_agent", side_effect=AssertionError("model forbidden")))
        self.patches.enter_context(mock.patch.object(runtime, "on_user_message", side_effect=AssertionError("human path forbidden")))
        self.patches.enter_context(mock.patch.object(transport, "_post", self.outbound))
        self.app = FastAPI()
        self.app.include_router(transport.router)
        for index, who in enumerate(self.co.ACTIVE):
            data = root / "instances" / who / "data"
            with mock.patch.object(settings, "DATA_DIR", data):
                database = DB()
            database.ensure_schema("""CREATE TABLE IF NOT EXISTS channel_bindings (
                id TEXT PRIMARY KEY,channel TEXT,chat_id TEXT,thread_id TEXT,
                agent_id TEXT,title TEXT,created REAL);""")
            database.insert("agents", id="ag_" + who, name="Synthetic " + who, role="review")
            database.kv_set("llm_profiles", [{"name": "synthetic", "base_url": "https://example.invalid/v1",
                "model": who + ":free", "api_key": "{{vault:LLM_" + who.upper() + "}}"}])
            database.kv_set("profile:ag_" + who, "synthetic")
            database.kv_set("noosphere_lab", {"version": 1, "provider": who, "compact_prompt": True})
            database.kv_set("policy:ag_" + who, {name: "deny" for name in
                set(gatekeeper.DEFAULT_POLICY) | set(tools.TOOLS) | set(tools.EXEC)})
            self.databases[who] = database
            key = root / "instances" / who / "data" / "transport" / "key"
            key.parent.mkdir(mode=0o700)
            self.keys[who] = bytes([index + 65]) * 32
            key.write_bytes(self.keys[who])
            key.chmod(0o600)
            policy = {"version": 1, "team_id": TEAM, "channel_ids": [CHANNEL], "human_user_ids": [OWNER],
                "self_bot_id": "BSHARED", "self_user_id": "USHARED", "self_app_id": "ASHARED",
                "max_hops": 3, "max_turns_per_thread": 8, "max_text_chars": 12000,
                "max_dialog_seconds": 900, "allow_peer_messages": False, "trusted_peers": [],
                "transport": {"schema_version": 1, "namespace": transport.NAMESPACE,
                    "instance_id": who, "credential_file": str(key),
                    "outbound_url": "http://127.0.0.1:19099" + transport.OUTBOUND_PATH,
                    "peer_instance_ids": sorted(set(self.co.ACTIVE) - {who})}}
            path = root / "instances" / who / "config/slack-policy.json"
            write(path, policy)
            self.policies[who] = path
            with self.instance(who):
                self.channels[who] = slack.SlackChannel()
                self.channels[who].status = "connected"

        routes = []
        for index, who in enumerate(self.gw.PROVIDER_LABELS):
            row = {"instance_id": who, "enabled": False, "blocked_reason": "not_configured"}
            if who in self.keys:
                row.update(enabled=True, blocked_reason=None, endpoint=f"http://127.0.0.1:{22000 + index}",
                    credential_file=str(root / "instances" / who / "data/transport/key"))
            routes.append(row)
        write(root / "slack.json", {"schema_version": 1, "bot_token": "xoxb-SYNTHETIC-BOT-TOKEN",
                                    "app_token": "xapp-SYNTHETIC-APP-TOKEN"})
        mission_key = root / "mission.key"
        mission_key.write_bytes(b"M" * 32)
        mission_key.chmod(0o600)
        write(root / "gateway.json", {"schema_version": 1, "enabled": True, "team_id": TEAM,
            "channel_ids": [CHANNEL], "owner_user_ids": [OWNER], "self_user_id": "USHARED",
            "self_bot_id": "BSHARED", "self_app_id": "ASHARED", "listen_port": 19099,
            "state_path": str(root / "routing.sqlite3"), "slack_credentials_file": str(root / "slack.json"),
            "instances": routes, "custom_identities": True, "mission_control_key_file": str(mission_key)})
        cfg = self.gw.load_config(str(root / "gateway.json"))
        self.routing = self.gw.RoutingStore(cfg.state_path, cfg.fingerprint())
        self.engine = self.gw.SharedSlackTransport(cfg, self.routing,
            SimpleNamespace(post=self.native_post), SimpleNamespace(post=self.slack_post))

        directory = root / "lifecycle/coordinator"
        write(directory / "config.json", {"schema_version": 1, "owner_user_id": OWNER, "team_id": TEAM,
            "channel_id": CHANNEL, "providers": list(self.co.ACTIVE), "objective": "Synthetic only",
            "autonomy_enabled": True, "max_calls_per_mission": 4, "max_reserved_tokens": 150000,
            "mission_seconds": 86400, "max_open_tasks": 16})
        # Preserve the production private-file/atomic functions with the test
        # UID instead of requiring a privileged test process.
        actual_read, actual_atomic = self.co.read, self.co.atomic
        uid, gid = os.geteuid(), os.getegid()

        def read_owned(path, **kwargs):
            kwargs.setdefault("owner", uid)
            return actual_read(path, **kwargs)

        def atomic_owned(path, value, **kwargs):
            kwargs.update(owner=uid, group=gid)
            return actual_atomic(path, value, **kwargs)

        self.patches.enter_context(mock.patch.object(self.co, "os", SimpleNamespace(**{**vars(os), "geteuid": lambda: 0})))
        self.patches.enter_context(mock.patch.object(self.co, "read", read_owned))
        self.patches.enter_context(mock.patch.object(self.co, "atomic", atomic_owned))
        self.coordinator = self.co.Coordinator(root, SimpleNamespace(call=self.call))
        self.mission = self.coordinator.ensure_mission()
        self.mid = self.mission["id"]
        # Explicit synthetic verified evaluation fixtures; no inherited R03
        # scores and no evaluation fabricated by model text.
        for who in self.co.ACTIVE:
            now = int(time.time())
            self.call("openrouter", {"operation": "evaluation.record", "arguments": {"evaluation": {
                "instance_id": who, "profile_sha256": self.mission["participants"][who]["profile_sha256"],
                "competency": "basic_response", "score": 80,
                "evidence_ref": "synthetic-test-fixture:" + who, "evidence_sha256": "a" * 64,
                "observed_at": now, "expires_at": now + 3600,
                "verification_method": "deterministic_oracle"}}, "mission_id": self.mid,
                "principal": "r04-oracle"})
        self.mission = self.coordinator.inspect()

    @contextlib.contextmanager
    def instance(self, who):
        with contextlib.ExitStack() as stack:
            database = self.databases[who]
            for name, module in tuple(sys.modules.items()):
                if name.startswith("opendot.") and hasattr(module, "db") and hasattr(module.db, "conn"):
                    stack.enter_context(mock.patch.object(module, "db", database))
            stack.enter_context(mock.patch.object(self.settings, "DATA_DIR", self.root / "instances" / who / "data"))
            stack.enter_context(mock.patch.dict(os.environ, {"DOT_SLACK_TEST_POLICY_FILE": str(self.policies[who]),
                "DOT_LLM_POLICY_FILE": str(self.root / "disabled-model-policy.json")}))
            if who in self.channels:
                stack.enter_context(mock.patch.object(self.slack, "slack", self.channels[who]))
            yield

    def availability(self, who):
        now = int(time.time())
        return {"instance_id": who, "profile_sha256": self.mission["participants"][who]["profile_sha256"],
            "observed_at": now, "expires_at": now + 60, "enabled": True,
            "local_calls_remaining": 20, "local_tokens_remaining": 200000,
            "reservation_calls": 1, "reservation_tokens": 20096,
            "provider_calls_remaining": None, "provider_tokens_remaining": None}

    def call(self, who, body, *, gateway=False):
        self.calls.append((who, copy.deepcopy(body), gateway))
        if gateway:
            raw = self.gw.encode_json(body)
            headers = self.transport.signed_headers(self.engine.config.mission_credential,
                "mission-control", "coordinator", raw)
            return asyncio.run(self.engine.mission_control(raw, headers))
        if body["operation"] == "native.availability":
            return {"reason": "ready", "availability": self.availability(who)}
        with self.instance(who):
            return self.control.execute({"instance_id": who, "owner_user_id": OWNER,
                                         "authority": who == "openrouter"}, body)

    async def slack_post(self, channel, root, text, *, guard=None, **identity):
        if guard:
            guard()
        self.slack_posts.append((channel, root, text, identity))
        return f"{int(time.time())}.{len(self.slack_posts):06d}"

    async def native_post(self, route, payload, *, guard=None):
        if guard:
            guard()
        self.native_posts.append(copy.deepcopy(payload))
        raw = self.gw.encode_json(payload)
        headers = self.transport.signed_headers(route.credential, "inbound", route.instance_id, raw)
        headers["Content-Type"] = "application/json"
        with self.instance(route.instance_id):
            async with self.httpx.AsyncClient(transport=self.httpx.ASGITransport(app=self.app,
                client=("127.0.0.1", 12345)), base_url=route.endpoint) as client:
                response = await client.post(self.transport.INBOUND_PATH, content=raw, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()["status"]

    async def outbound(self, channel, policy, payload, scope_check):
        assert scope_check()
        raw = self.gw.encode_json(payload)
        headers = self.transport.signed_headers(self.transport.read_secret(policy.transport.credential_file), "outbound",
                                                 policy.transport.instance_id, raw)
        delivery = self.engine.accept_outbound(raw, headers)
        assert delivery is not None
        await self.engine.deliver_outbound(delivery)
        return True

    def task(self, recipient="openrouter"):
        return self.coordinator.create_task(self.coordinator.inspect(), "Synthetic interop task",
            "Compare two synthetic retry designs.", recipient=recipient)

    def dispatch(self, task):
        return self.coordinator.dispatch(self.coordinator.inspect(), task,
            [self.availability(task["recipient"] or "openrouter")])

    def complete(self, task, text):
        job = self.coordinator.state["jobs"][task["id"]]
        who = job["who"]
        with self.instance(who):
            database = self.databases[who]
            incoming = self.runtime._mission_message_for_job(job["native_job_id"], job["native_thread_id"])
            assert incoming and incoming["role"] == "mission"
            run = "run_" + task["id"]
            database.update("jobs", job["native_job_id"], run_id=run, status="done", attempts=1,
                            started=time.time(), finished=time.time())
            output = database.insert("messages", id="m_synthetic_" + task["id"],
                thread_id=job["native_thread_id"], role="agent", agent_id="ag_" + who, content=text,
                meta={"native_job_id": job["native_job_id"], "run_id": run,
                      "mission_origin": incoming["meta"]["mission_origin"]})
            chat_id = CHANNEL + ":" + incoming["meta"]["mission_origin"]["thread_ts"]
            assert asyncio.run(self.transport.send_agent_message(self.channels[who], chat_id, output))
        rows = self.coordinator.gateway("outbox")["outputs"]
        return next(row for row in rows if row["native_message_id"] == output["id"])

    def close(self):
        self.routing.close()
        self.patches.close()
        for database in self.databases.values():
            database.conn.close()


def scenario(name, root):
    def forbidden(*args, **kwargs):
        raise AssertionError("network/model/subprocess access is forbidden inside native worker")

    with mock.patch.object(socket.socket, "connect", forbidden), \
            mock.patch.object(socket, "create_connection", forbidden), \
            mock.patch.object(subprocess, "Popen", forbidden):
        world = World(root)
        try:
            task = world.task()
            assert world.dispatch(task) == {"status": "accepted"}
            payload = world.native_posts[-1]
            ids = world.transport.mission_native_ids(payload)
            assert world.co.native_ids(payload) == {k: ids[k] for k in ("job_id", "thread_id")}
            assert payload["mission"]["grant_sha256"] == world.transport.mission_grant_digest(
                json.loads(world.policies["openrouter"].read_text())["transport"]["mission_grants"][0])
            if name == "owner":
                job = world.databases["openrouter"].one("SELECT * FROM jobs WHERE id=?", ids["job_id"])
                assert job["source"] == "noosphere_mission" and job["from_id"] == "noosphere_mission:owner"
                assert job["attempts"] == 0 and payload["mission"]["reserved_tokens"] == 20096
                state = world.databases["openrouter"].kv_get("slack_test_thread:" + CHANNEL + ":" + payload["thread_ts"])
                assert state["owner_started"] is False and state["owner_authorized"] is True
                assert world.coordinator.inspect()["counters"]["tokens_reserved"] == 20096
                return
            if name == "owner_reply_bootstrap_rejected":
                next_task = world.task("sea_lion")
                original = world.native_post

                async def changed(route, incoming, *, guard=None):
                    if incoming["kind"] == "mission":
                        incoming = dict(incoming, message_ts=f"{int(time.time())}.999999")
                    return await original(route, incoming, guard=guard)

                world.engine.native.post = changed
                try:
                    world.dispatch(next_task)
                except world.gw.TransportBlocked:
                    pass
                else:
                    raise AssertionError("owner bootstrap accepted an unrelated reply timestamp")
                assert world.databases["sea_lion"].q("SELECT id FROM jobs") == []
                assert world.coordinator.inspect()["counters"]["tokens_reserved"] == 40192
                return
            if name == "knowledge_review":
                row = world.complete(task, "Stable keys bound duplicate effects. [share:Retry design]")
                world.coordinator.process_output(world.coordinator.inspect(), row)
                mission = world.coordinator.inspect()
                proposal_id = world.coordinator.state["proposals"][task["id"]]
                review_tasks = [t for t in mission["tasks"].values() if t["kind"] == "review"]
                assert len(review_tasks) == 1 and review_tasks[0]["parent_task_id"] == task["id"]
                review = review_tasks[0]
                assert world.coordinator.dispatch(mission, review, [world.availability("openrouter")]) == {"status": "no_eligible_recipient"}
                assert world.coordinator.dispatch(mission, review, [world.availability("sea_lion")]) == {"status": "accepted"}
                result = world.complete(review, "The key must be atomically persisted. [review:approve]")
                world.coordinator.process_output(world.coordinator.inspect(), result)
                proposal = world.coordinator.inspect()["proposals"][proposal_id]
                assert proposal["trust"] == "independently_reviewed_proposal"
                assert proposal["reviews"][0]["reviewer"] == "sea_lion"
                assert proposal["reviews"][0]["verdict"] == "approve"
                assert world.coordinator.inspect()["counters"]["model_calls_reserved"] == 2
                return
            text = ("[task:A new synthetic question]\nPropose a second free-form question."
                    if name == "initiative" else "[to:sea_lion]\nPlease critique this synthetic retry design.")
            row = world.complete(task, text)
            assert "text" not in row and "body" not in row
            assert len(world.native_posts) == 1, "mission output must not directly invoke peer inference"
            assert world.slack_posts[-1][3] == {"instance_id": "openrouter"}
            world.coordinator.process_output(world.coordinator.inspect(), row)
            if name == "initiative":
                world.coordinator.tick()
                incoming = [p for p in world.native_posts if p["kind"] == "mission"][-1]
                assert incoming["mission"]["initiator_kind"] == "agent", "agent initiative relabelled as owner"
                assert incoming["mission"]["initiator_instance"] == "openrouter"
                assert incoming["mission"]["source_message_id"] == row["native_message_id"]
                assert incoming["mission"]["source_native_job_id"] == world.coordinator.state["jobs"][task["id"]]["native_job_id"]
                return
            incoming = [p for p in world.native_posts if p["kind"] == "mission"][-1]
            assert incoming["target_instance"] == "sea_lion"
            assert incoming["message_ts"] == row["slack_ts"] != incoming["thread_ts"]
            assert incoming["hop"] == 1 and incoming["mission"]["initiator_kind"] == "agent"
            assert incoming["mission"]["source_message_id"] == row["native_message_id"]
            job = world.databases["sea_lion"].one("SELECT * FROM jobs WHERE id=?",
                world.transport.mission_native_ids(incoming)["job_id"])
            assert job["from_id"] == "noosphere_mission:openrouter" and job["source"] == "noosphere_mission"
            assert world.coordinator.inspect()["counters"]["model_calls_reserved"] == 2
            assert world.coordinator.gateway("outbox")["outputs"] == []
        finally:
            world.close()


@unittest.skipUnless((NATIVE / "opendot/noosphere.py").is_file(), "native OpenDot source unavailable")
class ActualNativeCoordinationTests(unittest.TestCase):
    def run_case(self, name):
        with tempfile.TemporaryDirectory(prefix="opendot-native-interop-") as temporary:
            root = Path(temporary)
            root.chmod(0o700)
            env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(NATIVE),
                "DOT_DATA_DIR": str(root / "bootstrap"), "DOT_REVIEWER": "off", "DOT_PORT": "18099",
                "LLM_MAX_TOKENS": "1024", "LITELLM_LOCAL_MODEL_COST_MAP": "True",
                "OPENDOT_TEST_SOURCE": str(NATIVE), "OPENDOT_COORDINATION_SCRIPT": str(COORDINATOR),
                "OPENDOT_SHARED_TRANSPORT_SCRIPT": str(GATEWAY)}
            result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--worker", name, str(root)],
                check=False, env=env, cwd=root, capture_output=True, text=True, timeout=40)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(result.stdout.strip(), "native_interop_pass")

    def test_owner_dispatch_actual_native_grant_ids_and_full_reservation(self):
        self.run_case("owner")

    def test_first_agent_consultation_bootstraps_real_native_recipient(self):
        self.run_case("consultation")

    def test_owner_bootstrap_still_requires_actual_root_timestamp(self):
        self.run_case("owner_reply_bootstrap_rejected")

    def test_shared_proposal_routes_to_independent_native_review(self):
        self.run_case("knowledge_review")

    def test_agent_initiated_new_task_retains_actual_native_source(self):
        self.run_case("initiative")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--worker":
        scenario(sys.argv[2], Path(sys.argv[3]))
        print("native_interop_pass")
    else:
        unittest.main()
