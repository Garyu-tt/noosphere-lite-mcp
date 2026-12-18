"""Offline transport tests: synthetic credentials, no Slack/provider/network calls."""
import asyncio
import contextlib
import copy
import dataclasses
import importlib.util
import io
import json
import os
import signal
import socket
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

SCRIPT = Path(os.environ.get("OPENDOT_SHARED_TRANSPORT_SCRIPT", str(
    Path(__file__).resolve().parents[1] / "integrations/opendot/shared_slack_transport.py")))
SPEC = importlib.util.spec_from_file_location("noosphere_shared_slack_transport", SCRIPT)
relay = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = relay
SPEC.loader.exec_module(relay)


class Fixture:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.root.chmod(0o700)
        self.path = self.root / "config.json"
        self.tokens = {"schema_version": 1, "bot_token": "xoxb-SYNTHETIC-BOT-TOKEN",
                       "app_token": "xapp-SYNTHETIC-APP-TOKEN"}
        self.write("slack.json", json.dumps(self.tokens).encode())
        rows = []
        for index, name in enumerate(relay.PROVIDER_LABELS):
            row = {"instance_id": name, "enabled": False, "blocked_reason": "not_configured"}
            if name in {"openrouter", "kilo", "agnes"}:
                self.write(name + ".key", bytes([index + 65]) * 32)
                row.update(enabled=True, blocked_reason=None,
                           endpoint=f"http://127.0.0.1:{21000 + index}",
                           credential_file=str(self.root / (name + ".key")))
            rows.append(row)
        self.value = {
            "schema_version": 1, "enabled": True, "team_id": "TTEST123",
            "channel_ids": ["CTEST123"], "owner_user_ids": ["UOWNER123"],
            "self_user_id": "UBOT123", "self_bot_id": "BBOT123", "self_app_id": "AAPP123",
            "state_path": str(self.root / "transport.sqlite3"), "listen_port": 22000,
            "slack_credentials_file": str(self.root / "slack.json"), "instances": rows,
        }
        self.save()

    def write(self, name, value):
        path = self.root / name
        path.write_bytes(value)
        path.chmod(0o600)
        return path

    def save(self):
        self.write("config.json", json.dumps(self.value).encode())

    def config(self):
        self.save()
        return relay.load_config(str(self.path))

    def close(self):
        self.tmp.cleanup()


class FakeNative:
    def __init__(self):
        self.calls = []
        self.hook = None
        self.fail = False

    async def post(self, route, payload, *, guard=None):
        if guard:
            guard()
        self.calls.append((route.instance_id, copy.deepcopy(payload)))
        if self.hook:
            await self.hook(route, payload)
        if self.fail and payload["kind"] != "stop":
            raise RuntimeError("SYNTHETIC_PRIVATE_ERROR")
        return "accepted"


class FakeSlack:
    def __init__(self, clock):
        self.clock, self.calls, self.fail = clock, [], False

    async def post(self, channel, root, text, *, guard=None):
        if guard:
            guard()
        self.calls.append((channel, root, text))
        if self.fail:
            raise RuntimeError("SYNTHETIC_PRIVATE_SLACK_ERROR")
        return f"{int(self.clock())}.{len(self.calls):06d}"


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.fx = Fixture()
        self.addCleanup(self.fx.close)

    def test_exact_roster_private_files_and_no_network_check(self):
        with patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden")):
            cfg = self.fx.config()
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                result = relay.main(["check", "--config", str(self.fx.path)])
        self.assertEqual(result, 0)
        self.assertEqual(len(cfg.routes), 17)
        self.assertFalse((self.fx.root / "transport.sqlite3").exists())
        self.assertEqual(json.loads(output.getvalue())["enabled_routes"], 3)
        for value in self.fx.tokens.values():
            if isinstance(value, str):
                self.assertNotIn(value, output.getvalue())
                self.assertNotIn(value, repr(cfg))

    def test_config_failures_are_closed_before_service(self):
        mutations = [
            lambda x: x.update(schema_version=True),
            lambda x: x.update(enabled="true"),
            lambda x: x.update(channel_ids=["CTEST123", "COTHER123"]),
            lambda x: x.update(owner_user_ids=["UBOT123"]),
            lambda x: x["instances"].pop(),
            lambda x: x["instances"].append(x["instances"][0]),
            lambda x: x["instances"][1].update(endpoint="http://attacker.invalid:21001"),
            lambda x: x["instances"][1].update(endpoint="http://localhost:21001"),
            lambda x: x["instances"][1].update(endpoint="http://127.0.0.1:21001/path"),
            lambda x: x["instances"][1].update(endpoint="http://127.0.0.1:21001?token=SECRET"),
            lambda x: x["instances"][1].update(endpoint="http://user@127.0.0.1:21001"),
            lambda x: x["instances"][1].update(endpoint="http://127.0.0.1:22000"),
            lambda x: x["instances"][4].update(endpoint="http://127.0.0.1:21001"),
            lambda x: x["instances"][4].update(credential_file=x["instances"][1]["credential_file"]),
            lambda x: x["instances"][0].update(credential_file="/forbidden/secret"),
            lambda x: x["instances"][0].update(blocked_reason="PRIVATE_UNSAFE_TEXT"),
            lambda x: x.update(max_dialog_seconds=901),
            lambda x: x.update(max_turns_per_thread=9),
            lambda x: x.update(custom_identities="true"),
        ]
        original = copy.deepcopy(self.fx.value)
        for mutation in mutations:
            with self.subTest(mutation=mutations.index(mutation)):
                self.fx.value = copy.deepcopy(original)
                mutation(self.fx.value)
                with self.assertRaises(relay.TransportBlocked):
                    self.fx.config()

    def test_duplicate_json_and_symlink_and_public_permissions_rejected(self):
        self.fx.write("config.json", b'{"schema_version":1,"schema_version":1}')
        with self.assertRaises(relay.TransportBlocked):
            relay.load_config(str(self.fx.path))
        self.fx.save()
        self.fx.path.chmod(0o644)
        with self.assertRaises(relay.TransportBlocked):
            relay.load_config(str(self.fx.path))
        self.fx.path.chmod(0o600)
        link = self.fx.root / "link.json"
        link.symlink_to(self.fx.path)
        with self.assertRaises(relay.TransportBlocked):
            relay.load_config(str(link))

    def test_hmac_known_native_vector_and_direction_separation(self):
        raw = b'{"schema_version":1}'
        key, nonce = bytes(range(32)), "0123456789abcdef0123456789abcdef"
        expected = "4206ca2154569dd579c60390dc1b94027d7f1fe4a28c33a2cf94cb7a7a492b54"
        self.assertEqual(relay.signature(key, "inbound", "openrouter", "1700000000", nonce, raw), expected)
        headers = relay.signed_headers(key, "inbound", "openrouter", raw, now=1700000000, nonce=nonce)
        self.assertEqual(relay.verify_headers(key, "inbound", "openrouter", raw, headers,
                                              now=1700000000), (nonce, 1700000000))
        for direction, principal, body, now in [
            ("outbound", "openrouter", raw, 1700000000),
            ("inbound", "kilo", raw, 1700000000),
            ("inbound", "openrouter", raw + b" ", 1700000000),
            ("inbound", "openrouter", raw, 1700000061),
        ]:
            with (self.subTest(direction=direction, principal=principal, now=now),
                  self.assertRaises(relay.TransportBlocked)):
                relay.verify_headers(key, direction, principal, body, headers, now=now)


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fx = Fixture()
        self.now = 1700000000.1
        self.clock = lambda: self.now
        self.cfg = self.fx.config()
        self.store = relay.RoutingStore(self.cfg.state_path, self.cfg.fingerprint())
        self.native, self.slack = FakeNative(), FakeSlack(self.clock)
        self.engine = relay.SharedSlackTransport(self.cfg, self.store, self.native, self.slack,
                                                 clock=self.clock)
        self.network = patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden"))
        self.network.start()

    async def asyncTearDown(self):
        self.network.stop()
        self.store.close()
        self.fx.close()

    def event(self, text="discuss openrouter,kilo: SYNTHETIC_TASK", *, stamp="1700000000.100000",
              root=None):
        event = {"type": "app_mention", "text": "<@UBOT123> " + text, "ts": stamp,
                 "channel": "CTEST123", "user": "UOWNER123"}
        if root:
            event["thread_ts"] = root
        return {"team_id": "TTEST123", "api_app_id": "AAPP123", "event_id": "EvSYNTHETIC", "event": event}

    async def start(self):
        result = await self.engine.receive_slack(self.event())
        self.assertEqual(result, {"status": "accepted"})
        self.did = relay.discussion_id("TTEST123", "CTEST123", "1700000000.100000")
        return self.store.discussion(self.did)

    def output(self, scope, *, source="openrouter", message="m_synthetic", reply=None, hop=1,
               kind="agent", text="SYNTHETIC_PROPOSAL"):
        return {"schema_version": 1, "namespace": relay.NAMESPACE, "kind": kind,
                "instance_id": source, "native_message_id": message, "discussion_id": scope["id"],
                "team_id": "TTEST123", "channel_id": scope["channel"], "thread_ts": scope["root"],
                "owner_user_id": scope["owner"], "participants": scope["participants"],
                "expires_at": scope["expires"], "hop": hop, "text": text,
                "reply_to": ["kilo"] if reply is None else reply}

    def accept(self, value, *, signer="openrouter", nonce=None):
        raw = relay.encode_json(value)
        headers = relay.signed_headers(self.cfg.routes[signer].credential, "outbound", signer, raw,
                                       now=self.now, nonce=nonce)
        return self.engine.accept_outbound(raw, headers)

    async def test_registry_all17_no_native_or_model_call(self):
        result = await self.engine.receive_slack(self.event("/agents"))
        self.assertEqual(result, {"status": "accepted"})
        self.assertEqual(self.native.calls, [])
        text = self.slack.calls[0][2]
        for alias, name in relay.PROVIDER_LABELS.items():
            self.assertIn(alias, text)
            self.assertIn(name, text)
        self.assertIn("выключен: транспорт не настроен", text)
        self.assertNotIn("http://", text)

    async def test_control_commands_accept_only_exact_connector_footer(self):
        index = 0
        for command in ("/agents", "/help"):
            for separator in (" ", "\n"):
                for leading in ("", "<@UBOT123> ", "<@UBOT123> <@UOTHER123>\n"):
                    with self.subTest(command=command, separator=separator, leading=leading):
                        index += 1
                        text = leading + command + separator + "*Sent using* <@UCONNECTOR123>"
                        event = self.event(text, stamp=f"1700000000.{index:06d}")
                        result = await self.engine.receive_slack(event)
                        self.assertEqual(result, {"status": "accepted"})
                        if command == "/agents":
                            self.assertIn("реестр 17 отдельных native instances", self.slack.calls[-1][2])
                        else:
                            self.assertIn("Укажите получателя", self.slack.calls[-1][2])
        self.assertEqual(len(self.slack.calls), 12)
        self.assertEqual(self.native.calls, [])

    async def test_control_normalization_does_not_accept_arbitrary_instructions(self):
        invalid = ["/agents do something", "/help openrouter: TASK",
                   "/agents *Sent using* <@UCONNECTOR123> extra",
                   "/agents Sent using <@UCONNECTOR123>",
                   "/agents *sent using* <@UCONNECTOR123>",
                   "/agents *Sent using* <@UCONNECTOR123> <@UOTHER123>",
                   "<@UBOT123> /help\nopenrouter: TASK"]
        for text in invalid:
            with self.subTest(text=text), self.assertRaises(relay.TransportBlocked):
                self.engine._owner_command(text)
        task = "/agents *Sent using* <@UCONNECTOR123>"
        self.assertEqual(self.engine._owner_command("openrouter: " + task),
                         ("owner", ["openrouter"], task))
        self.assertEqual(self.native.calls, [])
        self.assertEqual(self.slack.calls, [])

    async def test_event_allowlist_ignores_bots_edits_other_scopes_and_unmentioned(self):
        mutations = [
            lambda b: b.update(team_id="TOTHER123"),
            lambda b: b.update(api_app_id="AOTHER123"),
            lambda b: b["event"].update(user="UOTHER123"),
            lambda b: b["event"].update(channel="COTHER123"),
            lambda b: b["event"].update(bot_id="BOTHER123"),
            lambda b: b["event"].update(bot_id="BBOT123", user="UBOT123"),
            lambda b: b["event"].update(subtype="message_changed"),
            lambda b: b["event"].update(hidden=True),
            lambda b: b["event"].update(text="openrouter: unmentioned"),
            lambda b: b["event"].update(ts="1600000000.000000"),
            lambda b: b["event"].update(type="file_shared"),
        ]
        for change in mutations:
            event = self.event()
            change(event)
            self.assertEqual(await self.engine.receive_slack(event), {"status": "ignored"})
        self.assertEqual(self.native.calls, [])
        self.assertEqual(self.slack.calls, [])

    async def test_native_owner_scope_and_duplicate_event_type(self):
        scope = await self.start()
        self.assertEqual(scope["participants"], ["kilo", "openrouter"])
        self.assertEqual(scope["turns"], 2)
        self.assertTrue(scope["ready"])
        for target, payload in self.native.calls:
            self.assertEqual(payload["target_instance"], target)
            self.assertEqual(payload["participants"], scope["participants"])
            self.assertEqual(payload["kind"], "owner")
            self.assertEqual(payload["hop"], 0)
            self.assertEqual(payload["discussion_id"], self.did)
        duplicate = self.event()
        duplicate["event_id"] = "EvDIFFERENT"
        duplicate["event"]["type"] = "message"
        self.assertEqual(await self.engine.receive_slack(duplicate), {"status": "ignored"})
        self.assertEqual(len(self.native.calls), 2)

    async def test_followup_subset_keeps_full_roster_and_cannot_expand(self):
        scope = await self.start()
        followup = self.event("kilo: CHECK_AGAIN", stamp="1700000000.200000", root=scope["root"])
        self.assertEqual(await self.engine.receive_slack(followup), {"status": "accepted"})
        self.assertEqual(self.native.calls[-1][1]["participants"], scope["participants"])
        expand = self.event("agnes: NOT_AUTHORIZED", stamp="1700000000.300000", root=scope["root"])
        self.assertEqual(await self.engine.receive_slack(expand), {"status": "ignored"})
        self.assertEqual(len(self.native.calls), 3)
        self.assertEqual(self.store.discussion(self.did)["expires"], scope["expires"])

    async def test_reply_cannot_bootstrap_and_disabled_route_is_not_called(self):
        result = await self.engine.receive_slack(self.event("openrouter: TASK", root="1699999999.100000"))
        self.assertEqual(result, {"status": "ignored"})
        result = await self.engine.receive_slack(self.event("gemini: TASK", stamp="1700000000.200000"))
        self.assertEqual(result, {"status": "ignored"})
        self.assertEqual(self.native.calls, [])

    async def test_authenticated_peer_is_native_peer_after_successful_slack_post(self):
        scope = await self.start()
        delivery = self.accept(self.output(scope))
        self.assertIsNotNone(delivery)
        self.assertEqual(len(self.native.calls), 2)
        await self.engine.deliver_outbound(delivery)
        target, peer = self.native.calls[-1]
        self.assertEqual(target, "kilo")
        self.assertEqual(peer["kind"], "peer")
        self.assertEqual(peer["source_instance"], "openrouter")
        self.assertEqual(peer["source_message_id"], "m_synthetic")
        self.assertEqual(peer["message_ts"], "1700000000.000001")
        self.assertEqual(peer["hop"], 1)
        self.assertEqual(peer["participants"], scope["participants"])
        self.assertIn("Aster · OpenRouter [OpenDot]", self.slack.calls[0][2])

    async def test_sender_spoofing_scope_change_and_bad_targets_are_rejected(self):
        scope = await self.start()
        mutations = [
            {"instance_id": "kilo"}, {"source_instance": "kilo"},
            {"team_id": "TOTHER123"}, {"channel_id": "COTHER123"},
            {"thread_ts": "1700000000.999999"}, {"owner_user_id": "UOTHER123"},
            {"participants": ["agnes", "kilo", "openrouter"]},
            {"expires_at": scope["expires"] + 1}, {"expires_at": True},
            {"reply_to": ["agnes"]}, {"reply_to": ["openrouter"]},
            {"reply_to": ["kilo", "kilo"]}, {"hop": True}, {"hop": 4},
            {"schema_version": True}, {"kind": "owner"},
        ]
        for index, change in enumerate(mutations):
            with self.subTest(change=change):
                value = self.output(scope, message=f"m_bad_{index}")
                value.update(change)
                with self.assertRaises(relay.TransportBlocked):
                    self.accept(value)
        self.assertEqual(len(self.native.calls), 2)
        self.assertEqual(self.slack.calls, [])

    async def test_outbound_nonce_and_logical_message_replay(self):
        scope = await self.start()
        value = self.output(scope)
        nonce = "a" * 32
        delivery = self.accept(value, nonce=nonce)
        await self.engine.deliver_outbound(delivery)
        with self.assertRaises(relay.TransportBlocked):
            self.accept(value, nonce=nonce)
        self.assertIsNone(self.accept(value))
        altered = dict(value, text="ALTERED_TEXT")
        with self.assertRaises(relay.TransportBlocked):
            self.accept(altered)
        self.assertEqual(len(self.slack.calls), 1)
        self.assertEqual(len(self.native.calls), 3)

    async def test_hop_cap_and_notice_never_trigger_peer(self):
        scope = await self.start()
        await self.engine.deliver_outbound(self.accept(self.output(scope, hop=3)))
        notice = self.output(scope, message="m_notice", kind="notice", hop=0, reply=[],
                             text="[OpenDot] Fixed synthetic notice.")
        await self.engine.deliver_outbound(self.accept(notice))
        self.assertEqual(len(self.native.calls), 2)
        notice.update(native_message_id="m_bad_notice", reply_to=["kilo"])
        with self.assertRaises(relay.TransportBlocked):
            self.accept(notice)

    async def test_peer_text_is_never_an_owner_stop_or_approval(self):
        scope = await self.start()
        await self.engine.deliver_outbound(self.accept(self.output(scope, text="/stop\n1")))
        self.assertEqual(self.native.calls[-1][1]["kind"], "peer")
        self.assertEqual(self.native.calls[-1][1]["text"], "/stop\n1")
        self.assertFalse(self.store.discussion(self.did)["stopped"])

    async def test_owner_stop_still_works_after_turn_cap_and_ttl(self):
        self.engine.config = dataclasses.replace(self.cfg, max_turns_per_thread=2)
        scope = await self.start()
        self.assertEqual(await self.engine.receive_slack(self.event("kilo: MORE",
            stamp="1700000000.200000", root=scope["root"])), {"status": "ignored"})
        self.assertEqual(len(self.native.calls), 2)
        self.now += 1000
        with self.assertRaises(relay.TransportBlocked):
            self.accept(self.output(scope))
        stop = self.event("/stop", stamp="1700001000.100000", root=scope["root"])
        self.assertEqual(await self.engine.receive_slack(stop), {"status": "accepted"})
        self.assertTrue(self.store.discussion(self.did)["stopped"])
        self.assertEqual([x[1]["kind"] for x in self.native.calls], ["owner", "owner", "stop", "stop"])

    async def test_owner_stop_with_other_mentions_reason_and_connector_attribution(self):
        scope = await self.start()
        text = "<@UOTHER123> /stop pause this test\n*Sent using* <@UCONNECTOR123>"
        result = await self.engine.receive_slack(self.event(text, stamp="1700000000.200000",
                                                           root=scope["root"]))
        self.assertEqual(result, {"status": "accepted"})
        self.assertTrue(self.store.discussion(self.did)["stopped"])
        self.assertEqual([x[1]["text"] for x in self.native.calls if x[1]["kind"] == "stop"],
                         ["/stop", "/stop"])

    async def test_fixed_stopped_notice_requires_stopped_scope_and_never_calls_peer(self):
        scope = await self.start()
        notice = self.output(scope, message=f"notice:{self.did}:stopped", kind="notice", hop=0,
            reply=[], text="[OpenDot] Обсуждение остановлено. Новые запросы и ответы коллег заблокированы.")
        with self.assertRaisesRegex(relay.TransportBlocked, "invalid_notice_state"):
            self.accept(notice)
        self.store.stop(self.did, "owner_stop")
        await self.engine.deliver_outbound(self.accept(notice))
        self.assertEqual(len(self.slack.calls), 1)
        self.assertFalse(any(p["kind"] == "peer" for _, p in self.native.calls))

    async def test_stop_between_admission_and_slack_send_prevents_agent_output(self):
        scope = await self.start()
        delivery = self.accept(self.output(scope))
        self.store.stop(self.did, "owner_stop")
        await self.engine.deliver_outbound(delivery)
        self.assertEqual(self.slack.calls, [])
        self.assertFalse(any(x[1]["kind"] == "peer" for x in self.native.calls))

    async def test_slack_failure_never_fans_out_or_retries_inference(self):
        scope = await self.start()
        self.slack.fail = True
        await self.engine.deliver_outbound(self.accept(self.output(scope)))
        self.assertEqual(len(self.slack.calls), 1)
        self.assertFalse(any(x[1]["kind"] == "peer" for x in self.native.calls))
        self.assertTrue(self.store.discussion(self.did)["stopped"])
        self.assertEqual(self.store.discussion(self.did)["reason"], "delivery_uncertain")

    async def test_native_delivery_failure_is_not_retried_and_stops_discussion(self):
        self.native.fail = True
        self.assertEqual(await self.engine.receive_slack(self.event()), {"status": "ignored"})
        self.assertEqual(sum(p["kind"] == "owner" for _, p in self.native.calls), 1)
        self.assertEqual(sum(p["kind"] == "stop" for _, p in self.native.calls), 2)
        self.assertNotIn("SYNTHETIC_PRIVATE_ERROR", repr(self.slack.calls))
        self.assertEqual(await self.engine.receive_slack(self.event()), {"status": "ignored"})
        self.assertEqual(sum(p["kind"] == "owner" for _, p in self.native.calls), 1)

    async def test_fast_first_output_waits_for_all_owner_bindings(self):
        delivery_task = None

        async def hook(route, payload):
            nonlocal delivery_task
            if payload["kind"] == "owner" and route.instance_id == "kilo":
                did = payload["discussion_id"]
                scope = self.store.discussion(did)
                value = self.output(scope, source="kilo", reply=["openrouter"])
                delivery_task = asyncio.create_task(self.engine.deliver_outbound(
                    self.accept(value, signer="kilo")))
                await asyncio.sleep(0)
                self.assertEqual(self.slack.calls, [])
        self.native.hook = hook
        await self.start()
        await delivery_task
        self.assertEqual([x[1]["kind"] for x in self.native.calls], ["owner", "owner", "peer"])

    async def test_restart_preserves_dedupe_and_uncertain_pending_stops(self):
        scope = await self.start()
        delivery = self.accept(self.output(scope))
        self.assertIsNotNone(delivery)
        self.store.close()
        self.store = relay.RoutingStore(self.cfg.state_path, self.cfg.fingerprint())
        self.engine = relay.SharedSlackTransport(self.cfg, self.store, self.native, self.slack, clock=self.clock)
        self.assertTrue(self.store.discussion(self.did)["stopped"])
        self.assertEqual(await self.engine.receive_slack(self.event()), {"status": "ignored"})
        with self.assertRaises(relay.TransportBlocked):
            self.accept(self.output(scope))
        self.assertEqual(self.slack.calls, [])

    async def test_store_is_transport_only_and_second_process_state_owner_rejected(self):
        await self.start()
        tables = {r[0] for r in self.store.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(tables, {"meta", "discussions", "events", "nonces",
                                 "mission_scopes", "mission_outputs", "mission_controls"})
        raw = self.cfg.state_path.read_bytes()
        self.assertNotIn(b"SYNTHETIC_TASK", raw)
        self.assertNotIn(self.cfg.bot_token.encode(), raw)
        self.assertNotIn(self.cfg.routes["openrouter"].credential, raw)
        with self.assertRaises(relay.TransportBlocked):
            relay.RoutingStore(self.cfg.state_path, self.cfg.fingerprint())

    async def test_fulltext_secret_redaction_precedes_chunks_and_peer_delivery(self):
        scope = await self.start()
        secret = self.cfg.bot_token
        text = "x" * (3800 - len("Aster · OpenRouter [OpenDot]\n") - 8) + secret + " END"
        await self.engine.deliver_outbound(self.accept(self.output(scope, text=text)))
        self.assertNotIn(secret, self.slack.calls[0][2])
        self.assertNotIn(secret, self.native.calls[-1][1]["text"])
        self.assertIn("[REDACTED]", self.slack.calls[0][2])

    async def test_config_revocation_after_admission_prevents_slack_and_peer(self):
        scope = await self.start()
        delivery = self.accept(self.output(scope))
        self.fx.value["enabled"] = False
        self.fx.save()
        await self.engine.deliver_outbound(delivery)
        self.assertEqual(self.slack.calls, [])
        self.assertFalse(any(p["kind"] == "peer" for _, p in self.native.calls))
        self.assertTrue(self.store.discussion(self.did)["stopped"])

    async def test_key_rotation_before_admission_rejects_cached_signature(self):
        scope = await self.start()
        self.fx.write("openrouter.key", b"NEW_SYNTHETIC_TRANSPORT_KEY_VALUE!"[:32])
        with self.assertRaisesRegex(relay.TransportBlocked, "configuration_changed"):
            self.accept(self.output(scope))
        self.assertEqual(self.slack.calls, [])

    async def test_stop_after_slack_delivery_prevents_peer_dispatch(self):
        scope = await self.start()
        original = self.slack.post

        async def stop_after_post(*args, **kwargs):
            stamp = await original(*args, **kwargs)
            self.store.stop(self.did, "owner_stop")
            return stamp
        self.slack.post = stop_after_post
        await self.engine.deliver_outbound(self.accept(self.output(scope)))
        self.assertEqual(len(self.slack.calls), 1)
        self.assertEqual(len(self.native.calls), 2)

    async def test_http_output_ack_is_admission_and_only_fixed_authenticated_route(self):
        from types import SimpleNamespace
        scope = await self.start()
        raw = relay.encode_json(self.output(scope))
        headers = relay.signed_headers(self.cfg.routes["openrouter"].credential, "outbound",
                                       "openrouter", raw, now=self.now)
        async def read():
            return raw
        request = SimpleNamespace(remote="127.0.0.1", content_type="application/json",
                                  query_string="", read=read, headers=headers)
        tasks = set()
        app = relay.build_http_app(self.engine, tasks)
        routes = list(app.router.routes())
        self.assertEqual(len(routes), 3)  # POST output, GET/HEAD non-secret health.
        self.assertEqual(routes[0].method, "POST")
        self.assertEqual(routes[0].resource.canonical, relay.OUTBOUND_PATH)
        response = await routes[0].handler(request)
        self.assertEqual(json.loads(response.text), {"status": "accepted"})
        self.assertEqual(response.status, 200)
        self.assertEqual(self.slack.calls, [])
        await asyncio.gather(*tuple(tasks))
        self.assertEqual(len(self.slack.calls), 1)
        request.remote = "192.0.2.1"
        response = await routes[0].handler(request)
        self.assertEqual(json.loads(response.text), {"status": "ignored"})
        self.assertEqual(response.status, 400)

    async def test_health_reports_actual_socket_and_detects_config_change(self):
        from types import SimpleNamespace
        connected = False
        async def socket_state():
            return connected
        request = SimpleNamespace(remote="127.0.0.1", query_string="")
        app = relay.build_http_app(self.engine, set(), is_connected=socket_state)
        handler = next(r.handler for r in app.router.routes()
                       if r.method == "GET" and r.resource.canonical == relay.HEALTH_PATH)
        response = await handler(request)
        self.assertFalse(json.loads(response.text)["connected"])
        connected = True
        response = await handler(request)
        self.assertEqual(json.loads(response.text), {"ok": True, "connected": True,
            "team_id": "TTEST123", "channel_id": "CTEST123", "instance_count": 17})
        self.fx.write("config.json", b'{}')
        response = await handler(request)
        self.assertEqual(response.status, 503)
        self.assertFalse(json.loads(response.text)["ok"])
        self.assertNotIn(self.cfg.bot_token, response.text)
        request.remote = "192.0.2.1"
        self.assertEqual((await handler(request)).status, 400)

    async def test_stopping_rejects_http_work_before_and_after_body_read(self):
        from types import SimpleNamespace
        self.engine.config = dataclasses.replace(self.cfg, mission_credential=b"m" * 32)
        stopping = False
        async def read_then_stop():
            nonlocal stopping
            stopping = True
            return b'{}'
        request = SimpleNamespace(remote="127.0.0.1", content_type="application/json",
                                  query_string="", read=read_then_stop, headers={})
        tasks = set()
        app = relay.build_http_app(self.engine, tasks, is_stopping=lambda: stopping)
        routes = {r.resource.canonical: r.handler for r in app.router.routes()}
        with (patch.object(self.engine, "accept_outbound") as accept,
              patch.object(self.engine, "mission_control", new_callable=AsyncMock) as mission):
            for path in (relay.OUTBOUND_PATH, relay.MISSION_PATH):
                stopping = False
                self.assertEqual((await routes[path](request)).status, 503)
                self.assertEqual((await routes[path](request)).status, 503)
            self.assertEqual((await routes[relay.HEALTH_PATH](request)).status, 503)
            accept.assert_not_called()
            mission.assert_not_called()
        self.assertEqual(tasks, set())
        self.assertEqual(self.slack.calls, [])
        self.assertEqual(self.native.calls, [])


class MissionTransportTests(unittest.IsolatedAsyncioTestCase):
    asyncTearDown = TransportTests.asyncTearDown
    event = TransportTests.event
    output = TransportTests.output
    accept = TransportTests.accept

    async def asyncSetUp(self):
        await TransportTests.asyncSetUp(self)
        self.cfg = dataclasses.replace(self.cfg, mission_credential=b"m" * 32)
        self.engine = relay.SharedSlackTransport(self.cfg, self.store, self.native, self.slack,
                                                 clock=self.clock)

    async def command(self, operation, arguments, request_id=None, *, key=None):
        import secrets
        body = {"operation": operation, "arguments": arguments,
                "request_id": request_id or secrets.token_hex(16)}
        raw = relay.encode_json(body)
        headers = relay.signed_headers(key or self.cfg.mission_credential, "mission-control",
                                       "coordinator", raw, now=self.now)
        return await self.engine.mission_control(raw, headers)

    async def open_mission(self):
        result = await self.command("open", {"mission_id": "mi_" + "a" * 24,
            "owner_user_id": "UOWNER123", "participants": ["kilo", "openrouter"],
            "title": "SYNTHETIC freely chosen question", "expires_at": int(self.now)+900})
        self.did = result["discussion_id"]
        return self.store.discussion(self.did)

    async def test_mission_output_waits_for_new_authority_claim_including_final_hop(self):
        scope = await self.open_mission()
        for hop in (1, 3):
            value = self.output(scope, message=f"m_mission_{hop}", hop=hop)
            delivery = self.accept(value)
            await self.engine.deliver_outbound(delivery)
        self.assertEqual(self.native.calls, [])
        out = await self.command("outbox", {})
        self.assertEqual(len(out["outputs"]), 2)
        self.assertEqual(out["outputs"][0]["reply_to"], ["kilo"])
        self.assertFalse(any("text" in row for row in out["outputs"]))
        self.assertEqual(len(self.slack.calls), 3)  # root + both native outputs
        await self.command("ack", {"output_id": out["outputs"][0]["id"]})
        self.assertEqual(len((await self.command("outbox", {}))["outputs"]), 1)

    async def test_mission_owner_followup_cannot_bypass_authority_budget(self):
        scope = await self.open_mission()
        result = await self.engine.receive_slack(self.event("openrouter: followup",
            stamp="1700000000.200000", root=scope["root"]))
        self.assertEqual(result["status"], "ignored")
        self.assertEqual(self.native.calls, [])
        self.assertEqual(self.store.discussion(self.did)["turns"], 0)

    async def test_operator_mutation_is_not_replayed_after_ambiguous_slack_write(self):
        self.slack.fail = True
        rid = "c" * 32
        args = {"mission_id": "mi_" + "a" * 24, "owner_user_id": "UOWNER123",
                "participants": ["openrouter"], "title": "SYNTHETIC", "expires_at": int(self.now)+900}
        with self.assertRaises(RuntimeError):
            await self.command("open", args, request_id=rid)
        self.slack.fail = False
        with self.assertRaisesRegex(relay.TransportBlocked, "mission_control_already_admitted"):
            await self.command("open", args, request_id=rid)
        self.assertEqual(len(self.slack.calls), 1)
        self.assertEqual(self.store.db.execute("SELECT status FROM mission_controls WHERE id=?", (rid,)).fetchone()[0], "uncertain")

    async def test_native_key_is_not_mission_operator_authority(self):
        for args in ({}, {"mission_id": "mi_" + "a" * 24}):
            with self.subTest(args=args):
                with self.assertRaisesRegex(relay.TransportBlocked, "invalid_authentication"):
                    await self.command("outbox", args, key=self.cfg.routes["openrouter"].credential)
        self.assertEqual(self.native.calls, [])
        self.assertEqual(self.slack.calls, [])

    async def test_mission_outbox_filters_before_limit_without_consuming_old_outputs(self):
        scopes = {}
        for label in ("a", "b", "c"):
            mid = "mi_" + label * 24
            opened = await self.command("open", {"mission_id": mid,
                "owner_user_id": "UOWNER123", "participants": ["kilo", "openrouter"],
                "title": "SYNTHETIC bounded mission", "expires_at": int(self.now) + 900})
            scope = self.store.discussion(opened["discussion_id"])
            scopes[mid] = scope
            for index in range(5 if label != "c" else 1):
                delivery = self.accept(self.output(scope, message=f"m_{label}_{index}"))
                await self.engine.deliver_outbound(delivery)
        current = "mi_" + "c" * 24
        before = self.store.db.execute("SELECT id,status FROM mission_outputs ORDER BY rowid").fetchall()
        legacy = await self.command("outbox", {})
        self.assertEqual(len(legacy["outputs"]), 8)
        self.assertNotIn(current, {row["mission_id"] for row in legacy["outputs"]})
        selected = await self.command("outbox", {"mission_id": current})
        self.assertEqual(len(selected["outputs"]), 1)
        row = selected["outputs"][0]
        self.assertEqual(row["mission_id"], current)
        self.assertEqual(row["scope"]["id"], scopes[current]["id"])
        self.assertEqual(row["native_message_id"], "m_c_0")
        self.assertNotIn("text", row)
        self.assertEqual(await self.command("outbox", {"mission_id": "mi_" + "d" * 24}),
                         {"outputs": []})
        after = self.store.db.execute("SELECT id,status FROM mission_outputs ORDER BY rowid").fetchall()
        self.assertEqual([tuple(row) for row in before], [tuple(row) for row in after])
        self.assertEqual(self.native.calls, [])

    async def test_mission_outbox_invalid_filter_rejected(self):
        invalid = [{"mission_id": value} for value in (
            None, True, 1, [], {}, "", "mi_" + "a" * 23, "mi_" + "A" * 24,
            "mi_" + "a" * 25, "mi_" + "a" * 24 + "' OR 1=1 --")]
        invalid += [{"mission_id": "mi_" + "a" * 24, "limit": 100},
                    {"mission": "mi_" + "a" * 24}]
        for args in invalid:
            with self.subTest(args=args):
                with self.assertRaisesRegex(relay.TransportBlocked, "^invalid_mission_control$"):
                    await self.command("outbox", args)
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM mission_outputs").fetchone()[0], 0)
        self.assertEqual(self.native.calls, [])
        self.assertEqual(self.slack.calls, [])

    async def test_mission_filter_is_authenticated_and_nonce_cannot_be_replayed(self):
        body = {"operation": "outbox", "request_id": "e" * 32,
                "arguments": {"mission_id": "mi_" + "a" * 24}}
        raw = relay.encode_json(body)
        headers = relay.signed_headers(self.cfg.mission_credential, "mission-control",
                                       "coordinator", raw, now=self.now)
        changed = copy.deepcopy(body)
        changed["arguments"]["mission_id"] = "mi_" + "b" * 24
        with self.assertRaisesRegex(relay.TransportBlocked, "invalid_authentication"):
            await self.engine.mission_control(relay.encode_json(changed), headers)
        self.assertEqual(await self.engine.mission_control(raw, headers), {"outputs": []})
        with self.assertRaisesRegex(relay.TransportBlocked, "nonce_replayed"):
            await self.engine.mission_control(raw, headers)
        self.assertEqual(self.native.calls, [])
        self.assertEqual(self.slack.calls, [])

    async def test_mission_dispatch_scope_and_turn_limit_are_separate_from_native_claim(self):
        scope = await self.open_mission()
        envelope = self.engine._envelope(scope, "openrouter", kind="mission",
            event_id="mission:nc_" + "a"*24, message_ts=scope["root"], text="SYNTHETIC")
        envelope["mission"] = {"mission_id": "mi_" + "a"*24}
        changed = copy.deepcopy(envelope)
        changed["owner_user_id"] = "UOTHER123"
        with self.assertRaisesRegex(relay.TransportBlocked, "mission_scope_mismatch"):
            await self.command("dispatch", {"envelope": changed})
        self.assertEqual(self.native.calls, [])
        result = await self.command("dispatch", {"envelope": envelope})
        self.assertEqual(result, {"status": "accepted"})
        self.assertEqual(self.native.calls[0][1]["kind"], "mission")
        self.store.db.execute("UPDATE discussions SET turns=8 WHERE id=?", (self.did,))
        with self.assertRaisesRegex(relay.TransportBlocked, "turn_limit"):
            await self.command("dispatch", {"envelope": envelope})
        self.assertEqual(len(self.native.calls), 1)


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_sigterm_interrupts_startup_and_idle_closes_once_restores_handlers(self):
        """The subprocess uses the real signal loop/SDK, with all I/O edges denied."""
        fx = Fixture()
        try:
            fx.config()
            code = textwrap.dedent('''
                import asyncio, importlib.util, json, os, signal, socket, sys
                from unittest.mock import AsyncMock, patch
                from aiohttp import web
                from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
                from slack_sdk.web.async_client import AsyncWebClient
                spec = importlib.util.spec_from_file_location("relay_signal_qa", sys.argv[1])
                relay = importlib.util.module_from_spec(spec)
                sys.modules[spec.name] = relay
                spec.loader.exec_module(relay)
                config = relay.load_config(sys.argv[2])
                before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
                counts = {"connect": 0, "close": 0}
                real_close = AsyncSocketModeHandler.close_async
                async def connect(handler):
                    counts["connect"] += 1
                    asyncio.get_running_loop().call_soon(os.kill, os.getpid(), signal.SIGTERM)
                    if sys.argv[3] == "startup":
                        await asyncio.Event().wait()
                async def close(handler):
                    counts["close"] += 1
                    os.kill(os.getpid(), signal.SIGTERM)  # A second signal must not cancel cleanup.
                    await real_close(handler)
                identity = {"ok": True, "team_id": config.team_id,
                            "user_id": config.self_user_id, "bot_id": config.self_bot_id}
                with (patch.dict(os.environ, {}, clear=True),
                      patch.object(relay.os, "geteuid", return_value=os.geteuid() or 65534),
                      patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden")) as network,
                      patch.object(socket.socket, "bind", side_effect=AssertionError("listener forbidden")) as listener,
                      patch.object(AsyncWebClient, "auth_test", new_callable=AsyncMock, return_value=identity) as auth,
                      patch.object(web.TCPSite, "start", new_callable=AsyncMock),
                      patch.object(AsyncSocketModeHandler, "connect_async", connect),
                      patch.object(AsyncSocketModeHandler, "close_async", close)):
                    asyncio.run(relay.serve(config))
                    auth.assert_awaited_once()
                    network.assert_not_called()
                    listener.assert_not_called()
                assert counts == {"connect": 1, "close": 1}, counts
                assert all(signal.getsignal(s) == handler for s, handler in before.items())
                print(json.dumps({"signal_qa": "passed", **counts}))
            ''')
            for phase in ("startup", "idle"):
                with self.subTest(phase=phase):
                    process = await asyncio.create_subprocess_exec(
                        sys.executable, "-c", code, str(SCRIPT), str(fx.path), phase,
                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                    try:
                        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=12)
                    finally:
                        if process.returncode is None:
                            process.kill()
                            await process.wait()
                    self.assertEqual(process.returncode, 0, stderr.decode())
                    rows = [json.loads(row) for row in stdout.splitlines()]
                    self.assertIn({"ok": True, "status": "transport_stopped", "cleanup_complete": True}, rows)
                    self.assertIn({"signal_qa": "passed", "connect": 1, "close": 1}, rows)
                    self.assertEqual("transport_connected" in stdout.decode(), phase == "idle")
                    self.assertNotIn("Unclosed", stderr.decode())
        finally:
            fx.close()

    async def test_cleanup_deadline_cancels_hung_close_without_second_attempt(self):
        from types import SimpleNamespace
        started, cancelled = asyncio.Event(), asyncio.Event()
        async def existing_work():
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        async def hung_close():
            await asyncio.Event().wait()
        work = asyncio.create_task(existing_work())
        await started.wait()
        handler = SimpleNamespace(client=SimpleNamespace(auto_reconnect_enabled=True, closed=False),
                                  close_async=AsyncMock(side_effect=hung_close))
        runner = SimpleNamespace(cleanup=AsyncMock())
        sessions = [SimpleNamespace(close=AsyncMock()), SimpleNamespace(close=AsyncMock())]
        before = time.monotonic()
        with patch.object(relay, "SHUTDOWN_TIMEOUT", 0.02):
            self.assertFalse(await relay._close_transport({work}, handler, runner, sessions))
        self.assertLess(time.monotonic() - before, 0.5)
        self.assertTrue(cancelled.is_set())
        self.assertTrue(work.cancelled())
        self.assertFalse(handler.client.auto_reconnect_enabled)
        self.assertTrue(handler.client.closed)
        handler.close_async.assert_awaited_once()
        runner.cleanup.assert_awaited_once()
        for session in sessions:
            session.close.assert_awaited_once()

    async def test_signal_registration_failure_restores_partial_registration(self):
        loop = asyncio.get_running_loop()
        previous = signal.getsignal(signal.SIGTERM)
        with (patch.object(loop, "add_signal_handler", side_effect=[None, RuntimeError("PRIVATE")]),
              patch.object(loop, "remove_signal_handler") as remove,
              patch.object(relay.signal, "signal") as restore):
            with self.assertRaisesRegex(relay.TransportBlocked, "^signal_handler_unavailable$"):
                with relay._termination_signals(asyncio.Event()):
                    self.fail("unsupported signal loop must fail before startup")
            remove.assert_called_once_with(signal.SIGTERM)
            restore.assert_called_once_with(signal.SIGTERM, previous)

    async def test_real_installed_slack_sdk_constructs_in_serve_without_network(self):
        """Exercise production constructors; fake only network/authentication edges."""
        from aiohttp import web
        from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
        from slack_bolt.async_app import AsyncApp
        from slack_sdk.web.async_client import AsyncWebClient

        class ConstructionComplete(Exception):
            pass

        constructed = []

        async def end_before_network(handler):
            constructed.append(handler)
            raise ConstructionComplete

        fx = Fixture()
        try:
            config = fx.config()
            identity = {"ok": True, "team_id": config.team_id,
                        "user_id": config.self_user_id, "bot_id": config.self_bot_id}
            service_uid = os.geteuid() or 65534
            with (patch.dict(os.environ, {}, clear=True),
                  patch.object(relay.os, "geteuid", return_value=service_uid),
                  patch.object(socket.socket, "connect", side_effect=AssertionError("network forbidden")) as network,
                  patch.object(socket.socket, "bind", side_effect=AssertionError("listener forbidden")) as listener,
                  patch.object(AsyncWebClient, "auth_test", new_callable=AsyncMock,
                               return_value=identity) as auth,
                  patch.object(web.TCPSite, "start", new_callable=AsyncMock) as site_start,
                  patch.object(AsyncSocketModeHandler, "connect_async", end_before_network)):
                with self.assertRaises(ConstructionComplete):
                    await relay.serve(config)
                auth.assert_awaited_once()
                site_start.assert_awaited_once()
                network.assert_not_called()
                listener.assert_not_called()
            self.assertEqual(len(constructed), 1)
            handler = constructed[0]
            self.assertIsInstance(handler, AsyncSocketModeHandler)
            self.assertIsInstance(handler.app, AsyncApp)
            self.assertIsInstance(handler.app.client, AsyncWebClient)
            self.assertIs(handler.client.web_client, handler.app.client)
            self.assertEqual(len(handler.app._async_listeners), 2)
            self.assertEqual(handler.app.client.retry_handlers, [])
        finally:
            fx.close()

    async def test_native_adapter_exact_authenticated_post_without_redirect_or_retry(self):
        calls = []

        class Content:
            async def read(self, _):
                return b'{"status":"accepted"}'

        class Response:
            status, content = 200, Content()

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                pass

        class Session:
            def post(self, url, **kwargs):
                calls.append((url, kwargs))
                return Response()

        route = relay.Route("kilo", True, "", "http://127.0.0.1:21111", b"k" * 32)
        client = relay.NativeClient(Session(), clock=lambda: 1700000000)
        self.assertEqual(await client.post(route, {"synthetic": True}), "accepted")
        self.assertEqual(len(calls), 1)
        url, args = calls[0]
        self.assertEqual(url, "http://127.0.0.1:21111/transport/slack/v1/inbound")
        self.assertFalse(args["allow_redirects"])
        relay.verify_headers(route.credential, "inbound", "kilo", args["data"], args["headers"], now=1700000000)
        Response.status = 302
        with self.assertRaises(relay.TransportBlocked):
            await client.post(route, {"synthetic": True})
        self.assertEqual(len(calls), 2)

    async def test_slack_poster_thread_chunking_no_identity_override_and_no_retry(self):
        class Client:
            def __init__(self):
                self.calls, self.fail = [], False

            async def chat_postMessage(self, **kw):
                self.calls.append(kw)
                if self.fail:
                    raise RuntimeError("PRIVATE_SDK_ERROR")
                return {"ok": True, "ts": f"1700000000.{len(self.calls):06d}"}

        client = Client()
        async def no_wait(_):
            pass
        poster = relay.SlackPoster(client, sleep=no_wait)
        self.assertEqual(await poster.post("CTEST123", "1700000000.000000", "x" * 5000),
                         "1700000000.000001")
        self.assertEqual(len(client.calls), 2)
        for call in client.calls:
            self.assertEqual(call["thread_ts"], "1700000000.000000")
            self.assertFalse({"username", "icon_url", "icon_emoji"} & set(call))
        client.fail = True
        with self.assertRaises(relay.TransportBlocked) as caught:
            await poster.post("CTEST123", "1700000000.000000", "failed")
        self.assertNotIn("PRIVATE_SDK_ERROR", str(caught.exception))
        self.assertEqual(len(client.calls), 3)

    async def test_custom_identity_is_fixed_bot_alias_not_model_chosen_name(self):
        class Client:
            calls = []
            async def chat_postMessage(self, **kw):
                self.calls.append(kw)
                return {"ok": True, "ts": "1700000000.000001"}
        client = Client()
        poster = relay.SlackPoster(client)
        await poster.post("CTEST123", "1700000000.000000", "SYNTHETIC",
                          instance_id="cloudflare")
        self.assertEqual(client.calls[0]["username"], "Cirrus · Cloudflare · OpenDot")
        self.assertEqual(client.calls[0]["icon_emoji"], ":cloud:")
        self.assertNotIn("icon_url", client.calls[0])
        with self.assertRaisesRegex(relay.TransportBlocked, "invalid_display_identity"):
            await poster.post("CTEST123", "1700000000.000000", "SYNTHETIC",
                              instance_id="Owner")
        self.assertEqual(len(client.calls), 1)

    async def test_serve_rejects_proxy_without_importing_or_connecting_sdk(self):
        fx = Fixture()
        try:
            config = fx.config()
            with (patch.dict(os.environ, {"HTTPS_PROXY": "http://private.invalid"}),
                  self.assertRaisesRegex(relay.TransportBlocked, "inherited_proxy_rejected")):
                await relay.serve(config)
        finally:
            fx.close()

    async def test_slack_rate_wait_rechecks_stop_before_next_chunk(self):
        class Client:
            calls = 0
            async def chat_postMessage(self, **_):
                self.calls += 1
                return {"ok": True, "ts": "1700000000.000001"}
        current = True
        async def stop_during_wait(_):
            nonlocal current
            current = False
        def guard():
            relay.require(current, "discussion_closed")
        client = Client()
        poster = relay.SlackPoster(client, monotonic=lambda: 1, sleep=stop_during_wait)
        with self.assertRaises(relay.TransportBlocked):
            await poster.post("CTEST123", "1700000000.000000", "x" * 5000, guard=guard)
        self.assertEqual(client.calls, 1)


if __name__ == "__main__":
    unittest.main()
