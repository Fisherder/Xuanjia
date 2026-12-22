"""Domain-specific simulation lab builders."""

import copy

from .simulation_core import (
    DOMAIN_LAB_BLUEPRINTS,
    DOMAIN_SCENARIO_PRESETS,
    SCENARIO_VERSION,
    prepare_scenario,
)

def _domain_lab_entities(profile, blueprint):
    entities = copy.deepcopy(profile["entities"])
    for entity_id, details in (blueprint.get("entityDetails") or {}).items():
        entities.setdefault(entity_id, {"id": entity_id}).update(copy.deepcopy(details))
    entities.update(copy.deepcopy(blueprint.get("extraEntities") or {}))
    return entities


def _domain_probe_success_effects(probe):
    finding_path = f"/public/investigation/findings/{probe['id']}"
    only_first_success = [
        {
            "path": finding_path,
            "operator": "ne",
            "value": True,
        }
    ]
    effects = [
        {
            "op": "increment",
            "path": "/public/investigation/evidenceCount",
            "value": 1,
            "when": copy.deepcopy(only_first_success),
        },
        {
            "op": "increment",
            "path": "/public/metrics/evidenceConfidence",
            "value": int(probe.get("confidenceGain") or 20),
            "when": copy.deepcopy(only_first_success),
        },
        {
            "op": "append",
            "path": "/public/evidence",
            "value": copy.deepcopy(probe["evidence"]),
            "maxItems": 40,
            "when": copy.deepcopy(only_first_success),
        },
        {
            "op": "append",
            "path": "/public/timeline",
            "value": {
                "turn": {"$turn": True},
                "level": "info",
                "category": "evidence",
                "message": f"{probe['label']}：获得一项可复核证据。",
            },
            "maxItems": 80,
            "when": copy.deepcopy(only_first_success),
        },
        {
            "op": "set",
            "path": finding_path,
            "value": True,
        },
        {
            "op": "set",
            "path": "/public/investigation/phase",
            "value": "证据研判",
        },
        {
            "op": "set",
            "path": "/public/investigation/currentTask",
            "value": probe.get("nextTask")
            or "比较新证据对各候选根因的支持与冲突。",
        },
    ]
    effects.extend(copy.deepcopy(probe.get("stateEffects") or []))
    return effects


def _domain_probe_action(probe):
    action = {
        "id": probe["id"],
        "label": probe["label"],
        "description": probe["description"],
        "group": "取证实验",
        "tool": probe.get("tool") or "调查工具",
        "riskLabel": probe.get("riskLabel") or "低风险",
        "riskTone": probe.get("riskTone") or "safe",
        "turnCost": 1,
        "expectedResult": probe.get("expectedResult") or "",
        "learningGoal": probe.get("learningGoal") or "",
        "maxUses": int(probe.get("maxUses") or 1),
        "preconditions": copy.deepcopy(probe.get("preconditions") or []),
        "unavailableMessage": probe.get("unavailableMessage")
        or "当前状态不足以执行该实验。",
        "parameters": copy.deepcopy(probe.get("parameters") or []),
    }
    success_when = copy.deepcopy(probe.get("successWhen") or [])
    if success_when:
        action["effects"] = [
            {
                "op": "set",
                "path": "/public/investigation/currentTask",
                "value": probe.get("failureObservation")
                or "本次实验参数没有产生可解释证据，请根据反馈调整。",
            },
            {
                "op": "append",
                "path": "/public/timeline",
                "value": {
                    "turn": {"$turn": True},
                    "level": "warning",
                    "category": "experiment",
                    "message": f"{probe['label']}：完成一次参数化实验。",
                },
                "maxItems": 80,
            },
        ]
        action["branches"] = [
            {
                "when": success_when,
                "effects": _domain_probe_success_effects(probe),
                "observation": {
                    "message": probe["observation"],
                    "level": "success",
                },
            }
        ]
        action["observation"] = {
            "message": probe.get("failureObservation")
            or "本次参数未产生可用于判断的证据，请调整后重试。",
            "level": "warning",
        }
    else:
        action["effects"] = _domain_probe_success_effects(probe)
        action["observation"] = {
            "message": probe["observation"],
            "level": "success",
        }
    return action


def default_domain_scenario(preset, *, title="", description=""):
    preset = str(preset).upper()
    profile = DOMAIN_SCENARIO_PRESETS[preset]
    blueprint = DOMAIN_LAB_BLUEPRINTS[preset]
    correct_cause = profile["correctCause"]
    correct_remediation = profile["correctRemediation"]
    evidence_target = int(blueprint.get("evidenceTarget") or 3)
    required_finding = str(blueprint["requiredFinding"])
    required_finding_path = (
        f"/public/investigation/findings/{required_finding}"
    )
    probe_actions = [
        _domain_probe_action(probe) for probe in blueprint.get("probes") or []
    ]
    findings = {
        probe["id"]: False for probe in blueprint.get("probes") or []
    }
    hypothesis_action = {
        "id": "form-hypothesis",
        "label": "提交可证伪根因假设",
        "description": "选择最能同时解释已见证据、且能被后续观测推翻的根因。",
        "group": "分析决策",
        "tool": "证据—假设矩阵",
        "riskLabel": "消耗 1 回合",
        "riskTone": "safe",
        "turnCost": 1,
        "expectedResult": "系统会指出该假设与当前证据是一致、不充分还是冲突。",
        "learningGoal": "用证据区分竞争性解释，而不是猜测标准答案。",
        "maxUses": 5,
        "preconditions": [
            {
                "path": "/public/investigation/evidenceCount",
                "operator": "gte",
                "value": 2,
            }
        ],
        "unavailableMessage": "至少需要两项独立证据才能提交可证伪假设；请自由选择调查工具。",
        "parameters": [
            {
                "id": "cause",
                "label": "当前最可能根因",
                "type": "choice",
                "options": copy.deepcopy(profile["causeOptions"]),
            },
            {
                "id": "rationale",
                "label": "证据依据与可排除解释",
                "type": "text",
                "placeholder": "引用至少两项证据，说明它们如何共同支持该根因，并指出一个被削弱的竞争性解释。",
                "maxLength": 800,
            },
        ],
        "effects": [
            {
                "op": "set",
                "path": "/public/investigation/hypothesis",
                "value": {"$param": "cause"},
            },
            {
                "op": "set",
                "path": "/public/investigation/lastDecision",
                "value": "已提交根因假设",
            },
            {
                "op": "append",
                "path": "/public/timeline",
                "value": {
                    "turn": {"$turn": True},
                    "level": "info",
                    "category": "analysis",
                    "message": "已提交一项根因假设并与现有证据进行一致性检查。",
                },
                "maxItems": 80,
            },
        ],
        "branches": [
            {
                "when": [
                    {
                        "parameter": "cause",
                        "operator": "eq",
                        "value": correct_cause,
                    }
                ],
                "effects": [
                    {
                        "op": "set",
                        "path": "/public/investigation/hypothesisStatus",
                        "value": "provisional",
                    },
                    {
                        "op": "set",
                        "path": "/public/investigation/phase",
                        "value": "证据研判",
                    },
                    {
                        "op": "set",
                        "path": "/public/investigation/currentTask",
                        "value": "假设方向合理，但证据覆盖仍不足；补充关键证据后重新检验。",
                    },
                    {
                        "op": "set",
                        "path": "/public/metrics/evidenceConfidence",
                        "value": 60,
                    },
                ],
                "observation": {
                    "message": "该假设能够解释已有证据，但证据来源或关键观测仍不足，因此只能标记为“暂定”，不能进入处置。",
                    "level": "warning",
                },
            },
            {
                "when": [
                    {
                        "parameter": "cause",
                        "operator": "eq",
                        "value": correct_cause,
                    },
                    {
                        "path": "/public/investigation/evidenceCount",
                        "operator": "gte",
                        "value": evidence_target,
                    },
                    {
                        "path": required_finding_path,
                        "operator": "eq",
                        "value": True,
                    },
                ],
                "effects": [
                    {
                        "op": "set",
                        "path": "/public/investigation/hypothesisStatus",
                        "value": "supported",
                    },
                    {
                        "op": "set",
                        "path": "/public/investigation/phase",
                        "value": "处置决策",
                    },
                    {
                        "op": "set",
                        "path": "/public/investigation/currentTask",
                        "value": "诊断已由多源证据支持；比较处置的安全风险与业务连续性代价。",
                    },
                    {
                        "op": "set",
                        "path": "/public/metrics/evidenceConfidence",
                        "value": 88,
                    },
                    {
                        "op": "append",
                        "path": "/public/timeline",
                        "value": {
                            "turn": {"$turn": True},
                            "level": "success",
                            "category": "analysis",
                            "message": "根因假设通过多源证据一致性检查。",
                        },
                        "maxItems": 80,
                    },
                ],
                "observation": {
                    "message": profile["evidenceObservation"]
                    + " 该假设已由足够的独立证据支持，可以进入处置决策。",
                    "level": "success",
                },
            },
            {
                "when": [
                    {
                        "parameter": "cause",
                        "operator": "ne",
                        "value": correct_cause,
                    }
                ],
                "effects": [
                    {
                        "op": "set",
                        "path": "/public/investigation/hypothesisStatus",
                        "value": "conflicted",
                    },
                    {
                        "op": "set",
                        "path": "/public/investigation/phase",
                        "value": "证据研判",
                    },
                    {
                        "op": "set",
                        "path": "/public/investigation/currentTask",
                        "value": "当前假设与至少一项证据冲突；检查它无法解释的观测并选择更有区分力的工具。",
                    },
                    {
                        "op": "set",
                        "path": "/public/metrics/evidenceConfidence",
                        "value": 35,
                    },
                    {
                        "op": "append",
                        "path": "/public/timeline",
                        "value": {
                            "turn": {"$turn": True},
                            "level": "warning",
                            "category": "analysis",
                            "message": "根因假设与交叉证据存在无法解释的冲突。",
                        },
                        "maxItems": 80,
                    },
                ],
                "observation": {
                    "message": "该假设不能同时解释当前交叉证据。它不是立即判错结束，而是一次可修正的研判：请找出冲突证据后重新取证或提交新假设。",
                    "level": "warning",
                },
            },
        ],
        "observation": {"message": "根因假设已记录。"},
    }
    remediation_effects = [
        {
            "op": "set",
            "path": "/public/metrics/risk",
            "value": 18,
        },
        {
            "op": "set",
            "path": "/public/metrics/serviceStatus",
            "value": "recovering",
        },
        {
            "op": "set",
            "path": "/public/metrics/operationalImpact",
            "value": 12,
        },
        {
            "op": "set",
            "path": "/public/investigation/containmentStatus",
            "value": "effective",
        },
        {
            "op": "set",
            "path": "/public/investigation/phase",
            "value": "独立验证",
        },
        {
            "op": "set",
            "path": "/public/investigation/currentTask",
            "value": "处置已生效但尚未验收；使用独立数据与业务检查验证是否真正恢复。",
        },
    ]
    remediation_effects.extend(
        copy.deepcopy(blueprint.get("remediationEffects") or [])
    )
    remediation_effects.append(
        {
            "op": "append",
            "path": "/public/timeline",
            "value": {
                "turn": {"$turn": True},
                "level": "success",
                "category": "response",
                "message": "最小安全处置已实施，系统进入独立验证阶段。",
            },
            "maxItems": 80,
        }
    )
    remediation_action = {
        "id": "apply-remediation",
        "label": "选择并实施响应策略",
        "description": "比较风险降低、证据保全、业务连续性和可回退性后再执行。",
        "group": "响应处置",
        "tool": "响应编排",
        "riskLabel": "会改变运行状态",
        "riskTone": "danger",
        "turnCost": 1,
        "expectedResult": "拓扑和服务指标会立即反映所选处置的真实代价。",
        "learningGoal": "安全处置不仅要降低威胁，还要控制业务与安全副作用。",
        "maxUses": 3,
        "preconditions": [
            {
                "path": "/public/investigation/hypothesisStatus",
                "operator": "eq",
                "value": "supported",
            }
        ],
        "unavailableMessage": "处置会改变运行状态，必须先形成由足够多源证据支持的诊断。",
        "parameters": [
            {
                "id": "strategy",
                "label": "响应策略",
                "type": "choice",
                "options": copy.deepcopy(profile["remediationOptions"]),
            },
            {
                "id": "safetyPlan",
                "label": "安全检查点与回退条件",
                "type": "text",
                "placeholder": "写明处置前要保留的证据/业务，以及出现什么副作用时回退。",
                "maxLength": 800,
            },
        ],
        "effects": [
            {
                "op": "set",
                "path": "/public/investigation/remediation",
                "value": {"$param": "strategy"},
            },
            {
                "op": "set",
                "path": "/public/investigation/lastDecision",
                "value": "已实施响应策略",
            },
        ],
        "branches": [
            {
                "when": [
                    {
                        "parameter": "strategy",
                        "operator": "eq",
                        "value": correct_remediation,
                    }
                ],
                "effects": remediation_effects,
                "observation": {
                    "message": profile["remediationObservation"]
                    + " 当前状态仅表示“处置生效”，仍需独立复测才能完成。",
                    "level": "success",
                },
            },
            {
                "when": [
                    {
                        "parameter": "strategy",
                        "operator": "ne",
                        "value": correct_remediation,
                    }
                ],
                "effects": [
                    {
                        "op": "set",
                        "path": "/public/metrics/risk",
                        "value": int(blueprint.get("wrongRisk") or 98),
                    },
                    {
                        "op": "set",
                        "path": "/public/metrics/serviceStatus",
                        "value": blueprint.get("wrongService")
                        or "business-at-risk",
                    },
                    {
                        "op": "set",
                        "path": "/public/metrics/operationalImpact",
                        "value": 78,
                    },
                    {
                        "op": "set",
                        "path": "/public/investigation/containmentStatus",
                        "value": "ineffective",
                    },
                    {
                        "op": "set",
                        "path": "/public/investigation/phase",
                        "value": "处置决策",
                    },
                    {
                        "op": "set",
                        "path": "/public/investigation/currentTask",
                        "value": "该处置造成较高业务或安全副作用，且没有关闭根因路径；请比较可回退的最小处置。",
                    },
                    {
                        "op": "append",
                        "path": "/public/timeline",
                        "value": {
                            "turn": {"$turn": True},
                            "level": "warning",
                            "category": "response",
                            "message": "所选处置未关闭根因路径，并造成明显运行代价；允许重新决策。",
                        },
                        "maxItems": 80,
                    },
                ],
                "observation": {
                    "message": "该处置没有同时满足根因隔离、业务连续性和可回退性要求。系统保留后果供你观察，但允许基于反馈重新选择。",
                    "level": "warning",
                },
            },
        ],
        "observation": {"message": "响应策略已执行。"},
    }
    verification_effects = [
        {
            "op": "set",
            "path": "/public/metrics/risk",
            "value": 5,
        },
        {
            "op": "set",
            "path": "/public/metrics/serviceStatus",
            "value": "healthy",
        },
        {
            "op": "set",
            "path": "/public/metrics/evidenceConfidence",
            "value": 100,
        },
        {
            "op": "set",
            "path": "/public/metrics/verified",
            "value": True,
        },
        {
            "op": "set",
            "path": "/public/incident/status",
            "value": "resolved",
        },
        {
            "op": "set",
            "path": "/public/investigation/containmentStatus",
            "value": "verified",
        },
        {
            "op": "set",
            "path": "/public/investigation/phase",
            "value": "完成",
        },
        {
            "op": "set",
            "path": "/public/investigation/currentTask",
            "value": "独立复测已通过；可在时间线中复盘证据、判断和处置后果。",
        },
        {
            "op": "append",
            "path": "/public/evidence",
            "value": copy.deepcopy(blueprint["verificationEvidence"]),
            "maxItems": 40,
        },
    ]
    verification_effects.extend(
        copy.deepcopy(blueprint.get("verificationEffects") or [])
    )
    verification_effects.append(
        {
            "op": "append",
            "path": "/public/timeline",
            "value": {
                "turn": {"$turn": True},
                "level": "success",
                "category": "verification",
                "message": "独立复测通过：根因路径关闭、业务恢复且没有引入新的高风险。",
            },
            "maxItems": 80,
        }
    )
    verification_action = {
        "id": "verify-recovery",
        "label": "运行独立复测并验收",
        "description": "使用未参与原诊断的数据和业务健康检查验证处置结果。",
        "group": "独立验证",
        "tool": "独立复测",
        "riskLabel": "只读验收",
        "riskTone": "safe",
        "turnCost": 1,
        "expectedResult": "同时验证威胁信号消失、业务可用和安全边界完整。",
        "learningGoal": "用独立证据验证处置，避免把“执行成功”误当“问题解决”。",
        "maxUses": 3,
        "preconditions": [
            {
                "path": "/public/investigation/containmentStatus",
                "operator": "eq",
                "value": "effective",
            }
        ],
        "unavailableMessage": "当前还没有可验收的有效处置；先关闭根因路径并保持关键业务。",
        "parameters": [
            {
                "id": "scope",
                "label": "验收范围",
                "type": "choice",
                "options": [
                    {
                        "value": "independent-threat-and-service",
                        "label": "独立数据集 + 威胁信号 + 业务健康 + 安全边界",
                    },
                    {
                        "value": "repeat-original-only",
                        "label": "仅重复原始异常检查",
                    },
                    {
                        "value": "operator-visual-check",
                        "label": "仅由操作员目视确认",
                    },
                ],
            }
        ],
        "effects": [
            {
                "op": "set",
                "path": "/public/investigation/currentTask",
                "value": "当前验收缺少独立数据、业务健康或安全边界检查，不能证明问题已经解决；请扩大复测范围。",
            },
            {
                "op": "append",
                "path": "/public/timeline",
                "value": {
                    "turn": {"$turn": True},
                    "level": "warning",
                    "category": "verification",
                    "message": "验收覆盖不足：执行动作成功不等于风险与业务均已恢复。",
                },
                "maxItems": 80,
            },
        ],
        "branches": [
            {
                "when": [
                    {
                        "parameter": "scope",
                        "operator": "eq",
                        "value": "independent-threat-and-service",
                    }
                ],
                "effects": verification_effects,
                "observation": {
                    "message": profile["verificationObservation"]
                    + " 复测数据来自独立观察窗，场景目标已完成。",
                    "level": "success",
                },
            }
        ],
        "observation": {
            "message": "当前验收方案只能说明动作被执行，不能排除同一测量偏差，也没有确认关键业务与安全边界。请选择完整的独立验收。",
            "level": "warning",
        },
    }
    return prepare_scenario(
        {
            "schemaVersion": SCENARIO_VERSION,
            "title": title or profile["title"],
            "description": description or profile["description"],
            "domain": profile["domain"],
            "version": 2,
            "maxTurns": int(blueprint.get("maxTurns") or 14),
            "completionPolicy": "OBJECTIVES",
            "failurePolicy": "CONTINUE",
            "brief": copy.deepcopy(blueprint["brief"]),
            "phaseModel": [
                {
                    "id": "evidence",
                    "label": "探索与取证",
                    "description": "自由选择工具，形成至少三项独立证据。",
                },
                {
                    "id": "analysis",
                    "label": "证据研判",
                    "description": "比较竞争性解释并提交可证伪假设。",
                },
                {
                    "id": "response",
                    "label": "最小处置",
                    "description": "权衡风险、连续性和可回退性。",
                },
                {
                    "id": "verification",
                    "label": "独立验证",
                    "description": "使用新数据证明风险下降与业务恢复。",
                },
            ],
            "initialState": {
                "public": {
                    "clock": {"tick": 0},
                    "zones": copy.deepcopy(blueprint["zones"]),
                    "entities": _domain_lab_entities(profile, blueprint),
                    "relations": copy.deepcopy(blueprint["relations"]),
                    "incident": {
                        "summary": profile["incident"],
                        "status": "degraded",
                    },
                    "evidence": copy.deepcopy(
                        blueprint.get("initialEvidence") or []
                    ),
                    "metrics": {
                        "risk": profile["initialRisk"],
                        "serviceStatus": "degraded",
                        "evidenceConfidence": 10,
                        "operationalImpact": 0,
                        "verified": False,
                    },
                    "investigation": {
                        "phase": "探索与取证",
                        "currentTask": "阅读任务简报与初始告警，选择最能区分候选根因的调查工具。",
                        "evidenceCount": 0,
                        "evidenceTarget": evidence_target,
                        "findings": findings,
                        "hypothesis": None,
                        "hypothesisStatus": "not-submitted",
                        "remediation": None,
                        "containmentStatus": "not-started",
                        "lastDecision": None,
                    },
                    "timeline": [
                        {
                            "turn": 0,
                            "level": "warning",
                            "category": "incident",
                            "message": profile["incident"],
                        },
                        {
                            "turn": 0,
                            "level": "info",
                            "category": "brief",
                            "message": "初始告警只说明症状，不等于根因；调查工具可自由选择。",
                        },
                    ],
                },
                "private": {
                    "rootCause": correct_cause,
                    "recommendedRemediation": correct_remediation,
                },
            },
            "actions": probe_actions
            + [hypothesis_action, remediation_action, verification_action],
            "objectives": [
                {
                    "id": "evidence",
                    "label": "建立多源证据链",
                    "description": f"获得至少 {evidence_target} 项独立证据，并包含本领域关键判别观测。",
                    "weight": 25,
                    "conditions": [
                        {
                            "path": "/public/investigation/evidenceCount",
                            "operator": "gte",
                            "value": evidence_target,
                        },
                        {
                            "path": required_finding_path,
                            "operator": "eq",
                            "value": True,
                        },
                    ],
                },
                {
                    "id": "diagnosis",
                    "label": "形成受证据支持的诊断",
                    "description": "不是猜中选项，而是让假设通过多源证据一致性检查。",
                    "weight": 30,
                    "conditions": [
                        {
                            "path": "/public/investigation/hypothesisStatus",
                            "operator": "eq",
                            "value": "supported",
                        }
                    ],
                },
                {
                    "id": "remediation",
                    "label": "实施可回退的最小处置",
                    "description": "关闭根因路径，同时保留关键业务与证据。",
                    "weight": 25,
                    "conditions": [
                        {
                            "path": "/public/investigation/containmentStatus",
                            "operator": "in",
                            "value": ["effective", "verified"],
                        }
                    ],
                },
                {
                    "id": "verification",
                    "label": "通过独立复测",
                    "description": "以新证据确认风险下降、业务恢复且未引入新问题。",
                    "weight": 20,
                    "conditions": [
                        {
                            "path": "/public/metrics/verified",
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
                    "title": "动态场景",
                    "zonesPath": "/public/zones",
                    "entitiesPath": "/public/entities",
                    "relationsPath": "/public/relations",
                    "evidencePath": "/public/evidence",
                },
                {
                    "id": "evidence",
                    "type": "table",
                    "title": "证据矩阵",
                    "path": "/public/evidence",
                    "emptyMessage": "尚未获得可复核证据。请从右侧选择一个调查工具；不同工具回答不同问题。",
                    "columns": [
                        {"field": "source", "label": "来源"},
                        {"field": "signal", "label": "信号"},
                        {"field": "value", "label": "观测"},
                        {"field": "interpretation", "label": "能够说明什么"},
                        {"field": "reliability", "label": "可信度"},
                    ],
                },
                {
                    "id": "metrics",
                    "type": "metrics",
                    "title": "当前状态",
                    "metrics": [
                        {
                            "label": profile["riskLabel"],
                            "path": "/public/metrics/risk",
                            "unit": "%",
                        },
                        {
                            "label": "证据置信度",
                            "path": "/public/metrics/evidenceConfidence",
                            "unit": "%",
                        },
                        {
                            "label": "运行影响",
                            "path": "/public/metrics/operationalImpact",
                            "unit": "%",
                        },
                        {
                            "label": "服务状态",
                            "path": "/public/metrics/serviceStatus",
                        },
                        {
                            "label": "独立复测",
                            "path": "/public/metrics/verified",
                            "format": "boolean",
                        },
                    ],
                },
                {
                    "id": "timeline",
                    "type": "timeline",
                    "title": "调查记录",
                    "path": "/public/timeline",
                },
            ],
            "invariants": [
                {
                    "path": "/public/metrics/risk",
                    "operator": "gte",
                    "value": 0,
                },
                {
                    "path": "/public/metrics/risk",
                    "operator": "lte",
                    "value": 100,
                },
                {
                    "path": "/public/metrics/evidenceConfidence",
                    "operator": "gte",
                    "value": 0,
                },
                {
                    "path": "/public/metrics/evidenceConfidence",
                    "operator": "lte",
                    "value": 100,
                },
            ],
            "initialEvents": [
                {
                    "message": "实验已载入：先阅读任务、约束与初始告警，再自行选择取证路径。"
                }
            ],
        }
    )
