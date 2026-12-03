"""Exploratory detector comparison on saved pilot data; never changes the baseline."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import gzip
import hashlib
import json
from pathlib import Path
import time
import zlib

import numpy as np
from PIL import Image

from statistical import VARIANTS, confusion_metrics, dump, write_confusion


def select_threshold(clean, positive, max_fpr=.05):
    """Use calibration labels only; a separating gap gets its midpoint."""
    clean, positive = np.asarray(clean,dtype=float), np.asarray(positive,dtype=float)
    if not clean.size or not positive.size or not np.all(np.isfinite(np.r_[clean,positive])):
        raise ValueError('Wymagane niepuste, skończone wyniki obu klas')
    if float(clean.max()) < float(positive.min()):
        return {'threshold':float((clean.max()+positive.min())/2), 'rule':'midpoint_of_calibration_gap', 'calibration_fpr':0., 'calibration_recall':1.}
    candidates = np.unique(np.r_[clean,positive])
    best = None
    for threshold in candidates:
        fpr = float(np.mean(clean > threshold))
        recall = float(np.mean(positive > threshold))
        if fpr <= max_fpr:
            rank = (recall,-fpr,float(threshold))
            if best is None or rank > best[0]:
                best = (rank,{'threshold':float(threshold),'rule':'max_recall_with_calibration_fpr_limit','calibration_fpr':fpr,'calibration_recall':recall})
    return best[1]


def jpeg_unit_score(row):
    h = row['dct']['all_ac']
    counts = dict(zip(h['values'],h['counts']))
    one = counts.get(-1,0) + counts.get(1,0)
    two = counts.get(-2,0) + counts.get(2,0)
    return two/(one+two) if one+two else 0.


def bitplane_feature(row, images_root):
    path = images_root/'images'/row['id']/(row['variant']+'.png')
    with Image.open(path) as image:
        rgb = np.asarray(image.convert('RGB'))
    packed = np.packbits((rgb.reshape(-1)&1),bitorder='big').tobytes()
    compressed = zlib.compress(packed,level=6)
    return {'id':row['id'],'split':row['split'],'variant':row['variant'],
            'lsb_bytes':len(packed),'zlib_bytes':len(compressed),
            'lsb_compressibility':1-len(compressed)/len(packed),
            'lsb_sha256':hashlib.sha256(packed).hexdigest()}


def save_csv(path, rows):
    with path.open('w',newline='',encoding='utf-8') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def compare(results, images_root, output, workers=4):
    output.mkdir(parents=True,exist_ok=True)
    identity={'baseline':str(results.resolve()),'files':{name:hashlib.sha256((results/name).read_bytes()).hexdigest() for name in ('predictions.csv','raw_measurements.jsonl.gz','evaluation.json')},'zlib_version':zlib.ZLIB_VERSION,'compression_level':6,'evaluation_status':'development_reuse_of_previously_inspected_test_set'}
    if (output/'bitplane_features.csv').exists():
        previous_path=output/'inputs.json'
        if not previous_path.exists() or json.loads(previous_path.read_text())['files']!=identity['files']:
            raise ValueError('Cache pochodzi z innych pomiarów; użyj nowego katalogu')
    dump(output/'inputs.json',identity)
    with (results/'predictions.csv').open() as stream:
        baseline=list(csv.DictReader(stream))
    expected={(r['id'],r['variant']) for r in baseline if r['variant'].startswith('png')}
    cache=output/'bitplane_features.csv'
    if cache.exists():
        with cache.open() as stream:
            features=list(csv.DictReader(stream))
        if {(r['id'],r['variant']) for r in features}!=expected:
            raise ValueError('Cache nie odpowiada próbie')
        for row in features:
            row['lsb_compressibility']=float(row['lsb_compressibility'])
    else:
        features=[]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures=[pool.submit(bitplane_feature,r,images_root) for r in baseline if r['variant'].startswith('png')]
            for future in as_completed(futures):
                features.append(future.result())
                if len(features)%100==0:
                    print(f'LSB: {len(features)}/{len(expected)}',flush=True)
        features.sort(key=lambda r:(r['id'],r['variant']))
        save_csv(cache,features)
    scores={(r['id'],r['variant']):{'png_compressibility':r['lsb_compressibility']} for r in features}
    with gzip.open(results/'raw_measurements.jsonl.gz','rt',encoding='utf-8') as stream:
        for line in stream:
            row=json.loads(line)
            if row['variant'].startswith('jpeg'):
                scores[row['id'],row['variant']]={'jpeg_unit_ratio':jpeg_unit_score(row)}
    calibration=[r for r in baseline if r['split']=='calibration']
    models={}
    for family,key,positive_variants in (
        ('png','png_compressibility',('png_lorem',)),
        ('jpeg','jpeg_unit_ratio',('jpeg_lorem','jpeg_random'))):
        clean=[scores[r['id'],r['variant']][key] for r in calibration if r['variant']==family+'_clean']
        positive=[scores[r['id'],r['variant']][key] for r in calibration if r['variant'] in positive_variants]
        models[family]=select_threshold(clean,positive)
        models[family]['feature']=key
        models[family]['clean_calibration_n']=len(clean)
        models[family]['stego_calibration_n']=len(positive)
    dump(output/'models.json',models)
    predictions=[]
    for row in baseline:
        family=row['variant'].split('_')[0]
        key=models[family]['feature']
        value=scores[row['id'],row['variant']][key]
        alarm=value>models[family]['threshold']
        if family=='png':
            alarm=alarm or bool(int(row['predicted_stego']))
        truth=int(row['actual_stego'])
        predictions.append({'id':row['id'],'split':row['split'],'variant':row['variant'],
            'actual_stego':truth,'baseline_predicted_stego':int(row['predicted_stego']),
            'baseline_score':float(row['score']),'baseline_threshold':float(row['threshold']),
            'new_feature':key,'new_score':value,'new_threshold':models[family]['threshold'],
            'predicted_stego':int(alarm),'outcome':('TP' if alarm else 'FN') if truth else ('FP' if alarm else 'TN')})
    save_csv(output/'predictions.csv',predictions)
    evaluation=[]
    for variant in VARIANTS:
        test=[r for r in predictions if r['variant']==variant and r['split']=='test']
        alarms=sum(r['predicted_stego'] for r in test)
        evaluation.append({'variant':variant,'n':len(test),'alarms':alarms,'rate':alarms/len(test)})
    dump(output/'evaluation.json',evaluation)
    confusion_text=write_confusion(output,evaluation)
    original_evaluation=json.loads((results/'evaluation.json').read_text())
    old={(r['family'],r['payload']):r for r in confusion_metrics(original_evaluation)}
    new=confusion_metrics(evaluation)
    lines=['# Eksperyment z poprawą detektorów', '',
        'To analiza rozwojowa na tej samej bazie 500 obrazów. Wyniki pierwotnego testu i histogramy były już oglądane i pomogły wybrać nowe cechy. Progi nowych cech wyznaczono wyłącznie na kalibracji, ale to nie jest nowy niezależny test. Potwierdzenie wymaga niewykorzystanych zdjęć oraz innych payloadów i poziomów zapełnienia.', '',
        'PNG: dotychczasowy alarm średniej p RGB LUB wysoka kompresowalność zapakowanego strumienia bitów LSB RGB (zlib, poziom 6). Powtarzany tekst ma regularny strumień; losowe bajty nadal wykrywa pierwotna reguła.',
        'JPEG: udział współczynników |AC|=2 wśród |AC|=1 i |AC|=2. Nasz JSteg zwiększa moduł współczynnika przy zmianie bitu, a część jedynek przechodzi w dwójki. Nie wymaga oryginału, odczytu ramki ani znajomości treści wiadomości.', '',
        'Jeżeli czyste i stego wyniki kalibracyjne rozdziela luka, próg jest jej środkiem. W przeciwnym razie maksymalizowana jest czułość przy kalibracyjnym FPR≤5%, z preferencją niższego FPR. Brak gwarancji tego FPR na nowych danych.', '',
        '| Format / payload | FN przed → po | FP przed → po | Recall przed → po | F1 przed → po |',
        '|---|---:|---:|---:|---:|']
    for entry in new:
        previous=old[entry['family'],entry['payload']]
        label={'all':'łącznie','lorem':'Lorem','random':'losowe'}[entry['payload']]
        lines.append(f"| {entry['family'].upper()} / {label} | {previous['fn']} → {entry['fn']} | {previous['fp']} → {entry['fp']} | {previous['recall']:.1%} → {entry['recall']:.1%} | {previous['f1']:.1%} → {entry['f1']:.1%} |")
    lines+=['',confusion_text,'','Surowe nowe cechy: bitplane_features.csv. Wszystkie wyniki, decyzje i progi: predictions.csv i models.json. Dotychczasowy katalog wyników pozostaje bez zmian.']
    (output/'summary.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    # Diagnostic threshold sweep: thresholds from clean calibration only, never test labels.
    sweep=[]
    for family in ('png','jpeg'):
        clean=[float(r['score']) for r in calibration if r['variant']==family+'_clean']
        for target in (.05,.10,.20):
            threshold=float(np.quantile(clean,1-target,method='higher'))
            for kind in ('clean','lorem','random'):
                test=[r for r in baseline if r['split']=='test' and r['variant']==family+'_'+kind]
                alarms=sum(float(r['score'])>threshold for r in test)
                sweep.append({'family':family,'target_calibration_fpr':target,'threshold':threshold,'variant':family+'_'+kind,'test_n':len(test),'test_alarms':alarms,'test_alarm_rate':alarms/len(test)})
    save_csv(output/'threshold_sweep.csv',sweep)
    plot_comparison(output,old,new)
    with (output/'summary.md').open('a',encoding='utf-8') as stream:
        stream.write('\n![Macierze przed i po](confusion-comparison.png)\n\nDobór progów: [dokumentacja scikit-learn](https://scikit-learn.org/stable/modules/classification_threshold.html). Reguła zmian JSteg: [kod projektu](../../../src/steganografia/jsteg.py).\n')
    return new


def plot_comparison(output,old,new,*,independent=False):
    import os
    os.environ.setdefault('MPLCONFIGDIR','/tmp/steganografia-matplotlib')
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    plt.rcParams.update({'font.family':'DejaVu Sans','svg.fonttype':'none'})
    fig,axes=plt.subplots(2,2,figsize=(11,10))
    improved={r['family']:r for r in new if r['payload']=='all'}
    for i,family in enumerate(('png','jpeg')):
        for j,entry in enumerate((old[family,'all'],improved[family])):
            ax=axes[i,j]
            matrix=np.array(entry['matrix_actual_rows_predicted_columns'])
            ratios=matrix/matrix.sum(axis=1,keepdims=True)
            ax.imshow(ratios,cmap='Blues',vmin=0,vmax=1)
            for row,col,code in ((0,0,'TN'),(0,1,'FP'),(1,0,'FN'),(1,1,'TP')):
                ax.text(col,row,f'{code} = {matrix[row,col]}\n{ratios[row,col]:.1%} klasy',ha='center',va='center',fontsize=13,color='white' if ratios[row,col]>.55 else '#0f172a')
            ax.set_xticks([0,1],['Czysty','Stego']); ax.set_yticks([0,1],['Czysty','Stego'])
            ax.set_xlabel('Decyzja detektora'); ax.set_ylabel('Stan rzeczywisty')
            ax.set_title(family.upper()+(' · dotychczasowy' if j==0 else ' · nowe cechy'))
    fig.suptitle('Zamrożone reguły · niezależny test nowych zdjęć' if independent else 'Macierze przed i po · eksperyment na znanej bazie',fontsize=15)
    fig.text(.02,.025,('Modele i progi zamrożono przed tym pomiarem. Wszystkie nowe zdjęcia służą wyłącznie do testu.' if independent else 'To ponowne użycie znanego zbioru; potrzebny nowy niezależny test. Progi wyznaczono na kalibracji.')+'\nKlasa dodatnia = ukryte dane; procenty wierszowe. Warianty jednego zdjęcia nie są niezależnymi źródłami.',fontsize=9,color='#475569')
    fig.tight_layout(rect=(0,.10,1,.93))
    for ext in ('png','svg'):
        fig.savefig(output/f'confusion-comparison.{ext}',dpi=170)
    plt.close(fig)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results',type=Path,default=Path('benchmarks/results/statistical-div2k-500'))
    parser.add_argument('--images',type=Path,default=Path('benchmarks/statistical-results-div2k-500'))
    parser.add_argument('--output',type=Path,default=Path('benchmarks/results/detector-improvements-div2k-500'))
    args=parser.parse_args()
    if args.output.resolve() in (args.results.resolve(),args.images.resolve()):
        raise ValueError('Wymagany osobny katalog eksperymentu')
    start=time.perf_counter()
    result=compare(args.results,args.images,args.output)
    print(json.dumps(result,indent=2))
    print(f'Czas: {time.perf_counter()-start:.1f} s; {args.output/"summary.md"}')

if __name__=='__main__':
    main()
