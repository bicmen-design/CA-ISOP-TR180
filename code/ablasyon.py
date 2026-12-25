"""Ablation study of NSGA-II v1.2.1 (final settings: 300 generations, ILS 5000): remove one component at a time.

Run (resumable; split over several computers with --part):
  python ablasyon.py calistir --workers 6
  python ablasyon.py calistir --workers 6 --part 1/2      # computer 1
  python ablasyon.py calistir --workers 6 --part 2/2      # computer 2
Analyse (after copying all abl/ folders into one place):
  python ablasyon.py analiz
  python ablasyon.py analiz --final <results_FINAL_180> --pilot <results_APPROX_PILOT_12>   # optional

Same 12-problem tuning set and 5 seeds as the sensitivity analysis. Per problem the reference set is the
non-dominated union of all fronts. Each variant is compared with the full algorithm: hypervolume share, additive
epsilon, gap of the carbon extreme to the certified lower bound (40/50 products), mean rank, number of problems
better/worse, matched-pairs rank-biserial effect size, paired Wilcoxon p and Holm-adjusted p.
"""
import argparse, os, sys

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
import duyarlilik as D

COMPONENTS = {
    'full':          ('-', 'full algorithm', []),
    'no_exactpack':  ('decoder', 'best-fit packing only', ['--bfd-only']),
    'no_core':       ('initialisation', 'no core seeds', ['--no-core']),
    'no_twocore':    ('initialisation', 'no two-core seeds', ['--no-twocore']),
    'no_memetic':    ('intensification', 'no memetic descent', ['--no-memetic']),
    'no_groupmove':  ('intensification', 'no group moves', ['--no-groupmove']),
    'no_ils':        ('intensification', 'no final ILS', ['--no-ils']),
    'no_epslns':     ('middle of front', 'no eps-LNS', ['--eps-per-gen', '0', '--eps-final', '0']),
    'no_gap':        ('middle of front', 'no gap descent', ['--gap-final', '0']),
    'plain':         ('all', 'plain NSGA-II', ['--plain']),
    # confirmation run: the three components without a measurable contribution removed together
    'reduced':       ('simplified', 'no core/memetic/groupmove', ['--no-core', '--no-memetic', '--no-groupmove']),
}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    r = sub.add_parser('calistir'); r.add_argument('--workers', type=int, default=1)
    r.add_argument('--seeds', nargs='+', default=D.SEEDS); r.add_argument('--part', default=None)
    r.add_argument('--out', default=os.path.join(_HERE, 'abl'))
    s = sub.add_parser('analiz'); s.add_argument('--out', default=os.path.join(_HERE, 'abl'))
    s.add_argument('--final', default=None); s.add_argument('--pilot', default=None)
    a = ap.parse_args()
    D.CONFIGS.clear(); D.CONFIGS.update(COMPONENTS)
    D.BASE_ARGS[:] = []          # final settings = current defaults (300 generations, ILS 5000)
    if a.cmd == 'calistir':
        D.calistir(a)
    else:
        a.prefix = 'ablasyon'; D.analiz(a, base='full')


if __name__ == '__main__':
    main()
