"""Validate frozen experimental rules on previously unused DIV2K photos."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import csv
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import time

import numpy as np

from statistical import prepare,process_image,dump,VARIANTS,confusion_metrics,write_confusion
from steganografia.steganalysis import hellinger_distance
from improve_detectors import bitplane_feature,jpeg_unit_score,save_csv,plot_comparison


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,default=Path('benchmarks/datasets/DIV2K_train_HR'))
    parser.add_argument('--baseline',type=Path,default=Path('benchmarks/results/statistical-div2k-500'))
    parser.add_argument('--experiment',type=Path,default=Path('benchmarks/results/detector-improvements-div2k-500'))
    parser.add_argument('--output',type=Path,default=Path('benchmarks/results/detector-improvements-independent-50'))
    args=parser.parse_args()
    seed=20261211
    work=Path('benchmarks/statistical-results-independent-50')
    staging=Path('benchmarks/datasets/DIV2K_independent_50')
    output=args.output
    output.mkdir(parents=True,exist_ok=True)
    frozen_path=args.experiment/'models.json'
    frozen_bytes=frozen_path.read_bytes()
    frozen=json.loads(frozen_bytes)
    baseline=json.loads((args.baseline/'models.json').read_text())
    old_manifest=json.loads((args.baseline/'manifest.json').read_text())
    used={item['source'] for item in old_manifest['images']}
    candidates=[p for p in args.source.glob('*.png') if p.name not in used]
    candidates.sort(key=lambda p:hashlib.sha256(f'{seed}:{p.name}'.encode()).hexdigest())
    if len(candidates)<50:
        raise ValueError('Brak 50 niewykorzystanych źródeł')
    staging.mkdir(parents=True,exist_ok=True)
    for path in candidates[:50]:
        target=staging/path.name
        if not target.exists():
            shutil.copyfile(path,target)
    assert len(list(staging.glob('*.png')))==50
    work.mkdir(parents=True,exist_ok=True)
    if (work/'manifest.json').exists():
        manifest=json.loads((work/'manifest.json').read_text())
    else:
        manifest=prepare(staging.resolve(),work,50,seed)
        for item in manifest['images']:
            item['split']='independent_test'
        dump(work/'manifest.json',manifest)
    assert not ({i['rgb_sha256'] for i in manifest['images']} & {i['rgb_sha256'] for i in old_manifest['images']})
    dump(output/'frozen_models.json',{'new':frozen,'baseline_png':baseline['png'],'baseline_jpeg':baseline['jpeg'],
        'experiment_models_sha256':hashlib.sha256(frozen_bytes).hexdigest(),'seed':seed,'status':'independent_validation_no_threshold_fitting'})
    start=time.perf_counter()
    reports=[]
    with ProcessPoolExecutor(max_workers=4) as pool:
        futures=[pool.submit(process_image,item,str(work),seed,65536) for item in manifest['images']]
        for future in as_completed(futures):
            reports.append(future.result())
            print(f'Nowy test: {len(reports)}/50',flush=True)
    assert frozen_path.read_bytes()==frozen_bytes
    rows=[row for report in sorted(reports,key=lambda r:r['id']) for row in report['rows']]
    predictions=[]
    for row in rows:
        family=row['variant'].split('_')[0]
        if family=='png':
            old_score=float(np.mean([row['chi_square']['channels'][c]['global']['p_value'] for c in 'RGB']))
            new_score=bitplane_feature(row,work)['lsb_compressibility']
            old_alarm=old_score>baseline['png']['threshold']
            new_alarm=old_alarm or new_score>frozen['png']['threshold']
        else:
            old_score=hellinger_distance(row['dct']['all_ac'],baseline['jpeg']['reference'])
            new_score=jpeg_unit_score(row)
            old_alarm=old_score>baseline['jpeg']['threshold']
            new_alarm=new_score>frozen['jpeg']['threshold']
        predictions.append({'id':row['id'],'split':'independent_test','variant':row['variant'],
            'actual_stego':int(not row['variant'].endswith('clean')),'baseline_score':old_score,
            'baseline_threshold':baseline[family]['threshold'],'baseline_predicted_stego':int(old_alarm),
            'new_score':new_score,'new_threshold':frozen[family]['threshold'],'predicted_stego':int(new_alarm)})
    save_csv(output/'predictions.csv',predictions)
    evaluations=[]
    for key in ('baseline_predicted_stego','predicted_stego'):
        entries=[]
        for variant in VARIANTS:
            selected=[r for r in predictions if r['variant']==variant]
            alarms=sum(r[key] for r in selected)
            entries.append({'variant':variant,'n':len(selected),'alarms':alarms,'rate':alarms/len(selected)})
        evaluations.append(entries)
    dump(output/'baseline_evaluation.json',evaluations[0])
    dump(output/'evaluation.json',evaluations[1])
    text=write_confusion(output,evaluations[1])
    # Clarify the role of this dataset rather than inheriting the development description.
    text=text.replace('progi i przewidywania pozostają bez zmian.','progi były zamrożone przed przetworzeniem nowych zdjęć.')
    (output/'confusion_matrices.md').write_text(text)
    old={(r['family'],r['payload']):r for r in confusion_metrics(evaluations[0])}
    new=confusion_metrics(evaluations[1])
    # Same visual layout, relabelled to describe the actual independent validation.
    plot_comparison(output,old,new,independent=True)
    with gzip.open(output/'raw_measurements.jsonl.gz','wt',encoding='utf-8') as stream:
        for row in rows:
            stream.write(json.dumps(row,ensure_ascii=False,separators=(',',':'))+'\n')
    shutil.copyfile(work/'manifest.json',output/'manifest.json')
    shutil.copyfile(__file__,output/'validation_script.py')
    assert sum(r['verified'] is True for r in rows)==200
    lines=['# Niezależna weryfikacja nowych reguł: 50 nowych zdjęć', '',
        'Wylosowano 50 z 300 niewykorzystanych PNG DIV2K train HR. Brak identycznych pikselowo źródeł z poprzednią próbą 500. Każde nowe zdjęcie ma sześć wariantów. Wszystkie 50 zdjęć służy wyłącznie do testu; nie wyznaczano na nich modeli ani progów.',
        'Progi i obie reguły skopiowano przed generowaniem nowych wariantów; ich hash zapisano w frozen_models.json i sprawdzono ponownie po pomiarze. Seed payloadów różni się od wcześniejszego eksperymentu.', '',
        '| Format / payload | FN stara → nowa reguła | FP stara → nowa reguła | Recall nowej |',
        '|---|---:|---:|---:|']
    for entry in new:
        previous=old[entry['family'],entry['payload']]
        lines.append(f"| {entry['family'].upper()} / {entry['payload']} | {previous['fn']} → {entry['fn']} | {previous['fp']} → {entry['fp']} | {entry['recall']:.1%} |")
    lines+=['',text,'','Wyniki odnoszą się do naszej kwantyzacji JPEG, implementacji JSteg/LSB, pełnego zapełnienia i tych samych dwóch typów payloadu. Nie sprawdzono innych tekstów, małego zapełnienia ani innych metod. Zero zaobserwowanych FN przy 50 nowych źródłach nie daje gwarancji zera błędów na przyszłych danych.']
    (output/'summary.md').write_text('\n'.join(lines)+'\n')
    dump(output/'run.json',{'images':50,'variants':300,'verified_frames':200,'seconds':time.perf_counter()-start})
    print((output/'summary.md').read_text())

if __name__=='__main__':
    main()
