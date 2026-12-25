"""Emission-factor scenarios used in the robustness check (Table tab:scenarios).

  python senaryo_olustur.py --out scenario_roots          # writes scenario_roots/{parcel,transport5}/<instance>
  python run_batch.py --problems <tuning set> --seeds 1001 1002 1003 1004 1005 --root scenario_roots/parcel --out res/parcel
  python yonetsel.py --runs res/parcel --root scenario_roots/parcel --out an/parcel

parcel:     +0.2 kg CO2e per parcel (added to every box emission; acts as a per-stop last-mile term)
transport5: line-haul and last-mile intensities multiplied by 5
"""
import argparse, csv, os, shutil, sys
_HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, _HERE)
import duyarlilik as D


def rewrite(path, fn):
    rows = list(csv.DictReader(open(path, encoding='utf-8-sig'))); keys = list(rows[0].keys())
    for r in rows: fn(r)
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=keys); w.writeheader(); w.writerows(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--root', default=os.path.join(_HERE, 'problem_sets_fixed_180'))
    ap.add_argument('--out', default='scenario_roots'); ap.add_argument('--per-parcel', type=float, default=0.2)
    ap.add_argument('--factor', type=float, default=5.0)
    a = ap.parse_args()
    for sc in ('parcel', 'transport5'):
        for n in D.TUNING:
            dst = os.path.join(a.out, sc, n); shutil.rmtree(dst, ignore_errors=True); shutil.copytree(os.path.join(a.root, n), dst)
            if sc == 'parcel':
                rewrite(os.path.join(dst, 'boxes.csv'), lambda r: r.__setitem__('box_carbon_kg', repr(float(r['box_carbon_kg']) + a.per_parcel)))
            else:
                def f(r):
                    for k in ('linehaul_kg_co2e_per_kg_km', 'last_mile_kg_co2e_per_kg_km'): r[k] = repr(a.factor * float(r[k]))
                rewrite(os.path.join(dst, 'carbon.csv'), f)
    print('written', a.out)


if __name__ == '__main__':
    main()
