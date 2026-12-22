{ pkgs }:

let
  service = import ./service.nix { inherit pkgs; };

  optionalKasmVnc = pkgs.lib.optionals (pkgs ? kasmvnc) [ pkgs.kasmvnc ];
  optionalEmojiFonts = pkgs.lib.optionals (pkgs ? noto-fonts-color-emoji) [ pkgs.noto-fonts-color-emoji ]
    ++ pkgs.lib.optionals (!(pkgs ? noto-fonts-color-emoji) && (pkgs ? noto-fonts-emoji)) [ pkgs.noto-fonts-emoji ];

  # Revert https://github.com/novnc/noVNC/pull/1672
  reconnectPatch = pkgs.writeText "reconnect_patch.diff" ''
    --- a/share/webapps/novnc/app/ui.js
    +++ b/share/webapps/novnc/app/ui.js
    @@ -1,3 +1,3 @@
    -        if (UI.getSetting('reconnect', false) === true && !UI.inhibitReconnect) {
    +        else if (UI.getSetting('reconnect', false) === true && !UI.inhibitReconnect) {
  '';
  novnc = pkgs.novnc.overrideAttrs (oldAttrs: {
    postInstall = (oldAttrs.postInstall or "") + ''
      patch -p1 -d $out < ${reconnectPatch}
      cp ${./desktop/keyboard-capture.js} $out/share/webapps/novnc/app/aisecedu-workspace-bridge.js
      cp ${./remote-console-frame.js} $out/share/webapps/novnc/app/aisecedu-console-frame.js
      substituteInPlace $out/share/webapps/novnc/vnc.html \
        --replace-fail \
        '<script type="module" crossorigin="anonymous" src="app/error-handler.js"></script>' \
        '<script type="module" crossorigin="anonymous" src="app/aisecedu-workspace-bridge.js"></script><script type="module" crossorigin="anonymous" src="app/error-handler.js"></script>'
    '';
  });

  openboxSingleAppRc = pkgs.writeText "aisecedu-openbox-single-app.xml" ''
    <?xml version="1.0" encoding="UTF-8"?>
    <openbox_config xmlns="http://openbox.org/3.4/rc">
      <resistance><strength>0</strength><screen_edge_strength>0</screen_edge_strength></resistance>
      <focus><focusNew>yes</focusNew><followMouse>no</followMouse></focus>
      <desktops><number>1</number><firstdesk>1</firstdesk></desktops>
      <applications>
        <application class="*">
          <decor>no</decor>
          <maximized>yes</maximized>
          <focus>yes</focus>
        </application>
      </applications>
    </openbox_config>
  '';

  serviceScript = pkgs.writeScript "dojo-desktop" ''
    #!${pkgs.bash}/bin/bash

    until [ -f /run/dojo/var/ready ]; do sleep 0.1; done

    export DISPLAY=:0
    export XDG_DATA_DIRS="/run/dojo/share:''${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
    export XDG_CONFIG_DIRS="/run/dojo/etc/xdg:''${XDG_CONFIG_DIRS:-/etc/xdg}"
    export XDG_CONFIG_HOME="''${XDG_CONFIG_HOME:-$HOME/.config}"
    cd /challenge

    desktop_dpi="''${XJ_DESKTOP_DPI:-96}"
    desktop_scale="''${XJ_DESKTOP_SCALE:-1}"
    desktop_geometry="''${XJ_DESKTOP_GEOMETRY:-1440x900}"
    desktop_mode="''${XJ_DESKTOP_MODE:-xfce}"
    desktop_engine="''${XJ_DESKTOP_ENGINE:-auto}"
    webaudio_enabled="''${XJ_WEBAUDIO_ENABLED:-1}"
    single_app_cmd="''${XJ_SINGLE_APP_CMD:-}"

    if [ -f /run/dojo/var/desktop-engine ]; then
      desktop_engine="$(cat /run/dojo/var/desktop-engine)"
    fi

    export GDK_SCALE="$desktop_scale"
    export QT_AUTO_SCREEN_SCALE_FACTOR=1
    export XFT_DPI="$desktop_dpi"

    mkdir -p /run/dojo/var/desktop-service
    xfconf_dir="$XDG_CONFIG_HOME/xfce4/xfconf/xfce-perchannel-xml"
    mkdir -p "$xfconf_dir"
    cat > "$xfconf_dir/xsettings.xml" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<channel name="xsettings" version="1.0">
  <property name="Net" type="empty">
    <property name="ThemeName" type="string" value="Blackbird"/>
    <property name="IconThemeName" type="string" value="elementary-xfce-dark"/>
  </property>
  <property name="Gtk" type="empty">
    <property name="FontName" type="string" value="Noto Sans CJK SC 10"/>
    <property name="MonospaceFontName" type="string" value="DejaVu Sans Mono 10"/>
    <property name="MenuImages" type="bool" value="true"/>
  </property>
  <property name="Xft" type="empty">
    <property name="DPI" type="int" value="$desktop_dpi"/>
    <property name="Antialias" type="int" value="1"/>
    <property name="Hinting" type="int" value="1"/>
    <property name="HintStyle" type="string" value="hintslight"/>
    <property name="RGBA" type="string" value="rgb"/>
  </property>
  <property name="Gdk" type="empty">
    <property name="WindowScalingFactor" type="int" value="$desktop_scale"/>
  </property>
</channel>
EOF

    auth_token="$(cat /run/dojo/var/auth_token)"
    password_interact="$(printf 'desktop-interact' | ${pkgs.openssl}/bin/openssl dgst -sha256 -hmac "$auth_token" | awk '{print $2}' | head -c 8)"
    password_view="$(printf 'desktop-view' | ${pkgs.openssl}/bin/openssl dgst -sha256 -hmac "$auth_token" | awk '{print $2}' | head -c 8)"

    start_novnc_stack() {
      printf '%s\n%s\n' "$password_interact" "$password_view" | ${pkgs.tigervnc}/bin/vncpasswd -f > /run/dojo/var/desktop-service/Xvnc.passwd
      ${service}/bin/dojo-service start desktop-service/Xvnc \
        ${pkgs.tigervnc}/bin/Xvnc \
          $DISPLAY \
          -localhost 0 \
          -AcceptSetDesktopSize=1 \
          -rfbunixpath /run/dojo/var/desktop-service/Xvnc.sock \
          -rfbauth /run/dojo/var/desktop-service/Xvnc.passwd \
          -nolisten tcp \
          -geometry "$desktop_geometry" \
          -dpi "$desktop_dpi" \
          -depth 24

      ${service}/bin/dojo-service start desktop-service/novnc \
        ${pkgs.coreutils}/bin/env OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
          ${novnc}/bin/novnc \
          --vnc --unix-target=/run/dojo/var/desktop-service/Xvnc.sock \
          --listen 6080
    }

    kasm_started=0
    if [ "$desktop_engine" != "novnc" ] && command -v kasmvncserver >/dev/null 2>&1; then
      kasm_cfg="/run/dojo/var/desktop-service/kasmvnc.yaml"
      cat > "$kasm_cfg" <<EOF
desktop:
  resolution:
    width: ''${desktop_geometry%x*}
    height: ''${desktop_geometry#*x}
  allow_resize: true
  pixel_depth: 24
encoding:
  max_frame_rate: 60
  rect_encoding_mode:
    min_quality: 7
    max_quality: 9
    consider_lossless_video: true
  video_time: 5
  video_area: 45
network:
  protocol: http
  interface: 0.0.0.0
  websocket_port: 6080
  use_ipv4: true
  use_ipv6: false
  ssl:
    require_ssl: false
EOF
      ${service}/bin/dojo-service start desktop-service/kasmvnc \
        kasmvncserver "$DISPLAY" -config "$kasm_cfg" -select-de manual -fg
      # 5-second healthcheck fallback to noVNC preserves instant rollback (?engine=novnc).
      for _ in $(seq 1 50); do
        if [ -e /tmp/.X11-unix/X0 ] && ${pkgs.curl}/bin/curl -fs localhost:6080 >/dev/null 2>&1; then
          kasm_started=1
          break
        fi
        sleep 0.1
      done
      if [ "$kasm_started" -ne 1 ]; then
        ${service}/bin/dojo-service stop desktop-service/kasmvnc >/dev/null 2>&1 || true
      fi
    fi

    if [ "$kasm_started" -ne 1 ]; then
      start_novnc_stack
      until [ -e /tmp/.X11-unix/X0 ]; do sleep 0.1; done
      until ${pkgs.curl}/bin/curl -fs localhost:6080 >/dev/null; do sleep 0.1; done
    fi

    if [ "$webaudio_enabled" = "1" ] && command -v pulseaudio >/dev/null 2>&1; then
      export PULSE_RUNTIME_PATH="/run/dojo/var/desktop-service/pulse"
      mkdir -p "$PULSE_RUNTIME_PATH"
      ${pkgs.pulseaudio}/bin/pulseaudio --start --exit-idle-time=-1 --disallow-exit >/dev/null 2>&1 || true
      ${pkgs.pulseaudio}/bin/pactl load-module module-null-sink \
        sink_name=aisecedu_audio \
        rate=48000 \
        channels=2 \
        sink_properties=device.description=AISecEdu_WebAudio >/dev/null 2>&1 || true
      ${pkgs.pulseaudio}/bin/pactl set-default-sink aisecedu_audio >/dev/null 2>&1 || true
    fi

    if [ "$desktop_mode" = "single-app" ] && [ -n "$single_app_cmd" ]; then
      ${service}/bin/dojo-service start desktop-service/openbox \
        ${pkgs.dbus}/bin/dbus-launch --sh-syntax --exit-with-session --config-file=${pkgs.dbus}/share/dbus-1/session.conf \
        ${pkgs.openbox}/bin/openbox --config-file ${openboxSingleAppRc}
      ${service}/bin/dojo-service start desktop-service/single-app \
        ${pkgs.bash}/bin/bash -lc "exec $single_app_cmd"
    else
      # By default, xfce4-session invokes dbus-launch without `--config-file`, and it fails to find /etc/dbus-1/session.conf; so we manually specify the config file here.
      ${service}/bin/dojo-service start desktop-service/xfce4-session \
        ${pkgs.dbus}/bin/dbus-launch --sh-syntax --exit-with-session --config-file=${pkgs.dbus}/share/dbus-1/session.conf ${pkgs.xfce.xfce4-session}/bin/xfce4-session
    fi
  '';

  xfce = pkgs.symlinkJoin {
    name = "xfce";
    paths = with pkgs.xfce; [
      xfce4-session
      xfce4-settings
      xfce4-terminal
      xfce4-panel
      xfce4-appfinder
      xfwm4
      xfdesktop
      xfconf
      exo
      thunar
    ] ++ (with pkgs; [
      dbus
      dejavu_fonts
      noto-fonts-cjk-sans
      fontconfig
      openbox
      pulseaudio
      xdotool
      xorg.xrandr
      blackbird
    ]) ++ optionalEmojiFonts ++ optionalKasmVnc;
  };

in pkgs.stdenv.mkDerivation {
  name = "desktop-service";
  src = ./desktop;

  buildInputs = with pkgs; [
    bash
    openssl
    curl
    rsync
  ];
  propagatedBuildInputs = with pkgs; [
    tigervnc
    novnc
    xclip
    xorg.xprop
    xorg.xrandr
    xdotool
    openbox
    pulseaudio
    noto-fonts-cjk-sans
    xfce
    elementary-xfce-icon-theme  # If we include this in `xfce`, we get a "Permission denied" error related to `nix-support/propagated-build-inputs`.
  ] ++ optionalEmojiFonts ++ optionalKasmVnc;

  dontMoveSystemdUserUnits = true;  # We run into an issue where we `mv` "the same file".

  unpackPhase = ''
    runHook preUnpack
    cp -r $src $PWD
    runHook postUnpack
  '';

  installPhase = ''
    runHook preInstall
    mkdir -p $out/bin
    cp ${serviceScript} $out/bin/dojo-desktop
    ln -s ${pkgs.xfce.xfce4-terminal}/bin/xfce4-terminal $out/bin/x-terminal-emulator
    ln -s ${pkgs.xclip}/bin/xclip $out/bin/xclip
    ln -s ${pkgs.xorg.xprop}/bin/xprop $out/bin/xprop
    ln -s ${pkgs.xorg.xrandr}/bin/xrandr $out/bin/xrandr
    ln -s ${pkgs.xdotool}/bin/xdotool $out/bin/xdotool
    ln -s ${pkgs.openbox}/bin/openbox $out/bin/openbox
    rsync -a --ignore-existing $src/. ${xfce}/. ${pkgs.elementary-xfce-icon-theme}/. $out
    runHook postInstall
  '';
}
