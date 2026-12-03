"""Confusion matrices, raw chi-square distributions and mean JPEG DCT histograms."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import gzip
import hashlib
import json
import os
from pathlib import Path

os.environ.setdefault('MPLCONFIGDIR','/tmp/steganografia-matplotlib')
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

from statistical import VARIANTS, confusion_metrics

LABELS=('Czysty','Lorem ipsum','Losowe bajty')
COLORS=('#64748b','#e58a23','#14967f')


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def save_csv(path,rows):
    with path.open('w',newline='',encoding='utf-8') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
        writer.writeheader(); writer.writerows(rows)


def mean_histograms(rows):
    """Mean of per-image probabilities AND mean raw counts, full signed support."""
    totals=defaultdict(Counter)
    probability_sums=defaultdict(Counter)
    image_counts=Counter()
    for row in rows:
        if not row['variant'].startswith('jpeg'):
            continue
        for kind in ('ac','dc'):
            combined=Counter()
            for component,data in row['dct']['components'].items():
                h=data[kind]
                counts=Counter(dict(zip(h['values'],h['counts'])))
                combined.update(counts)
                key=(row['variant'],component,kind)
                total=sum(counts.values())
                if total:
                    totals[key].update(counts)
                    probability_sums[key].update({v:c/total for v,c in counts.items()})
                    image_counts[key]+=1
            key=(row['variant'],'all',kind)
            total=sum(combined.values())
            if total:
                totals[key].update(combined)
                probability_sums[key].update({v:c/total for v,c in combined.items()})
                image_counts[key]+=1
    export=[]
    lookup={}
    for key in sorted(totals):
        n=image_counts[key]
        lookup[key]={v:probability_sums[key][v]/n for v in totals[key]}
        for value in sorted(totals[key]):
            export.append({'variant':key[0],'component':key[1],'kind':key[2], 'value':value,
                           'mean_fraction':probability_sums[key][value]/n,
                           'mean_count':totals[key][value]/n,'n_images':n})
    return lookup,export


def confusion_plot(entries,combined,output,name,subtitle):
    selected=[r for r in entries if (r['payload']=='all')==combined]
    fig,axes=plt.subplots(1 if combined else 2,2,figsize=(11,6.6 if combined else 10))
    for ax,entry in zip(axes.flat,selected):
        matrix=np.array(entry['matrix_actual_rows_predicted_columns'])
        proportions=matrix/matrix.sum(axis=1,keepdims=True)
        ax.imshow(proportions,cmap='Blues',vmin=0,vmax=1)
        for i,j,code in ((0,0,'TN'),(0,1,'FP'),(1,0,'FN'),(1,1,'TP')):
            ax.text(j,i,f'{code} = {matrix[i,j]}\n{proportions[i,j]:.1%} klasy',ha='center',va='center',fontsize=13,color='white' if proportions[i,j]>.55 else '#0f172a')
        payload={'all':'tekst + losowe','lorem':'Lorem ipsum','random':'losowe bajty'}[entry['payload']]
        ax.set_title(f"{entry['family'].upper()} · {payload} · N={entry['n']}")
        ax.set_xticks([0,1],['Czysty','Stego']); ax.set_yticks([0,1],['Czysty','Stego'])
        ax.set_xlabel('Decyzja detektora'); ax.set_ylabel('Stan rzeczywisty')
    fig.suptitle('Macierze pomyłek nowych detektorów',fontsize=15)
    caption=subtitle+'\nKlasa dodatnia = ukryte dane; procenty wierszowe. Czyste obrazy liczone raz w każdej macierzy.'
    save(fig,output,name,caption)


def save(fig,output,name,caption):
    fig.text(.02,.015,caption,fontsize=9,color='#475569',va='bottom')
    fig.tight_layout(rect=(0,.10,1,.93))
    for extension in ('png','svg'):
        fig.savefig(output/f'{name}.{extension}',dpi=180,facecolor='white')
    plt.close(fig)


def generate(data,evaluation,output,role):
    output.mkdir(parents=True,exist_ok=True)
    with gzip.open(data/'raw_measurements.jsonl.gz','rt',encoding='utf-8') as stream:
        rows=[json.loads(line) for line in stream]
    counts=Counter(r['variant'] for r in rows)
    if set(counts)!=set(VARIANTS) or len(set(counts.values()))!=1:
        raise ValueError('Wymagany komplet sześciu wariantów każdego zdjęcia')
    n=counts['png_clean']
    with (evaluation/'predictions.csv').open() as stream:
        predictions=list(csv.DictReader(stream))
    if {(r['id'],r['variant']) for r in rows}!={(r['id'],r['variant']) for r in predictions}:
        raise ValueError('Pomiary i decyzje dotyczą różnych prób')
    if (evaluation/'inputs.json').exists():
        expected=read_json(evaluation/'inputs.json')['files']['raw_measurements.jsonl.gz']
        if hashlib.sha256((data/'raw_measurements.jsonl.gz').read_bytes()).hexdigest()!=expected:
            raise ValueError('Niezgodny hash pomiarów źródłowych')
    metrics=confusion_metrics(read_json(evaluation/'evaluation.json'))
    test_n=metrics[0]['tn']+metrics[0]['fp']
    subtitle=(f'Niezależny test: {test_n} nowych zdjęć; modele i progi zamrożone przed pomiarem.' if role=='independent'
              else f'Wynik rozwojowy: {test_n} wcześniej oglądanych zdjęć testowych; wymaga niezależnej weryfikacji.')
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'svg.fonttype':'none'})
    figures=[]
    confusion_plot(metrics,True,output,'01-macierze',subtitle)
    figures.append(('01-macierze','Macierze pomyłek · oba payloady'))
    confusion_plot(metrics,False,output,'02-macierze-payloady',subtitle)
    figures.append(('02-macierze-payloady','Macierze pomyłek · osobno Lorem i losowe'))

    chi_rows=[]
    for row in rows:
        if row['variant'].startswith('png'):
            for channel in 'RGB':
                result=row['chi_square']['channels'][channel]['global']
                chi_rows.append({'id':row['id'],'split':row['split'],'variant':row['variant'],'channel':channel,
                                 'chi_square':result['statistic'],'degrees_of_freedom':result['degrees_of_freedom'],
                                 'p_value':result['p_value'],'sample_count':result['sample_count']})
    save_csv(output/'chi_square_values.csv',chi_rows)
    values=np.array([r['chi_square'] for r in chi_rows],dtype=float)
    if not np.all(np.isfinite(values)) or np.any(values<=0):
        raise ValueError('Histogram logarytmiczny wymaga dodatnich, skończonych statystyk')
    edges=np.geomspace(values.min()*.95,values.max()*1.05,46)
    fig,axes=plt.subplots(1,3,figsize=(14,5.7),sharey=True)
    histogram_rows=[]
    for ax,channel in zip(axes,'RGB'):
        for variant,label,color in zip(VARIANTS[:3],LABELS,COLORS):
            samples=[r['chi_square'] for r in chi_rows if r['variant']==variant and r['channel']==channel]
            frequencies,_=np.histogram(samples,bins=edges)
            percentages=frequencies/len(samples)*100
            ax.stairs(percentages,edges,color=color,label=label,linewidth=2)
            for left,right,count in zip(edges[:-1],edges[1:],frequencies):
                histogram_rows.append({'channel':channel,'variant':variant,'left':left,'right':right,'count':int(count),
                                       'fraction':float(count/len(samples)),'n_images':len(samples)})
        ax.set_xscale('log'); ax.set_title(f'Kanał {channel}')
        ax.set_xlabel('Surowa statystyka χ² · oś logarytmiczna')
        ax.grid(alpha=.18); ax.spines[['top','right']].set_visible(False)
    axes[0].set_ylabel('Udział zdjęć w przedziale [%]'); axes[-1].legend(frameon=False)
    fig.suptitle(f'Histogram wartości χ² · {n} PNG w każdym wariancie',fontsize=15)
    save(fig,output,'03-histogram-chi-square',f'Jedna globalna wartość na zdjęcie i kanał; bez dzielenia przez ν i bez uśredniania RGB. Te same przedziały dla wszystkich serii.\nPrzedziały równe w skali logarytmicznej; wysokość = odsetek zdjęć, nie gęstość. Statystyka zależy także od rozmiaru obrazu.')
    save_csv(output/'chi_square_bins.csv',histogram_rows)
    figures.append(('03-histogram-chi-square','Histogramy surowych χ² · R, G i B'))

    histograms,dct_rows=mean_histograms(rows)
    save_csv(output/'mean_dct_histograms.csv',dct_rows)
    variants=VARIANTS[3:]
    values=sorted(set().union(*(histograms[v,'all','ac'] for v in variants)))
    fig,axes=plt.subplots(1,2,figsize=(13,5.8))
    for variant,label,color in zip(variants,LABELS,COLORS):
        h=histograms[variant,'all','ac']
        axes[0].plot(values,[h.get(v,0)*100 for v in values],label=label,color=color,linewidth=1.5)
    axes[0].set_yscale('log'); axes[0].set_title('Pełen zakres, łącznie z zerami')
    axes[0].set_xlabel('Wartość AC'); axes[0].set_ylabel('Średni udział [%] · oś logarytmiczna')
    zoom=np.r_[np.arange(-8,0),np.arange(1,9)]
    for offset,variant,label,color in zip((-.25,0,.25),variants,LABELS,COLORS):
        h=histograms[variant,'all','ac']
        axes[1].bar(np.arange(len(zoom))+offset,[h.get(int(v),0)*100 for v in zoom],width=.25,color=color,label=label)
    axes[1].set_xticks(range(len(zoom)),[str(v) for v in zoom]); axes[1].set_title('Powiększenie −8…−1 i 1…8, bez słupka 0')
    axes[1].set_xlabel('Wartość AC'); axes[1].set_ylabel('Średni udział [%]')
    for ax in axes:
        ax.grid(axis='y',alpha=.18); ax.set_axisbelow(True); ax.spines[['top','right']].set_visible(False)
    axes[0].legend(frameon=False)
    zero_text='; '.join(f'{label}: {histograms[v,"all","ac"].get(0,0):.1%}' for v,label in zip(variants,LABELS))
    fig.suptitle(f'Uśredniony histogram AC DCT · Y + Cb + Cr · {n} JPEG',fontsize=15)
    save(fig,output,'04-dct-ac',f'Średnia z histogramów znormalizowanych osobno dla każdego zdjęcia; równa waga zdjęć. Powiększenie bez ponownej normalizacji.\nŚredni udział zer: {zero_text}. Pełne wartości i średnie liczności są w CSV.')
    figures.append(('04-dct-ac','Uśrednione AC DCT · pełen zakres i powiększenie'))

    fig,axes=plt.subplots(1,3,figsize=(14,5.8),sharey=True)
    for ax,component in zip(axes,('Y','Cb','Cr')):
        for offset,variant,label,color in zip((-.25,0,.25),variants,LABELS,COLORS):
            h=histograms[variant,component,'ac']
            ax.bar(np.arange(len(zoom))+offset,[h.get(int(v),0)*100 for v in zoom],width=.25,color=color,label=label)
        ax.set_xticks(range(len(zoom)),[str(v) for v in zoom],fontsize=8)
        ax.set_title(component); ax.set_xlabel('Wartość AC (0 pominięte)')
        ax.grid(axis='y',alpha=.18); ax.set_axisbelow(True); ax.spines[['top','right']].set_visible(False)
    axes[0].set_ylabel('Średni udział wśród wszystkich AC komponentu [%]'); axes[-1].legend(frameon=False)
    fig.suptitle(f'Uśrednione histogramy AC osobno dla Y, Cb i Cr · {n} JPEG',fontsize=15)
    save(fig,output,'05-dct-komponenty','Każde zdjęcie ma równą wagę. Pokazano tylko wartości −8…−1 i 1…8; normalizacja obejmuje również zera i ogony.\nNie łączymy w tym wykresie rozkładów różnych komponentów. CSV zachowuje pełny zakres.')
    figures.append(('05-dct-komponenty','Histogramy AC DCT · osobno Y, Cb i Cr'))

    fig,axes=plt.subplots(1,3,figsize=(14,5.8))
    for ax,component in zip(axes,('Y','Cb','Cr')):
        dc_values=sorted(set().union(*(histograms[v,component,'dc'] for v in variants)))
        for variant,label,color,style in zip(variants,LABELS,COLORS,('-','--',':')):
            h=histograms[variant,component,'dc']
            ax.plot(dc_values,[h.get(v,0)*100 for v in dc_values],color=color,linestyle=style,label=label,linewidth=1.7)
        ax.set_title(component); ax.set_xlabel('Wartość DC'); ax.set_ylabel('Średni udział [%]')
        ax.grid(alpha=.18); ax.spines[['top','right']].set_visible(False)
    axes[-1].legend(frameon=False)
    fig.suptitle(f'Uśrednione histogramy DC DCT · {n} JPEG',fontsize=15)
    save(fig,output,'06-dct-dc','DC i AC pokazano osobno. Nasz JSteg modyfikuje wyłącznie AC, więc histogramy DC tych samych obrazów pokrywają się.\nHistogram każdego zdjęcia normalizowany osobno; równa waga zdjęć, pełen zakres DC.')
    figures.append(('06-dct-dc','Histogramy DC DCT · kontrola niezmienionych współczynników'))

    heading=f'Wykresy nowych detektorów · {n} zdjęć'
    gallery=[f'# {heading}','',subtitle,'',
        f'Histogramy opisują wszystkie {n} zdjęć w tej próbie. Macierze dotyczą {test_n} źródeł testowych i ich wariantów; czyste obrazy nie są podwajane przy łączeniu payloadów.',
        'Dane PNG i JPEG pochodzą z tych samych źródeł. W każdym formacie oddzielono czyste, Lorem ipsum i losowe bajty.','']
    for name,title in figures:
        gallery += [f'## {title}','',f'![{title}]({name}.png)','',f'[SVG do prezentacji]({name}.svg)','']
    gallery += ['## Dane do własnych wykresów','',
        '- [Wartości χ² każdego zdjęcia i kanału](chi_square_values.csv)',
        '- [Przedziały i liczności histogramów χ²](chi_square_bins.csv)',
        '- [Pełne średnie histogramy DCT: udziały i liczności](mean_dct_histograms.csv)','']
    (output/'README.md').write_text('\n'.join(gallery),encoding='utf-8')
    manifest={'source_data':str(data.resolve()),'evaluation':str(evaluation.resolve()),'role':role,'histogram_images':n,
              'confusion_test_images':test_n,'raw_sha256':hashlib.sha256((data/'raw_measurements.jsonl.gz').read_bytes()).hexdigest(),
              'histogram_weighting':'mean of per-image normalized frequencies; CSV also contains mean raw counts',
              'chi_square':'global raw statistic, separate R/G/B, common logarithmic bin edges'}
    (output/'plot_sources.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
    summary=evaluation/'summary.md'
    if summary.exists():
        text=summary.read_text()
        marker='\n<!-- distribution-gallery -->'
        text=text.split(marker)[0].rstrip()
        relative=os.path.relpath(output/'README.md',evaluation)
        text+=marker+f'\n\n## Histogramy i macierze\n\n[Otwórz zestaw wykresów]({relative})\n'
        summary.write_text(text,encoding='utf-8')
    return output


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,required=True,help='Folder z raw_measurements.jsonl.gz')
    parser.add_argument('--evaluation',type=Path,required=True,help='Wyniki nowych reguł z predictions.csv i evaluation.json')
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--role',choices=('development','independent'),required=True)
    args=parser.parse_args()
    print(generate(args.data,args.evaluation,args.output,args.role))

if __name__=='__main__':
    main()
