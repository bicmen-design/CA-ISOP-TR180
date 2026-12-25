# CA-ISOP / TR-180: Carbon-aware internet shopping optimisation

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25627555.svg)](https://doi.org/10.5281/zenodo.25627555)

Code, benchmark instances and complete results for the paper

> B. İçmen Erdem. *Carbon-aware multi-platform internet shopping with depot sourcing and parcel consolidation: an exact benchmark and a memetic NSGA-II with an exact packing decoder.* Submitted to *Soft Computing*, 2026. (Reference and DOI will be added on publication.)

The buyer chooses, for every unit of every product, a platform and a depot; the units are packed into boxes
and consolidated into shipments. Cost, delivery time and carbon emissions (packaging plus line-haul and
last-mile transport) are minimised simultaneously.

## Contents

| Folder | What it holds |
|---|---|
| `code/` | Memetic NSGA-II with exact packing decoder (`nsga2_tr180.py`), MOEA/D baseline (`moead_tr180.py`), exact packing (`packing.py`), carbon lower bound (`karbon_alt_sinir.py`), independent re-evaluation (`solution_io.py`), Gurobi audit (`audit_gurobi.py`), experiment drivers and analysis scripts |
| `code/problem_sets_fixed_180/` | The 180 TR-180 instances (one folder per instance, CSV + JSON; schema in `augmecon/DATA_SCHEMA_TR.md`) |
| `augmecon/` | MILP model (`integrated_shopping_v05.py`), AUGMECON runner, instance generator and frozen product pool |
| `results/augmecon/` | AUGMECON fronts, payoff tables and logs (`results_FINAL_180`), approximate grids of the six pilot instances (`results_APPROX_PILOT_12`) |
| `results/final_runs/` | Final runs of all four algorithms (17,280 runs): `runs.csv` per algorithm and the per-instance analysis (`final_problem.csv`, `final_augmecon.csv`, `final_ozet.csv`, `carbon_extreme_full.csv`) |
| `results/paper_data/` | The CSV files from which every table and figure of the paper is generated, the Gurobi audit (`audit_part*.csv`) and its logs |
| Zenodo archive | Every exported front and the minimum-carbon solution of every final run (`final_runs_full.zip`, `final_runs_plain.zip`, `final_runs_moeadE.zip`, `final_runs_moeadT.zip`; 740 MB unpacked), and the MIP starts of the AUGMECON runs (`zenodo_augmecon_mip_starts.zip`): [10.5281/zenodo.25627555](https://doi.org/10.5281/zenodo.25627555) |

Instance names read `tr_n{products}_m{platforms}_r{depots per platform}_k{parcel slots}_l{shipment slots}_s{seed}`.

## Requirements

- Python ≥ 3.9 with `numpy` and `scipy` (`pip install -r code/requirements.txt`); SciPy's HiGHS is used for the
  packing fallback and the lower bound.
- Gurobi (tested with 12.0.3) only for AUGMECON (`augmecon/`) and for the audit (`code/audit_gurobi.py`).

## Reproducing the experiments (run inside `code/`)

```bash
# one run of the proposed algorithm (final setting)
python run_batch.py --problems tr_n40_m10_r2_k10_l5_s53 --seeds 1001 --out results_demo

# final experiments, split over K computers (same K everywhere; k = 1..K)
python final_kosu.py plan --parts K
python final_kosu.py calistir --part k/K --workers 6
python final_kosu.py birlestir <folders of all parts> --out final
# (to re-analyse the published runs, unpack the four final_runs_*.zip archives into a folder named final)
python final_kosu.py analiz --out final --final ../results/augmecon/results_FINAL_180 --pilot ../results/augmecon/results_APPROX_PILOT_12

# parameter sensitivity and ablation (tuning set of 12 instances)
python duyarlilik.py ...      # see the header of the script
python ablasyon.py ...

# carbon extreme vs AUGMECON and lower bound; audit of solutions that beat AUGMECON
python summarize.py --out final/full
python audit_gurobi.py --better-than-augmecon --out final/full --certify 1800 --csv audit.csv

# managerial analysis and figure
python yonetsel.py --runs final/full final/plain final/moeadE final/moeadT --out managerial
python fig_tradeoff.py --runs final/full final/plain final/moeadE final/moeadT --example tr_n40_m10_r2_k10_l5_s53 \
       --final ../results/augmecon/results_FINAL_180 --pilot ../results/augmecon/results_APPROX_PILOT_12 --out fig.pdf
```

Runs are deterministic for a given seed. Times in the paper were measured on Intel Xeon E5-1650 v2 workstations
(six runs in parallel per computer); the time-matched MOEA/D must be run on the same computer as the runs it is
matched to.

## Data status

Platform shipping policies and product reference prices are observed; stocks, cross-platform price dispersion and
lead times are synthetic; emission intensities are GLEC well-to-wheel proxies, not measurements for Turkey.
Every field carries a status flag in the instance files.

## Funding

This study was supported by the Scientific Research Projects Commission of Eskişehir Technical University (project number 25GAP070).

## Licence

Code: MIT licence (`LICENSE`). Instances and results: CC BY 4.0. Please cite the paper (see `CITATION.cff`).
