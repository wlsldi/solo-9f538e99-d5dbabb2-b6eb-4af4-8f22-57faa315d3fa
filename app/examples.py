"""Built-in scenario presets shown by the analysis page."""

from __future__ import annotations

from typing import Any, Dict, List

SCENARIOS: List[Dict[str, Any]] = [
    {
        "id": "mixed_snapshot",
        "name": "混合恢复：快照 + 现场 + 异或空间",
        "description": (
            "5 条指令覆盖复制/清零/异或；C 的入口值在第 2 条后被覆盖，"
            "自动求解选择在入口留存 C，各退出点分别取快照 C 或现场寄存器。"
        ),
        "payload": {
            "allow_xor": True,
            "snapshot_policy": "auto",
            "instructions": [
                {"type": "xor", "dst": "A", "src": "B"},
                {"type": "copy", "dst": "C", "src": "A"},
                {"type": "xor", "dst": "B", "src": "C"},
                {"type": "zero", "dst": "A"},
                {"type": "xor", "dst": "C", "src": "B"},
            ],
            "exits": [
                {"after": 2, "reg": "C"},
                {"after": 5, "reg": "A"},
                {"after": 5, "reg": "B"},
                {"after": 5, "reg": "C"},
            ],
        },
    },
    {
        "id": "xor_pair",
        "name": "异或一次即可：无需快照",
        "description": (
            "两次异或后，被覆盖的入口值可由两个现场寄存器按位异或一次还原；"
            "禁用快照时仍然有解（勾选允许异或）。"
        ),
        "payload": {
            "allow_xor": True,
            "snapshot_policy": "auto",
            "instructions": [
                {"type": "xor", "dst": "A", "src": "B"},
                {"type": "xor", "dst": "B", "src": "C"},
            ],
            "exits": [
                {"after": 1, "reg": "A"},
                {"after": 2, "reg": "B"},
            ],
        },
    },
    {
        "id": "unsat_zero",
        "name": "无解示例：三寄存器全清零",
        "description": (
            "A/B/C 依次清零后，三个退出点分别索要 A/B/C 的入口值；"
            "无论禁用快照还是只留存任一寄存器，都无法兼顾全部退出点，"
            "证书给出四种快照模式的穷尽不可行证明。"
        ),
        "payload": {
            "allow_xor": True,
            "snapshot_policy": "auto",
            "instructions": [
                {"type": "zero", "dst": "A"},
                {"type": "zero", "dst": "B"},
                {"type": "zero", "dst": "C"},
            ],
            "exits": [
                {"after": 3, "reg": "A"},
                {"after": 3, "reg": "B"},
                {"after": 3, "reg": "C"},
            ],
        },
    },
    {
        "id": "fixed_snapshot_b",
        "name": "指定只留存 B（固定策略）",
        "description": (
            "工程约束规定只能在入口留存 B；该场景下多个退出点的恢复式"
            "都围绕快照 B 与现场值展开，证书只覆盖这一种快照策略。"
        ),
        "payload": {
            "allow_xor": True,
            "snapshot_policy": "B",
            "instructions": [
                {"type": "xor", "dst": "A", "src": "C"},
                {"type": "copy", "dst": "B", "src": "A"},
                {"type": "xor", "dst": "C", "src": "B"},
            ],
            "exits": [
                {"after": 1, "reg": "B"},
                {"after": 3, "reg": "C"},
            ],
        },
    },
]


def get_scenario(scenario_id: str) -> Dict[str, Any] | None:
    for s in SCENARIOS:
        if s["id"] == scenario_id:
            return s
    return None
