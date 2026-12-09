"""JIT bailout entry-value recovery — core solver.

Formal model
------------
Each byte register A/B/C holds an arbitrary 8-bit value.  All supported
instructions (copy, zero, bitwise XOR with the result written back to the
left operand) only move whole bytes and XOR whole bytes; there is no
bit-level mixing.  Therefore every register value at every program point is
an XOR of a subset of the three *entry* bytes.

A mask is a 3-bit value: bit i set means "the value contains entry register
i's byte" (bit 0 = A, bit 1 = B, bit 2 = C).  Mask addition is XOR.  Equality
of masks is exactly the condition under which two recovery expressions are
equal for *all* entry bytes (the Coq certificate proves both directions for
the finite grammar used here).

The solver enumerates, for every globally allowed snapshot mode
(disabled / retain A / retain B / retain C), the finite grammar of recovery
expressions at each exit (one pool value, or — when enabled — XOR of two
distinct pool values) and checks whether every exit's required entry
register can be recovered.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

REGISTERS = ("A", "B", "C")
RINDEX = {"A": 0, "B": 1, "C": 2}
# Unit masks: entry A / B / C respectively.
UNIT_MASK = (1, 2, 4)

MAX_INSTRUCTIONS = 12
MAX_EXITS = 64

INSTR_TYPES = ("copy", "zero", "xor")
SNAPSHOT_POLICIES = ("auto", "off", "A", "B", "C")

# Pool slot constructors used by the generated Coq development.
SLOT_COQ = ("PA", "PB", "PC", "PS")


class AnalysisInputError(ValueError):
    """Raised when the submitted problem is invalid."""


# ---------------------------------------------------------------------------
# Validation / normalization
# ---------------------------------------------------------------------------

def _as_register(value: Any, where: str) -> str:
    if not isinstance(value, str) or value not in RINDEX:
        raise AnalysisInputError(f"{where} 必须是 A、B、C 之一，收到：{value!r}")
    return value


def normalize_problem(payload: Any) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise AnalysisInputError("请求体必须是 JSON 对象")

    raw_instructions = payload.get("instructions", [])
    if not isinstance(raw_instructions, list):
        raise AnalysisInputError("instructions 必须是数组")
    if len(raw_instructions) > MAX_INSTRUCTIONS:
        raise AnalysisInputError(f"指令最多 {MAX_INSTRUCTIONS} 条，当前 {len(raw_instructions)} 条")

    instructions: List[Dict[str, Optional[str]]] = []
    for i, raw in enumerate(raw_instructions):
        where = f"第 {i + 1} 条指令"
        if not isinstance(raw, dict):
            raise AnalysisInputError(f"{where} 必须是对象")
        itype = raw.get("type")
        if itype not in INSTR_TYPES:
            raise AnalysisInputError(f"{where} 类型必须是 copy / zero / xor，收到：{itype!r}")
        dst = _as_register(raw.get("dst"), f"{where} 的左操作数（目的寄存器）")
        ins: Dict[str, Optional[str]] = {"type": itype, "dst": dst, "src": None}
        if itype in ("copy", "xor"):
            ins["src"] = _as_register(raw.get("src"), f"{where} 的右操作数（源寄存器）")
        instructions.append(ins)

    raw_exits = payload.get("exits", [])
    if not isinstance(raw_exits, list):
        raise AnalysisInputError("exits 必须是数组")
    if len(raw_exits) > MAX_EXITS:
        raise AnalysisInputError(f"退出点最多 {MAX_EXITS} 个，当前 {len(raw_exits)} 个")

    n = len(instructions)
    exits: List[Dict[str, Any]] = []
    for j, raw in enumerate(raw_exits):
        where = f"第 {j + 1} 个退出点"
        if not isinstance(raw, dict):
            raise AnalysisInputError(f"{where} 必须是对象")
        after = raw.get("after", n)
        if isinstance(after, bool) or not isinstance(after, int):
            raise AnalysisInputError(f"{where} 的 after 必须是 0..{n} 的整数")
        if after < 0 or after > n:
            raise AnalysisInputError(f"{where} 标记在第 {after} 条指令后，但程序只有 {n} 条指令")
        reg = _as_register(raw.get("reg"), f"{where} 需要的入口寄存器")
        exits.append({"after": after, "reg": reg})

    allow_xor = bool(payload.get("allow_xor", True))
    policy = payload.get("snapshot_policy", "auto")
    if policy not in SNAPSHOT_POLICIES:
        policy = "auto"

    return {
        "instructions": instructions,
        "exits": exits,
        "allow_xor": allow_xor,
        "snapshot_policy": policy,
    }


# ---------------------------------------------------------------------------
# Mask-level simulation
# ---------------------------------------------------------------------------

def simulate(instructions: List[Dict[str, Optional[str]]]) -> List[tuple]:
    """Return mask files after each prefix; states[0] is the entry state."""
    masks = [UNIT_MASK[0], UNIT_MASK[1], UNIT_MASK[2]]  # A, B, C entry units
    states: List[tuple] = [tuple(masks)]
    for ins in instructions:
        dst_i = RINDEX[ins["dst"]]  # type: ignore[arg-type]
        itype = ins["type"]
        if itype == "copy":
            src_i = RINDEX[ins["src"]]  # type: ignore[arg-type]
            masks[dst_i] = masks[src_i]
        elif itype == "zero":
            masks[dst_i] = 0
        else:  # xor: dst ^= src, result written back to the left operand
            src_i = RINDEX[ins["src"]]  # type: ignore[arg-type]
            masks[dst_i] = masks[dst_i] ^ masks[src_i]
        states.append((masks[0], masks[1], masks[2]))
    return states


def mask_entry_regs(mask: int) -> List[str]:
    return [REGISTERS[i] for i in range(3) if mask & (1 << i)]


def mask_formula(mask: int, entry_suffix: str = "₀") -> str:
    """Human-readable XOR-of-entry-registers form of a mask."""
    regs = mask_entry_regs(mask)
    if not regs:
        return "0"
    return " ⊕ ".join(f"{r}{entry_suffix}" for r in regs)


def mask_binary(mask: int) -> str:
    return f"{mask:03b}"


# ---------------------------------------------------------------------------
# Recovery grammar
# ---------------------------------------------------------------------------

def build_pool(states: List[tuple], exit_spec: Dict[str, Any],
               snapshot: Optional[str]) -> List[Dict[str, Any]]:
    """Pool of values readable at one exit.

    Slots 0..2 are the live registers A/B/C at the exit position; slot 3 is
    the entry snapshot of `snapshot` when a snapshot mode is active.
    """
    after = exit_spec["after"]
    mf = states[after]
    pool: List[Dict[str, Any]] = [
        {"index": 0, "coq_slot": "PA", "kind": "live", "reg": "A",
         "after": after, "mask": mf[0]},
        {"index": 1, "coq_slot": "PB", "kind": "live", "reg": "B",
         "after": after, "mask": mf[1]},
        {"index": 2, "coq_slot": "PC", "kind": "live", "reg": "C",
         "after": after, "mask": mf[2]},
    ]
    if snapshot is not None:
        pool.append({
            "index": 3, "coq_slot": "PS", "kind": "snapshot",
            "reg": snapshot, "after": 0,
            "mask": UNIT_MASK[RINDEX[snapshot]],
        })
    return pool


def slot_display(slot: Dict[str, Any]) -> str:
    if slot["kind"] == "live":
        return f"现场 {slot['reg']}[{slot['after']}]"
    return f"入口快照 {slot['reg']}"


def expr_display(expr: Dict[str, Any], pool: List[Dict[str, Any]]) -> str:
    if expr["kind"] == "one":
        return slot_display(pool[expr["slots"][0]])
    return " ⊕ ".join(slot_display(pool[i]) for i in expr["slots"])


def enumerate_candidates(pool: List[Dict[str, Any]], allow_xor: bool) -> List[Dict[str, Any]]:
    """All allowed recovery expressions with their resulting mask."""
    candidates: List[Dict[str, Any]] = []
    for slot in pool:
        candidates.append({
            "kind": "one",
            "slots": [slot["index"]],
            "coq": f"ROne {slot['coq_slot']}",
            "mask": slot["mask"],
        })
    if allow_xor:
        for i in range(len(pool)):
            for j in range(i + 1, len(pool)):
                mi = pool[i]["mask"] ^ pool[j]["mask"]
                candidates.append({
                    "kind": "xor",
                    "slots": [pool[i]["index"], pool[j]["index"]],
                    "coq": f"RXor {pool[i]['coq_slot']} {pool[j]['coq_slot']}",
                    "mask": mi,
                })
    for c in candidates:
        c["display"] = expr_display(c, pool)
        c["formula"] = _expr_formula(c, pool)
    return candidates


def _expr_formula(expr: Dict[str, Any], pool: List[Dict[str, Any]]) -> str:
    """Compact mathematical notation using A[k]/B[k]/C[k] and S_r."""
    def atom(i: int) -> str:
        s = pool[i]
        if s["kind"] == "live":
            return f"{s['reg']}[{s['after']}]"
        return f"S_{s['reg']}"
    if expr["kind"] == "one":
        return atom(expr["slots"][0])
    return "(" + " ⊕ ".join(atom(i) for i in expr["slots"]) + ")"


# ---------------------------------------------------------------------------
# Solving
# ---------------------------------------------------------------------------

def solve_mode(problem: Dict[str, Any], states: List[tuple],
               snapshot: Optional[str]) -> Dict[str, Any]:
    exit_results: List[Dict[str, Any]] = []
    for ei, ex in enumerate(problem["exits"]):
        pool = build_pool(states, ex, snapshot)
        candidates = enumerate_candidates(pool, problem["allow_xor"])
        target_mask = UNIT_MASK[RINDEX[ex["reg"]]]
        matches = [c for c in candidates if c["mask"] == target_mask]
        chosen = matches[0] if matches else None
        exit_results.append({
            "exit_index": ei,
            "after": ex["after"],
            "target_reg": ex["reg"],
            "target_mask": target_mask,
            "target_formula": mask_formula(target_mask),
            "pool": pool,
            "candidates": candidates,
            "matches": matches,
            "chosen": chosen,
            "feasible": chosen is not None,
        })
    feasible = all(e["feasible"] for e in exit_results)
    blocking = next((e["exit_index"] for e in exit_results if not e["feasible"]), None)
    return {
        "snapshot": snapshot,  # None == snapshot disabled
        "feasible": feasible,
        "exits": exit_results,
        "blocking_exit": blocking,
    }


def snapshot_modes(policy: str) -> List[Optional[str]]:
    if policy == "auto":
        return [None, "A", "B", "C"]
    if policy == "off":
        return [None]
    return [policy]


def analyze(payload: Any) -> Dict[str, Any]:
    """Validate and solve. Returns a JSON-serializable analysis dict."""
    problem = normalize_problem(payload)
    states = simulate(problem["instructions"])
    modes = [solve_mode(problem, states, snap) for snap in snapshot_modes(problem["snapshot_policy"])]
    solution = next((m for m in modes if m["feasible"]), None)
    return {
        "problem": problem,
        "states": [list(s) for s in states],
        "modes": modes,
        "solution": solution,
        "solvable": solution is not None,
    }


# ---------------------------------------------------------------------------
# Small helpers used by the UI / proof generator
# ---------------------------------------------------------------------------

def instruction_text(ins: Dict[str, Optional[str]]) -> str:
    if ins["type"] == "copy":
        return f"{ins['dst']} ← {ins['src']}"
    if ins["type"] == "zero":
        return f"{ins['dst']} ← 0"
    return f"{ins['dst']} ^= {ins['src']}"


def scenario_summary(result: Dict[str, Any]) -> str:
    p = result["problem"]
    if result["solvable"]:
        sol = result["solution"]
        snap = "禁用快照" if sol["snapshot"] is None else f"入口留存 {sol['snapshot']}"
        return f"有解：{snap}；{len(p['exits'])} 个退出点均有恢复式。"
    blockers = []
    for m in result["modes"]:
        be = m["blocking_exit"]
        if be is not None:
            ex = m["exits"][be]
            snap = "禁用快照" if m["snapshot"] is None else f"快照 {m['snapshot']}"
            blockers.append(f"{snap} 在退出点 #{be + 1}（第 {ex['after']} 条后需要 {ex['target_reg']}₀）")
    return "无解：" + "；".join(blockers) + "。"
