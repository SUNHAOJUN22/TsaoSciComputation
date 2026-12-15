# TsaoSciComputation

**把研究问题整理成计算计划，核对关键数值，追溯每个结果的输入与依据。**

[English](README.md) · [快速上手](#快速上手) · [电缆算例](#制定电缆多物理场计算计划) · [接口与公式](docs/scientific-contracts.zh-CN.md) · [智能体用法](SKILL.md) · [验证与交付证据](#验证与交付证据)

![version](https://img.shields.io/badge/version-3.0.4-2563eb)

TsaoSciComputation 面向需要组织仿真、复核结果和传递模型参数的科研人员。只用 Python 标准库，就能从 JSON 文件读取数据、检查热量衡算、制定多物理场计算计划。实际开展外部仿真，还需准备相应求解器、输入文件及运行授权。

## 快速上手

在 Windows 或 Linux 上使用 Python 3.10 及以上版本。打开终端，运行以下命令。已有源码时，在仓库根目录执行最后一行即可。

```bash
git clone https://github.com/SUNHAOJUN22/TsaoSciComputation.git
cd TsaoSciComputation
python -m tsao_computation invoke balance-check --payload examples/cable-fem/heat-balance.json --execute
```

[示例文件](examples/cable-fem/heat-balance.json)描述一段正在升温的电缆。输入功率为 10 W，向外散热 7 W，储能增长率为 3 W，衡算残差为 $10-7-3=0$ W。返回的 JSON 中，`output` 字段如下。

```json
{
  "normalized_residual": 0.0,
  "passed": true,
  "residual": 0.0,
  "tolerance": 1e-08
}
```

**再试一次衡算未通过的情况。** 复制示例文件，将 `outputs` 改成 `6.9`，再把 `--payload` 后的路径换成副本路径。此时残差约为 0.1 W，归一化误差为 0.01。命令可以正常结束，`output.passed` 却会返回 `false`。批量处理时请读取这个字段，同时保留返回的输入与结果 SHA-256 摘要。

三项功率应对应同一控制体、时间区间和单位。储能增加时，`accumulation` 取正值。程序将残差绝对值除以三项绝对值中的最大值，三项均为零时误差定义为零。示例采用无量纲容差，实际工程应根据数据精度另行确定。

![AI 生成的计算任务、受控执行与结果审阅示意图](docs/assets/readme-vnext/hero.zh-CN.svg)

## 制定电缆多物理场计算计划

一个负载周期内，电缆绝缘层的温度、电场与应力如何变化？[电缆有限元算例](examples/cable-fem/contract.json)将这一问题拆成目标物理量、材料参数、边界条件和验证项目。

```bash
python -m tsao_computation validate-contract examples/cable-fem/contract.json --strict
python -m tsao_computation plan examples/cable-fem/contract.json --strict
```

第一条命令检查并返回计算任务书。第二条生成包含九个阶段的 `multiphysics` 计划，选用 `finite-element` 与 `multiphysics` 两类方法。建议先看下表中的字段。

| 输出字段 | 示例给出的内容 | 用于自己的课题时需要补充 |
|---|---|---|
| `ready_for_preflight`、`blockers` | 分别为 `true` 和 `[]`，可以进入运行前检查 | 电缆几何尺寸、负载历程、可追溯的材料参数 |
| `validation_plan` | 电荷与能量衡算、温度实测对照、力学合理性检查 | 网格及时间步长的收敛判据、独立测量数据 |
| `evidence_plan` | 应保存的原始资料、摘要与人工审阅节点 | 网格、材料数据、原始求解器输出和审阅记录 |

计划列出了如何计算和验证，温度分布与电场分布需要运行模型后才能获得。其他研究可从[聚丙烯渗流](examples/pp-percolation)、[挤出流动](examples/extrusion-cfd)、[聚合反应](examples/polymerization-pbe)或[全部十二个算例](examples)开始。

## 跨模型传递物理量与不确定度

向下游模型传递参数时，数值和不确定度应同步换算。以下示例将 **6 °F 的温升**及其 1.8 °F 的标准不确定度换算为开尔文。若处理绝对温度，应使用 `degF` 或 `K`，换算时还要考虑温标零点。

```python
from decimal import Decimal
from tsao_computation import ScientificQuantity

rise = ScientificQuantity(
    value=Decimal("6"),
    unit="delta_degF",
    dimension=(0, 0, 0, 1, 0, 0, 0),
    source_id="example-temperature-rise",
    basis="REFERENCE",
    uncertainty=Decimal("1.8"),
)
kelvin = rise.convert(unit="delta_K", dimension=rise.dimension)
assert kelvin.value == Decimal("3." + "3" * 49)
assert kelvin.uncertainty == Decimal("1")
assert kelvin.source_quantity_digest == rise.digest
print(kelvin.value, kelvin.uncertainty)
```

温升为 $10/3$ K，标准不确定度为 1 K。程序在最后一次除法时舍入，保留 50 位有效十进制数字。[模型交接记录](tsao_computation/contracts/handoff.py)还保存工况、参考态与适用范围。相互独立的标准不确定度可在统一单位后按平方和开方合成，存在相关性时需要引入协方差。

![AI 生成的输运、力学与不确定度参考关系示意图](docs/assets/ai-generated/algorithm.png)

以下命令运行八项[本地基准算例](docs/scientific-contracts.zh-CN.md#参考夹具)，涵盖稳态导热、圆管层流、两类反应器、简谐振子、理想链、平行板电场和电热平衡。

```bash
python -m tsao_computation invoke scientific-benchmarks --execute
```

`output` 中逐项列出参考值、计算值、误差、容差及通过状态。各算例检验固定条件下的数学关系。实际材料模型仍需独立的实验或参考数据验证。

## 选择计算方式

<!-- SUPER_SKILL_ORCHESTRATION:START -->

[能力目录](capability-index/README.md)登记了 164 项能力、27 个适配器和 20 个工作流。[编排模块](docs/orchestration.md)提供 23 类方法和 13 项加速策略，其中可通过 `invoke --execute` 直接调用的本地函数有 7 个。执行 `python -m tsao_computation list invocations`，可通过 `trusted_local_execution` 字段识别这些函数。

| 目的 | 入口 | 使用要点 |
|---|---|---|
| 根据研究问题选方法 | `route` | 采用关键词加权匹配，需复核命中词和候选工作流 |
| 核对一项本地计算 | `invoke` | `--payload` 接收 JSON 文件路径，省略 `--execute` 可以先检查调用计划 |
| 准备外部仿真 | [适配器协议](docs/scientific-contracts.zh-CN.md#执行协议) | 已实现 GROMACS、Quantum ESPRESSO、ORCA 及指定 Python 驱动的命令构建，其他条目需单独实现 |
| 运行已经批准的命令 | [执行模块](tsao_computation/execution/runner.py) | 初始计划默认禁止执行，授权绑定可执行文件、输入文件内容、环境和工作目录 |
| 评估计算加速 | [原生模块](native/README.md)及[性能分析](docs/scientific-contracts.zh-CN.md#性能准入) | 先确认数值等价，再对相同负载计时。探测到设备只说明设备可见 |

<!-- SUPER_SKILL_ORCHESTRATION:END -->

![AI 生成的数值检查、证据留存及独立审阅流程](docs/assets/ai-generated/roadmap.png)

## 外部批准合同

进程正常结束后，求解结果仍可能未收敛。[解析器](tsao_computation/adapters/base.py)分别记录完成与收敛状态。[数值检查](tsao_computation/validation/numerical.py)比较末两个观测值，取绝对容差与相对容差对应阈值中的较大值。判断网格无关性仍需开展网格加密研究。

[科学验收](tsao_computation/validation/acceptance.py)逐项核对执行完成、输出解析、数值收敛、物理验证、不确定度量化、适用范围及证据绑定。最终验收还要求结果文件摘要及针对该摘要的有效独立审批。缺少必要的外部证据时，状态保留为 `EXTERNAL_HOLD`。详见[验收指南](README_ACCEPTANCE.md)和[置信分级](tsao_computation/validation/confidence.py)。

## 验证与交付证据

若要在源码目录外调用，在虚拟环境中执行 `python -m pip install .` 即可。复现仓库测试时，建议用 `python -m venv .venv` 单独建一个干净环境。Linux 使用 `source .venv/bin/activate` 激活，Windows PowerShell 使用 `.\.venv\Scripts\Activate.ps1` 激活。

```bash
python -m pip install --require-hashes --only-binary=:all: -r requirements-ci.txt
python -m pip install --no-index --no-deps --no-build-isolation -e ".[validation,quality,security]"
python scripts/verify_all.py --profile all
python scripts/verify_all.py --profile benchmark
```

`all` 检查代码质量、自动化测试、95% 总覆盖率要求、注册表、数据结构、源码清单、可重复构建以及 wheel 隔离安装。基准测试单独报告本机性能。验证可选的 C++20 接口时，安装 CMake 与编译器，再执行 `python scripts/verify_native_core.py`。详见[完整验证流程](docs/scientific-contracts.zh-CN.md#验证配置与维护)。

<!-- CURRENT_MAIN_VERIFICATION:START -->

| 源码信息 | 内容 |
|---|---|
| 版本 | 3.0.4 |
| 维护分支 | `main` |
| 持续集成平台 | Windows 与 Linux，Python 3.10 和 3.13 |

<!-- CURRENT_MAIN_VERIFICATION:END -->

部署时请核对对应提交的 [CI 结果](https://github.com/SUNHAOJUN22/TsaoSciComputation/actions/workflows/ci.yml)。升级前请查阅[尚未发布的接口变动](CHANGELOG.md#unreleased)。验证执行回执时，请从自己的任务记录中取得预期请求标识、授权标识与执行者标识。[发布流程](docs/release.md) · [依赖策略](docs/CI_DEPENDENCY_POLICY.md) · [MIT 许可](LICENSE) · [引用信息](CITATION.cff)

<!-- CURRENT_MAIN_ACCEPTANCE_V2:START -->

## 科研流程与源码导航

![AI 生成的七个仓库之间的预期科研交接关系](docs/assets/ai-generated/seven-repo-roadmap.png)

本仓库在整体研究流程中提供计算计划与证据记录，图中的跨仓库接口需要逐项联调。四幅图均为 AI 生成的技术示意图。[图源记录](docs/assets/ai-generated/README.md) · [架构](docs/architecture.md) · [科学验证](docs/scientific-validation.md) · [V13 技术图谱](assets/visuals/README.md) · [图示规范](assets/visuals/DESIGN_SYSTEM.md)
<!-- CURRENT_MAIN_ACCEPTANCE_V2:END -->
