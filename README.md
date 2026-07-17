# MergeEvo: Software Upgrade Conflict Resolution with Intent and Impact Awareness

This repository provides the implementation and experimental artifacts for the ICSE 2027 submission **“MergeEvo: Software Upgrade Conflict Resolution with Intent and Impact Awareness.”**

The artifact contains the C/C++ and Java implementations of MergeEvo, summarized results reported in the paper, detailed outputs organized by research question, and the materials used in the expert review.

## 📝 Overview

Long-lived downstream projects commonly preserve project-specific changes while continuously incorporating new upstream releases. Given an old upstream version (`U0`), a downstream version derived from it (`D0`), and a new upstream version (`U1`), MergeEvo resolves upgrade conflicts through four main stages:

1. **Change identification:** detect downstream changes and distinguish intrusive, native, and extensive entities.
2. **Intent-aware alignment:** align affected entities across \(D_0\), \(U_0\), and \(U_1\), and infer the intent of downstream modifications.
3. **Impact-aware analysis:** combine logical dependencies with historical co-change evidence to estimate the influence of each change.
4. **Resolution generation:** analyze risks, select an upgrade strategy, and generate the resolved code.

## 📖 Repository Structure

```text
MergeEvo-ICSE2027/
├── MergeEvo/
│   ├── cpp/                         # C/C++ implementation
│   │   ├── model/
│   │   │   ├── diff/                # Repository differencing
│   │   │   ├── position/            # Cross-version entity alignment
│   │   │   ├── influ/               # Dependency and co-change analysis
│   │   │   ├── type/                # Intrusive-change classification
│   │   │   ├── main.py              # C/C++ preprocessing pipeline
│   │   │   ├── PositionMatch_U1.py  # U0-to-U1 entity alignment
│   │   │   └── model.py             # Risk, strategy, and resolution stage
│   │   ├── requirements.txt
│   │   └── README.md                # Detailed C/C++ instructions
│   ├── java/                        # Java implementation
│   │   ├── model/
│   │   │   ├── diff/                # Repository differencing
│   │   │   ├── position/            # Entity-map construction and alignment
│   │   │   ├── influ/               # Dependency and co-change analysis
│   │   │   ├── PositionMatch_U1.py  # U0-to-U1 entity alignment
│   │   │   └── model.py             # Risk, strategy, and resolution stage
│   │   ├── requirements.txt
│   │   └── README.md                # Detailed Java instructions
│   └── README.md
├── data/
│   ├── overall_results.xlsx         # Paper-level summarized results
│   ├── cpp/
│   │   ├── RQ1/                     # Overall resolution results
│   │   ├── RQ2/                     # Strategy-level summaries
│   │   ├── RQ3/                     # Ablation results
│   │   ├── RQ4/                     # Expert-review cases and labels
│   │   └── README.md
│   ├── java/
│   │   ├── RQ1/                     # Overall resolution results
│   │   ├── RQ2/                     # Strategy-level summaries
│   │   ├── RQ3/                     # Ablation results
│   │   ├── RQ4/                     # Expert-review cases and labels
│   │   └── README.md
│   └── README.md
└── README.md
```

## 📈 Experimental Data

### Subject systems

The packaged results cover the following subject systems:

| Language | Subject systems |
| --- | --- |
| C/C++ | `cef`, `curl`, `libuv`, `musl`, `openssl`, `skia` |
| Java | `frameworkbase`, `messaging`, `opt_telephony` |

### Data by research question

| Research question | Artifact location | Description |
| --- | --- | --- |
| RQ1 | `data/{cpp,java}/RQ1/` | Overall resolution outputs for MergeEvo variants and comparison baselines. |
| RQ2 | `data/{cpp,java}/RQ2/strategy_summaries/` | Per-project summaries of the upgrade strategies selected by MergeEvo. |
| RQ3 | `data/{cpp,java}/RQ3/` | Main-run and ablation outputs, including variants without influence analysis, without intrusive-change information, and direct raw-LLM resolution. |
| RQ4 | `data/{cpp,java}/RQ4/` | Expert-review cases and the corresponding review labels. |

`data/overall_results.xlsx` provides the consolidated results used in the paper. Detailed RQ1 and RQ3 archives contain:

- `summary.csv`: the case-level result summary;
- `*.txt`: the per-entity audit and decision report;
- `*_code.txt`: the generated resolution code.

The directory names preserve the experimental configurations used to generate the results. For example, `ours_dsV4_flash`, `ours_glm5_1`, and `ours_qwen3_5` denote MergeEvo runs with different LLM backends; `codex_agent_direct`, `mergebert`, and `mergegen` denote comparison settings where available.

## 💻 Usage Instructions

### 1. Prerequisites

- Python 3.9 or later;
- Git;
- ENRE-generated entity-dependency JSON files for the relevant project versions;
- an API key for the LLM-based resolution stage.

The input versions used by the pipeline are:

| Symbol | Meaning |
| --- | --- |
| `U0` | old upstream version |
| `D0` | downstream version derived from `U0` |
| `U1` | new upstream version to be integrated |

### 2. Install dependencies

We recommend using an isolated Python environment. Install dependencies from the implementation directory corresponding to the target language:

```bash
# C/C++
cd MergeEvo/cpp
python -m pip install -r requirements.txt
```

```bash
# Java
cd MergeEvo/java
python -m pip install -r requirements.txt
```

### 3. Configure the LLM provider

No API keys are included in this repository. Configure credentials through environment variables at runtime.

For the C/C++ implementation:

```bash
export DEEPSEEK_API_KEY="<your-api-key>"
```

For the Java implementation, DashScope is the default provider:

```bash
export LLM_PROVIDER="dashscope"
export DASHSCOPE_API_KEY="<your-api-key>"
```

Alternatively, the Java implementation supports SiliconFlow:

```bash
export LLM_PROVIDER="siliconflow"
export SILICONFLOW_API_KEY="<your-api-key>"
```

The Java model name can be overridden with `GIT_DIFF_JAVA_MODEL`.

## 🚀 Running MergeEvo

### C/C++ pipeline

Run the following commands from `MergeEvo/cpp/`.

#### Step 1: Identify and analyze downstream changes

```bash
python model/main.py \
  --up_repo <U0_REPO> \
  --down_repo <D0_REPO> \
  --up_json <U0_JSON> \
  --down_json <D0_JSON> \
  --output <OUT_DIR>
```

#### Step 2: Align affected entities with the new upstream version

```bash
python model/PositionMatch_U1.py \
  --match_intrusive <OUT_DIR>/match_intrusive.xlsx \
  --up_old_json <U0_JSON> \
  --up_new_json <U1_JSON> \
  --up_old_repo <U0_REPO> \
  --up_new_repo <U1_REPO> \
  --out_u1_match <OUT_DIR>/u1_match.xlsx \
  --out_3way <OUT_DIR>/three_way_match.xlsx
```

#### Step 3: Generate conflict-resolution decisions and code

```bash
python model/model.py \
  <OUT_DIR>/three_way_match.xlsx \
  <OUT_DIR>/intrusive_type.xlsx \
  <OUT_DIR>/influence.xlsx \
  <U0_REPO> \
  <D0_REPO> \
  <RISK_OUT_DIR> \
  <U1_REPO> \
  <U1_JSON> \
  --workers 10
```

See [`MergeEvo/cpp/README.md`](MergeEvo/cpp/README.md) for the detailed C/C++ workflow.

### Java pipeline

Run the following commands from `MergeEvo/java/`.

#### Step 1: Compute the `U0`–`D0` diff

```bash
python model/diff/git-diff.py <U0_REPO> <D0_REPO> <OUT_DIR>/diff.txt
python model/diff/git-diff1.py <OUT_DIR>/diff.txt <OUT_DIR>/diff.xlsx
python model/diff/git-diff2.py <D0_JSON> <OUT_DIR>/diff.xlsx <OUT_DIR>/belong.xlsx
```

#### Step 2: Build the entity map and align entities

```bash
python model/position/build_entity_map.py \
  <U0_JSON> <D0_JSON> <OUT_DIR>/entity_map.json

python model/position/PositionMatch.py \
  --down_json <D0_JSON> \
  --up_json <U0_JSON> \
  --excel <OUT_DIR>/belong.xlsx \
  --out_intrusive <OUT_DIR>/match_intrusive.xlsx \
  --out_native <OUT_DIR>/match_native.xlsx \
  --out_extensive <OUT_DIR>/match_extensive.xlsx \
  --down_repo <D0_REPO> \
  --up_repo <U0_REPO>
```

#### Step 3: Analyze change influence

```bash
python model/influ/evolution.py \
  <OUT_DIR>/match_intrusive.xlsx \
  <D0_JSON> \
  <D0_REPO> \
  <OUT_DIR>/cochange.xlsx \
  --max_commits 100 \
  --topk 10

python model/influ/logical_enhance.py \
  <OUT_DIR>/cochange.xlsx \
  <D0_JSON> \
  <OUT_DIR>/influence.xlsx \
  --threshold 3 \
  --logic_weight 0.7 \
  --history_weight 0.3
```

#### Step 4: Align with `U1` and generate resolutions

```bash
python model/PositionMatch_U1.py \
  --match_intrusive <OUT_DIR>/match_intrusive.xlsx \
  --up_old_json <U0_JSON> \
  --up_new_json <U1_JSON> \
  --up_old_repo <U0_REPO> \
  --up_new_repo <U1_REPO> \
  --out_u1_match <OUT_DIR>/u1_match.xlsx \
  --out_3way <OUT_DIR>/three_way_match.xlsx

python model/model.py \
  <OUT_DIR>/match_intrusive.xlsx \
  <OUT_DIR>/influence.xlsx \
  <U0_REPO> \
  <D0_REPO> \
  <RISK_OUT_DIR> \
  <U1_REPO> \
  <U1_JSON> \
  --workers 10
```

See [`MergeEvo/java/README.md`](MergeEvo/java/README.md) for the detailed Java workflow and provider configuration.

## 🧪 Inspecting the Paper Results

The provided data can be inspected without invoking an LLM:

1. Open `data/overall_results.xlsx` for the consolidated C/C++ and Java results.
2. Inspect `data/{cpp,java}/RQ1/` for the archived outputs of MergeEvo variants and baselines.
3. Compare the CSV files under `data/{cpp,java}/RQ2/strategy_summaries/` to examine strategy selection by subject system.
4. Compare the main and ablated configurations under `data/{cpp,java}/RQ3/`.
5. Use the cases and labels under `data/{cpp,java}/RQ4/` to inspect the expert-review materials.

Additional descriptions are available in [`data/README.md`](data/README.md), [`data/cpp/README.md`](data/cpp/README.md), and [`data/java/README.md`](data/java/README.md).

## 📌 Reproducibility Scope

This review artifact includes the main MergeEvo implementations and the result packages used for paper-level inspection. To keep the repository compact and suitable for anonymous review, it does not redistribute the original subject repositories, generated ENRE JSON files, or separate evaluation and ablation driver scripts.

Accordingly:

- the **main-tool workflow** and its expected `U0`, `D0`, `U1`, and ENRE inputs are documented above;
- the **reported experiments** can be inspected through the packaged summaries, per-case reports, generated code, ablation outputs, and expert-review labels;
- reproducing every paper table from scratch additionally requires the original subject versions and the evaluation harness described in the paper.

## 🔒 Anonymity and Sensitive Information

This repository is prepared for double-anonymous peer review. This README intentionally omits author identities, affiliations, direct links to the source repository, and API credentials. LLM credentials must be supplied locally through environment variables and should never be committed to the repository.
