# AISecEdu Edge Stream Bridge (`:6080`)

Host-side zero-guest-intrusion streaming bridge for Windows 11 and Windows 2000 QEMU workspaces (`-nic none`).

## Capabilities

- **Dual Framebuffer Sources**: Supports QEMU 9.0+ private D-Bus display (`--dbus-socket`) and QEMU 8.2/9.0+ Local Unix RFB (`--rfb-socket`).
- **Adaptive WebP / QOI + 400ms Idle Lossless Refresh**: Uses dynamic WebP (when Pillow is present) and built-in lossless QOI encoding, automatically refreshing static regions losslessly after `400ms` of idle so 8–9pt disassembly stays crisp.
- **Selkies WebRTC Dual-Stack Adapter**: Exposes `StreamingTransportAdapter` and `SelkiesWebRTCAdapter` (`/api/webrtc/offer`) with separate unordered `mouse` and ordered `keyboard` DataChannel profiles and `500ms` UDP-to-WSS fallback.
- **Protocol-Level 4-Tier `clipboardPolicy` Enforcement**: Reads `/run/dojo/var/workspace_policy.json` (read-only) and enforces `bidirectional`, `guest_to_host_only`, `flag_only`, and `locked` directly on RFB `ClientCutText` / `ServerCutText` frames before they cross the guest boundary.

## Usage

```bash
python3 bridge.py \
  --listen 0.0.0.0:6080 \
  --rfb-socket /var/lib/windows-lab/vnc.sock \
  --dbus-socket /var/lib/windows-lab/dbus.sock \
  --web-root /usr/share/novnc \
  --policy-file /run/dojo/var/workspace_policy.json
```
