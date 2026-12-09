# JIT 退出口入口值恢复分析器

供编译器工程师分析：JIT 代码中途退回解释器时，需要交还的寄存器入口值可能已被覆盖。
本页面对字节寄存器 **A / B / C** 建模，允许编排至多 **12 条**
**复制（`dst ← src`）/ 清零（`dst ← 0`）/ 异或（`dst ^= src`，结果写回左操作数）**
指令；在指令后标记若干**退出点**并指定该处需要哪个寄存器的**入口值**。

恢复手段（全局约束）：

- 快照策略：**禁用快照**，或在入口留存 **A / B / C 中恰好一个**寄存器的值，所有退出点共用；
- 恢复式可直接取**退出点现场寄存器**或**快照**的值；
- 勾选「允许异或」后，还可把池中**两个值按位异或一次**。

页面给出：

- 求解出的**快照选择**（自动在 禁用/A/B/C 中选第一个可行策略，也可强制指定）；
- 每个退出点的**恢复式**（带掩码等式与候选枚举），或**无解**时逐策略给出阻塞退出点与全部非法表达式；
- 每份结果附带一个**自包含、无 Require、无公理**的 Coq 证书 `bailout_recovery_certificate.v`，
  可下载后用任意 Coq 8.12+ 执行 `coqc bailout_recovery_certificate.v` 独立校验
  （末尾 `Print Assumptions` 输出 `Closed under the global context`）；
- Docker 镜像内置 Coq 8.16，页面会在分析后自动调用 `coqc` 校验并显示结果。

## 快速开始（Docker Compose，推荐）

```bash
docker compose up --build
# 打开 http://localhost:8080
```

镜像基于 `python:3.11-slim-bookworm`，通过 apt 安装 Debian 的 `coq` 包；
Web 服务仅使用 Python 标准库，无 pip 依赖。

## 本地运行

```bash
python3 app/server.py            # 默认 0.0.0.0:8080，可用 HOST/PORT 环境变量调整
# 若本机装有 coqc（或解压的 Coq），设置 COQC 指向可执行文件即可启用页面内自动校验：
COQC=/path/to/coqc python3 app/server.py
```

打开 http://localhost:8080 。

## 测试

```bash
python3 -m unittest discover -s tests -v
# 若有 coqc，证书测试会实际编译全部预设与边界用例的 Coq 证书：
COQC=$(which coqc) CERT_OUT_DIR=/tmp/certs python3 -m unittest tests.test_coq_certs -v
```

## HTTP API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/health` | 服务与 coqc 可用性、版本、上限 |
| `GET` | `/api/examples` | 内置示例场景 |
| `POST` | `/api/analyze` | 提交问题，返回求解结果与 Coq 源码 |
| `POST` | `/api/verify-coq` | `{ "source": "<.v 源码>" }`，用 coqc 编译并返回报告 |

`POST /api/analyze` 请求体示例：

```json
{
  "allow_xor": true,
  "snapshot_policy": "auto",
  "instructions": [
    { "type": "xor", "dst": "A", "src": "B" },
    { "type": "copy", "dst": "C", "src": "A" },
    { "type": "zero", "dst": "A" }
  ],
  "exits": [
    { "after": 3, "reg": "A" },
    { "after": 2, "reg": "C" }
  ]
}
```

`snapshot_policy` 取值：`auto`（依次尝试 off/A/B/C）、`off`、`A`、`B`、`C`。
`after` 为「第几条指令之后」，`0` 表示入口处（第 0 条之前）。

## 形式化与证明思路

- 字节 = 8 个布尔位；所有指令只整字节搬运/异或，因此任意程序点的值都是三个入口字节的
  某个 GF(2)³ 线性组合。掩码是 3 位系数，掩码运算即按位 XOR。
- 求解器枚举每个快照模式下、每个退出点的有限恢复文法
  （池大小 3 或 4；直接取值 3/4 个 + 两两异或至多 6 个），检查目标单位掩码是否可达。
- Coq 证书（`app/coqgen.py` 生成）包含：
  1. 字节/掩码代数与 `den1` 指称，以及 `den1_mxor` 等有限情形证明；
  2. 指令的掩码语义 `mrun` 与字节语义 `brun`，以及归纳仿真引理 `run_sim`，
     把证书中的掩码计算与真实指令执行连接起来；
  3. 恢复表达式求值器及其指称引理 `evalRB_denote`；
  4. **有解**：逐退出点证明 `rec_i a b c = <目标入口字节>` 对任意 `a b c : Byte` 成立，
     并合并为 `solution_covers_all_exits`；
  5. **无解**：对每种允许的快照模式，在其阻塞退出点生成候选文法的归纳枚举谓词，
     逐条证明候选掩码 ≠ 目标掩码（`vm_compute` + `congruence`）；
     再用 `mask_sep`（不同掩码必存在可区分的入口字节，附具体见证）推出
     任何合法选择都在某个退出点对某组入口字节失败，合并为
     `no_plan_under_given_restrictions`。

所有证明均以 `Qed` 结束，不声明 `Axiom/Parameter/Conjecture`，不 `Require` 任何库，
因此可被独立 Coq 校验且无额外公理。

## 目录结构

```
app/
  server.py       # 标准库 HTTP 服务与 API
  solver.py       # 掩码模拟、文法枚举、可行性求解
  coqgen.py       # Coq 证书生成器（prelude + 实例/证明）
  coqcheck.py     # 调用 coqc 校验生成的证书
  examples.py     # 内置示例
  static/         # index.html / app.js / styles.css / favicon.svg
tests/
  test_solver.py
  test_coq_certs.py
Dockerfile
docker-compose.yml
```
