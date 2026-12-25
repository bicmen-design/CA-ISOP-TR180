"""Figure: (a) best-known front of one instance (cost vs carbon, colour = delivery days) with AUGMECON points;
(b) share of the attainable carbon reduction vs extra cost, median and interquartile range over instances.

  python fig_tradeoff.py --runs F1 F2 ... --example tr_n40_m10_r2_k10_l5_s53 --final ... --pilot ... --out fig.pdf
"""
import argparse, glob, json, os, sys
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
from instance_io import load_instance
from cephe_karsilastir import aug_points
from yonetsel import nd2, nd3

INK, INK2, GRID = '#191919', '#666666', '#e6e6e6'
DAYS = {1.0: '#6aabf1', 2.0: '#2370cd', 3.0: '#0e3d7e'}   # one blue ramp, light = fast
BLUE, BAND = '#257de0', '#cce3fd'


def union_front(name, runs):
    uniq = {}
    for folder in runs:
        for f in glob.glob(os.path.join(folder, 'fronts', f'{name}_s*.json')):
            for p in json.load(open(f))['points']:
                uniq.setdefault(tuple(round(x, 9) for x in p['fitness']), tuple(p['source_assignment']))
    return nd3(list(uniq.items()))


def style(ax):
    for s in ('top', 'right'): ax.spines[s].set_visible(False)
    for s in ('left', 'bottom'): ax.spines[s].set_color(INK2); ax.spines[s].set_linewidth(0.6)
    ax.tick_params(colors=INK2, labelsize=8, width=0.6, length=3)
    ax.grid(True, color=GRID, linewidth=0.5); ax.set_axisbelow(True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--runs', nargs='+', required=True)
    ap.add_argument('--example', required=True)
    ap.add_argument('--final', required=True); ap.add_argument('--pilot', default=None)
    ap.add_argument('--root', default=os.path.join(_HERE, 'problem_sets_fixed_180'))
    ap.add_argument('--out', required=True)
    ap.add_argument('--xmax', type=float, default=10.0)
    a = ap.parse_args()
    plt.rcParams.update({'font.family': 'serif', 'font.serif': ['cmr10', 'DejaVu Serif'], 'mathtext.fontset': 'cm',
                         'axes.unicode_minus': False, 'axes.formatter.use_mathtext': True, 'font.size': 8,
                         'axes.labelcolor': INK, 'axes.labelsize': 8})
    fig, (A, B) = plt.subplots(1, 2, figsize=(5.16, 2.45), gridspec_kw=dict(wspace=0.38))

    # (a) example front
    front = union_front(a.example, a.runs)
    k0 = min(f[0] for f, _ in front)
    for dd, col in DAYS.items():
        pts = [f for f, _ in front if abs(f[2] - dd) < 1e-9]
        if pts:
            A.scatter([p[1] for p in pts], [100 * (p[0] - k0) / k0 for p in pts], s=7, color=col,
                      linewidths=0, label=f'{int(dd)} day' + ('s' if dd > 1 else ''), zorder=2)
    d, _ = load_instance(os.path.join(a.root, a.example))
    aug = aug_points(a.example, d, a.final, a.pilot) or []
    if aug:
        A.scatter([p[1] for p in aug], [100 * (p[0] - k0) / k0 for p in aug], s=26, marker='s', facecolors='none',
                  edgecolors=INK, linewidths=0.8, label='AUGMECON', zorder=3)
    cc = nd2(front)
    A.plot([f[1] for f, _ in cc], [100 * (f[0] - k0) / k0 for f, _ in cc], color=INK2, linewidth=0.6,
           drawstyle='steps-post', zorder=1)
    A.set_xlabel(r'Carbon (kg CO$_2$e)'); A.set_ylabel('Extra cost over the cheapest plan (%)')
    n = a.example.split('_')
    A.set_title(rf'(a) Best-known front, $|I|={int(n[1][1:])}$, $|J|={int(n[2][1:])}$', fontsize=8, color=INK, loc='left')
    style(A)
    A.legend(frameon=False, fontsize=7, handletextpad=0.2, borderaxespad=0.2, labelcolor=INK2, loc='upper right')

    # (b) diminishing returns over all instances
    names = sorted({os.path.basename(f).rsplit('_s', 1)[0] for f in glob.glob(os.path.join(a.runs[0], 'fronts', '*.json'))})
    xs = np.linspace(0, a.xmax, 201); curves = []
    for name in names:
        cc = nd2(union_front(name, a.runs))
        k0, c0, c1 = cc[0][0][0], cc[0][0][1], cc[-1][0][1]
        if c0 - c1 < 1e-12: continue
        ext = np.array([100 * (f[0] - k0) / k0 for f, _ in cc]); red = np.array([100 * (c0 - f[1]) / (c0 - c1) for f, _ in cc])
        curves.append([red[ext <= x + 1e-12].max() for x in xs])
    C = np.array(curves)
    q1, med, q3 = np.percentile(C, [25, 50, 75], axis=0)
    B.fill_between(xs, q1, q3, color=BAND, linewidth=0, label='interquartile range')
    B.plot(xs, med, color=BLUE, linewidth=2, label='median')
    for x in (1, 5):
        i = int(round(x / a.xmax * (len(xs) - 1)))
        B.annotate(f'{med[i]:.0f}%', (xs[i], med[i]), xytext=(4, -10), textcoords='offset points', fontsize=7, color=INK)
        B.plot([xs[i]], [med[i]], 'o', color=BLUE, markersize=4, markeredgecolor='white', markeredgewidth=0.8)
    B.set_xlim(0, a.xmax); B.set_ylim(0, 102)
    B.set_xlabel('Extra cost over the cheapest plan (%)'); B.set_ylabel('Share of attainable carbon reduction (%)')
    B.set_title(rf'(b) All instances ($n={len(curves)}$)', fontsize=8, color=INK, loc='left')
    style(B)
    B.legend(frameon=False, fontsize=7, loc='lower right', labelcolor=INK2)
    fig.savefig(a.out, bbox_inches='tight', pad_inches=0.02)
    fig.savefig(os.path.splitext(a.out)[0] + '.png', dpi=200, bbox_inches='tight', pad_inches=0.02)
    print('written', a.out, 'instances in (b):', len(curves), 'median at 1%/5%:',
          round(float(med[int(round(1 / a.xmax * 200))]), 1), round(float(med[int(round(5 / a.xmax * 200))]), 1))


if __name__ == '__main__':
    main()
