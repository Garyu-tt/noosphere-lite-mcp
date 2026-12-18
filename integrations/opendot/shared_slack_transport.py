#!/usr/bin/env python3
"""One Slack connection for independent native OpenDot instances.

This process transports authenticated messages only. It never imports OpenDot,
loads provider credentials, calls a model, selects a model, or runs an agent.
Its small SQLite file contains routing receipts, hashes and deduplication state,
not conversation text, model memory, or the native shared token ledger.

Configuration and credentials are operator-owned private files outside Git.
All 17 canonical provider IDs must be listed; routes are disabled by default.
Use ``check --config PATH`` before ``serve --config PATH``. Serving is an explicit
operation: importing this module and checking a configuration perform no I/O
beyond the specified local files, and never start a connection or service.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import dataclasses
import fcntl
import hashlib
import hmac
import inspect
import json
import logging
import os
import re
import secrets
import signal
import sqlite3
import stat
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

NAMESPACE = "shared_slack_transport"
INBOUND_PATH = "/transport/slack/v1/inbound"
OUTBOUND_PATH = "/transport/slack/v1/outbound"
HEALTH_PATH = "/noosphere/slack/health"
MISSION_PATH = "/transport/noosphere/v1/mission"
MAX_BODY = 65536
MAX_RECEIPTS = 100000
SHUTDOWN_TIMEOUT = 5.0
PROVIDER_LABELS = {
    "gemini": "Lyra · Gemini", "openrouter": "Aster · OpenRouter",
    "cloudflare": "Cirrus · Cloudflare", "nvidia": "Vega · NVIDIA",
    "kilo": "Forge · Kilo", "opentyphoon": "Sora · OpenTyphoon",
    "requesty": "Relay · Requesty", "sea_lion": "Marin · SEA-LION",
    "aihubmix": "Mosaic · AIHubMix", "ollama": "Orion · Ollama",
    "pollinations": "Bloom · Pollinations", "routeway": "Compass · Routeway",
    "kiwi": "Koru · Kiwi", "agnes": "Agnes · Planner", "cohere": "Index · Cohere",
    "mistral": "Zephyr · Mistral", "aionlabs": "Aion · AionLabs",
}
# Operator-selected bot identities, never supplied by a model or Slack text.
# Slack still exposes one app/bot principal for mentions and direct messages.
PROVIDER_ICONS = {
    "gemini": ":gem:", "openrouter": ":star2:", "cloudflare": ":cloud:",
    "nvidia": ":zap:", "kilo": ":hammer_and_wrench:", "opentyphoon": ":cyclone:",
    "requesty": ":satellite:", "sea_lion": ":ocean:", "aihubmix": ":art:",
    "ollama": ":llama:", "pollinations": ":blossom:", "routeway": ":compass:",
    "kiwi": ":kiwifruit:", "agnes": ":notebook:", "cohere": ":books:",
    "mistral": ":wind_blowing_face:", "aionlabs": ":hourglass_flowing_sand:",
}
BLOCK_REASONS = {
    "not_configured": "транспорт не настроен",
    "pending_activation": "ожидает отдельной активации",
    "native_policy_disabled": "native policy выключена",
    "disabled_pending_evidence": "ожидает проверки подключения и бесплатности",
    "credentials_missing": "нет подтверждённых credentials",
    "catalog_unavailable": "каталог недоступен",
    "free_boundary_unverified": "граница бесплатного использования не подтверждена",
    "quota_exhausted": "бесплатная квота исчерпана",
    "rate_limited": "провайдер ограничил частоту запросов",
    "native_endpoint_unavailable": "native endpoint недоступен",
    "provider_unavailable": "подключение провайдера недоступно",
    "access_denied": "провайдер отказал в доступе",
    "usage_overrun": "фактический usage превысил подтверждённую границу",
}
ID_RE = re.compile(r"[A-Za-z0-9_.:-]{1,160}\Z")
TS_RE = re.compile(r"[0-9]{10,14}\.[0-9]{6}\Z")
HEADER_NAMES = ("X-OpenDot-Instance", "X-OpenDot-Timestamp", "X-OpenDot-Nonce",
                "X-OpenDot-Signature")
PROXY_ENV = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy",
             "all_proxy")


class TransportBlocked(RuntimeError):
    """Only a fixed safe code; raw upstream exceptions must never be exposed."""


def require(condition, code: str) -> None:
    if not condition:
        raise TransportBlocked(code)


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate_json_key")
        result[key] = value
    return result


def parse_json(raw: bytes) -> dict:
    require(type(raw) is bytes and 0 < len(raw) <= MAX_BODY, "invalid_body_size")
    try:
        value = json.loads(raw, object_pairs_hook=_pairs,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except TransportBlocked:
        raise
    except (ValueError, UnicodeError, TypeError):
        raise TransportBlocked("invalid_json") from None
    require(type(value) is dict, "invalid_json_object")
    return value


def encode_json(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def discussion_id(team_id: str, channel_id: str, thread_ts: str) -> str:
    return hashlib.sha256(f"{team_id}|{channel_id}|{thread_ts}".encode()).hexdigest()[:24]


def _integer(value, low, high, code):
    require(type(value) is int and low <= value <= high, code)
    return value


def _slack_id(value, prefix):
    require(type(value) is str and re.fullmatch(prefix + r"[A-Z0-9]{2,32}", value),
            "invalid_slack_identity")
    return value


def _private_path(value: str, *, must_exist: bool) -> Path:
    require(type(value) is str and value.startswith("/")
            and not re.search(r"[\x00-\x1f\x7f]", value), "invalid_private_path")
    path = Path(value)
    require(path == path.resolve() and not path.is_symlink(), "symlink_path_rejected")
    try:
        parent = path.parent.stat()
        require(stat.S_ISDIR(parent.st_mode) and not parent.st_mode & 0o077
                and parent.st_uid in (0, os.geteuid()), "private_parent_required")
        if must_exist or path.exists():
            info = path.stat()
            require(stat.S_ISREG(info.st_mode) and not info.st_mode & 0o077
                    and info.st_uid in (0, os.geteuid()) and info.st_nlink == 1,
                    "private_file_required")
    except OSError:
        raise TransportBlocked("private_file_unavailable") from None
    return path


def _private_bytes(value: str, limit: int = MAX_BODY) -> bytes:
    path = _private_path(value, must_exist=True)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as handle:
            raw = handle.read(limit + 1)
    except OSError:
        raise TransportBlocked("private_file_unavailable") from None
    require(len(raw) <= limit, "private_file_too_large")
    return raw


def _endpoint(value):
    require(type(value) is str, "invalid_native_endpoint")
    try:
        parsed = urlsplit(value)
        valid = (parsed.scheme == "http" and parsed.hostname == "127.0.0.1"
                 and parsed.username is None and parsed.password is None
                 and not parsed.path and not parsed.query and not parsed.fragment
                 and parsed.port is not None and 1024 <= parsed.port <= 65535
                 and value == f"http://127.0.0.1:{parsed.port}")
    except ValueError:
        valid = False
    require(valid, "invalid_native_endpoint")
    return value


@dataclasses.dataclass(frozen=True)
class Route:
    instance_id: str
    enabled: bool = False
    blocked_reason: str = "not_configured"
    endpoint: str | None = None
    credential: bytes = dataclasses.field(default=b"", repr=False)


@dataclasses.dataclass(frozen=True)
class Config:
    enabled: bool
    team_id: str
    channel_ids: tuple[str, ...]
    owner_user_ids: tuple[str, ...]
    self_user_id: str
    self_bot_id: str
    self_app_id: str
    state_path: Path
    listen_port: int
    routes: dict[str, Route]
    bot_token: str = dataclasses.field(repr=False)
    app_token: str = dataclasses.field(repr=False)
    max_dialog_seconds: int = 900
    max_hops: int = 3
    max_turns_per_thread: int = 8
    max_text_chars: int = 12000
    watched_files: tuple[tuple[str, str], ...] = dataclasses.field(default=(), repr=False)
    custom_identities: bool = False
    mission_credential: bytes = dataclasses.field(default=b"", repr=False)

    def fingerprint(self) -> str:
        value = {key: getattr(self, key) for key in (
            "team_id", "channel_ids", "owner_user_ids", "self_user_id", "self_bot_id",
            "self_app_id")}
        return hashlib.sha256(encode_json(value)).hexdigest()

    def unchanged(self) -> bool:
        # An operator change requires restart. Never silently replace a live
        # roster/key while signed requests or outbound tasks are in flight.
        try:
            return bool(self.watched_files) and all(hmac.compare_digest(
                hashlib.sha256(_private_bytes(path)).hexdigest(), digest)
                for path, digest in self.watched_files)
        except (TransportBlocked, OSError):
            return False


def load_config(path: str) -> Config:
    raw_config = _private_bytes(path)
    data = parse_json(raw_config)
    watched = [(path, hashlib.sha256(raw_config).hexdigest())]
    required = {"schema_version", "enabled", "team_id", "channel_ids", "owner_user_ids",
                "self_user_id", "self_bot_id", "self_app_id", "state_path", "listen_port",
                "instances", "slack_credentials_file"}
    optional = {"max_dialog_seconds", "max_hops", "max_turns_per_thread", "max_text_chars",
                "custom_identities", "mission_control_key_file"}
    require(required <= set(data) <= required | optional, "invalid_config_fields")
    require(type(data["schema_version"]) is int and data["schema_version"] == 1
            and type(data["enabled"]) is bool, "invalid_config_version")
    require(type(data.get("custom_identities", False)) is bool, "invalid_display_setting")
    team = _slack_id(data["team_id"], "T")
    channels, owners = data["channel_ids"], data["owner_user_ids"]
    require(type(channels) is list and len(channels) == 1, "one_test_channel_required")
    require(type(owners) is list and 1 <= len(owners) <= 8, "owner_allowlist_required")
    channels = tuple(_slack_id(x, "[CG]") for x in channels)
    owners = tuple(_slack_id(x, "[UW]") for x in owners)
    require(len(set(owners)) == len(owners), "duplicate_owner")
    own_user = _slack_id(data["self_user_id"], "[UW]")
    require(own_user not in owners, "owner_bot_identity_conflict")
    port = _integer(data["listen_port"], 1024, 65535, "invalid_listen_port")
    rows = data["instances"]
    require(type(rows) is list and len(rows) == len(PROVIDER_LABELS), "all_instances_required")
    routes, used_keys, endpoints = {}, set(), set()
    for row in rows:
        require(type(row) is dict and {"instance_id", "enabled", "blocked_reason"} <= set(row)
                <= {"instance_id", "enabled", "blocked_reason", "endpoint", "credential_file"},
                "invalid_instance_fields")
        instance = row["instance_id"]
        require(type(instance) is str and instance in PROVIDER_LABELS and instance not in routes,
                "invalid_or_duplicate_instance")
        require(type(row["enabled"]) is bool, "invalid_route_enabled")
        if not row["enabled"]:
            require(type(row["blocked_reason"]) is str and row["blocked_reason"] in BLOCK_REASONS,
                    "invalid_blocked_reason")
            require(not row.get("endpoint") and not row.get("credential_file"),
                    "disabled_route_must_not_hold_credentials")
            routes[instance] = Route(instance, blocked_reason=row["blocked_reason"])
            continue
        require(row["blocked_reason"] is None, "enabled_route_has_blocker")
        endpoint = _endpoint(row.get("endpoint"))
        require(endpoint not in endpoints and endpoint != f"http://127.0.0.1:{port}",
                "duplicate_or_self_endpoint")
        key = _private_bytes(row.get("credential_file"), 32)
        require(len(key) == 32 and key not in used_keys, "distinct_32_byte_keys_required")
        endpoints.add(endpoint)
        used_keys.add(key)
        watched.append((row["credential_file"], hashlib.sha256(key).hexdigest()))
        routes[instance] = Route(instance, True, "", endpoint, key)
    require(set(routes) == set(PROVIDER_LABELS), "all_instances_required")
    raw_tokens = _private_bytes(data["slack_credentials_file"], 32768)
    tokens = parse_json(raw_tokens)
    watched.append((data["slack_credentials_file"], hashlib.sha256(raw_tokens).hexdigest()))
    require(set(tokens) == {"schema_version", "bot_token", "app_token"}
            and type(tokens["schema_version"]) is int and tokens["schema_version"] == 1,
            "invalid_slack_credentials")
    for key, prefix in (("bot_token", "xoxb-"), ("app_token", "xapp-")):
        require(type(tokens[key]) is str and re.fullmatch(prefix + r"[A-Za-z0-9-]{10,8192}",
                                                        tokens[key]), "invalid_slack_credentials")
    mission_credential = b""
    if data.get("mission_control_key_file") is not None:
        mission_credential = _private_bytes(data["mission_control_key_file"], 32)
        require(len(mission_credential) == 32 and mission_credential not in used_keys,
                "distinct_32_byte_keys_required")
        watched.append((data["mission_control_key_file"], hashlib.sha256(mission_credential).hexdigest()))
    return Config(
        data["enabled"], team, channels, owners, own_user,
        _slack_id(data["self_bot_id"], "B"), _slack_id(data["self_app_id"], "A"),
        _private_path(data["state_path"], must_exist=False), port, routes,
        tokens["bot_token"], tokens["app_token"],
        _integer(data.get("max_dialog_seconds", 900), 60, 900, "invalid_dialog_limit"),
        _integer(data.get("max_hops", 3), 1, 6, "invalid_hop_limit"),
        _integer(data.get("max_turns_per_thread", 8), 1, 8, "invalid_turn_limit"),
        _integer(data.get("max_text_chars", 12000), 256, 12000, "invalid_text_limit"), tuple(watched),
        data.get("custom_identities", False), mission_credential)


def signature(key: bytes, direction: str, instance: str, timestamp: str, nonce: str,
              raw: bytes) -> str:
    framed = f"v1\n{direction}\n{instance}\n{timestamp}\n{nonce}\n".encode() + raw
    return hmac.new(key, framed, hashlib.sha256).hexdigest()


def signed_headers(key: bytes, direction: str, instance: str, raw: bytes, *, now=None,
                   nonce=None) -> dict[str, str]:
    timestamp = str(int(time.time() if now is None else now))
    nonce = secrets.token_hex(16) if nonce is None else nonce
    return dict(zip(HEADER_NAMES, (instance, timestamp, nonce,
        signature(key, direction, instance, timestamp, nonce, raw))))


def verify_headers(key: bytes, direction: str, instance: str, raw: bytes, headers,
                   *, now: float) -> tuple[str, int]:
    lowered = {}
    for key_name, header_value in headers.items():
        name = str(key_name).lower()
        if name in {x.lower() for x in HEADER_NAMES}:
            require(name not in lowered, "invalid_authentication")
        lowered[name] = header_value
    values = [lowered.get(key.lower()) for key in HEADER_NAMES]
    require(all(type(x) is str for x in values), "invalid_authentication")
    sender, timestamp, nonce, provided = values
    require(sender == instance and re.fullmatch(r"[0-9]{1,12}", timestamp)
            and abs(now - int(timestamp)) <= 60
            and re.fullmatch(r"[0-9a-f]{32}", nonce)
            and re.fullmatch(r"[0-9a-f]{64}", provided), "invalid_authentication")
    expected = signature(key, direction, instance, timestamp, nonce, raw)
    require(hmac.compare_digest(provided, expected), "invalid_authentication")
    return nonce, int(timestamp)


class RoutingStore:
    """Private transport receipts only; no native DB or token-ledger access."""

    def __init__(self, path: Path, fingerprint: str):
        _private_path(str(path), must_exist=False)
        lock_path = _private_path(str(path) + ".lock", must_exist=False)
        self.lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(self.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(self.lock_fd)
            raise TransportBlocked("transport_already_running") from None
        self.db = None
        try:
            if not path.exists():
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
                os.close(fd)
            self.db = sqlite3.connect(path, isolation_level=None)
            self.db.row_factory = sqlite3.Row
            self.db.executescript("""
                PRAGMA synchronous=FULL;
                PRAGMA foreign_keys=ON;
                CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS discussions(
                    id TEXT PRIMARY KEY, channel TEXT NOT NULL, root TEXT NOT NULL,
                    owner TEXT NOT NULL, participants TEXT NOT NULL, expires INTEGER NOT NULL,
                    stopped INTEGER NOT NULL DEFAULT 0, reason TEXT NOT NULL DEFAULT '',
                    turns INTEGER NOT NULL DEFAULT 0, ready INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS events(
                    id TEXT PRIMARY KEY, discussion TEXT, kind TEXT NOT NULL,
                    content_hash TEXT NOT NULL, status TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS nonces(
                    instance TEXT NOT NULL, nonce TEXT NOT NULL, timestamp INTEGER NOT NULL,
                    PRIMARY KEY(instance, nonce));
                CREATE TABLE IF NOT EXISTS mission_scopes(
                    discussion TEXT PRIMARY KEY, mission_id TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS mission_controls(
                    id TEXT PRIMARY KEY, content_hash TEXT NOT NULL, status TEXT NOT NULL,
                    result TEXT NOT NULL DEFAULT '{}');
                CREATE TABLE IF NOT EXISTS mission_outputs(
                    id TEXT PRIMARY KEY, discussion TEXT NOT NULL, instance TEXT NOT NULL,
                    native_message_id TEXT NOT NULL, slack_ts TEXT NOT NULL,
                    reply_to TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'offered');
            """)
            old = self.db.execute("SELECT v FROM meta WHERE k='scope'").fetchone()
            require(old is None or old[0] == fingerprint, "state_scope_changed")
            self.db.execute("INSERT OR IGNORE INTO meta VALUES('scope',?)", (fingerprint,))
            # A crash while a delivery was in flight is ambiguous. Never replay it
            # into an agent after restart. The operator can start a fresh thread.
            self.db.execute("""UPDATE discussions SET stopped=1, reason='delivery_uncertain'
                WHERE id IN (SELECT discussion FROM events WHERE status='pending')""")
            self.db.execute("UPDATE events SET status='uncertain' WHERE status='pending'")
            self.db.execute("UPDATE mission_controls SET status='uncertain' WHERE status='pending'")
        except Exception:
            self.close()
            raise

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None
        if self.lock_fd is not None:
            os.close(self.lock_fd)
            self.lock_fd = None

    @contextlib.contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def discussion(self, identity: str) -> dict | None:
        row = self.db.execute("SELECT * FROM discussions WHERE id=?", (identity,)).fetchone()
        if not row:
            return None
        value = dict(row)
        value["participants"] = json.loads(value["participants"])
        return value

    def claim(self, event_id: str, discussion: str | None, kind: str, raw: bytes) -> bool:
        old = self.db.execute("SELECT content_hash FROM events WHERE id=?", (event_id,)).fetchone()
        digest = hashlib.sha256(raw).hexdigest()
        if old:
            require(old[0] == digest, "event_content_conflict")
            return False
        count = self.db.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        require(count < MAX_RECEIPTS, "transport_receipt_capacity")
        self.db.execute("INSERT INTO events VALUES(?,?,?,?, 'pending')",
                        (event_id, discussion, kind, digest))
        return True

    def finish(self, event_id: str, status: str):
        self.db.execute("UPDATE events SET status=? WHERE id=?", (status, event_id))

    def stop(self, identity: str, reason: str):
        self.db.execute("UPDATE discussions SET stopped=1, reason=? WHERE id=?", (reason, identity))

    def nonce(self, instance: str, nonce: str, timestamp: int, now: float):
        self.db.execute("DELETE FROM nonces WHERE timestamp<?", (int(now) - 120,))
        try:
            self.db.execute("INSERT INTO nonces VALUES(?,?,?)", (instance, nonce, timestamp))
        except sqlite3.IntegrityError:
            raise TransportBlocked("nonce_replayed") from None

    def mission(self, did):
        row = self.db.execute("SELECT mission_id FROM mission_scopes WHERE discussion=?", (did,)).fetchone()
        return row[0] if row else None


def _event_id(kind: str, *parts: str) -> str:
    return kind + ":" + hashlib.sha256("|".join(parts).encode()).hexdigest()


def _roster(value):
    require(type(value) is list and 1 <= len(value) <= len(PROVIDER_LABELS)
            and all(type(x) is str and x in PROVIDER_LABELS for x in value)
            and value == sorted(set(value)), "invalid_participants")
    return value


class SharedSlackTransport:
    """Admission and delivery, with injected network adapters for offline tests."""

    def __init__(self, config: Config, store: RoutingStore, native, slack, *, clock=time.time):
        self.config, self.store = config, store
        self.native, self.slack, self.clock = native, slack, clock
        self.ready_events = {}
        values = {config.bot_token, config.app_token}
        if config.mission_credential:
            values.add(config.mission_credential.hex())
            values.add(base64.b64encode(config.mission_credential).decode())
        for route in config.routes.values():
            if route.credential:
                values.add(route.credential.hex())
                values.add(base64.b64encode(route.credential).decode())
                with contextlib.suppress(UnicodeError):
                    values.add(route.credential.decode("utf-8"))
        self.redactions = tuple(sorted((x for x in values if x), key=len, reverse=True))

    def safe_text(self, text: str) -> str:
        # Redact the complete text before any chunking or peer forwarding.
        for value in self.redactions:
            text = text.replace(value, "[REDACTED]")
        text = re.sub(r"\b(?:xox[baprs]-|xapp-)[A-Za-z0-9-]+", "[REDACTED]", text)
        text = re.sub(r"<@[A-Z0-9]+(?:\|[^>]*)?>", "[mention]", text)
        text = re.sub(r"<![^>]+>", "[mention]", text)
        return re.sub(r"@(channel|here|everyone)\b", r"[\1]", text)

    def registry_text(self) -> str:
        lines = ["OpenDot: реестр 17 отдельных native instances.",
                 "Включённый маршрут не отменяет проверку policy внутри экземпляра."]
        for alias, name in PROVIDER_LABELS.items():
            route = self.config.routes[alias]
            state = ("маршрут включён" if route.enabled else
                     "выключен: " + BLOCK_REASONS[route.blocked_reason])
            lines.append(f"• {alias} — {name}: {state}.")
        lines.append("Адресация: @OpenDot kiwi: задача; "
                     "@OpenDot discuss kiwi,agnes: задача; @OpenDot /stop в треде.")
        return "\n".join(lines)

    def _live(self, scope):
        return (scope is not None and not scope["stopped"]
                and self.clock() < scope["expires"])

    def _current(self):
        require(self.config.unchanged(), "configuration_changed")

    def _dispatch_valid(self, identity, *, closed_notice=False):
        self._current()
        require(self._live(self.store.discussion(identity)) or closed_notice, "discussion_closed")

    def _wake_scope(self, identity):
        event = self.ready_events.pop(identity, None)
        if event is not None:
            event.set()

    async def _wait_ready(self, identity):
        scope = self.store.discussion(identity)
        require(self._live(scope), "discussion_closed")
        if not scope["ready"]:
            event = self.ready_events.setdefault(identity, asyncio.Event())
            await asyncio.wait_for(event.wait(), timeout=10)
        scope = self.store.discussion(identity)
        require(self._live(scope) and scope["ready"], "discussion_closed")

    async def _notice(self, channel, root, code):
        messages = {
            "help": "Укажите получателя: @OpenDot kiwi: задача или "
                    "@OpenDot discuss kiwi,agnes: задача. Реестр: @OpenDot /agents.",
            "blocked": "Запрос не принят ограничениями тестового транспорта. "
                       "Проверьте @OpenDot /agents; для нового обсуждения создайте новый тред.",
            "stopped": "Обсуждение остановлено. Новые обращения к моделям через этот транспорт заблокированы.",
            "uncertain": "Результат доставки не подтверждён. Обсуждение остановлено; "
                         "автоматического повторного обращения к модели не будет.",
            "limit": "Достигнут предел обращений в этом обсуждении. Новый запрос к модели не отправлен.",
        }
        try:
            await self.slack.post(channel, root, "[OpenDot transport] " + messages[code], guard=self._current)
        except Exception:  # noqa: BLE001 - SDK errors may contain private request data.
            return  # A notice is never retried and cannot launch an agent.

    def _owner_command(self, text: str):
        control = re.sub(r"^(?:<@[A-Z0-9]+(?:\|[^>]*)?>\s*)+", "", text).lstrip()
        if re.match(r"^/stop(?:\s|$)", control):
            return "/stop", [], ""
        command = re.fullmatch(
            r"(/agents|/help)(?:\s+\*Sent using\*\s+<@[A-Z0-9]+(?:\|[^>]*)?>)?\s*", control)
        if command:
            return command[1], [], ""
        match = re.fullmatch(r"(?:discuss\s+)?([a-z_]+(?:\s*,\s*[a-z_]+)*)\s*:\s*([\s\S]+)", text)
        require(match is not None, "explicit_recipient_required")
        targets = [x.strip() for x in match[1].split(",")]
        require(len(set(targets)) == len(targets)
                and all(x in PROVIDER_LABELS for x in targets), "invalid_recipients")
        value = match[2].strip()
        require(0 < len(value) <= self.config.max_text_chars, "invalid_text_size")
        return "owner", sorted(targets), value

    def _envelope(self, scope, target, *, kind, event_id, message_ts, text, hop=0,
                  source_instance=None, source_message_id=None):
        value = {
            "schema_version": 1, "namespace": NAMESPACE, "kind": kind,
            "event_id": event_id, "team_id": self.config.team_id,
            "channel_id": scope["channel"], "thread_ts": scope["root"],
            "message_ts": message_ts, "discussion_id": scope["id"],
            "target_instance": target, "owner_user_id": scope["owner"],
            "participants": scope["participants"], "expires_at": scope["expires"],
            "hop": hop, "text": text,
        }
        if kind == "peer":
            value.update(source_instance=source_instance, source_message_id=source_message_id)
        return value

    async def _stop_native(self, scope, event_id, message_ts):
        # Control-only, idempotent native stop. No generation/retry/fallback.
        for target in scope["participants"]:
            route = self.config.routes[target]
            if not route.enabled:
                continue
            payload = self._envelope(scope, target, kind="stop", event_id=event_id,
                                     message_ts=message_ts, text="/stop")
            with contextlib.suppress(Exception):
                await self.native.post(route, payload)

    async def receive_slack(self, body: dict) -> dict:
        cfg = self.config
        if not cfg.enabled or type(body) is not dict:
            return {"status": "ignored"}
        event = body.get("event")
        if (body.get("team_id") != cfg.team_id or body.get("api_app_id") != cfg.self_app_id
                or type(event) is not dict or event.get("type") not in {"message", "app_mention"}
                or event.get("subtype") or event.get("hidden") or event.get("bot_id")
                or event.get("user") not in cfg.owner_user_ids
                or event.get("channel") not in cfg.channel_ids):
            return {"status": "ignored"}
        text, stamp = event.get("text"), event.get("ts")
        root = event.get("thread_ts") or stamp
        mention = f"<@{cfg.self_user_id}>"
        if (type(text) is not str or len(text) > cfg.max_text_chars + 512
                or type(stamp) is not str or not TS_RE.fullmatch(stamp)
                or type(root) is not str or not TS_RE.fullmatch(root)
                or abs(self.clock() - float(stamp)) > 300
                or not text.lstrip().startswith(mention)):
            return {"status": "ignored"}
        text = text.lstrip()[len(mention):].strip()
        channel, owner = event["channel"], event["user"]
        did = discussion_id(cfg.team_id, channel, root)
        eid = _event_id("owner", cfg.team_id, channel, stamp)
        scope = self.store.discussion(did)
        claimed = False
        try:
            self._current()
            with self.store.transaction():
                if not self.store.claim(eid, did, "owner", encode_json({"text": text, "owner": owner})):
                    return {"status": "ignored"}
                claimed = True
            command, targets, text = self._owner_command(text)
            if command in {"/agents", "/help"}:
                if command == "/agents":
                    await self.slack.post(channel, root, self.registry_text(), guard=self._current)
                else:
                    await self._notice(channel, root, "help")
                self.store.finish(eid, "done")
                return {"status": "accepted"}
            if command == "/stop":
                require(scope is not None and scope["owner"] == owner, "owner_thread_required")
                self.store.stop(did, "owner_stop")
                self._wake_scope(did)
                self.store.finish(eid, "done")
                await self._stop_native(scope, eid, stamp)
                await self._notice(channel, root, "stopped")
                return {"status": "accepted"}
            require(all(cfg.routes[x].enabled for x in targets), "route_disabled")
            require(self.store.mission(did) is None, "mission_claim_required")
            with self.store.transaction():
                scope = self.store.discussion(did)
                if scope is None:
                    require(stamp == root, "owner_root_required")
                    expiry = int(self.clock()) + cfg.max_dialog_seconds
                    self.store.db.execute("""INSERT INTO discussions
                        (id,channel,root,owner,participants,expires) VALUES(?,?,?,?,?,?)""",
                        (did, channel, root, owner, json.dumps(targets), expiry))
                    scope = self.store.discussion(did)
                else:
                    require(scope["ready"], "owner_initialization_incomplete")
                require(self._live(scope) and scope["owner"] == owner, "discussion_closed")
                require(set(targets) <= set(scope["participants"]), "participants_immutable")
                require(scope["turns"] + len(targets) <= cfg.max_turns_per_thread, "turn_limit")
                self.store.db.execute("UPDATE discussions SET turns=turns+? WHERE id=?",
                                      (len(targets), did))
            for target in targets:
                require(self._live(self.store.discussion(did)), "discussion_closed")
                payload = self._envelope(scope, target, kind="owner", event_id=eid,
                                         message_ts=stamp, text=self.safe_text(text))
                require(await self.native.post(cfg.routes[target], payload,
                    guard=lambda: self._dispatch_valid(did)) == "accepted",
                        "delivery_uncertain")
            self.store.db.execute("UPDATE discussions SET ready=1 WHERE id=?", (did,))
            self._wake_scope(did)
            self.store.finish(eid, "done")
            return {"status": "accepted"}
        except TransportBlocked as exc:
            code = str(exc)
            if code == "delivery_uncertain":
                self.store.stop(did, "delivery_uncertain")
                self._wake_scope(did)
                self.store.finish(eid, "uncertain")
                if scope:
                    await self._stop_native(scope, _event_id("stop", eid), stamp)
                await self._notice(channel, root, "uncertain")
            else:
                if claimed:
                    self.store.finish(eid, "ignored")
                await self._notice(channel, root, "limit" if code == "turn_limit" else "blocked")
            return {"status": "ignored"}
        except Exception:  # noqa: BLE001 - Stop ambiguous delivery without exposing SDK error data.
            self.store.stop(did, "delivery_uncertain")
            self._wake_scope(did)
            self.store.finish(eid, "uncertain")
            if scope:
                await self._stop_native(scope, _event_id("stop", eid), stamp)
            await self._notice(channel, root, "uncertain")
            return {"status": "ignored"}

    def accept_outbound(self, raw: bytes, headers) -> dict | None:
        """Durably admit one output. HTTP acknowledgement is admission, not delivery."""
        cfg = self.config
        require(cfg.enabled, "transport_disabled")
        require(type(raw) is bytes and 0 < len(raw) <= MAX_BODY, "invalid_body_size")
        instance = next((v for k, v in headers.items() if k.lower() == HEADER_NAMES[0].lower()), None)
        require(type(instance) is str and instance in cfg.routes and cfg.routes[instance].enabled,
                "invalid_authentication")
        self._current()
        nonce, timestamp = verify_headers(cfg.routes[instance].credential, "outbound", instance,
                                          raw, headers, now=self.clock())
        value = parse_json(raw)
        expected = {"schema_version", "namespace", "kind", "instance_id", "native_message_id",
                    "discussion_id", "team_id", "channel_id", "thread_ts", "owner_user_id",
                    "participants", "expires_at", "hop", "text", "reply_to"}
        require(set(value) == expected and type(value["schema_version"]) is int
                and value["schema_version"] == 1 and value["namespace"] == NAMESPACE
                and value["instance_id"] == instance and value["kind"] in {"agent", "notice"},
                "invalid_outbound_schema")
        require(type(value["native_message_id"]) is str and ID_RE.fullmatch(value["native_message_id"])
                and type(value["text"]) is str and 0 < len(value["text"]) <= cfg.max_text_chars,
                "invalid_outbound_text")
        _roster(value["participants"])
        reply = value["reply_to"]
        require(type(reply) is list and all(type(x) is str for x in reply)
                and len(set(reply)) == len(reply)
                and set(reply) <= set(value["participants"]) - {instance}, "invalid_reply_to")
        require(type(value["expires_at"]) is int and type(value["hop"]) is int,
                "invalid_outbound_limits")
        if value["kind"] == "notice":
            require(value["hop"] == 0 and not reply and value["text"].startswith("[OpenDot]"),
                    "invalid_notice")
        else:
            require(1 <= value["hop"] <= cfg.max_hops, "invalid_outbound_hop")
        did = value["discussion_id"]
        require(type(did) is str and re.fullmatch(r"[0-9a-f]{24}", did), "invalid_discussion")
        scope = self.store.discussion(did)
        require(scope is not None and instance in scope["participants"]
                and value["team_id"] == cfg.team_id and value["channel_id"] == scope["channel"]
                and value["thread_ts"] == scope["root"] and value["owner_user_id"] == scope["owner"]
                and value["participants"] == scope["participants"]
                and value["expires_at"] == scope["expires"], "outbound_scope_mismatch")
        if value["native_message_id"] == f"notice:{did}:stopped":
            require(scope["stopped"], "invalid_notice_state")
        closed_notice = (
            value["kind"] == "notice" and not reply
            and ((scope["stopped"] and value["native_message_id"] == f"notice:{did}:stopped"
                  and value["text"] == "[OpenDot] Обсуждение остановлено. Новые запросы и ответы коллег заблокированы.")
                 or (value["native_message_id"] == f"notice:{did}:time_limit"
                     and not scope["stopped"] and self.clock() >= scope["expires"]
                     and value["text"] == "[OpenDot] Время обсуждения истекло. Новый запрос к модели не запускался.")))
        require(self._live(scope) or closed_notice, "discussion_closed")
        eid = _event_id("output", instance, value["native_message_id"])
        with self.store.transaction():
            self.store.nonce(instance, nonce, timestamp, self.clock())
            if not self.store.claim(eid, did, "outbound", raw):
                return None
        return {"value": value, "event_id": eid, "closed_notice": closed_notice}

    async def deliver_outbound(self, delivery: dict) -> None:
        value, eid = delivery["value"], delivery["event_id"]
        cfg, did = self.config, value["discussion_id"]
        scope = self.store.discussion(did)
        try:
            require(self._live(scope) or delivery["closed_notice"], "discussion_closed")
            if not delivery["closed_notice"]:
                await self._wait_ready(did)
            text = self.safe_text(value["text"])
            rendered = PROVIDER_LABELS[value["instance_id"]] + " [OpenDot]\n" + text
            # Slack delivery (including all chunks) must succeed before a peer call.
            display = {"instance_id": value["instance_id"]} if cfg.custom_identities else {}
            stamp = await self.slack.post(scope["channel"], scope["root"], rendered,
                guard=lambda: self._dispatch_valid(did, closed_notice=delivery["closed_notice"]),
                **display)
            require(type(stamp) is str and TS_RE.fullmatch(stamp), "delivery_uncertain")
            if value["kind"] == "agent" and self.store.mission(did):
                # Consultation needs a new authority claim. Never use the
                # ordinary peer path to bypass a mission's reserved budget.
                self.store.db.execute("""INSERT OR IGNORE INTO mission_outputs
                    (id,discussion,instance,native_message_id,slack_ts,reply_to)
                    VALUES(?,?,?,?,?,?)""", (eid, did, value["instance_id"],
                    value["native_message_id"], stamp, json.dumps(value["reply_to"])))
                self.store.finish(eid, "done")
                return
            if value["kind"] == "agent" and value["hop"] < cfg.max_hops:
                for target in sorted(value["reply_to"]):
                    route = cfg.routes[target]
                    with self.store.transaction():
                        scope = self.store.discussion(did)
                        if not self._live(scope) or scope["turns"] >= cfg.max_turns_per_thread:
                            break
                        require(route.enabled, "route_disabled")
                        self.store.db.execute("UPDATE discussions SET turns=turns+1 WHERE id=?", (did,))
                    payload = self._envelope(
                        scope, target, kind="peer", event_id=_event_id("peer", did, value["instance_id"],
                            value["native_message_id"]), message_ts=stamp, text=text,
                        hop=value["hop"], source_instance=value["instance_id"],
                        source_message_id=value["native_message_id"])
                    require(await self.native.post(route, payload,
                        guard=lambda: self._dispatch_valid(did)) == "accepted", "delivery_uncertain")
            self.store.finish(eid, "done")
        except (Exception, asyncio.CancelledError):  # noqa: BLE001 - Preserve ambiguous receipt on any delivery failure.
            # Never repeat a post or native call after an ambiguous failure.
            self.store.stop(did, "delivery_uncertain")
            self.store.finish(eid, "uncertain")
            if scope:
                with contextlib.suppress(Exception, asyncio.CancelledError):
                    await self._stop_native(scope, _event_id("stop", eid), scope["root"])

    async def mission_control(self, raw, headers):
        """Fixed operator routing operations; no model client, queue or memory."""
        cfg = self.config
        require(cfg.enabled and len(cfg.mission_credential) == 32, "missions_disabled")
        self._current()
        nonce, stamp = verify_headers(cfg.mission_credential, "mission-control", "coordinator",
                                     raw, headers, now=self.clock())
        value = parse_json(raw)
        require(set(value) == {"operation", "request_id", "arguments"}
                and re.fullmatch(r"[a-f0-9]{32}", value["request_id"])
                and type(value["arguments"]) is dict, "invalid_mission_control")
        operation, args, rid = value["operation"], value["arguments"], value["request_id"]
        require(operation in {"open", "dispatch", "outbox", "ack", "stop", "status"},
                "invalid_mission_control")
        with self.store.transaction():
            self.store.nonce("coordinator", nonce, stamp, self.clock())
            if operation not in {"outbox", "status"}:
                old = self.store.db.execute("SELECT id FROM mission_controls WHERE id=?", (rid,)).fetchone()
                require(old is None, "mission_control_already_admitted")
                require(self.store.db.execute("SELECT COUNT(*) FROM mission_controls").fetchone()[0]
                        < MAX_RECEIPTS, "transport_receipt_capacity")
                self.store.db.execute("INSERT INTO mission_controls(id,content_hash,status) VALUES(?,?,'pending')",
                    (rid, hashlib.sha256(raw).hexdigest()))
        try:
            result = await self._mission_operation(operation, args, rid)
            if operation not in {"outbox", "status"}:
                self.store.db.execute("UPDATE mission_controls SET status='done',result=? WHERE id=?",
                                      (json.dumps(result), rid))
            return result
        except Exception:
            self.store.db.execute("UPDATE mission_controls SET status='uncertain' WHERE id=?", (rid,))
            raise

    async def _mission_operation(self, operation, args, rid):
        cfg = self.config
        if operation == "open":
            require(set(args) == {"mission_id", "owner_user_id", "participants", "title", "expires_at"},
                    "invalid_mission_control")
            require(type(args["mission_id"]) is str and re.fullmatch(r"mi_[a-f0-9]{24}", args["mission_id"])
                    and args["owner_user_id"] in cfg.owner_user_ids, "invalid_mission_control")
            targets = _roster(args["participants"])
            require(all(cfg.routes[x].enabled for x in targets), "route_disabled")
            require(type(args["title"]) is str and 0 < len(args["title"]) <= 500
                    and type(args["expires_at"]) is int
                    and self.clock() < args["expires_at"] <= self.clock() + cfg.max_dialog_seconds,
                    "invalid_mission_control")
            channel = cfg.channel_ids[0]
            root = await self.slack.post(channel, None,
                "[OpenDot · Ноосфера] Автономное обсуждение в пределах поручения владельца.\n"
                + self.safe_text(args["title"]), guard=self._current)
            did = discussion_id(cfg.team_id, channel, root)
            with self.store.transaction():
                self.store.db.execute("""INSERT INTO discussions
                    (id,channel,root,owner,participants,expires,ready) VALUES(?,?,?,?,?,?,1)""",
                    (did, channel, root, args["owner_user_id"], json.dumps(targets), args["expires_at"]))
                self.store.db.execute("INSERT INTO mission_scopes VALUES(?,?)", (did, args["mission_id"]))
            return {"discussion_id": did, "thread_ts": root, "channel_id": channel,
                    "expires_at": args["expires_at"]}
        if operation == "dispatch":
            require(set(args) == {"envelope"} and type(args["envelope"]) is dict, "invalid_mission_control")
            payload = args["envelope"]
            scope = self.store.discussion(payload.get("discussion_id"))
            mission = payload.get("mission", {})
            require(type(mission) is dict and scope is not None and self._live(scope)
                    and self.store.mission(scope["id"]) == mission.get("mission_id")
                    and payload.get("kind") == "mission" and payload.get("namespace") == NAMESPACE
                    and payload.get("schema_version") == 1 and payload.get("team_id") == cfg.team_id
                    and payload.get("channel_id") == scope["channel"] and payload.get("thread_ts") == scope["root"]
                    and payload.get("owner_user_id") == scope["owner"]
                    and payload.get("participants") == scope["participants"]
                    and payload.get("expires_at") == scope["expires"]
                    and payload.get("target_instance") in scope["participants"]
                    and type(payload.get("text")) is str and 0 < len(payload["text"]) <= cfg.max_text_chars,
                    "mission_scope_mismatch")
            require(scope["turns"] < cfg.max_turns_per_thread, "turn_limit")
            self.store.db.execute("UPDATE discussions SET turns=turns+1 WHERE id=?", (scope["id"],))
            try:
                require(await self.native.post(cfg.routes[payload["target_instance"]], payload,
                    guard=lambda: self._dispatch_valid(scope["id"])) == "accepted", "delivery_uncertain")
            except Exception:
                self.store.stop(scope["id"], "delivery_uncertain")
                await self._stop_native(scope, _event_id("stop", rid), scope["root"])
                raise
            return {"status": "accepted"}
        if operation == "outbox":
            require(set(args) in (set(), {"mission_id"}), "invalid_mission_control")
            if args:
                require(type(args["mission_id"]) is str
                        and re.fullmatch(r"mi_[a-f0-9]{24}", args["mission_id"]),
                        "invalid_mission_control")
                # Filter before the bound: unacknowledged historical missions
                # must not occupy every slot of the current mission's outbox.
                rows = self.store.db.execute("""SELECT output.* FROM mission_outputs AS output
                    JOIN mission_scopes AS scope ON scope.discussion=output.discussion
                    WHERE output.status='offered' AND scope.mission_id=?
                    ORDER BY output.rowid LIMIT 8""", (args["mission_id"],)).fetchall()
            else:
                rows = self.store.db.execute("SELECT * FROM mission_outputs WHERE status='offered' ORDER BY rowid LIMIT 8").fetchall()
            result = []
            for row in rows:
                item = dict(row)
                item["reply_to"] = json.loads(item["reply_to"])
                item["scope"] = self.store.discussion(item["discussion"])
                item["mission_id"] = self.store.mission(item["discussion"])
                result.append(item)
            return {"outputs": result}
        if operation == "ack":
            require(set(args) == {"output_id"} and type(args["output_id"]) is str, "invalid_mission_control")
            self.store.db.execute("UPDATE mission_outputs SET status='processed' WHERE id=?", (args["output_id"],))
            return {"status": "acknowledged"}
        if operation == "status":
            require(set(args) == {"discussion_id"}, "invalid_mission_control")
            return {"scope": self.store.discussion(args["discussion_id"])}
        require(set(args) == {"discussion_id"}, "invalid_mission_control")
        scope = self.store.discussion(args["discussion_id"])
        require(scope is not None and self.store.mission(scope["id"]), "mission_scope_mismatch")
        self.store.stop(scope["id"], "mission_operator_stop")
        await self._stop_native(scope, _event_id("stop", rid), scope["root"])
        return {"status": "stopped"}


class NativeClient:
    def __init__(self, session, *, clock=time.time):
        self.session, self.clock = session, clock

    async def post(self, route: Route, payload: dict, *, guard=None) -> str:
        require(route.enabled and route.endpoint is not None, "route_disabled")
        url = _endpoint(route.endpoint) + INBOUND_PATH
        raw = encode_json(payload)
        headers = signed_headers(route.credential, "inbound", route.instance_id, raw, now=self.clock())
        headers["Content-Type"] = "application/json"
        try:
            if guard:
                guard()
            async with self.session.post(url, data=raw, headers=headers,
                                         allow_redirects=False) as response:
                require(response.status == 200, "delivery_uncertain")
                result = parse_json(await response.content.read(2049))
                require(result in ({"status": "accepted"}, {"status": "ignored"}), "delivery_uncertain")
                return result["status"]
        except Exception:  # noqa: BLE001 - Do not expose native error bodies or request headers.
            raise TransportBlocked("delivery_uncertain") from None


class SlackPoster:
    """Serialised posting; optional fixed bot names/avatars, no retries/model calls."""

    def __init__(self, client, *, monotonic=time.monotonic, sleep=asyncio.sleep):
        self.client, self.monotonic, self.sleep = client, monotonic, sleep
        self.lock, self.last_post = asyncio.Lock(), {}

    async def post(self, channel: str, root: str | None, text: str, *, guard=None,
                   instance_id: str | None = None) -> str:
        identity = {}
        if instance_id is not None:
            require(instance_id in PROVIDER_LABELS, "invalid_display_identity")
            identity = {"username": PROVIDER_LABELS[instance_id] + " · OpenDot",
                        "icon_emoji": PROVIDER_ICONS[instance_id]}
        first = None
        # Caller redacts complete text before it reaches this chunker.
        for offset in range(0, len(text), 3800):
            async with self.lock:
                elapsed = self.monotonic() - self.last_post.get(channel, float("-inf"))
                if elapsed < 1:
                    await self.sleep(1 - elapsed)
                if guard:
                    guard()
                self.last_post[channel] = self.monotonic()
                try:
                    response = await self.client.chat_postMessage(
                        channel=channel, thread_ts=root, text=text[offset:offset + 3800],
                        mrkdwn=False, parse="none", unfurl_links=False, unfurl_media=False,
                        **identity)
                    require(response.get("ok") is True and type(response.get("ts")) is str
                            and TS_RE.fullmatch(response["ts"]), "slack_delivery_uncertain")
                    first = first or response["ts"]
                except Exception:  # noqa: BLE001 - SDK exception text can include request data.
                    raise TransportBlocked("slack_delivery_uncertain") from None
        require(first is not None, "empty_slack_message")
        return first


def build_http_app(engine: SharedSlackTransport, tasks: set, *, is_connected=None,
                   is_stopping=lambda: False):
    """Authenticated ingress and a credential-free loopback health probe."""
    from aiohttp import web

    async def outbound(request):
        if is_stopping():
            return web.json_response({"status": "ignored"}, status=503)
        if (request.remote != "127.0.0.1" or request.content_type != "application/json"
                or request.query_string or len(tasks) >= 32):
            return web.json_response({"status": "ignored"}, status=400)
        try:
            raw = await request.read()
            if is_stopping():
                return web.json_response({"status": "ignored"}, status=503)
            delivery = engine.accept_outbound(raw, request.headers)
            if delivery is None:
                return web.json_response({"status": "ignored"})
            task = asyncio.create_task(engine.deliver_outbound(delivery))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
            return web.json_response({"status": "accepted"})
        except TransportBlocked:
            return web.json_response({"status": "ignored"}, status=400)
        except Exception:  # noqa: BLE001 - Untrusted HTTP boundary returns a fixed response only.
            return web.json_response({"status": "ignored"}, status=400)

    async def health(request):
        if request.remote != "127.0.0.1" or request.query_string:
            return web.json_response({"ok": False}, status=400)
        connected = False
        try:
            if is_connected is not None:
                result = is_connected()
                connected = (await result if inspect.isawaitable(result) else result) is True
            current = not is_stopping() and engine.config.unchanged()
        except Exception:  # noqa: BLE001 - Health reports a fixed failure without private exception data.
            current = False
        return web.json_response({"ok": current, "connected": connected,
            "team_id": engine.config.team_id, "channel_id": engine.config.channel_ids[0],
            "instance_count": len(engine.config.routes)}, status=200 if current else 503)

    async def mission(request):
        if is_stopping():
            return web.json_response({"ok": False}, status=503)
        if (request.remote != "127.0.0.1" or request.content_type != "application/json"
                or request.query_string):
            return web.json_response({"ok": False}, status=400)
        task = asyncio.current_task()
        tasks.add(task)
        try:
            raw = await request.read()
            if is_stopping():
                return web.json_response({"ok": False}, status=503)
            result = await engine.mission_control(raw, request.headers)
            return web.json_response({"ok": True, "result": result})
        except Exception:  # noqa: BLE001 - Authenticated operator boundary still returns only fixed errors.
            return web.json_response({"ok": False, "code": "mission_control_blocked"}, status=400)
        finally:
            tasks.discard(task)

    app = web.Application(client_max_size=MAX_BODY)
    app.router.add_post(OUTBOUND_PATH, outbound)
    app.router.add_get(HEALTH_PATH, health)
    if engine.config.mission_credential:
        app.router.add_post(MISSION_PATH, mission)
    return app


@contextlib.contextmanager
def _termination_signals(stopping: asyncio.Event):
    """PID 1 needs an explicit SIGTERM handler, including during SDK startup."""
    loop, task = asyncio.get_running_loop(), asyncio.current_task()
    installed = []

    def request_stop():
        if not stopping.is_set():
            stopping.set()
            task.cancel()  # Interrupt an outstanding auth/connect/read, never resend it.

    try:
        try:
            for number in (signal.SIGTERM, signal.SIGINT):
                previous = signal.getsignal(number)
                loop.add_signal_handler(number, request_stop)
                installed.append((number, previous))
        except (NotImplementedError, RuntimeError, ValueError):
            raise TransportBlocked("signal_handler_unavailable") from None
        yield
    finally:
        for number, previous in reversed(installed):
            loop.remove_signal_handler(number)
            signal.signal(number, previous)


async def _close_transport(tasks: set, handler, runner, sessions: list) -> bool:
    """Cancel work and close each resource once; cleanup has a finite deadline."""
    work = set(tasks)
    for task in work:
        task.cancel()
    if handler is not None:
        # Disable the SDK's connection monitor before any cleanup await.
        handler.client.auto_reconnect_enabled = False
        handler.client.closed = True

    async def close(resource, method):
        try:
            await getattr(resource, method)()
            return True
        except Exception:  # noqa: BLE001 - Shutdown must not print SDK/request data.
            return False

    closers = [asyncio.create_task(close(resource, method))
               for resource, method in (
                   [(handler, "close_async"), (runner, "cleanup")]
                   + [(session, "close") for session in sessions]) if resource is not None]
    work.update(closers)
    if not work:
        return True

    def consume_result(task):
        with contextlib.suppress(asyncio.CancelledError, Exception):
            task.exception()

    for task in work:
        task.add_done_callback(consume_result)
    _, pending = await asyncio.wait(work, timeout=SHUTDOWN_TIMEOUT)
    complete = not pending and all(not task.cancelled() and task.result() is True
                                   for task in closers)
    for task in pending:
        task.cancel()
    if pending:
        # Give cooperative SDK cancellation a bounded opportunity to finish.
        # The service manager also has an independent hard stop timeout.
        await asyncio.wait(pending, timeout=0.25)
    return complete


async def serve(config: Config) -> None:
    require(config.enabled, "transport_disabled")
    require(not any(os.environ.get(key) for key in PROXY_ENV), "inherited_proxy_rejected")
    # This process has only relay/Slack credentials; use an unprivileged service.
    require(os.geteuid() != 0, "unprivileged_transport_required")
    from aiohttp import ClientSession, ClientTimeout, web
    from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
    from slack_bolt.async_app import AsyncApp
    from slack_sdk.web.async_client import AsyncWebClient

    quiet = logging.getLogger("noosphere.shared_slack.sdk")
    quiet.handlers = [logging.NullHandler()]
    quiet.propagate = False
    quiet.setLevel(logging.CRITICAL + 1)
    stopping = asyncio.Event()
    with _termination_signals(stopping):
        store = RoutingStore(config.state_path, config.fingerprint())
        tasks, runner, handler, sessions = set(), None, None, []
        signalled = False
        try:
            native_session = ClientSession(trust_env=False, timeout=ClientTimeout(total=5))
            sessions.append(native_session)
            slack_session = ClientSession(trust_env=False, timeout=ClientTimeout(total=10))
            sessions.append(slack_session)
            client = AsyncWebClient(token=config.bot_token, session=slack_session, timeout=10,
                                    retry_handlers=[], trust_env_in_session=False, logger=quiet)
            identity = await client.auth_test()
            require(identity.get("ok") is True and identity.get("team_id") == config.team_id
                    and identity.get("user_id") == config.self_user_id
                    and identity.get("bot_id") == config.self_bot_id, "slack_identity_mismatch")
            if config.custom_identities:
                scopes = {x.strip() for key, value in identity.headers.items()
                          if key.lower() == "x-oauth-scopes" for x in value.split(",")}
                require({"chat:write", "chat:write.customize"} <= scopes,
                        "slack_customize_scope_required")
            engine = SharedSlackTransport(config, store, NativeClient(native_session), SlackPoster(client))
            app = AsyncApp(client=client, logger=quiet)

            async def receive(body):
                if stopping.is_set():
                    return
                task = asyncio.current_task()
                tasks.add(task)
                try:
                    await engine.receive_slack(body)
                finally:
                    tasks.discard(task)

            app.event("app_mention")(receive)
            app.event("message")(receive)
            async def connected():
                return not stopping.is_set() and handler is not None and await handler.client.is_connected()

            runner = web.AppRunner(build_http_app(engine, tasks, is_connected=connected,
                                                 is_stopping=stopping.is_set), access_log=None,
                                   shutdown_timeout=SHUTDOWN_TIMEOUT)
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", config.listen_port).start()
            handler = AsyncSocketModeHandler(app, config.app_token, logger=quiet, web_client=client)
            await handler.connect_async()
            print(json.dumps({"ok": True, "status": "transport_connected",
                              "instance_count": len(config.routes), "models_called": False}), flush=True)
            await stopping.wait()
        except asyncio.CancelledError:
            if not stopping.is_set():
                raise
            signalled = True
        finally:
            stopping.set()  # Repeated signals cannot interrupt cleanup or admit new work.
            try:
                complete = await _close_transport(tasks, handler, runner, sessions)
            finally:
                store.close()
        if signalled:
            print(json.dumps({"ok": True, "status": "transport_stopped",
                              "cleanup_complete": complete}), flush=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "serve"))
    parser.add_argument("--config", required=True, help="Private absolute JSON path outside Git")
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        config = load_config(args.config)
        if args.action == "check":
            print(json.dumps({"ok": True, "status": "configuration_checked",
                              "enabled": config.enabled, "instance_count": len(config.routes),
                              "enabled_routes": sum(x.enabled for x in config.routes.values()),
                              "network_accessed": False, "models_called": False}))
            return 0
        asyncio.run(serve(config))
        return 0
    except KeyboardInterrupt:
        print(json.dumps({"ok": True, "status": "transport_stopped"}))
        return 0
    except TransportBlocked as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2
    except Exception:  # noqa: BLE001 - Final operator boundary never prints private exception text.
        print(json.dumps({"ok": False, "error": "transport_failed"}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
