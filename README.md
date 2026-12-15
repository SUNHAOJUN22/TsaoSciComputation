# TsaoSciComputation

**Plan a simulation, check its numbers and trace a result back to the inputs that produced it.**

[简体中文](README.zh-CN.md) · [Quick start](#quick-start) · [Cable example](#plan-a-cable-study) · [API and equations](docs/scientific-contracts.md) · [Agent instructions](SKILL.md) · [Verification](#verification)

![version](https://img.shields.io/badge/version-3.0.4-2563eb)

TsaoSciComputation is a Python toolkit for computational scientists. You can run a heat balance from a JSON file, prepare a multiphysics study and check whether an output has enough evidence for review. The local checks use the Python standard library. An external simulation needs a separately installed solver, suitable inputs and authorization.

## Quick start

Use Python 3.10 or later on Windows or Linux. Run these commands from a terminal. If you already have the source, start in the repository root and run the last line.

```bash
git clone https://github.com/SUNHAOJUN22/TsaoSciComputation.git
cd TsaoSciComputation
python -m tsao_computation invoke balance-check --payload examples/cable-fem/heat-balance.json --execute
```

The [sample input](examples/cable-fem/heat-balance.json) describes one cable segment during a heating interval. Of 10 W supplied, 7 W leaves as heat and the stored energy increases at 3 W. The residual is $10-7-3=0$ W. Look for this `output` object in the JSON response.

```json
{
  "normalized_residual": 0.0,
  "passed": true,
  "residual": 0.0,
  "tolerance": 1e-08
}
```

**Try a failed balance.** Copy the file, change `outputs` to `6.9` and pass the new path to `--payload`. The residual is approximately 0.1 W and the normalized error is 0.01. The command runs successfully while `output.passed` is `false`. Check that field in automation. The response also records the request and result SHA-256 digests.

Use the same units, time interval and control volume for all three terms. `accumulation` is positive for stored energy increasing with time. The program divides the absolute residual by the largest absolute term, assigning zero error to an all-zero balance. The tolerance in this example is dimensionless and applies only to these illustrative inputs.

![AI-generated overview of calculation contracts, execution and review](docs/assets/readme-vnext/hero.en.svg)

## Plan a cable study

How do temperature, electric field and stress change across a cable under a load cycle? Start with the [cable FEM contract](examples/cable-fem/contract.json). It names the observables, material inputs, boundary conditions and validation checks.

```bash
python -m tsao_computation validate-contract examples/cable-fem/contract.json --strict
python -m tsao_computation plan examples/cable-fem/contract.json --strict
```

The first command returns the checked specification. The second returns a nine-stage plan for `multiphysics`, using `finite-element` and `multiphysics` methods.

| Inspect | What to look for | What to supply for your study |
|---|---|---|
| `ready_for_preflight` and `blockers` | The example returns `true` and `[]` | Replace template values with geometry, load history and traceable material properties |
| `validation_plan` | Charge and energy balance, temperature measurements, mechanical checks | Define mesh and time-step tolerances and identify independent measurements |
| `evidence_plan` | Required outputs, hashes and review points | Retain the mesh, material data, original solver output and review record |

A complete template is ready for preflight. It contains no computed temperature or field profile. For other problems, start with [PP percolation](examples/pp-percolation), [extrusion CFD](examples/extrusion-cfd), [polymerization](examples/polymerization-pbe) or [all twelve templates](examples).

## Check quantities and uncertainty

For a cross-model transfer, convert the value and its uncertainty together. This example converts a **temperature interval** of 6 °F with a standard uncertainty of 1.8 °F. An absolute temperature uses `degF` or `K` and a different conversion rule.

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

The conversion rounds once to 50 significant decimal digits. The [handoff record](tsao_computation/contracts/handoff.py) also carries conditions, reference state and applicability. Combine independent standard uncertainties in a common unit by root sum of squares. Correlated terms require a covariance model.

![AI-generated illustration of reference equations for transport, mechanics and uncertainty](docs/assets/ai-generated/algorithm.png)

Run eight [analytical and numerical checks](docs/scientific-contracts.md#reference-fixtures) for conduction, pipe flow, two reactor models, an oscillator, an ideal chain, parallel plates and electrothermal balance.

```bash
python -m tsao_computation invoke scientific-benchmarks --execute
```

Each item in `output` includes its reference, observed value, error, tolerance and pass flag. These checks exercise fixed mathematical cases. A material model still needs its own validation data.

## Choose an execution path

<!-- SUPER_SKILL_ORCHESTRATION:START -->

The [catalog](capability-index/README.md) covers 164 capabilities, 27 adapter records and 20 workflows. The [planner](docs/orchestration.md) provides 23 method families, 13 acceleration strategies and seven local functions you can run with `invoke --execute`. Use `python -m tsao_computation list invocations` to inspect `trusted_local_execution`.

| Goal | Entry point | Scope |
|---|---|---|
| Find a workflow | `route` | Weighted keyword matching. Review the terms and alternatives before selecting a method. |
| Check a local result | `invoke` | Supply a JSON file with `--payload`. Omit `--execute` to inspect the invocation plan. |
| Prepare a solver | [Adapter protocols](docs/scientific-contracts.md#execution-protocols) | GROMACS, Quantum ESPRESSO, ORCA and declared Python drivers have command builders. Other entries need their own implementation. |
| Run an approved command | [Runner](tsao_computation/execution/runner.py) | Authorization binds the executable, input bytes, environment and working directory. New plans start with execution disabled. |
| Evaluate acceleration | [Native core](native/README.md) and [profiler](docs/scientific-contracts.md#performance-admission) | Check numerical equivalence before timing matched workloads. Device discovery only reports what is visible to the process. |

<!-- SUPER_SKILL_ORCHESTRATION:END -->

![AI-generated workflow from numerical checks to independent review](docs/assets/ai-generated/roadmap.png)

## External approval contract

A process may finish with unconverged results. The [parser](tsao_computation/adapters/base.py) records completion and convergence separately. The [numerical check](tsao_computation/validation/numerical.py) compares only the final pair of observations against the larger of the absolute and relative thresholds. Mesh independence requires a refinement study.

The [acceptance gate](tsao_computation/validation/acceptance.py) checks completion, parsing, convergence, physical validation, quantified uncertainty, applicability and evidence binding. Acceptance also requires an artifact digest and valid independent approval for that digest. Keep `EXTERNAL_HOLD` when required external evidence is missing. See [review procedures](README_ACCEPTANCE.md) and [confidence levels](tsao_computation/validation/confidence.py).

## Verification

To install the package for use outside the source directory, run `python -m pip install .` in a virtual environment. To reproduce the repository checks, use a fresh environment instead. Create it with `python -m venv .venv` and activate it with `source .venv/bin/activate` on Linux or `.\.venv\Scripts\Activate.ps1` in PowerShell.

```bash
python -m pip install --require-hashes --only-binary=:all: -r requirements-ci.txt
python -m pip install --no-index --no-deps --no-build-isolation -e ".[validation,quality,security]"
python scripts/verify_all.py --profile all
python scripts/verify_all.py --profile benchmark
```

The `all` profile checks code quality, tests, the 95% coverage threshold, registries, schemas, the source manifest, reproducible archives and wheel installation. The benchmark reports local performance separately. For the optional C++20 bridge, install CMake and a compiler and run `python scripts/verify_native_core.py`. See the [full verification procedure](docs/scientific-contracts.md#verification-profiles-and-maintenance).

<!-- CURRENT_MAIN_VERIFICATION:START -->

| Source metadata | Value |
|---|---|
| Version | 3.0.4 |
| Maintained branch | `main` |
| CI platforms | Windows and Linux, Python 3.10 and 3.13 |

<!-- CURRENT_MAIN_VERIFICATION:END -->

Use the [CI results](https://github.com/SUNHAOJUN22/TsaoSciComputation/actions/workflows/ci.yml) for the exact commit under review. Check [unreleased API changes](CHANGELOG.md#unreleased) before upgrading. Signed receipt verification needs the expected request, capability and executor identities from your own execution context. [Release process](docs/release.md) · [Dependency policy](docs/CI_DEPENDENCY_POLICY.md) · [MIT license](LICENSE) · [Citation](CITATION.cff)

<!-- CURRENT_MAIN_ACCEPTANCE_V2:START -->

## Research workflow and source guides

![AI-generated overview of proposed research handoffs across seven repositories](docs/assets/ai-generated/seven-repo-roadmap.png)

This toolkit supplies calculation plans and evidence records. Each connection in the overview needs separate integration testing. The four illustrations are AI-generated diagrams. [Image provenance](docs/assets/ai-generated/README.md) · [Architecture](docs/architecture.md) · [Scientific validation](docs/scientific-validation.md) · [V13 visual atlas](assets/visuals/README.md) · [Visual specifications](assets/visuals/DESIGN_SYSTEM.md)
<!-- CURRENT_MAIN_ACCEPTANCE_V2:END -->
