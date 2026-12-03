"""Generate PNG/SVG figures from pilot measurements, without reading photos."""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import os
from pathlib import Path

os.environ.setdefault('MPLCONFIGDIR', '/tmp/steganografia-matplotlib')
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
import numpy as np

from statistical import confusion_metrics

VARIANTS = ('png_clean', 'png_lorem', 'png_random', 'jpeg_clean', 'jpeg_lorem', 'jpeg_random')
LABELS = ('Czysty PNG', 'PNG · Lorem', 'PNG · losowe', 'Czysty JPEG', 'JPEG · Lorem', 'JPEG · losowe')
COLORS = ('#64748b', '#e58a23', '#14967f') * 2


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def save(fig, output, name, caption):
    fig.text(.02, .015, caption, fontsize=9, color='#475569', va='bottom')
    fig.tight_layout(rect=(0, .09, 1, .94))
    for extension in ('png', 'svg'):
        fig.savefig(output / f'{name}.{extension}', dpi=170, facecolor='white')
    plt.close(fig)


def distributions(ax, groups, labels, colors, *, seed=42):
    positions = np.arange(1, len(groups) + 1)
    boxes = ax.boxplot(groups, positions=positions, tick_labels=labels, patch_artist=True, showfliers=False,
                       medianprops={'color':'#0f172a', 'linewidth':1.6})
    rng = np.random.default_rng(seed)
    for position, values, box, color in zip(positions, groups, boxes['boxes'], colors):
        box.set_facecolor(color)
        box.set_alpha(.25)
        ax.scatter(position + rng.uniform(-.13, .13, len(values)), values, s=12, color=color, alpha=.7, zorder=3)
    ax.spines[['top','right']].set_visible(False)
    ax.grid(axis='y', alpha=.18)
    ax.set_axisbelow(True)


def generate(results, details=None):
    output = results / 'figures'
    output.mkdir(exist_ok=True, parents=True)
    with (results / 'measurements.csv').open(newline='', encoding='utf-8') as stream:
        rows = list(csv.DictReader(stream))
    grouped = {variant:[r for r in rows if r['variant']==variant] for variant in VARIANTS}
    counts = {len(group) for group in grouped.values()}
    if len(counts) != 1 or not rows:
        raise ValueError('Wymagane kompletne dane sześciu wariantów')
    n = counts.pop()
    plt.rcParams.update({'font.family':'DejaVu Sans', 'font.size':10, 'axes.titlesize':12,
                         'figure.titlesize':15, 'svg.fonttype':'none'})
    figures = []

    fig, ax = plt.subplots(figsize=(11,5.5))
    distributions(ax, [[float(r['seconds']) for r in grouped[v]] for v in VARIANTS], LABELS, COLORS)
    ax.set_yscale('log')
    ax.set_ylabel('Czas wariantu [s] · skala logarytmiczna')
    fig.suptitle(f'Czas przetwarzania · {n} zdjęć × 6 wariantów')
    save(fig, output, '01-czasy', 'Punkt = zdjęcie; pudełko = kwartyle, linia = mediana, wąsy = do 1,5 IQR.\nCzas obejmuje zapis, odczyt, kontrolę ramki i analizę; wariant czysty PNG obejmuje analizę gotowej kopii.')
    figures.append(('01-czasy', 'Czasy przetwarzania'))

    fig, axes = plt.subplots(1,2,figsize=(11,5.5))
    png = VARIANTS[:3]
    chi = [[np.mean([float(r[f'chi_{c}_statistic'])/float(r[f'chi_{c}_degrees_of_freedom']) for c in 'RGB']) for r in grouped[v]] for v in png]
    p_values = [[np.mean([float(r[f'chi_{c}_p_value']) for c in 'RGB']) for r in grouped[v]] for v in png]
    labels = ('Czysty', 'Lorem ipsum', 'Losowe bajty')
    distributions(axes[0], chi, labels, COLORS[:3])
    axes[0].set_yscale('log')
    axes[0].axhline(1, linestyle='--', color='#475569', linewidth=1)
    axes[0].set_ylabel('Średnia χ² / ν kanałów RGB · skala log.')
    axes[0].set_title('Odchylenie par od równowagi 50/50')
    distributions(axes[1], p_values, labels, COLORS[:3])
    axes[1].set_ylim(-.04,1.04)
    axes[1].set_ylabel('Średnia globalnych wartości p RGB')
    axes[1].set_title('Cecha używana przez prosty detektor PNG')
    fig.suptitle(f'Ślad LSB w PNG · wszystkie {n} zdjęć')
    save(fig,output,'02-chi-kwadrat','Losowe bity wyrównują pary wartości, a powtarzany tekst ma inną strukturę bitów.\nŚrednia p jest cechą empiryczną; nie jest prawdopodobieństwem steganografii. Zera mogą wynikać z niedomiaru float.')
    figures.append(('02-chi-kwadrat','χ² i wartości p dla PNG'))

    evaluation = {r['variant']:r for r in read_json(results/'evaluation.json')}
    fig, axes = plt.subplots(1,2,figsize=(11,5.5),sharey=True)
    for family, ax in zip(('png','jpeg'),axes):
        entries = [evaluation[family+'_'+kind] for kind in ('clean','lorem','random')]
        rates = np.array([e['rate'] for e in entries])
        bounds = np.array([e['wilson95'] for e in entries])
        ax.bar(range(3),rates*100,color=COLORS[:3],width=.65,alpha=.85)
        ax.errorbar(range(3), rates*100, yerr=np.maximum(0,np.array([rates-bounds[:,0],bounds[:,1]-rates]))*100,fmt='none',ecolor='#0f172a',capsize=6)
        for index,e in enumerate(entries):
            ax.text(index, -12, f"{e['alarms']}/{e['n']}", ha='center', color='#334155', fontweight='bold')
        ax.set_xticks(range(3), ['Czysty\n(FPR)','Lorem\n(TPR)','Losowe\n(TPR)'])
        ax.set_ylim(-18,112)
        ax.set_yticks([0,25,50,75,100])
        ax.yaxis.set_major_formatter(PercentFormatter(100))
        ax.set_title('PNG · średnia p RGB' if family=='png' else 'JPEG · histogram AC i Hellinger')
        ax.spines[['top','right']].set_visible(False)
        ax.grid(axis='y',alpha=.18)
        ax.set_axisbelow(True)
    axes[0].set_ylabel('Udział zdjęć wywołujących alarm')
    fig.suptitle('Detekcja na osobnym zbiorze testowym')
    save(fig,output,'03-detekcja','Kreski: 95% przedziały Wilsona. FPR = fałszywe alarmy; TPR = wykrycia. Liczby pod słupkami: alarmy / liczba zdjęć.\nProgi wyznaczono na odrębnej czystej kalibracji; przedziały zakładają niezależność zdjęć.')
    figures.append(('03-detekcja','Wykrycia i fałszywe alarmy'))

    paired = read_json(results/'paired_analysis.json')
    fig, ax = plt.subplots(figsize=(9,5.5))
    distances = [[r['paired_ac_hellinger'] for r in paired if r['variant']==v] for v in VARIANTS[4:]]
    distributions(ax, distances, ('JPEG · Lorem ipsum','JPEG · losowe bajty'), COLORS[1:3])
    ax.set_ylabel('Odległość Hellingera histogramów wszystkich AC')
    ax.set_ylim(bottom=0)
    fig.suptitle('Zmiana histogramu względem tego samego czystego JPEG')
    save(fig,output,'04-dct-odleglosc',f'Porównanie parami dla wszystkich {n} zdjęć, wszystkie komponenty JPEG. Zero = identyczne rozkłady.\nTo opis różnicy przy znanym oryginale, a nie ocena samodzielnego detektora ani prawdopodobieństwo wiadomości.')
    figures.append(('04-dct-odleglosc','Zmiana histogramu DCT względem oryginału'))

    # Detailed reports contain only numeric features; photo pixels are never opened.
    if details is not None:
        reports = [read_json(p) for p in sorted((details/'images').glob('*/report.json'))]
        detail_rows = [r for report in reports for r in report['rows']]
    elif (results/'raw_measurements.jsonl.gz').exists():
        with gzip.open(results/'raw_measurements.jsonl.gz','rt',encoding='utf-8') as stream:
            detail_rows = [json.loads(line) for line in stream]
    else:
        detail_rows = None
    if detail_rows is not None:
        if {(r['id'],r['variant']) for r in detail_rows} != {(r['id'],r['variant']) for r in rows}:
            raise ValueError('Raporty szczegółowe nie odpowiadają measurements.csv')
        variants = VARIANTS[3:]
        values = np.array([*range(-8,0), *range(1,9)])
        fig, ax = plt.subplots(figsize=(12,5.7))
        zeros = []
        for offset, variant, label, color in zip((-.25,0,.25),variants,labels,COLORS[:3]):
            distributions_y = []
            for row in (r for r in detail_rows if r['variant']==variant):
                h = row['dct']['components']['Y']['ac']
                total = sum(h['counts'])
                probabilities = {v:c/total for v,c in zip(h['values'],h['counts'])}
                distributions_y.append([probabilities.get(int(v),0) for v in values])
                zeros.append((variant, probabilities.get(0,0)))
            ax.bar(np.arange(len(values))+offset,np.mean(distributions_y,axis=0)*100,width=.25,label=label,color=color,alpha=.85)
        ax.set_xticks(np.arange(len(values)),[str(v) for v in values])
        ax.set_xlabel('Wartość skwantyzowanego współczynnika AC · komponent Y')
        ax.set_ylabel('Średni udział wśród wszystkich AC Y [%]')
        ax.legend(frameon=False)
        ax.spines[['top','right']].set_visible(False)
        ax.grid(axis='y',alpha=.18)
        ax.set_axisbelow(True)
        zero_text = '; '.join(f'{label}: {np.mean([p for v,p in zeros if v==variant]):.1%}' for variant,label in zip(variants,labels))
        fig.suptitle(f'Histogram DCT · średnia z {n} zdjęć JPEG')
        save(fig,output,'05-histogram-dct','Każde zdjęcie ma równą wagę. Pokazano tylko wartości −8…−1 i 1…8, bez ponownej normalizacji.\nDominujący słupek 0 pominięto dla czytelności. Średni udział zer: '+zero_text+'.')
        figures.append(('05-histogram-dct','Histogramy AC luminancji JPEG'))

    confusion = confusion_metrics(list(evaluation.values()))
    test_n = evaluation['png_clean']['n']
    for name, combined in (('06-macierze-pomylek',True), ('07-macierze-payloady',False)):
        selected = [entry for entry in confusion if (entry['payload']=='all') == combined]
        fig, axes = plt.subplots(1 if combined else 2, 2, figsize=(11,6.6 if combined else 10))
        for ax, entry in zip(axes.flat,selected):
            matrix = np.array(entry['matrix_actual_rows_predicted_columns'])
            fractions = np.divide(matrix,matrix.sum(axis=1,keepdims=True),out=np.zeros_like(matrix,dtype=float),where=matrix.sum(axis=1,keepdims=True)!=0)
            ax.imshow(fractions,cmap='Blues',vmin=0,vmax=1)
            for i,j,code in ((0,0,'TN'),(0,1,'FP'),(1,0,'FN'),(1,1,'TP')):
                ax.text(j,i,f'{code} = {matrix[i,j]}\n{fractions[i,j]:.1%} klasy',ha='center',va='center',fontsize=14,color='white' if fractions[i,j]>.55 else '#0f172a')
            ax.set_xticks([0,1],['Czysty','Stego'])
            ax.set_yticks([0,1],['Czysty','Stego'])
            ax.set_xlabel('Decyzja detektora')
            ax.set_ylabel('Stan rzeczywisty')
            payload_label = {'all':'tekst + losowe','lorem':'Lorem ipsum','random':'losowe bajty'}[entry['payload']]
            ax.set_title(f"{entry['family'].upper()} · {payload_label} · N={entry['n']}")
            ax.set_xticks([.5],minor=True)
            ax.set_yticks([.5],minor=True)
            ax.grid(which='minor',color='white',linewidth=3)
            ax.tick_params(which='minor',bottom=False,left=False)
        fig.suptitle('Macierze pomyłek · odrębny zbiór testowy')
        caption = ('Klasa dodatnia = ukryte dane. Kolor i procenty odnoszą się do rzeczywistej klasy (wiersza).\n'
                   + (f'{test_n} czystych + {2*test_n} stego na format; czyste liczone raz. Warianty tych samych {test_n} zdjęć.' if combined else f'{test_n} czystych + {test_n} stego na porównanie; ten sam zbiór czystych w obu porównaniach payloadów.'))
        save(fig,output,name,caption)
        figures.append((name,'Macierze pomyłek · oba payloady' if combined else 'Macierze pomyłek · osobno tekst i losowe dane'))

    links = ['# Wykresy pilotażu statystycznego', '', 'Wykresy utworzono z zapisanych pomiarów; bez ponownego przetwarzania zdjęć.',
             f'Liczba zdjęć: {n}; sześć wariantów każdego zdjęcia. Pełne wyniki: [raport](../summary.md).', '']
    for name,title in figures:
        links += [f'## {title}', '', f'![{title}]({name}.png)', '', f'[SVG do prezentacji]({name}.svg)', '']
    (output/'README.md').write_text('\n'.join(links),encoding='utf-8')
    summary = results/'summary.md'
    if summary.exists():
        content = summary.read_text(encoding='utf-8')
        marker = '\n<!-- statistical-figures -->'
        content = content.split(marker)[0].rstrip()
        content += marker+'\n\n## Wykresy\n\n[Zobacz wszystkie wykresy](figures/README.md) · [macierze pomyłek](figures/06-macierze-pomylek.svg) · [wykrycia i fałszywe alarmy](figures/03-detekcja.svg)\n\n![Macierze pomyłek PNG i JPEG](figures/06-macierze-pomylek.png)\n\n![χ² i wartości p dla PNG](figures/02-chi-kwadrat.png)\n'
        summary.write_text(content,encoding='utf-8')
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results',type=Path,default=Path('benchmarks/results/statistical-div2k-50'))
    parser.add_argument('--details',type=Path,help='Katalog pilotażu z images/*/report.json, potrzebny do histogramu DCT')
    args = parser.parse_args()
    print(generate(args.results,args.details))

if __name__ == '__main__':
    main()
