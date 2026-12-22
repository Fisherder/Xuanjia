"""Security and wireless default simulation scenario builders."""

from .simulation_core import SCENARIO_VERSION, prepare_scenario

def default_security_scenario(
    title="安全系统调查与缓解",
    description="",
    *,
    domain="GENERAL",
):
    return prepare_scenario(
        {
            "schemaVersion": SCENARIO_VERSION,
            "title": title,
            "description": description
            or "检查场景、收集可信证据、形成假设，并验证缓解措施是否真正降低风险。",
            "domain": str(domain or "GENERAL").upper()[:64],
            "version": 1,
            "maxTurns": 10,
            "completionPolicy": "OBJECTIVES",
            "failurePolicy": "CONTINUE",
            "initialState": {
                "public": {
                    "phase": "initial",
                    "confidence": 0,
                    "risk": 80,
                    "hypothesis": "尚未形成",
                    "mitigation": {
                        "applied": False,
                        "verified": False,
                    },
                    "entities": {
                        "target": {
                            "id": "target",
                            "kind": "system",
                            "label": "目标系统",
                            "status": "at-risk",
                            "position": {"x": 28, "y": 48},
                        },
                        "observer": {
                            "id": "observer",
                            "kind": "sensor",
                            "label": "观测节点",
                            "status": "idle",
                            "position": {"x": 72, "y": 48},
                        },
                    },
                    "relations": [
                        {
                            "source": "observer",
                            "target": "target",
                            "status": "limited",
                        }
                    ],
                    "evidence": [],
                    "timeline": [
                        {
                            "turn": 0,
                            "level": "info",
                            "message": "模拟场景已初始化，等待建立基线。",
                        }
                    ],
                },
                "private": {
                    "groundTruth": "异常源可通过多源证据关联后确认",
                },
            },
            "actions": [
                {
                    "id": "inspect",
                    "label": "检查场景与建立基线",
                    "description": "记录资产、边界和当前异常状态。",
                    "group": "调查",
                    "maxUses": 1,
                    "effects": [
                        {
                            "op": "set",
                            "path": "/public/phase",
                            "value": "surveyed",
                        },
                        {
                            "op": "increment",
                            "path": "/public/confidence",
                            "value": 20,
                        },
                        {
                            "op": "set",
                            "path": "/public/entities/observer/status",
                            "value": "observing",
                        },
                        {
                            "op": "append",
                            "path": "/public/timeline",
                            "value": {
                                "turn": {"$turn": True},
                                "level": "info",
                                "message": "已建立初始资产与风险基线。",
                            },
                        },
                    ],
                    "observation": {
                        "message": "基线已建立，可以选择证据源继续调查。",
                        "level": "success",
                    },
                },
                {
                    "id": "collect",
                    "label": "采集证据",
                    "description": "从不同观测面获得可关联的证据。",
                    "group": "调查",
                    "parameters": [
                        {
                            "id": "source",
                            "label": "证据源",
                            "type": "choice",
                            "options": [
                                {"value": "telemetry", "label": "遥测"},
                                {"value": "trace", "label": "信号/执行轨迹"},
                                {"value": "configuration", "label": "配置快照"},
                            ],
                            "required": True,
                        }
                    ],
                    "preconditions": [
                        {
                            "path": "/public/confidence",
                            "operator": "gte",
                            "value": 20,
                        }
                    ],
                    "maxUses": 3,
                    "effects": [
                        {
                            "op": "append",
                            "path": "/public/evidence",
                            "value": {
                                "turn": {"$turn": True},
                                "source": {"$param": "source"},
                                "quality": "corroborated",
                            },
                        },
                        {
                            "op": "increment",
                            "path": "/public/confidence",
                            "value": 18,
                        },
                        {
                            "op": "append",
                            "path": "/public/timeline",
                            "value": {
                                "turn": {"$turn": True},
                                "level": "info",
                                "message": "已采集 {{param:source}} 证据。",
                            },
                        },
                    ],
                    "observation": {
                        "message": "{{param:source}} 证据已进入证据链。",
                        "level": "success",
                    },
                },
                {
                    "id": "hypothesize",
                    "label": "形成可证伪假设",
                    "description": "明确当前最可能的安全机理。",
                    "group": "分析",
                    "parameters": [
                        {
                            "id": "hypothesis",
                            "label": "假设",
                            "type": "choice",
                            "options": [
                                {
                                    "value": "boundary-control-failure",
                                    "label": "边界控制失效",
                                },
                                {
                                    "value": "observable-leakage",
                                    "label": "可观察侧漏",
                                },
                                {
                                    "value": "protocol-state-confusion",
                                    "label": "协议状态混淆",
                                },
                            ],
                            "required": True,
                        }
                    ],
                    "preconditions": [
                        {
                            "path": "/public/confidence",
                            "operator": "gte",
                            "value": 38,
                        }
                    ],
                    "maxUses": 1,
                    "effects": [
                        {
                            "op": "set",
                            "path": "/public/hypothesis",
                            "value": {"$param": "hypothesis"},
                        },
                        {
                            "op": "increment",
                            "path": "/public/confidence",
                            "value": 18,
                        },
                        {
                            "op": "set",
                            "path": "/public/phase",
                            "value": "analyzed",
                        },
                    ],
                    "observation": {
                        "message": "假设已固定；下一步应施加有针对性的控制并验证。",
                        "level": "success",
                    },
                },
                {
                    "id": "mitigate",
                    "label": "实施缓解措施",
                    "description": "根据假设调整控制面。",
                    "group": "处置",
                    "preconditions": [
                        {
                            "path": "/public/phase",
                            "operator": "eq",
                            "value": "analyzed",
                        }
                    ],
                    "maxUses": 1,
                    "effects": [
                        {
                            "op": "set",
                            "path": "/public/mitigation/applied",
                            "value": True,
                        },
                        {
                            "op": "set",
                            "path": "/public/risk",
                            "value": 35,
                        },
                        {
                            "op": "set",
                            "path": "/public/entities/target/status",
                            "value": "mitigated",
                        },
                        {
                            "op": "set",
                            "path": "/public/relations/0/status",
                            "value": "controlled",
                        },
                    ],
                    "observation": {
                        "message": "控制已应用，但仍需独立验证其效果。",
                        "level": "warning",
                    },
                },
                {
                    "id": "verify",
                    "label": "验证处置效果",
                    "description": "重复观测并确认风险下降不是表面现象。",
                    "group": "验证",
                    "preconditions": [
                        {
                            "path": "/public/mitigation/applied",
                            "operator": "eq",
                            "value": True,
                        }
                    ],
                    "maxUses": 1,
                    "effects": [
                        {
                            "op": "set",
                            "path": "/public/mitigation/verified",
                            "value": True,
                        },
                        {
                            "op": "set",
                            "path": "/public/risk",
                            "value": 15,
                        },
                        {
                            "op": "set",
                            "path": "/public/confidence",
                            "value": 100,
                        },
                        {
                            "op": "set",
                            "path": "/public/phase",
                            "value": "verified",
                        },
                        {
                            "op": "append",
                            "path": "/public/timeline",
                            "value": {
                                "turn": {"$turn": True},
                                "level": "success",
                                "message": "复测确认风险已稳定下降。",
                            },
                        },
                    ],
                    "observation": {
                        "message": "缓解效果已由确定性目标验证。",
                        "level": "success",
                    },
                },
            ],
            "objectives": [
                {
                    "id": "baseline",
                    "label": "建立可复现基线",
                    "description": "完成场景检查并启动可信观测。",
                    "weight": 20,
                    "conditions": [
                        {
                            "path": "/public/confidence",
                            "operator": "gte",
                            "value": 20,
                        }
                    ],
                },
                {
                    "id": "evidence",
                    "label": "形成多源证据链",
                    "description": "证据质量足以支撑可证伪假设。",
                    "weight": 30,
                    "conditions": [
                        {
                            "path": "/public/confidence",
                            "operator": "gte",
                            "value": 56,
                        }
                    ],
                },
                {
                    "id": "mitigation",
                    "label": "实施针对性控制",
                    "description": "风险面已根据分析结果发生可观测变化。",
                    "weight": 20,
                    "conditions": [
                        {
                            "path": "/public/mitigation/applied",
                            "operator": "eq",
                            "value": True,
                        }
                    ],
                },
                {
                    "id": "verification",
                    "label": "验证缓解有效",
                    "description": "复测结果确认风险已降至可接受范围。",
                    "weight": 30,
                    "conditions": [
                        {
                            "path": "/public/mitigation/verified",
                            "operator": "eq",
                            "value": True,
                        },
                        {
                            "path": "/public/risk",
                            "operator": "lte",
                            "value": 20,
                        },
                    ],
                },
            ],
            "views": [
                {
                    "id": "topology",
                    "type": "topology",
                    "title": "场景关系",
                    "entitiesPath": "/public/entities",
                    "relationsPath": "/public/relations",
                },
                {
                    "id": "metrics",
                    "type": "metrics",
                    "title": "风险指标",
                    "metrics": [
                        {
                            "label": "分析置信度",
                            "path": "/public/confidence",
                            "unit": "%",
                        },
                        {
                            "label": "剩余风险",
                            "path": "/public/risk",
                            "unit": "%",
                        },
                        {
                            "label": "缓解已验证",
                            "path": "/public/mitigation/verified",
                            "format": "boolean",
                        },
                    ],
                },
                {
                    "id": "evidence",
                    "type": "table",
                    "title": "证据链",
                    "path": "/public/evidence",
                    "columns": [
                        {"field": "turn", "label": "回合"},
                        {"field": "source", "label": "来源"},
                        {"field": "quality", "label": "质量"},
                    ],
                },
                {
                    "id": "timeline",
                    "type": "timeline",
                    "title": "事件记录",
                    "path": "/public/timeline",
                },
            ],
            "invariants": [
                {
                    "path": "/public/risk",
                    "operator": "gte",
                    "value": 0,
                },
                {
                    "path": "/public/risk",
                    "operator": "lte",
                    "value": 100,
                },
            ],
        }
    )


def default_wireless_scenario(title="企业无线接入异常诊断", description=""):
    return prepare_scenario(
        {
            "schemaVersion": SCENARIO_VERSION,
            "title": title,
            "description": description
            or "分析无线拓扑和频谱状态，形成可验证的干扰假设并恢复客户端服务。",
            "domain": "WIRELESS",
            "version": 1,
            "maxTurns": 12,
            "completionPolicy": "OBJECTIVES",
            "failurePolicy": "CONTINUE",
            "initialState": {
                "public": {
                    "clock": {"tick": 0},
                    "entities": {
                        "ap-east": {
                            "id": "ap-east",
                            "kind": "access-point",
                            "label": "AP-East",
                            "status": "degraded",
                            "channel": 6,
                            "clients": 18,
                            "position": {"x": 24, "y": 38},
                        },
                        "ap-west": {
                            "id": "ap-west",
                            "kind": "access-point",
                            "label": "AP-West",
                            "status": "healthy",
                            "channel": 1,
                            "clients": 9,
                            "position": {"x": 72, "y": 38},
                        },
                        "client-17": {
                            "id": "client-17",
                            "kind": "client",
                            "label": "Client-17",
                            "status": "unstable",
                            "position": {"x": 35, "y": 74},
                        },
                        "sensor-a": {
                            "id": "sensor-a",
                            "kind": "sensor",
                            "label": "Spectrum Sensor",
                            "status": "online",
                            "position": {"x": 54, "y": 70},
                        },
                    },
                    "relations": [
                        {
                            "source": "client-17",
                            "target": "ap-east",
                            "kind": "associated",
                            "status": "unstable",
                        }
                    ],
                    "spectrum": {
                        "visible": False,
                        # Measurements are evidence, not initial public state.
                        # Keep the collection empty until the learner performs
                        # the scan so raw-state/API access cannot bypass the
                        # investigation step even when the view is hidden.
                        "channels": [],
                    },
                    "service": {
                        "packetLoss": 38,
                        "latencyMs": 184,
                        "verified": False,
                    },
                    "investigation": {
                        "topologyInspected": False,
                        "spectrumScanned": False,
                        "clientInspected": False,
                        "hypothesis": None,
                        "remediation": None,
                    },
                    "timeline": [
                        {
                            "turn": 0,
                            "level": "warning",
                            "message": "Client-17 报告高时延和丢包，AP-East 状态降级。",
                        }
                    ],
                },
                "private": {
                    "rootCause": "co-channel-interference",
                    "recommendedChannel": 11,
                },
            },
            "actions": [
                {
                    "id": "inspect-topology",
                    "label": "检查无线拓扑",
                    "description": "确认客户端关联关系和接入点当前状态。",
                    "group": "调查",
                    "maxUses": 2,
                    "effects": [
                        {
                            "op": "set",
                            "path": "/public/investigation/topologyInspected",
                            "value": True,
                        },
                        {
                            "op": "append",
                            "path": "/public/timeline",
                            "value": {
                                "turn": {"$turn": True},
                                "level": "info",
                                "message": "拓扑检查完成：Client-17 当前关联 AP-East。",
                            },
                        },
                    ],
                    "observation": {
                        "message": "Client-17 关联 AP-East；相邻 AP-West 工作正常。",
                    },
                },
                {
                    "id": "scan-spectrum",
                    "label": "扫描频谱",
                    "description": "采集 2.4GHz 信道占用率和噪声。",
                    "group": "调查",
                    "maxUses": 2,
                    "effects": [
                        {
                            "op": "set",
                            "path": "/public/spectrum/visible",
                            "value": True,
                        },
                        {
                            "op": "set",
                            "path": "/public/spectrum/channels",
                            "value": [
                                {"channel": 1, "occupancy": 24, "noise": -91},
                                {"channel": 6, "occupancy": 94, "noise": -62},
                                {"channel": 11, "occupancy": 18, "noise": -93},
                            ],
                        },
                        {
                            "op": "set",
                            "path": "/public/investigation/spectrumScanned",
                            "value": True,
                        },
                        {
                            "op": "append",
                            "path": "/public/timeline",
                            "value": {
                                "turn": {"$turn": True},
                                "level": "info",
                                "message": "频谱扫描显示信道 6 占用率异常。",
                            },
                        },
                    ],
                    "observation": {
                        "message": "信道 6 占用率 94%，噪声 -62 dBm；信道 11 较为空闲。",
                    },
                },
                {
                    "id": "inspect-client",
                    "label": "检查客户端指标",
                    "description": "核对丢包、时延以及关联状态。",
                    "group": "调查",
                    "maxUses": 1,
                    "effects": [
                        {
                            "op": "set",
                            "path": "/public/investigation/clientInspected",
                            "value": True,
                        }
                    ],
                    "observation": {
                        "message": "客户端认证正常，但无线重传率和丢包率持续偏高。",
                    },
                },
                {
                    "id": "form-hypothesis",
                    "label": "提交诊断假设",
                    "description": "根据已观察证据选择最可能的根因。",
                    "group": "分析",
                    "preconditions": [
                        {
                            "path": "/public/investigation/topologyInspected",
                            "operator": "eq",
                            "value": True,
                        },
                        {
                            "path": "/public/investigation/spectrumScanned",
                            "operator": "eq",
                            "value": True,
                        },
                        {
                            "path": "/public/investigation/clientInspected",
                            "operator": "eq",
                            "value": True,
                        },
                    ],
                    "unavailableMessage": "请先检查拓扑、扫描频谱并核对客户端指标。",
                    "parameters": [
                        {
                            "id": "cause",
                            "label": "最可能的根因",
                            "type": "choice",
                            "options": [
                                {
                                    "value": "co-channel-interference",
                                    "label": "同信道干扰",
                                },
                                {
                                    "value": "authentication-failure",
                                    "label": "认证失败",
                                },
                                {
                                    "value": "dhcp-exhaustion",
                                    "label": "地址池耗尽",
                                },
                            ],
                        }
                    ],
                    "effects": [
                        {
                            "op": "set",
                            "path": "/public/investigation/hypothesis",
                            "value": {"$param": "cause"},
                        }
                    ],
                    "branches": [
                        {
                            "when": [
                                {
                                    "parameter": "cause",
                                    "operator": "eq",
                                    "value": "co-channel-interference",
                                }
                            ],
                            "observation": {
                                "message": "假设与当前拓扑、频谱和客户端证据一致。",
                                "level": "success",
                            },
                        },
                        {
                            "when": [
                                {
                                    "parameter": "cause",
                                    "operator": "ne",
                                    "value": "co-channel-interference",
                                }
                            ],
                            "observation": {
                                "message": "该假设无法同时解释高信道占用与正常认证，请继续核对证据。",
                                "level": "warning",
                            },
                        },
                    ],
                    "observation": {"message": "诊断假设已记录。"},
                },
                {
                    "id": "change-channel",
                    "label": "调整 AP-East 信道",
                    "description": "选择新的工作信道并观察服务变化。",
                    "group": "处置",
                    "preconditions": [
                        {
                            "path": "/public/investigation/hypothesis",
                            "operator": "eq",
                            "value": "co-channel-interference",
                        }
                    ],
                    "unavailableMessage": "需要先形成与证据一致的诊断假设。",
                    "parameters": [
                        {
                            "id": "channel",
                            "label": "目标信道",
                            "type": "choice",
                            "options": [
                                {"value": 1, "label": "信道 1"},
                                {"value": 6, "label": "信道 6"},
                                {"value": 11, "label": "信道 11"},
                            ],
                        }
                    ],
                    "effects": [
                        {
                            "op": "set",
                            "path": "/public/entities/ap-east/channel",
                            "value": {"$param": "channel"},
                        },
                        {
                            "op": "set",
                            "path": "/public/investigation/remediation",
                            "value": {"$param": "channel"},
                        },
                    ],
                    "branches": [
                        {
                            "when": [
                                {
                                    "parameter": "channel",
                                    "operator": "eq",
                                    "value": 11,
                                }
                            ],
                            "effects": [
                                {
                                    "op": "set",
                                    "path": "/public/entities/ap-east/status",
                                    "value": "recovering",
                                },
                                {
                                    "op": "set",
                                    "path": "/public/service/packetLoss",
                                    "value": 2,
                                },
                                {
                                    "op": "set",
                                    "path": "/public/service/latencyMs",
                                    "value": 24,
                                },
                            ],
                            "observation": {
                                "message": "AP-East 已切换到信道 11，丢包和时延显著下降。",
                                "level": "success",
                            },
                        },
                        {
                            "when": [
                                {
                                    "parameter": "channel",
                                    "operator": "ne",
                                    "value": 11,
                                }
                            ],
                            "observation": {
                                "message": "信道调整后指标没有恢复，请重新评估信道选择。",
                                "level": "warning",
                            },
                        },
                    ],
                    "observation": {"message": "信道配置已应用。"},
                },
                {
                    "id": "verify-service",
                    "label": "验证业务恢复",
                    "description": "复测客户端丢包、时延和关联稳定性。",
                    "group": "验证",
                    "preconditions": [
                        {
                            "path": "/public/entities/ap-east/channel",
                            "operator": "eq",
                            "value": 11,
                        }
                    ],
                    "unavailableMessage": "当前配置尚不满足恢复验证条件。",
                    "effects": [
                        {
                            "op": "set",
                            "path": "/public/service/verified",
                            "value": True,
                        },
                        {
                            "op": "set",
                            "path": "/public/entities/ap-east/status",
                            "value": "healthy",
                        },
                        {
                            "op": "set",
                            "path": "/public/entities/client-17/status",
                            "value": "healthy",
                        },
                        {
                            "op": "set",
                            "path": "/public/relations/0/status",
                            "value": "stable",
                        },
                        {
                            "op": "append",
                            "path": "/public/timeline",
                            "value": {
                                "turn": {"$turn": True},
                                "level": "success",
                                "message": "复测通过：客户端服务恢复稳定。",
                            },
                        },
                    ],
                    "observation": {
                        "message": "复测通过：丢包 2%，时延 24ms，关联保持稳定。",
                        "level": "success",
                    },
                },
            ],
            "objectives": [
                {
                    "id": "baseline",
                    "label": "建立可复核基线",
                    "description": "完成拓扑和频谱调查。",
                    "weight": 20,
                    "conditions": [
                        {
                            "path": "/public/investigation/topologyInspected",
                            "operator": "eq",
                            "value": True,
                        },
                        {
                            "path": "/public/investigation/spectrumScanned",
                            "operator": "eq",
                            "value": True,
                        },
                        {
                            "path": "/public/investigation/clientInspected",
                            "operator": "eq",
                            "value": True,
                        },
                    ],
                },
                {
                    "id": "diagnosis",
                    "label": "形成正确诊断",
                    "description": "识别同信道干扰。",
                    "weight": 30,
                    "conditions": [
                        {
                            "path": "/public/investigation/hypothesis",
                            "operator": "eq",
                            "value": "co-channel-interference",
                        }
                    ],
                },
                {
                    "id": "remediation",
                    "label": "实施最小安全处置",
                    "description": "把 AP-East 切换到低干扰信道。",
                    "weight": 25,
                    "conditions": [
                        {
                            "path": "/public/entities/ap-east/channel",
                            "operator": "eq",
                            "value": 11,
                        }
                    ],
                },
                {
                    "id": "verification",
                    "label": "验证业务恢复",
                    "description": "确认指标和客户端关联恢复。",
                    "weight": 25,
                    "conditions": [
                        {
                            "path": "/public/service/verified",
                            "operator": "eq",
                            "value": True,
                        }
                    ],
                },
            ],
            "views": [
                {
                    "id": "topology",
                    "type": "topology",
                    "title": "无线拓扑",
                    "entitiesPath": "/public/entities",
                    "relationsPath": "/public/relations",
                },
                {
                    "id": "spectrum",
                    "type": "spectrum",
                    "title": "频谱占用",
                    "path": "/public/spectrum/channels",
                    "visiblePath": "/public/spectrum/visible",
                    "xField": "channel",
                    "yFields": ["occupancy", "noise"],
                    "units": {"occupancy": "%", "noise": "dBm"},
                },
                {
                    "id": "service",
                    "type": "metrics",
                    "title": "业务指标",
                    "metrics": [
                        {
                            "label": "丢包率",
                            "path": "/public/service/packetLoss",
                            "unit": "%",
                        },
                        {
                            "label": "时延",
                            "path": "/public/service/latencyMs",
                            "unit": "ms",
                        },
                        {
                            "label": "恢复验证",
                            "path": "/public/service/verified",
                            "format": "boolean",
                        },
                    ],
                },
                {
                    "id": "timeline",
                    "type": "timeline",
                    "title": "事件时间线",
                    "path": "/public/timeline",
                },
            ],
            "invariants": [
                {
                    "path": "/public/service/packetLoss",
                    "operator": "gte",
                    "value": 0,
                },
                {
                    "path": "/public/service/latencyMs",
                    "operator": "gte",
                    "value": 0,
                },
            ],
            "initialEvents": [{"message": "无线环境已载入，请先建立拓扑和频谱基线。"}],
        }
    )
