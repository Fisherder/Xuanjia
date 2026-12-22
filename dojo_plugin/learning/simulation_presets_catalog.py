"""Catalog presets and mobile/side-channel blueprints for simulations."""

DOMAIN_SCENARIO_PRESETS = {
    "MOBILE": {
        "domain": "MOBILE_SECURITY",
        "title": "移动终端权限滥用调查",
        "description": (
            "关联应用权限、后台流量与设备行为，识别过度授权应用并完成最小化处置。"
        ),
        "incident": "员工手机待机耗电异常，并持续向未知接口发送设备标识。",
        "entities": {
            "device-23": {
                "id": "device-23",
                "kind": "mobile-device",
                "label": "Device-23",
                "status": "degraded",
                "position": {"x": 18, "y": 48},
            },
            "travel-app": {
                "id": "travel-app",
                "kind": "application",
                "label": "Travel Helper",
                "status": "suspicious",
                "position": {"x": 50, "y": 30},
            },
            "unknown-api": {
                "id": "unknown-api",
                "kind": "external-service",
                "label": "api-sync.example",
                "status": "unknown",
                "position": {"x": 82, "y": 48},
            },
        },
        "relations": [
            {
                "source": "device-23",
                "target": "travel-app",
                "kind": "installed",
                "status": "warning",
            },
            {
                "source": "travel-app",
                "target": "unknown-api",
                "kind": "background-upload",
                "status": "critical",
            },
        ],
        "evidence": [
            {
                "source": "manifest",
                "signal": "READ_SMS + location",
                "value": "与导航核心功能不相称",
            },
            {
                "source": "network",
                "signal": "background POST",
                "value": "每 60 秒上传设备标识",
            },
            {
                "source": "battery",
                "signal": "wake lock",
                "value": "后台持续持有",
            },
        ],
        "causeOptions": [
            {"value": "overprivileged-app", "label": "应用过度授权并后台外传"},
            {"value": "os-update", "label": "系统更新造成短时耗电"},
            {"value": "weak-wifi", "label": "无线信号弱导致重传"},
        ],
        "correctCause": "overprivileged-app",
        "remediationOptions": [
            {
                "value": "revoke-and-quarantine",
                "label": "撤销非必要权限并隔离应用",
            },
            {"value": "factory-reset", "label": "直接恢复出厂设置"},
            {"value": "disable-wifi", "label": "永久关闭无线网络"},
        ],
        "correctRemediation": "revoke-and-quarantine",
        "evidenceObservation": (
            "权限、后台请求与唤醒行为具有同一时间相关性，且均指向 Travel Helper。"
        ),
        "remediationObservation": (
            "非必要权限已撤销，应用进入隔离区，后台外联与异常唤醒停止。"
        ),
        "verificationObservation": "观察窗口内无异常上传，设备耗电恢复到基线。",
        "riskLabel": "终端风险",
        "initialRisk": 86,
    },
    "SIDE_CHANNEL": {
        "domain": "SIDE_CHANNEL",
        "title": "功耗侧信道泄漏评估",
        "description": (
            "通过采样质量、对齐结果和相关峰值判断密码实现是否泄漏，并验证缓解措施。"
        ),
        "incident": "密码模块在固定输入下出现与中间值相关的稳定功耗差异。",
        "entities": {
            "crypto-target": {
                "id": "crypto-target",
                "kind": "embedded-target",
                "label": "Crypto Target",
                "status": "exposed",
                "position": {"x": 18, "y": 48},
            },
            "power-probe": {
                "id": "power-probe",
                "kind": "measurement",
                "label": "Power Probe",
                "status": "online",
                "position": {"x": 50, "y": 28},
            },
            "analysis-node": {
                "id": "analysis-node",
                "kind": "analysis",
                "label": "Trace Analyst",
                "status": "ready",
                "position": {"x": 82, "y": 48},
            },
        },
        "relations": [
            {
                "source": "power-probe",
                "target": "crypto-target",
                "kind": "samples",
                "status": "normal",
            },
            {
                "source": "power-probe",
                "target": "analysis-node",
                "kind": "trace-stream",
                "status": "warning",
            },
        ],
        "evidence": [
            {
                "source": "trace-set",
                "signal": "aligned traces",
                "value": "2,000 / 2,000",
            },
            {
                "source": "correlation",
                "signal": "maximum peak",
                "value": "0.83 at round-1 S-box",
            },
            {
                "source": "control",
                "signal": "random-key baseline",
                "value": "peak below 0.09",
            },
        ],
        "causeOptions": [
            {
                "value": "first-order-power-leakage",
                "label": "一阶功耗泄漏",
            },
            {"value": "network-jitter", "label": "网络抖动"},
            {"value": "storage-corruption", "label": "存储介质损坏"},
        ],
        "correctCause": "first-order-power-leakage",
        "remediationOptions": [
            {
                "value": "masking-and-jitter",
                "label": "中间值掩码并引入执行随机化",
            },
            {"value": "increase-clock", "label": "仅提高时钟频率"},
            {"value": "compress-traces", "label": "压缩测量记录"},
        ],
        "correctRemediation": "masking-and-jitter",
        "evidenceObservation": (
            "对齐后的相关峰值显著高于控制组，并稳定落在敏感中间值计算窗口。"
        ),
        "remediationObservation": (
            "已启用中间值掩码与执行顺序随机化，重新采集独立测试集。"
        ),
        "verificationObservation": "独立复测的最大相关峰值降至 0.07，低于验收阈值。",
        "riskLabel": "泄漏强度",
        "initialRisk": 91,
    },
    "ICS": {
        "domain": "INDUSTRIAL_CONTROL",
        "title": "工控 PLC 非授权写入处置",
        "description": (
            "关联工程站会话、PLC 程序摘要与过程变量，识别非授权写入并安全恢复生产。"
        ),
        "incident": "灌装线 PLC 逻辑摘要变化，阀门开度出现不符合配方的偏移。",
        "entities": {
            "engineering-station": {
                "id": "engineering-station",
                "kind": "engineering-workstation",
                "label": "ENG-WS-04",
                "status": "suspicious",
                "position": {"x": 16, "y": 35},
            },
            "plc-7": {
                "id": "plc-7",
                "kind": "plc",
                "label": "PLC-7",
                "status": "degraded",
                "position": {"x": 50, "y": 50},
            },
            "fill-line": {
                "id": "fill-line",
                "kind": "physical-process",
                "label": "Fill Line",
                "status": "unstable",
                "position": {"x": 84, "y": 35},
            },
        },
        "relations": [
            {
                "source": "engineering-station",
                "target": "plc-7",
                "kind": "programming-session",
                "status": "critical",
            },
            {
                "source": "plc-7",
                "target": "fill-line",
                "kind": "controls",
                "status": "warning",
            },
        ],
        "evidence": [
            {
                "source": "change-log",
                "signal": "write session",
                "value": "ENG-WS-04 outside maintenance window",
            },
            {
                "source": "plc-integrity",
                "signal": "logic digest",
                "value": "does not match signed baseline",
            },
            {
                "source": "historian",
                "signal": "valve command",
                "value": "+22% without recipe change",
            },
        ],
        "causeOptions": [
            {
                "value": "unauthorized-plc-write",
                "label": "工程站发起的非授权 PLC 写入",
            },
            {"value": "sensor-drift", "label": "单一传感器自然漂移"},
            {"value": "operator-typo", "label": "操作员录入配方错误"},
        ],
        "correctCause": "unauthorized-plc-write",
        "remediationOptions": [
            {
                "value": "isolate-and-restore",
                "label": "隔离工程站并恢复签名逻辑",
            },
            {"value": "power-cycle-all", "label": "全厂直接断电重启"},
            {"value": "ignore-change", "label": "继续运行并观察"},
        ],
        "correctRemediation": "isolate-and-restore",
        "evidenceObservation": (
            "写入会话、摘要偏差和过程变量变化在同一窗口内发生，排除单点传感器漂移。"
        ),
        "remediationObservation": (
            "工程站已隔离，PLC 恢复签名基线，并按安全联锁顺序恢复控制。"
        ),
        "verificationObservation": "逻辑摘要、阀门命令和过程变量均通过双人复核。",
        "riskLabel": "过程风险",
        "initialRisk": 94,
    },
    "GNSS": {
        "domain": "GNSS_SECURITY",
        "title": "GNSS 欺骗信号识别与降级",
        "description": (
            "交叉比对卫星信号、惯导轨迹和时钟偏差，识别协同欺骗并切换完整性模式。"
        ),
        "incident": "无人平台定位轨迹突然平滑偏移，但惯导与里程计未观测到相应运动。",
        "entities": {
            "receiver": {
                "id": "receiver",
                "kind": "gnss-receiver",
                "label": "GNSS-RX",
                "status": "degraded",
                "position": {"x": 18, "y": 48},
            },
            "inertial-unit": {
                "id": "inertial-unit",
                "kind": "inertial-sensor",
                "label": "INS",
                "status": "healthy",
                "position": {"x": 50, "y": 25},
            },
            "navigation-controller": {
                "id": "navigation-controller",
                "kind": "controller",
                "label": "Nav Controller",
                "status": "warning",
                "position": {"x": 82, "y": 48},
            },
        },
        "relations": [
            {
                "source": "receiver",
                "target": "navigation-controller",
                "kind": "position-fix",
                "status": "warning",
            },
            {
                "source": "inertial-unit",
                "target": "navigation-controller",
                "kind": "dead-reckoning",
                "status": "normal",
            },
        ],
        "evidence": [
            {
                "source": "rf-monitor",
                "signal": "carrier power",
                "value": "all satellites rise by 8 dB together",
            },
            {
                "source": "clock",
                "signal": "receiver bias",
                "value": "coherent ramp of 42 ns/s",
            },
            {
                "source": "cross-check",
                "signal": "GNSS vs INS",
                "value": "position divergence 31 m",
            },
        ],
        "causeOptions": [
            {"value": "coordinated-spoofing", "label": "协同 GNSS 欺骗"},
            {"value": "urban-multipath", "label": "普通城市多径"},
            {"value": "ins-drift", "label": "惯导短时漂移"},
        ],
        "correctCause": "coordinated-spoofing",
        "remediationOptions": [
            {
                "value": "multi-sensor-integrity",
                "label": "启用多源完整性模式并降权 GNSS",
            },
            {"value": "trust-gnss-only", "label": "仅信任 GNSS 平滑轨迹"},
            {"value": "disable-all-navigation", "label": "关闭全部导航传感器"},
        ],
        "correctRemediation": "multi-sensor-integrity",
        "evidenceObservation": (
            "多星功率同步上升、时钟偏差同向变化且与惯导轨迹矛盾，符合协同欺骗特征。"
        ),
        "remediationObservation": (
            "控制器已进入多源完整性模式，GNSS 被降权并由惯导与里程计约束。"
        ),
        "verificationObservation": "导航解恢复一致，欺骗信号不再驱动控制输出。",
        "riskLabel": "导航风险",
        "initialRisk": 89,
    },
}


DOMAIN_LAB_BLUEPRINTS_PART1 = {
    "MOBILE": {
        "brief": {
            "role": "企业移动安全响应工程师",
            "mission": "在不清除员工业务数据的前提下，判断异常耗电与设备标识外传是否来自同一应用，并完成最小化处置。",
            "requirements": [
                "从权限、网络、能耗和终端基线中选择至少三类独立证据。",
                "提出能够解释全部已见证据、且可被后续观测推翻的根因假设。",
                "处置后确认业务登录可用、异常外联停止且耗电恢复。",
            ],
            "constraints": [
                "禁止直接恢复出厂设置；员工的工作资料必须保留。",
                "调查窗口为 15 分钟，所有工具调用都会消耗一个回合。",
            ],
            "method": "先列出至少两个竞争性解释，再选择最能区分它们的观测。工具可自由选择，错误判断不会立即结束实验。",
        },
        "zones": [
            {
                "id": "endpoint",
                "label": "受管终端",
                "x": 3,
                "y": 7,
                "width": 33,
                "height": 86,
                "trust": "受信",
            },
            {
                "id": "enterprise",
                "label": "企业信任服务",
                "x": 38,
                "y": 7,
                "width": 27,
                "height": 86,
                "trust": "受控",
            },
            {
                "id": "internet",
                "label": "外部网络",
                "x": 67,
                "y": 7,
                "width": 30,
                "height": 86,
                "trust": "不受信",
            },
        ],
        "entityDetails": {
            "device-23": {
                "zone": "endpoint",
                "role": "受管 Android 终端",
                "address": "MDM 资产 D23",
                "platform": "Android 15",
                "position": {"x": 15, "y": 48},
            },
            "travel-app": {
                "zone": "endpoint",
                "role": "第三方出行应用",
                "address": "uid 10342",
                "platform": "Travel Helper 4.8.1",
                "position": {"x": 29, "y": 29},
            },
            "unknown-api": {
                "zone": "internet",
                "role": "未备案遥测接口",
                "address": "203.0.113.46:443",
                "platform": "HTTPS",
                "position": {"x": 84, "y": 27},
            },
        },
        "extraEntities": {
            "mdm-console": {
                "id": "mdm-console",
                "kind": "management",
                "label": "MDM Console",
                "status": "healthy",
                "zone": "enterprise",
                "role": "终端策略与资产基线",
                "address": "mdm.corp",
                "position": {"x": 51, "y": 24},
            },
            "identity-service": {
                "id": "identity-service",
                "kind": "identity",
                "label": "Corp Identity",
                "status": "healthy",
                "zone": "enterprise",
                "role": "企业 OAuth 身份服务",
                "address": "id.corp:443",
                "position": {"x": 51, "y": 49},
            },
            "dns-resolver": {
                "id": "dns-resolver",
                "kind": "dns",
                "label": "DNS Resolver",
                "status": "warning",
                "zone": "enterprise",
                "role": "企业递归解析器",
                "address": "10.23.0.53",
                "position": {"x": 51, "y": 74},
            },
            "approved-api": {
                "id": "approved-api",
                "kind": "external-service",
                "label": "maps.vendor",
                "status": "healthy",
                "zone": "internet",
                "role": "备案地图接口",
                "address": "198.51.100.18:443",
                "position": {"x": 84, "y": 52},
            },
            "network-sensor": {
                "id": "network-sensor",
                "kind": "sensor",
                "label": "NDR Sensor",
                "status": "online",
                "zone": "internet",
                "role": "移动出口流量探针",
                "address": "sensor-7",
                "position": {"x": 84, "y": 76},
            },
        },
        "relations": [
            {
                "source": "device-23",
                "target": "travel-app",
                "kind": "installed",
                "label": "安装与运行",
                "protocol": "Binder",
                "status": "warning",
            },
            {
                "source": "device-23",
                "target": "mdm-console",
                "kind": "management",
                "label": "设备合规遥测",
                "protocol": "MDM/TLS",
                "status": "normal",
            },
            {
                "source": "travel-app",
                "target": "identity-service",
                "kind": "authentication",
                "label": "企业登录",
                "protocol": "OAuth 2.0",
                "status": "normal",
            },
            {
                "source": "travel-app",
                "target": "dns-resolver",
                "kind": "name-resolution",
                "label": "域名查询",
                "protocol": "DNS",
                "status": "warning",
            },
            {
                "source": "dns-resolver",
                "target": "unknown-api",
                "kind": "resolution",
                "label": "解析结果",
                "protocol": "A/AAAA",
                "status": "warning",
            },
            {
                "source": "travel-app",
                "target": "unknown-api",
                "kind": "background-upload",
                "label": "后台设备遥测",
                "protocol": "HTTPS POST",
                "status": "critical",
            },
            {
                "source": "travel-app",
                "target": "approved-api",
                "kind": "map-service",
                "label": "地图瓦片",
                "protocol": "HTTPS GET",
                "status": "normal",
            },
            {
                "source": "network-sensor",
                "target": "unknown-api",
                "kind": "observes",
                "label": "出口观测",
                "protocol": "NetFlow",
                "status": "warning",
            },
        ],
        "initialEvidence": [
            {
                "source": "终端告警",
                "signal": "待机耗电",
                "value": "过去 30 分钟高于个人基线 38%",
                "interpretation": "只能确认异常，尚不能归因到应用或网络。",
                "reliability": "待复核",
                "entity": "device-23",
            }
        ],
        "probes": [
            {
                "id": "inspect-permissions",
                "label": "审计应用权限与调用记录",
                "description": "比较声明权限、近 24 小时实际调用和应用核心功能。",
                "tool": "APK/权限审计",
                "riskLabel": "无业务影响",
                "riskTone": "safe",
                "expectedResult": "确认权限是否必要，以及敏感权限是否被后台调用。",
                "learningGoal": "区分“声明了权限”和“实际滥用权限”。",
                "evidence": {
                    "source": "权限审计",
                    "signal": "READ_SMS + 精确位置",
                    "value": "待机时每 60 秒调用；与离线行程功能无关",
                    "interpretation": "支持应用在无用户交互时采集超出功能所需的数据。",
                    "reliability": "高",
                    "entity": "travel-app",
                },
                "observation": "权限调用记录显示 Travel Helper 在后台持续读取短信元数据与精确位置；同类合规应用没有该行为。",
                "nextTask": "用网络或能耗证据判断这些后台调用是否产生了外传。",
            },
            {
                "id": "capture-background-traffic",
                "label": "捕获并解码后台流量",
                "description": "在隔离镜像上记录 SNI、请求周期、负载类型和目标资产归属。",
                "tool": "移动网络抓包",
                "riskLabel": "需正确选择隔离采集点",
                "riskTone": "caution",
                "expectedResult": "区分正常地图请求和未备案设备遥测。",
                "learningGoal": "用时序与目标归属把应用行为和网络行为关联起来。",
                "maxUses": 3,
                "parameters": [
                    {
                        "id": "capturePoint",
                        "label": "采集位置",
                        "type": "choice",
                        "options": [
                            {
                                "value": "work-profile-vpn",
                                "label": "工作资料隔离 VPN（完整出口流量）",
                            },
                            {
                                "value": "dns-log-only",
                                "label": "仅查看 DNS 查询日志",
                            },
                            {
                                "value": "production-mitm",
                                "label": "直接对生产终端做全局中间人解密",
                            },
                        ],
                    },
                    {
                        "id": "window",
                        "label": "观察窗口",
                        "type": "choice",
                        "options": [
                            {"value": "30s", "label": "30 秒快速采样"},
                            {"value": "15m", "label": "15 分钟待机观察"},
                            {"value": "2h", "label": "2 小时无筛选采集"},
                        ],
                    },
                ],
                "successWhen": [
                    {
                        "parameter": "capturePoint",
                        "operator": "eq",
                        "value": "work-profile-vpn",
                    },
                    {
                        "parameter": "window",
                        "operator": "eq",
                        "value": "15m",
                    },
                ],
                "evidence": {
                    "source": "出口抓包",
                    "signal": "周期性 HTTPS POST",
                    "value": "api-sync.example 每 60 秒接收 device_id 与位置摘要",
                    "interpretation": "请求周期与敏感权限调用、异常唤醒完全重合。",
                    "reliability": "高",
                    "entity": "unknown-api",
                },
                "observation": "解码后的测试流量确认未备案接口接收设备标识和位置摘要；企业登录与地图接口流量均正常。",
                "failureObservation": "本次采集无法形成有效证据：DNS 日志看不到负载与周期，30 秒窗口不足以验证 60 秒行为，而生产终端全局解密违反最小影响约束。请改用隔离工作资料并选择足够观察窗口。",
                "nextTask": "检查唤醒或 MDM 基线，排除系统更新和弱网络等竞争性解释。",
                "stateEffects": [
                    {
                        "op": "set",
                        "path": "/public/entities/unknown-api/status",
                        "value": "critical",
                    }
                ],
            },
            {
                "id": "correlate-wakelock",
                "label": "关联唤醒锁与耗电曲线",
                "description": "对齐应用唤醒、CPU 活跃、无线发送和电池电流时间窗。",
                "tool": "Battery Historian",
                "riskLabel": "无业务影响",
                "riskTone": "safe",
                "expectedResult": "判断耗电是否由同一后台任务驱动。",
                "learningGoal": "避免把相关性较弱的单一耗电告警直接当作根因。",
                "evidence": {
                    "source": "能耗时间线",
                    "signal": "partial wakelock",
                    "value": "Travel Helper 每 60 秒唤醒并保持 8.4 秒",
                    "interpretation": "唤醒周期与未知接口请求一致，不符合弱 Wi-Fi 随机重传。",
                    "reliability": "中高",
                    "entity": "device-23",
                },
                "observation": "异常电流峰值与 Travel Helper 的唤醒锁、后台请求逐次对齐，弱信号重传没有相同节律。",
                "nextTask": "再找一项独立基线证据，或据现有证据提交可证伪假设。",
            },
            {
                "id": "compare-mdm-baseline",
                "label": "比较 MDM 与同型号控制组",
                "description": "比较系统版本、策略变更、信号质量及同型号终端耗电。",
                "tool": "MDM 基线",
                "riskLabel": "无业务影响",
                "riskTone": "safe",
                "expectedResult": "排除系统升级、策略漂移和弱网络等共同原因。",
                "learningGoal": "使用控制组降低错误归因。",
                "evidence": {
                    "source": "MDM 控制组",
                    "signal": "版本与网络基线",
                    "value": "无近期升级；RSSI 正常；同型号终端未出现耗电异常",
                    "interpretation": "削弱“系统更新”与“弱 Wi-Fi”两种解释。",
                    "reliability": "高",
                    "entity": "mdm-console",
                },
                "observation": "控制组终端版本、网络信号和策略均一致，只有安装 Travel Helper 的 Device-23 出现异常。",
                "nextTask": "比较当前证据对三个候选根因的支持与冲突。",
            },
        ],
        "requiredFinding": "capture-background-traffic",
        "evidenceTarget": 3,
        "remediationEffects": [
            {
                "op": "set",
                "path": "/public/entities/travel-app/status",
                "value": "quarantined",
            },
            {
                "op": "set",
                "path": "/public/relations/5/status",
                "value": "blocked",
            },
            {
                "op": "set",
                "path": "/public/entities/device-23/status",
                "value": "recovering",
            },
        ],
        "verificationEffects": [
            {
                "op": "set",
                "path": "/public/entities/device-23/status",
                "value": "healthy",
            }
        ],
        "verificationEvidence": {
            "source": "独立观察窗",
            "signal": "外联与电池基线",
            "value": "15 分钟无异常 POST，待机电流回落至个人基线 ±3%",
            "interpretation": "处置同时消除了数据外传和异常耗电，企业登录仍可用。",
            "reliability": "高",
            "entity": "device-23",
        },
        "wrongRisk": 93,
        "wrongService": "business-at-risk",
    },
    "SIDE_CHANNEL": {
        "brief": {
            "role": "硬件密码评估工程师",
            "mission": "设计一组可复现的功耗实验，判断 AES 实现是否存在一阶数据相关泄漏，并在缓解后用独立数据集复测。",
            "requirements": [
                "说明采样率、触发方式、轨迹数量和泄漏模型为何适合目标实现。",
                "将真实目标的相关峰与随机密钥控制组比较，避免把噪声当泄漏。",
                "缓解后必须使用未参与原分析的独立轨迹验收。",
            ],
            "constraints": [
                "最多 14 回合；错误采集参数会消耗回合但不会产生有效证据。",
                "不能把单次高峰或未经对齐的轨迹作为结论。",
            ],
            "method": "把实验拆成测量质量、泄漏模型和控制组三个相互独立的问题；参数失败时根据仪器反馈调整，而不是盲目重复。",
        },
        "zones": [
            {
                "id": "target-bench",
                "label": "目标与控制组",
                "x": 3,
                "y": 7,
                "width": 32,
                "height": 86,
                "trust": "被测区",
            },
            {
                "id": "acquisition",
                "label": "采集链路",
                "x": 37,
                "y": 7,
                "width": 29,
                "height": 86,
                "trust": "测量区",
            },
            {
                "id": "analysis",
                "label": "隔离分析区",
                "x": 68,
                "y": 7,
                "width": 29,
                "height": 86,
                "trust": "分析区",
            },
        ],
        "entityDetails": {
            "crypto-target": {
                "zone": "target-bench",
                "role": "AES-128 固件目标",
                "address": "board DUT-07",
                "platform": "Cortex-M4 @ 48MHz",
                "position": {"x": 18, "y": 36},
            },
            "power-probe": {
                "zone": "acquisition",
                "role": "低噪声差分探头",
                "address": "CH1 / 10x",
                "position": {"x": 50, "y": 29},
            },
            "analysis-node": {
                "zone": "analysis",
                "role": "CPA 分析工作站",
                "address": "analysis-02",
                "position": {"x": 82, "y": 38},
            },
        },
        "extraEntities": {
            "reference-target": {
                "id": "reference-target",
                "kind": "embedded-target",
                "label": "Control Target",
                "status": "healthy",
                "zone": "target-bench",
                "role": "随机密钥控制组",
                "address": "board CTRL-02",
                "position": {"x": 18, "y": 70},
            },
            "trigger-source": {
                "id": "trigger-source",
                "kind": "trigger",
                "label": "GPIO Trigger",
                "status": "ready",
                "zone": "target-bench",
                "role": "加密轮次硬件触发",
                "address": "GPIO PA7",
                "position": {"x": 29, "y": 53},
            },
            "oscilloscope": {
                "id": "oscilloscope",
                "kind": "measurement",
                "label": "Scope",
                "status": "online",
                "zone": "acquisition",
                "role": "100 MS/s 数字示波器",
                "address": "scope-03",
                "position": {"x": 53, "y": 62},
            },
            "trace-store": {
                "id": "trace-store",
                "kind": "storage",
                "label": "Trace Store",
                "status": "ready",
                "zone": "analysis",
                "role": "只读轨迹数据集",
                "address": "dataset/current",
                "position": {"x": 74, "y": 70},
            },
            "hypothesis-space": {
                "id": "hypothesis-space",
                "kind": "analysis",
                "label": "Key Hypotheses",
                "status": "waiting",
                "zone": "analysis",
                "role": "256 个候选字节假设",
                "address": "round1.sbox",
                "position": {"x": 90, "y": 70},
            },
        },
        "relations": [
            {
                "source": "trigger-source",
                "target": "crypto-target",
                "kind": "trigger",
                "label": "轮次触发",
                "protocol": "GPIO",
                "status": "normal",
            },
            {
                "source": "crypto-target",
                "target": "power-probe",
                "kind": "power-leakage",
                "label": "分流电阻压降",
                "protocol": "Analog",
                "status": "warning",
            },
            {
                "source": "power-probe",
                "target": "oscilloscope",
                "kind": "analog-signal",
                "label": "差分通道",
                "protocol": "50Ω/BNC",
                "status": "normal",
            },
            {
                "source": "oscilloscope",
                "target": "trace-store",
                "kind": "trace-stream",
                "label": "采样轨迹",
                "protocol": "100 MS/s",
                "status": "warning",
            },
            {
                "source": "trace-store",
                "target": "analysis-node",
                "kind": "aligned-traces",
                "label": "对齐数据集",
                "protocol": "NumPy",
                "status": "warning",
            },
            {
                "source": "analysis-node",
                "target": "hypothesis-space",
                "kind": "correlation",
                "label": "候选相关峰",
                "protocol": "CPA",
                "status": "critical",
            },
            {
                "source": "reference-target",
                "target": "power-probe",
                "kind": "control-sample",
                "label": "控制组测量",
                "protocol": "Analog",
                "status": "normal",
            },
        ],
        "initialEvidence": [
            {
                "source": "预筛查",
                "signal": "平均功耗差",
                "value": "固定输入与随机输入均值差 3.1 mV",
                "interpretation": "提示可能泄漏，但也可能来自触发漂移或电源噪声。",
                "reliability": "低",
                "entity": "crypto-target",
            }
        ],
        "probes": [
            {
                "id": "calibrate-probe",
                "label": "校准探头与噪声底",
                "description": "断开目标信号，测量探头、供电和示波器本底噪声。",
                "tool": "测量链校准",
                "riskLabel": "无目标影响",
                "riskTone": "safe",
                "expectedResult": "获得可用于判断信噪比的噪声底与带宽。",
                "learningGoal": "先证明测量系统可信，再解释目标信号。",
                "evidence": {
                    "source": "采集校准",
                    "signal": "RMS 噪声 / 带宽",
                    "value": "0.42 mV @ 20 MHz；无离散同步峰",
                    "interpretation": "采集链噪声低于目标差异，且不会产生轮次同步伪峰。",
                    "reliability": "高",
                    "entity": "power-probe",
                },
                "observation": "探头与示波器本底噪声为 0.42 mV，触发关闭时不存在与 AES 轮次同步的离散峰。",
                "nextTask": "配置能够稳定对齐轮次边界的采样参数。",
            },
            {
                "id": "capture-aligned-traces",
                "label": "配置采样并采集轨迹",
                "description": "选择轨迹数量和触发方式；配置不当会得到不可用的轨迹。",
                "tool": "示波器采集",
                "riskLabel": "消耗实验时间",
                "riskTone": "caution",
                "expectedResult": "得到足够数量、可对齐的独立功耗轨迹。",
                "learningGoal": "理解样本量与触发稳定性如何影响侧信道结论。",
                "maxUses": 3,
                "parameters": [
                    {
                        "id": "samples",
                        "label": "轨迹数量",
                        "type": "choice",
                        "options": [
                            {"value": 200, "label": "200（快速预览）"},
                            {"value": 2000, "label": "2,000（标准评估）"},
                            {"value": 8000, "label": "8,000（高置信）"},
                        ],
                    },
                    {
                        "id": "trigger",
                        "label": "触发方式",
                        "type": "choice",
                        "options": [
                            {"value": "free-run", "label": "自由运行"},
                            {"value": "rising-edge", "label": "轮次 GPIO 上升沿"},
                        ],
                    },
                ],
                "successWhen": [
                    {
                        "parameter": "samples",
                        "operator": "in",
                        "value": [2000, 8000],
                    },
                    {
                        "parameter": "trigger",
                        "operator": "eq",
                        "value": "rising-edge",
                    },
                ],
                "evidence": {
                    "source": "轨迹数据集",
                    "signal": "对齐率 / SNR",
                    "value": "2,000+ 条轨迹，99.6% 对齐，SNR 11.8 dB",
                    "interpretation": "数据质量足以比较候选泄漏模型。",
                    "reliability": "高",
                    "entity": "trace-store",
                },
                "observation": "轨迹已按 GPIO 轮次边界稳定对齐，样本量与信噪比达到评估要求。",
                "failureObservation": "采集结果不可用于归因：轨迹数量不足或自由运行导致轮次边界漂移。请调整参数后重试。",
                "nextTask": "选择与 AES 中间值相符的泄漏模型进行相关分析。",
                "stateEffects": [
                    {
                        "op": "set",
                        "path": "/public/relations/3/status",
                        "value": "normal",
                    },
                    {
                        "op": "set",
                        "path": "/public/relations/4/status",
                        "value": "normal",
                    },
                ],
            },
            {
                "id": "run-leakage-model",
                "label": "运行候选泄漏模型",
                "description": "选择物理上可解释的模型，比较 256 个候选字节的峰值。",
                "tool": "CPA 分析",
                "riskLabel": "分析操作",
                "riskTone": "safe",
                "expectedResult": "判断相关峰是否稳定落在敏感中间值计算窗口。",
                "learningGoal": "把统计相关与实现中的物理泄漏机制对应起来。",
                "maxUses": 3,
                "preconditions": [
                    {
                        "path": "/public/investigation/findings/capture-aligned-traces",
                        "operator": "eq",
                        "value": True,
                    }
                ],
                "unavailableMessage": "需要先得到达到质量要求的对齐轨迹；未经对齐的相关峰没有解释力。",
                "parameters": [
                    {
                        "id": "model",
                        "label": "泄漏模型",
                        "type": "choice",
                        "options": [
                            {
                                "value": "hamming-weight-sbox",
                                "label": "首轮 S-box 输出汉明重量",
                            },
                            {"value": "packet-size", "label": "网络包长度"},
                            {"value": "elapsed-time", "label": "整次加密耗时"},
                        ],
                    }
                ],
                "successWhen": [
                    {
                        "parameter": "model",
                        "operator": "eq",
                        "value": "hamming-weight-sbox",
                    }
                ],
                "evidence": {
                    "source": "CPA 结果",
                    "signal": "最大相关峰",
                    "value": "ρ=0.83，稳定出现在首轮 S-box 窗口",
                    "interpretation": "一个候选字节显著高于其余 255 个候选，支持一阶数据相关泄漏。",
                    "reliability": "高",
                    "entity": "hypothesis-space",
                },
                "observation": "汉明重量模型在首轮 S-box 窗口产生稳定且唯一的 0.83 相关峰。",
                "failureObservation": "当前模型与采样到的物理量没有合理对应关系，峰值分散且不可复现。请选择能描述目标中间值的模型。",
                "nextTask": "使用随机密钥控制组确认该峰不是采集链或分析流程造成的伪相关。",
            },
            {
                "id": "compare-random-key-control",
                "label": "测量随机密钥控制组",
                "description": "保持采集参数不变，仅替换为随机密钥控制目标。",
                "tool": "对照实验",
                "riskLabel": "无目标影响",
                "riskTone": "safe",
                "expectedResult": "确认分析流程自身不会稳定产生同等强度的峰。",
                "learningGoal": "用控制组区分真实泄漏和过拟合。",
                "evidence": {
                    "source": "随机密钥控制组",
                    "signal": "最大相关峰",
                    "value": "ρ<0.09，峰位置不稳定",
                    "interpretation": "原目标的稳定高峰不是采集链或脚本固有伪影。",
                    "reliability": "高",
                    "entity": "reference-target",
                },
                "observation": "相同采集与分析流程下，随机密钥控制组没有稳定相关峰，最大值低于 0.09。",
                "nextTask": "综合测量质量、目标峰和控制组结果形成泄漏假设。",
            },
        ],
        "requiredFinding": "run-leakage-model",
        "evidenceTarget": 3,
        "remediationEffects": [
            {
                "op": "set",
                "path": "/public/entities/crypto-target/status",
                "value": "mitigated",
            },
            {
                "op": "set",
                "path": "/public/relations/1/status",
                "value": "normal",
            },
            {
                "op": "set",
                "path": "/public/relations/5/status",
                "value": "warning",
            },
        ],
        "verificationEffects": [
            {
                "op": "set",
                "path": "/public/entities/hypothesis-space/status",
                "value": "healthy",
            }
        ],
        "verificationEvidence": {
            "source": "独立复测集",
            "signal": "最大相关峰 / 功能测试",
            "value": "ρ=0.07；10,000 组 AES 向量全部正确",
            "interpretation": "泄漏低于验收阈值，且缓解没有破坏密码功能。",
            "reliability": "高",
            "entity": "crypto-target",
        },
        "wrongRisk": 96,
        "wrongService": "leakage-unchanged",
        "maxTurns": 14,
    },
}
