ARG BASE_IMAGE=aisecedu/windows-course-runtime:20260911-v2
FROM ${BASE_IMAGE}
ARG QEMU_TARGET_VERSION=9.0
ARG ENABLE_DBUS_DISPLAY=1
LABEL org.aisecedu.runtime="windows-qemu" \
      org.aisecedu.runtime.version="2" \
      org.aisecedu.runtime.bootstrap="/usr/local/bin/windows-runtime-start" \
      org.aisecedu.qemu.target="${QEMU_TARGET_VERSION}" \
      org.aisecedu.qemu.dbus_display="${ENABLE_DBUS_DISPLAY}"
ENV TZ=Asia/Shanghai \
    WINDOWS_QEMU_TRANSITION_COMPAT=1 \
    WINDOWS_SNAPSHOT_DIR=/opt/windows/golden \
    WINDOWS_STREAM_ENGINE=auto \
    WINDOWS_DBUS_DISPLAY=auto \
    WINDOWS_VIRTIO_GPU=auto \
    WINDOWS_VIRTIO_SCSI=auto \
    WINDOWS_VIRTIO_SERIAL=auto \
    WINDOWS_VIRTIOFS=auto
COPY --chmod=0444 seed/course-seed.qcow2 /opt/windows/course-seed.qcow2
COPY --chmod=0444 seed/vars.fd /opt/windows/firmware-vars.fd
COPY seed/tpm/ /opt/windows/tpm-base/
COPY runtime.py gateway.py client.py /usr/local/lib/windows-runtime/
COPY edge-stream-bridge/ /usr/local/lib/windows-runtime/edge-stream-bridge/
COPY win2k-c-agent/ /usr/local/lib/windows-runtime/win2k-c-agent/
COPY install-display.py /usr/local/lib/windows-runtime/install-display.py
RUN python3 /usr/local/lib/windows-runtime/install-display.py \
    && chmod 0755 /usr/local/lib/windows-runtime/runtime.py \
                  /usr/local/lib/windows-runtime/client.py \
                  /usr/local/lib/windows-runtime/edge-stream-bridge/bridge.py \
    && ln -sf /usr/local/lib/windows-runtime/runtime.py /usr/local/bin/windows-runtime-start \
    && ln -sf /usr/local/lib/windows-runtime/client.py /usr/local/bin/windows-exec \
    && ln -sf /usr/local/lib/windows-runtime/client.py /usr/local/bin/windows-request \
    && chmod -R a-w /opt/windows/tpm-base
