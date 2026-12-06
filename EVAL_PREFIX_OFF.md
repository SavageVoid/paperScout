# Retrieval evaluation

Golden set: 180 queries, k=10, base `http://localhost:8090`.

| kind | mode | n | hit@1 | recall@k | MRR | mean ms | empty |
|---|---|---|---|---|---|---|---|
| author | author | 60 | 0.67 | 0.983 | 0.813 | 0.8 | 0 |
| phrase | keyword | 60 | 0.93 | 0.983 | 0.958 | 4.5 | 0 |
| phrase | vector | 60 | 0.25 | 0.333 | 0.282 | 25.9 | 0 |
| title | keyword | 60 | 1.00 | 1.000 | 1.000 | 5.9 | 0 |
| title | vector | 60 | 0.97 | 0.983 | 0.975 | 26.3 | 0 |

## Misses (recall 0)

| kind | mode | query | expected | got |
|---|---|---|---|---|
| phrase | vector | for a performatively stable predictor $f^\star$. Under total | 2611.05277 | 2611.10051, 2512.21208, 2611.24272 |
| phrase | vector | conventional image-generation problem. Its multiscale dynami | 2610.35123 | 2607.28760, 2605.26032, 2610.28003 |
| phrase | vector | and healthcare more predictive, preventive, personalized, an | 2407.21665 | 2610.24662, 2611.21218, 2610.41437 |
| phrase | vector | the model is instructed to optimize for. In | 2611.01304 | 2509.22979, 2610.33826, 2404.08164 |
| phrase | vector | the current action. We introduce a hierarchical agent | 2610.31918 | 2506.19846, 2611.15515, 2611.04321 |
| phrase | vector | cohort contains 22,212 units, including 21 missing outcomes | 2611.00597 | 2611.25219, 2611.09400, 2509.17228 |
| phrase | keyword | cohort contains 22,212 units, including 21 missing outcomes | 2611.00597 | 2609.19385, 2611.10972, 2610.39606 |
| phrase | vector | choosing the pool on half the runs and | 2611.02571 | 2509.10600, 2610.31090, 2610.41001 |
| phrase | vector | for the entire domain, employs k-means clustering to | 2601.07442 | 2611.01207, 2611.18238, 2611.09600 |
| phrase | vector | of the Pinney constant $c$: linear diffusion ($c=-1$ | 2611.03964 | 2611.00800, 2503.15105, 2611.11826 |
| phrase | vector | constraint, and existing generators are purely \emph{syntact | 2610.37716 | 2611.01825, 2602.07710, 2610.16837 |
| phrase | vector | the DPO loss gives rise to an implicit | 2610.37085 | 2611.00266, 2609.00071, 2605.04838 |
| phrase | vector | temporal and variables structures, and most methods optimise | 2611.07720 | 2610.40328, 2606.13799, 2611.23749 |
| phrase | vector | $n_T=1$, and at most $k\geq2$ affine segments per | 2611.07973 | 2611.06470, 2610.04874, 2607.13796 |
| phrase | vector | class predictions decomposable into patch-level contribution | 2610.35593 | 2604.27742, 2605.09630, 2611.18113 |
| author | author | Wei Zhang sap-vit | 2610.35593 | 2611.21072, 2611.15246, 2611.12976 |
| phrase | vector | component of the pooled vector at 0.77-0.99, yet | 2611.05565 | 2611.02449, 2608.26552, 2605.06884 |
| phrase | vector | offer a natural alternative, decomposing the policy into | 2610.31062 | 2611.00536, 2610.28910, 2611.25258 |
| phrase | vector | not directly investigate what resources are shared between | 2611.06078 | 2610.33020, 2611.03020, 2610.30867 |
| title | vector | trajectory-judge: What Outcome-Only LLM Judges Miss on Agent | 2609.00038 | 2611.16174, 2610.21624, 2611.13254 |
| phrase | vector | with a scripted oracle and a one-step fault | 2609.00038 | 2611.23353, 2611.19549, 2611.24037 |
| phrase | vector | deterministic. Analytical two-stage examples show persistent | 2611.05225 | 2602.07473, 2610.37361, 2602.00474 |
| phrase | vector | assesses performance without external context. Removing the  | 2611.07988 | 2609.27176, 2610.40966, 2608.02985 |
| phrase | vector | tokenizes inputs as balanced quadtrees using a wavelet-inspi | 2610.04044 | 2610.31235, 2609.40016, 2610.42112 |
| phrase | vector | learns the stand-in better. When the design law | 2611.01666 | 2604.09568, 2611.03034, 2607.14256 |
| phrase | vector | instance. Candidate planner prompts are evolved with a | 2610.35426 | 2610.34938, 2404.08164, 2610.27367 |
| phrase | vector | 18.07 to 22.68 percentage points on average with | 2611.03020 | 2610.29207, 2609.27144, 2608.25304 |
| phrase | vector | Our algorithm runs the dynamic program for the | 2611.02739 | 2606.13799, 2611.20882, 2610.02571 |
| phrase | vector | for joint multi-label classification and weakly-supervised l | 2512.16700 | 2412.00101, 2605.09857, 2605.17624 |
| phrase | vector | is still lacking} for robust RL, particularly for | 2610.35656 | 2610.32971, 2610.34894, 2606.14536 |
| phrase | vector | delivers highly precise distance measurements and dense poin | 2611.03942 | 2611.08342, 2609.11894, 2611.26603 |
| phrase | vector | rated by 180 speakers. There are 6,962 ratings | 2611.03718 | 2611.11497, 2610.21614, 2610.37912 |
| phrase | vector | raises two challenges: deriving requirements from the questi | 2610.34684 | 2611.23864, 2611.04218, 2605.31561 |
| phrase | vector | selected by minimum redundancy and maximum relevance (mRMR) | 2610.40848 | 2605.25773, 2611.07323, 2611.05616 |
| phrase | vector | foundations, familiarity with graph applications in SCM, and | 2411.08550 | 2606.09484, 2608.01684, 2611.12990 |
| phrase | vector | to logarithmic factors. Under stationarity and mixing condit | 2611.04157 | 2611.03442, 2610.32265, 2610.19652 |
| phrase | vector | it writes anyway and how much less its | 2610.39068 | 2611.11899, 2610.31125, 2611.14039 |
| phrase | vector | score is its probability of beating the best | 2610.36708 | 2611.22227, 2610.34375, 2611.22595 |
| phrase | vector | it plays an important role in making or | 2611.03764 | 2609.20658, 2610.36116, 2611.21405 |
| phrase | vector | We study alternating-current optimal power flow (AC-OPF), th | 2611.08837 | 2610.38985, 2611.13566, 2611.23729 |
