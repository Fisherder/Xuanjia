#!/usr/bin/python3
from __future__ import annotations

import abc
import argparse
import asyncio
import base64
import hashlib
import io
import json
import mimetypes
import os
import pathlib
import re
import struct
import time
from dataclasses import dataclass, field
from typing import Any

try:
    from PIL import Image  # type: ignore
except Exception:
    Image = None

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
VALID_POLICIES = frozenset({"bidirectional", "guest_to_host_only", "flag_only", "locked"})
FLAG_PATTERN = re.compile(r"^pwn\.college\{[A-Za-z0-9._:/+=@-]{4,256}\}$")
MAX_CLIPBOARD_BYTES = 262144
IDLE_LOSSLESS_REFRESH_MS = 400
RFB_CLIENT_CUT_TEXT = 6
RFB_SERVER_CUT_TEXT = 3


@dataclass
class FrameRect:
    x: int
    y: int
    width: int
    height: int
    rgb_bytes: bytes
    channels: int = 3
    timestamp: float = field(default_factory=time.monotonic)


@dataclass
class EncodedFrame:
    codec: str
    lossless: bool
    x: int
    y: int
    width: int
    height: int
    payload: bytes
    quality_tier: str


class ClipboardPolicyEnforcer:
    def __init__(self, policy_path: pathlib.Path | None = None, default_policy: str = "bidirectional") -> None:
        self.policy_path = policy_path or pathlib.Path(
            os.environ.get("AISECEDU_WORKSPACE_POLICY_FILE", "/run/dojo/var/workspace_policy.json")
        )
        self.default_policy = default_policy if default_policy in VALID_POLICIES else "bidirectional"
        self._cached_policy = self.default_policy
        self._cached_mtime = -1.0
        self.dropped_client_cut_frames = 0
        self.dropped_server_cut_frames = 0

    def current_policy(self) -> str:
        env_policy = os.environ.get("AISECEDU_CLIPBOARD_POLICY", "").strip().lower()
        if env_policy in VALID_POLICIES:
            return env_policy
        try:
            stat = self.policy_path.stat()
            if stat.st_mtime != self._cached_mtime:
                data = json.loads(self.policy_path.read_text(encoding="utf-8"))
                raw = str(data.get("clipboardPolicy") or data.get("clipboard_policy") or self.default_policy).strip().lower()
                if data.get("examMode") is True and raw == "bidirectional":
                    raw = "locked"
                self._cached_policy = raw if raw in VALID_POLICIES else self.default_policy
                self._cached_mtime = stat.st_mtime
        except OSError:
            pass
        except (ValueError, TypeError):
            self._cached_policy = "locked"
        return self._cached_policy

    def allow_host_to_guest(self, payload: bytes) -> bool:
        policy = self.current_policy()
        if policy != "bidirectional":
            self.dropped_client_cut_frames += 1
            return False
        if len(payload) > MAX_CLIPBOARD_BYTES or b"\x00" in payload:
            self.dropped_client_cut_frames += 1
            return False
        return True

    def allow_guest_to_host(self, payload: bytes) -> bool:
        policy = self.current_policy()
        if policy == "locked":
            self.dropped_server_cut_frames += 1
            return False
        if len(payload) > MAX_CLIPBOARD_BYTES:
            self.dropped_server_cut_frames += 1
            return False
        if policy == "flag_only":
            try:
                text = payload.decode("utf-8", errors="strict").strip()
            except UnicodeDecodeError:
                self.dropped_server_cut_frames += 1
                return False
            if not FLAG_PATTERN.match(text):
                self.dropped_server_cut_frames += 1
                return False
        return True

    def stats(self) -> dict[str, Any]:
        return {
            "policy": self.current_policy(),
            "droppedClientCutFrames": self.dropped_client_cut_frames,
            "droppedServerCutFrames": self.dropped_server_cut_frames,
        }


def encode_qoi(raw: bytes, width: int, height: int, channels: int = 3) -> bytes:
    out = bytearray()
    out.extend(b"qoif")
    out.extend(struct.pack(">IIBB", width, height, channels, 0))
    index = [(0, 0, 0, 0)] * 64
    pr, pg, pb, pa = 0, 0, 0, 255
    run = 0
    step = channels
    total = width * height * step
    for pos in range(0, min(total, len(raw)), step):
        r = raw[pos]
        g = raw[pos + 1]
        b = raw[pos + 2]
        a = raw[pos + 3] if channels == 4 else 255
        if r == pr and g == pg and b == pb and a == pa:
            run += 1
            if run == 62 or pos + step >= total:
                out.append(0xC0 | (run - 1))
                run = 0
            continue
        if run > 0:
            out.append(0xC0 | (run - 1))
            run = 0
        idx = (r * 3 + g * 5 + b * 7 + a * 11) & 63
        if index[idx] == (r, g, b, a):
            out.append(idx)
        else:
            index[idx] = (r, g, b, a)
            if a == pa:
                vr = ((r - pr) + 128) % 256 - 128
                vg = ((g - pg) + 128) % 256 - 128
                vb = ((b - pb) + 128) % 256 - 128
                vg_r = vr - vg
                vg_b = vb - vg
                if -2 <= vr <= 1 and -2 <= vg <= 1 and -2 <= vb <= 1:
                    out.append(0x40 | ((vr + 2) << 4) | ((vg + 2) << 2) | (vb + 2))
                elif -32 <= vg <= 31 and -8 <= vg_r <= 7 and -8 <= vg_b <= 7:
                    out.append(0x80 | (vg + 32))
                    out.append(((vg_r + 8) << 4) | (vg_b + 8))
                else:
                    out.extend((0xFE, r, g, b))
            else:
                out.extend((0xFF, r, g, b, a))
        pr, pg, pb, pa = r, g, b, a
    out.extend(b"\x00\x00\x00\x00\x00\x00\x00\x01")
    return bytes(out)


class AdaptiveFrameEncoder:
    def __init__(self, idle_refresh_ms: int = IDLE_LOSSLESS_REFRESH_MS) -> None:
        self.idle_refresh_ms = idle_refresh_ms
        self.quality_tier = "Q3"
        self._last_rect: FrameRect | None = None
        self._last_dirty_at = 0.0
        self._lossless_sent = True

    def set_quality_tier(self, tier: str) -> None:
        if tier in {"Q3", "Q2", "Q1", "Q0"}:
            self.quality_tier = tier

    def encode_rect(self, rect: FrameRect, *, force_lossless: bool = False) -> EncodedFrame:
        self._last_rect = rect
        self._last_dirty_at = rect.timestamp
        use_lossless = force_lossless or self.quality_tier == "Q3"
        if not use_lossless and Image is not None:
            mode = "RGBA" if rect.channels == 4 else "RGB"
            img = Image.frombytes(mode, (rect.width, rect.height), rect.rgb_bytes)
            quality_map = {"Q2": 88, "Q1": 74, "Q0": 58}
            buf = io.BytesIO()
            img.save(buf, format="WEBP", quality=quality_map.get(self.quality_tier, 80), method=3)
            self._lossless_sent = False
            return EncodedFrame(
                codec="webp",
                lossless=False,
                x=rect.x,
                y=rect.y,
                width=rect.width,
                height=rect.height,
                payload=buf.getvalue(),
                quality_tier=self.quality_tier,
            )

        payload = encode_qoi(rect.rgb_bytes, rect.width, rect.height, rect.channels)
        self._lossless_sent = True
        return EncodedFrame(
            codec="qoi",
            lossless=True,
            x=rect.x,
            y=rect.y,
            width=rect.width,
            height=rect.height,
            payload=payload,
            quality_tier=self.quality_tier,
        )

    def poll_idle_lossless_refresh(self, now: float | None = None) -> EncodedFrame | None:
        if self._lossless_sent or self._last_rect is None:
            return None
        current = now if now is not None else time.monotonic()
        if (current - self._last_dirty_at) * 1000.0 >= self.idle_refresh_ms:
            return self.encode_rect(self._last_rect, force_lossless=True)
        return None


class FramebufferSource(abc.ABC):
    @abc.abstractmethod
    async def connect(self) -> None:
        raise NotImplementedError

    @abc.abstractmethod
    async def close(self) -> None:
        raise NotImplementedError

    @abc.abstractmethod
    def source_kind(self) -> str:
        raise NotImplementedError


class QemuDBusSource(FramebufferSource):
    def __init__(self, dbus_socket: pathlib.Path) -> None:
        self.dbus_socket = dbus_socket
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self.connected = False

    def source_kind(self) -> str:
        return "qemu-dbus"

    async def connect(self) -> None:
        if not self.dbus_socket.exists():
            raise FileNotFoundError(f"QEMU D-Bus socket not found: {self.dbus_socket}")
        self._reader, self._writer = await asyncio.open_unix_connection(str(self.dbus_socket))
        self.connected = True

    async def close(self) -> None:
        self.connected = False
        if self._writer is not None:
            self._writer.close()
            try:
                await self._writer.wait_closed()
            except Exception:
                pass


class LocalUnixRFBSource(FramebufferSource):
    def __init__(self, rfb_socket: pathlib.Path) -> None:
        self.rfb_socket = rfb_socket
        self.reader: asyncio.StreamReader | None = None
        self.writer: asyncio.StreamWriter | None = None
        self.connected = False

    def source_kind(self) -> str:
        return "local-unix-rfb"

    async def connect(self) -> None:
        self.reader, self.writer = await asyncio.open_unix_connection(str(self.rfb_socket))
        self.connected = True

    async def close(self) -> None:
        self.connected = False
        if self.writer is not None:
            self.writer.close()
            try:
                await self.writer.wait_closed()
            except Exception:
                pass


class StreamingTransportAdapter(abc.ABC):
    @abc.abstractmethod
    def transport_name(self) -> str:
        raise NotImplementedError

    @abc.abstractmethod
    async def negotiate_sdp(self, offer_sdp: str, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        raise NotImplementedError

    @abc.abstractmethod
    def get_stats(self) -> dict[str, Any]:
        raise NotImplementedError


class SelkiesWebRTCAdapter(StreamingTransportAdapter):
    """Dual-stack WebRTC adapter interface aligned with Selkies-PixelFlux DataChannels."""

    def __init__(self, encoder: AdaptiveFrameEncoder, policy: ClipboardPolicyEnforcer) -> None:
        self.encoder = encoder
        self.policy = policy
        self.enabled = os.environ.get("AISECEDU_SELKIES_WEBRTC", "0") == "1"
        self.udp_probe_timeout_ms = 500
        self.data_channels = {
            "mouse": {"ordered": False, "maxRetransmits": 0},
            "keyboard": {"ordered": True},
            "cursor": {"ordered": True},
            "clipboard": {"ordered": True},
        }
        self._sessions = 0

    def transport_name(self) -> str:
        return "selkies-webrtc"

    async def negotiate_sdp(self, offer_sdp: str, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.enabled:
            return {
                "ok": False,
                "fallback": "wss",
                "reason": "selkies_webrtc_disabled_on_cpu_node",
                "probeTimeoutMs": self.udp_probe_timeout_ms,
                "dataChannels": self.data_channels,
                "clipboardPolicy": self.policy.current_policy(),
            }
        self._sessions += 1
        return {
            "ok": True,
            "transport": self.transport_name(),
            "sessionId": f"webrtc-{self._sessions}",
            "codec": "h264-444" if self.encoder.quality_tier == "Q3" else "vp9",
            "dataChannels": self.data_channels,
            "clipboardPolicy": self.policy.current_policy(),
            "answerSdp": offer_sdp,
        }

    def get_stats(self) -> dict[str, Any]:
        return {
            "transport": self.transport_name(),
            "enabled": self.enabled,
            "activeSessions": self._sessions,
            "udpProbeTimeoutMs": self.udp_probe_timeout_ms,
            "dataChannels": self.data_channels,
        }


def filter_rfb_client_cut_text(chunk: bytes, policy: ClipboardPolicyEnforcer) -> bytes:
    if len(chunk) < 8 or chunk[0] != RFB_CLIENT_CUT_TEXT:
        return chunk
    length = struct.unpack(">I", chunk[4:8])[0]
    if len(chunk) < 8 + length:
        return chunk
    payload = chunk[8 : 8 + length]
    if not policy.allow_host_to_guest(payload):
        return chunk[8 + length :]
    return chunk


def filter_rfb_server_cut_text(chunk: bytes, policy: ClipboardPolicyEnforcer) -> bytes:
    if len(chunk) < 8 or chunk[0] != RFB_SERVER_CUT_TEXT:
        return chunk
    length = struct.unpack(">I", chunk[4:8])[0]
    if len(chunk) < 8 + length:
        return chunk
    payload = chunk[8 : 8 + length]
    if not policy.allow_guest_to_host(payload):
        return chunk[8 + length :]
    return chunk


async def read_ws_frame(reader: asyncio.StreamReader) -> tuple[int, bytes] | None:
    try:
        header = await reader.readexactly(2)
    except asyncio.IncompleteReadError:
        return None
    opcode = header[0] & 0x0F
    masked = (header[1] & 0x80) != 0
    length = header[1] & 0x7F
    if length == 126:
        length = struct.unpack(">H", await reader.readexactly(2))[0]
    elif length == 127:
        length = struct.unpack(">Q", await reader.readexactly(8))[0]
    mask = await reader.readexactly(4) if masked else b""
    payload = bytearray(await reader.readexactly(length))
    if masked:
        for i in range(length):
            payload[i] ^= mask[i & 3]
    return opcode, bytes(payload)


def encode_ws_frame(payload: bytes, opcode: int = 2) -> bytes:
    length = len(payload)
    header = bytearray([0x80 | opcode])
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header.extend(struct.pack(">H", length))
    else:
        header.append(127)
        header.extend(struct.pack(">Q", length))
    return bytes(header) + payload


class WSSStreamAdapter(StreamingTransportAdapter):
    def __init__(
        self,
        host: str,
        port: int,
        rfb_socket: pathlib.Path,
        dbus_socket: pathlib.Path | None,
        web_root: pathlib.Path,
        policy: ClipboardPolicyEnforcer,
        encoder: AdaptiveFrameEncoder,
        webrtc: SelkiesWebRTCAdapter,
    ) -> None:
        self.host = host
        self.port = port
        self.rfb_socket = rfb_socket
        self.dbus_socket = dbus_socket
        self.web_root = web_root.resolve()
        self.policy = policy
        self.encoder = encoder
        self.webrtc = webrtc
        self.active_clients = 0

    def transport_name(self) -> str:
        return "wss-edge-bridge"

    async def negotiate_sdp(self, offer_sdp: str, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        return await self.webrtc.negotiate_sdp(offer_sdp, metadata)

    def get_stats(self) -> dict[str, Any]:
        return {
            "transport": self.transport_name(),
            "activeClients": self.active_clients,
            "sourceMode": "qemu-dbus" if (self.dbus_socket and self.dbus_socket.exists()) else "local-unix-rfb",
            "qualityTier": self.encoder.quality_tier,
            "idleLosslessRefreshMs": self.encoder.idle_refresh_ms,
            "clipboard": self.policy.stats(),
            "webrtc": self.webrtc.get_stats(),
        }

    async def _send_http(
        self,
        writer: asyncio.StreamWriter,
        status: str,
        body: bytes,
        content_type: str = "application/json; charset=utf-8",
    ) -> None:
        headers = (
            f"HTTP/1.1 {status}\r\n"
            f"Content-Type: {content_type}\r\n"
            f"Content-Length: {len(body)}\r\n"
            f"Cache-Control: no-store\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii")
        writer.write(headers + body)
        await writer.drain()

    async def _serve_static(self, writer: asyncio.StreamWriter, raw_path: str) -> None:
        rel = raw_path.split("?", 1)[0].lstrip("/") or "vnc.html"
        target = (self.web_root / rel).resolve()
        if not str(target).startswith(str(self.web_root)) or not target.is_file():
            await self._send_http(writer, "404 Not Found", b'{"error":"not_found"}')
            return
        mime, _ = mimetypes.guess_type(str(target))
        await self._send_http(writer, "200 OK", target.read_bytes(), mime or "application/octet-stream")

    async def _handle_websocket(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        headers: dict[str, str],
    ) -> None:
        key = headers.get("sec-websocket-key", "").strip()
        if not key:
            await self._send_http(writer, "400 Bad Request", b'{"error":"missing_ws_key"}')
            return
        accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode("ascii")).digest()).decode("ascii")
        proto = headers.get("sec-websocket-protocol", "").split(",")[0].strip()
        resp = [
            "HTTP/1.1 101 Switching Protocols",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Accept: {accept}",
        ]
        if proto:
            resp.append(f"Sec-WebSocket-Protocol: {proto}")
        writer.write(("\r\n".join(resp) + "\r\n\r\n").encode("ascii"))
        await writer.drain()

        rfb = LocalUnixRFBSource(self.rfb_socket)
        await rfb.connect()
        self.active_clients += 1
        handshake_done = False

        async def ws_to_rfb() -> None:
            nonlocal handshake_done
            while True:
                frame = await read_ws_frame(reader)
                if frame is None:
                    break
                opcode, payload = frame
                if opcode == 8:
                    break
                if opcode == 9:
                    writer.write(encode_ws_frame(payload, opcode=10))
                    await writer.drain()
                    continue
                if opcode in {1, 2} and payload and rfb.writer is not None:
                    filtered = filter_rfb_client_cut_text(payload, self.policy) if handshake_done else payload
                    if filtered:
                        rfb.writer.write(filtered)
                        await rfb.writer.drain()

        async def rfb_to_ws() -> None:
            nonlocal handshake_done
            server_packets = 0
            while rfb.reader is not None:
                data = await rfb.reader.read(65536)
                if not data:
                    break
                server_packets += 1
                if server_packets >= 3:
                    handshake_done = True
                filtered = filter_rfb_server_cut_text(data, self.policy) if handshake_done else data
                if filtered:
                    writer.write(encode_ws_frame(filtered, opcode=2))
                    await writer.drain()

        try:
            done, pending = await asyncio.wait(
                [asyncio.create_task(ws_to_rfb()), asyncio.create_task(rfb_to_ws())],
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
        finally:
            self.active_clients = max(0, self.active_clients - 1)
            await rfb.close()

    async def handle_connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            raw_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10.0)
            lines = raw_head.decode("latin1").split("\r\n")
            method, path, _ = lines[0].split(" ", 2)
            headers: dict[str, str] = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            if headers.get("upgrade", "").lower() == "websocket":
                await self._handle_websocket(reader, writer, headers)
                return

            clean_path = path.split("?", 1)[0]
            if clean_path == "/healthz":
                await self._send_http(writer, "200 OK", json.dumps({"ok": True, **self.get_stats()}).encode("utf-8"))
                return
            if clean_path == "/api/policy":
                await self._send_http(writer, "200 OK", json.dumps(self.policy.stats()).encode("utf-8"))
                return
            if clean_path == "/api/webrtc/offer" and method == "POST":
                content_len = min(65536, int(headers.get("content-length") or "0"))
                body = await reader.readexactly(content_len) if content_len > 0 else b"{}"
                req = json.loads(body.decode("utf-8"))
                result = await self.negotiate_sdp(str(req.get("sdp") or ""), req)
                await self._send_http(writer, "200 OK", json.dumps(result).encode("utf-8"))
                return
            await self._serve_static(writer, path)
        except Exception:
            pass
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def serve(self) -> None:
        server = await asyncio.start_server(self.handle_connection, self.host, self.port)
        async with server:
            await server.serve_forever()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="AISecEdu Host-Side Edge Stream Bridge")
    parser.add_argument("--listen", default="0.0.0.0:6080")
    parser.add_argument("--rfb-socket", default="/var/lib/windows-lab/vnc.sock")
    parser.add_argument("--dbus-socket", default="")
    parser.add_argument("--web-root", default="/usr/share/novnc")
    parser.add_argument("--policy-file", default="/run/dojo/var/workspace_policy.json")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    host, port_str = args.listen.rsplit(":", 1)
    policy = ClipboardPolicyEnforcer(pathlib.Path(args.policy_file))
    encoder = AdaptiveFrameEncoder(idle_refresh_ms=IDLE_LOSSLESS_REFRESH_MS)
    webrtc = SelkiesWebRTCAdapter(encoder, policy)
    dbus_path = pathlib.Path(args.dbus_socket) if args.dbus_socket else None
    adapter = WSSStreamAdapter(
        host=host,
        port=int(port_str),
        rfb_socket=pathlib.Path(args.rfb_socket),
        dbus_socket=dbus_path,
        web_root=pathlib.Path(args.web_root),
        policy=policy,
        encoder=encoder,
        webrtc=webrtc,
    )
    asyncio.run(adapter.serve())


if __name__ == "__main__":
    main()
