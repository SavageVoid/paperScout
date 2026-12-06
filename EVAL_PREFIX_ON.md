# Retrieval evaluation

Golden set: 180 queries, k=10, base `http://localhost:8090`.

| kind | mode | n | hit@1 | recall@k | MRR | mean ms | empty |
|---|---|---|---|---|---|---|---|
| author | author | 60 | 0.67 | 0.983 | 0.813 | 0.8 | 0 |
| phrase | keyword | 60 | 0.93 | 0.983 | 0.958 | 4.5 | 0 |
| phrase | vector | 60 | 0.23 | 0.400 | 0.290 | 17.5 | 0 |
| title | keyword | 60 | 1.00 | 1.000 | 1.000 | 5.9 | 0 |
| title | vector | 60 | 1.00 | 1.000 | 1.000 | 17.1 | 0 |

## Misses (recall 0)

| kind | mode | query | expected | got |
|---|---|---|---|---|
| phrase | vector | and healthcare more predictive, preventive, personalized, an | 2407.21665 | 2610.24662, 2610.41437, 2611.21218 |
| phrase | vector | the model is instructed to optimize for. In | 2611.01304 | 2404.08164, 2602.08351, 2610.30917 |
| phrase | vector | the current action. We introduce a hierarchical agent | 2610.31918 | 2611.00773, 2610.34668, 2611.13161 |
| phrase | vector | cohort contains 22,212 units, including 21 missing outcomes | 2611.00597 | 2610.36100, 2611.25219, 2509.17228 |
| phrase | keyword | cohort contains 22,212 units, including 21 missing outcomes | 2611.00597 | 2609.19385, 2611.10972, 2610.39606 |
| phrase | vector | choosing the pool on half the runs and | 2611.02571 | 2509.10600, 2610.31090, 2610.41001 |
| phrase | vector | for the entire domain, employs k-means clustering to | 2601.07442 | 2611.09501, 2611.01207, 2611.18238 |
| phrase | vector | of the Pinney constant $c$: linear diffusion ($c=-1$ | 2611.03964 | 2610.36488, 2611.23617, 2611.00800 |
| phrase | vector | constraint, and existing generators are purely \emph{syntact | 2610.37716 | 2602.07710, 2611.01825, 2611.11502 |
| phrase | vector | the DPO loss gives rise to an implicit | 2610.37085 | 2611.00266, 2611.15607, 2610.35430 |
| phrase | vector | temporal and variables structures, and most methods optimise | 2611.07720 | 2301.12412, 2610.32584, 2610.40328 |
| phrase | vector | $n_T=1$, and at most $k\geq2$ affine segments per | 2611.07973 | 2611.06470, 2609.40290, 2611.11151 |
| phrase | vector | class predictions decomposable into patch-level contribution | 2610.35593 | 2604.22391, 2604.27742, 2508.13288 |
| author | author | Wei Zhang sap-vit | 2610.35593 | 2611.21072, 2611.15246, 2611.12976 |
| phrase | vector | component of the pooled vector at 0.77-0.99, yet | 2611.05565 | 2611.02449, 2610.33967, 2608.26552 |
| phrase | vector | offer a natural alternative, decomposing the policy into | 2610.31062 | 2611.00536, 2610.28910, 2610.37484 |
| phrase | vector | not directly investigate what resources are shared between | 2611.06078 | 2610.33020, 2611.03599, 2601.14271 |
| phrase | vector | with a scripted oracle and a one-step fault | 2609.00038 | 2611.19549, 2611.23353, 2611.24037 |
| phrase | vector | deterministic. Analytical two-stage examples show persistent | 2611.05225 | 2611.19135, 2602.07473, 2611.13210 |
| phrase | vector | assesses performance without external context. Removing the  | 2611.07988 | 2610.40966, 2611.09662, 2611.10175 |
| phrase | vector | tokenizes inputs as balanced quadtrees using a wavelet-inspi | 2610.04044 | 2610.31235, 2610.33540, 2602.09297 |
| phrase | vector | learns the stand-in better. When the design law | 2611.01666 | 2611.19099, 2604.09568, 2611.11342 |
| phrase | vector | instance. Candidate planner prompts are evolved with a | 2610.35426 | 2610.34938, 2609.38372, 2404.08164 |
| phrase | vector | 18.07 to 22.68 percentage points on average with | 2611.03020 | 2610.29207, 2609.27144, 2608.25304 |
| phrase | vector | Our algorithm runs the dynamic program for the | 2611.02739 | 2606.13799, 2611.20882, 2610.36618 |
| phrase | vector | for joint multi-label classification and weakly-supervised l | 2512.16700 | 2611.12420, 2412.00101, 2611.10321 |
| phrase | vector | delivers highly precise distance measurements and dense poin | 2611.03942 | 2609.33457, 2611.26603, 2609.11894 |
| phrase | vector | raises two challenges: deriving requirements from the questi | 2610.34684 | 2502.17383, 2611.04218, 2611.16300 |
| phrase | vector | selected by minimum redundancy and maximum relevance (mRMR) | 2610.40848 | 2605.25773, 2610.40966, 2610.35868 |
| phrase | vector | foundations, familiarity with graph applications in SCM, and | 2411.08550 | 2608.01684, 2611.03246, 2611.12990 |
| phrase | vector | to logarithmic factors. Under stationarity and mixing condit | 2611.04157 | 2609.20260, 2611.11852, 2605.10163 |
| phrase | vector | it writes anyway and how much less its | 2610.39068 | 2611.11899, 2610.31125, 2610.36717 |
| phrase | vector | score is its probability of beating the best | 2610.36708 | 2611.22227, 2611.22595, 2610.34375 |
| phrase | vector | it plays an important role in making or | 2611.03764 | 2609.20658, 2610.36116, 2611.21405 |
| phrase | vector | We study alternating-current optimal power flow (AC-OPF), th | 2611.08837 | 2611.13566, 2610.38985, 2608.09921 |
| phrase | vector | premises to research targets, attempted arguments, counterex | 2611.02186 | 2611.21367, 2611.25361, 2611.02545 |
| phrase | vector | across two canonical circuits: the Indirect Object Identific | 2610.37157 | 2609.09124, 2609.35890, 2310.03186 |
| phrase | vector | and biases so that it meets the target | 2611.04074 | 2611.11396, 2611.23218, 2604.02485 |
