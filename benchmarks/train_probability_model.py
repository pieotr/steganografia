"""Fit and calibrate a small runtime model from the preserved measurements."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from steganografia.steganalysis.probability import _predict_features


def class_weights(y):
    weights=np.empty(len(y))
    for label in (0,1):
        mask=y==label
        if not np.any(mask):
            raise ValueError('Wymagane obie klasy')
        weights[mask]=.5/np.count_nonzero(mask)
    return weights


def fit_logistic(x,y,weights,penalty):
    design=np.column_stack([np.ones(len(x)),x])
    beta=np.zeros(design.shape[1])
    regularizer=np.r_[0.,np.full(x.shape[1],penalty)]
    def loss(b):
        z=design@b
        return float(np.sum(weights*(np.logaddexp(0,z)-y*z))+.5*np.dot(regularizer,b*b))
    for _ in range(100):
        p=np.exp(-np.logaddexp(0,-design@beta))
        gradient=design.T@(weights*(p-y))+regularizer*beta
        if np.max(np.abs(gradient))<1e-10:
            break
        curvature=weights*p*(1-p)
        hessian=design.T@(design*curvature[:,None])+np.diag(regularizer+1e-12)
        step=np.linalg.solve(hessian,gradient)
        scale=1.
        previous=loss(beta)
        while scale>1e-8:
            candidate=beta-scale*step
            if loss(candidate)<=previous:
                beta=candidate
                break
            scale*=.5
        else:
            raise RuntimeError('Brak zbieżności regresji')
    return beta


def features(row,family):
    if family=='png':
        return {'mean_rgb_p':float(row['baseline_score']),'lsb_compressibility':float(row['new_score'])}
    return {'ac_two_fraction':float(row['new_score'])}


def evaluate(rows,model):
    x=[features(row,model['family']) for row in rows]
    y=np.array([int(row['actual_stego']) for row in rows])
    p=np.array([_predict_features(row,model,.5) for row in x])
    w=class_weights(y)
    predicted=p>=.5
    reliability=[]
    for left,right in zip(np.linspace(0,1,11)[:-1],np.linspace(0,1,11)[1:]):
        mask=(p>=left)&(p<right if right<1 else p<=right)
        if np.any(mask):
            reliability.append({'left':float(left),'right':float(right),'n':int(mask.sum()),
                                'mean_probability':float(np.average(p[mask],weights=w[mask])),
                                'observed_fraction':float(np.average(y[mask],weights=w[mask]))})
    metrics={'n_variants':len(rows),'n_images':len({r['id'] for r in rows}),
        'brier_balanced':float(np.sum(w*(p-y)**2)),
        'log_loss_balanced':float(-np.sum(w*(y*np.log(p)+(1-y)*np.log1p(-p)))),
        'tn':int(np.sum((y==0)&~predicted)),'fp':int(np.sum((y==0)&predicted)),
        'fn':int(np.sum((y==1)&~predicted)),'tp':int(np.sum((y==1)&predicted)),
        'reliability_balanced':reliability}
    return metrics,[{'id':row['id'],'split':row['split'],'variant':row['variant'],'actual_stego':int(row['actual_stego']),
                    'probability_percent':float(probability*100)} for row,probability in zip(rows,p)]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--development',type=Path,default=Path('benchmarks/results/detector-improvements-div2k-500'))
    parser.add_argument('--validation',type=Path,default=Path('benchmarks/results/detector-improvements-independent-50'))
    parser.add_argument('--output',type=Path,default=Path('src/steganografia/steganalysis/models/probability_v1.json'))
    parser.add_argument('--report',type=Path,default=Path('benchmarks/results/probability-model-v1'))
    args=parser.parse_args()
    with (args.development/'predictions.csv').open() as stream:
        rows=list(csv.DictReader(stream))
    with (args.validation/'predictions.csv').open() as stream:
        independent=list(csv.DictReader(stream))
    assert {r['id'] for r in rows if r['split']=='reference'}.isdisjoint({r['id'] for r in rows if r['split']=='calibration'})
    model_bundle={'schema_version':1,'model_version':'div2k-full-capacity-v1',
        'scope':{'dataset':'DIV2K RGB 8-bit','methods':['LSB','JSteg'],'payloads':['repeated Lorem ipsum','uniform random bytes'],
                 'capacity_fraction':1.0,'positive_payload_mixture':{'lorem':.5,'random':.5},
                 'probability_interpretation':'conditional on this study and assumed prior; not universal steganography probability'},
        'fitting':{'train_images':200,'calibration_images':100,'development_test_images':200,
                   'additional_validation_images':50,'sampling_positive_fraction':2/3,
                   'effective_reference_prior':.5,'calibration_method':'sigmoid with balanced Platt targets',
                   'l2_training':.001,'l2_calibration':.0001,'split_unit':'source image, all variants kept together',
                   'note':'Feature definitions were developed on the known 500-image study. Validation 50 was previously used for frozen rule evaluation; neither its labels nor the 200-image test fit these parameters.'},
        'source_sha256':{str(path):hashlib.sha256(path.read_bytes()).hexdigest() for path in (args.development/'predictions.csv',args.validation/'predictions.csv')},
        'models':{}}
    report={}; all_predictions=[]
    for family in ('png','jpeg'):
        training=[r for r in rows if r['split']=='reference' and r['variant'].startswith(family)]
        calibration=[r for r in rows if r['split']=='calibration' and r['variant'].startswith(family)]
        names=list(features(training[0],family))
        x=np.array([list(features(r,family).values()) for r in training])
        y=np.array([int(r['actual_stego']) for r in training])
        weights=class_weights(y)
        mean=np.average(x,axis=0,weights=weights)
        scale=np.sqrt(np.average((x-mean)**2,axis=0,weights=weights))
        scale=np.maximum(scale,1e-8)
        beta=fit_logistic((x-mean)/scale,y,weights,.001)
        cal_x=np.array([list(features(r,family).values()) for r in calibration])
        cal_y=np.array([int(r['actual_stego']) for r in calibration])
        logits=beta[0]+((cal_x-mean)/scale)@beta[1:]
        cal_weights=class_weights(cal_y)
        score_mean=float(np.average(logits,weights=cal_weights))
        score_scale=max(1e-8,float(np.sqrt(np.average((logits-score_mean)**2,weights=cal_weights))))
        n_clean=sum(cal_y==0)
        softened=np.where(cal_y==1,(n_clean+1)/(n_clean+2),1/(n_clean+2))
        calibration_beta=fit_logistic(((logits-score_mean)/score_scale)[:,None],softened,cal_weights,.0001)
        slope=float(calibration_beta[1]/score_scale)
        if slope<=0:
            raise RuntimeError('Nieprawidłowy kierunek kalibracji')
        model={'family':family,'feature_names':names,'mean':mean.tolist(),'scale':scale.tolist(),
               'intercept':float(beta[0]),'coefficients':beta[1:].tolist(),
               'calibration':{'slope':slope,'intercept':float(calibration_beta[0]-slope*score_mean)},'reference_prior':.5}
        model_bundle['models'][family]=model
        report[family]={}
        for name,subset in [('calibration',calibration),('development_test',[r for r in rows if r['split']=='test' and r['variant'].startswith(family)]),
                            ('additional_validation',[r for r in independent if r['variant'].startswith(family)])]:
            metrics,predictions=evaluate(subset,model)
            report[family][name]=metrics
            all_predictions+=predictions
    manifest=json.loads(Path('benchmarks/results/statistical-div2k-500/manifest.json').read_text())
    train_items=[r for r in manifest['images'] if r['split']=='reference']
    model_bundle['training_pixels']={'min':min(r['width']*r['height'] for r in train_items),'max':max(r['width']*r['height'] for r in train_items)}
    args.output.parent.mkdir(exist_ok=True,parents=True)
    args.output.write_text(json.dumps(model_bundle,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    args.report.mkdir(exist_ok=True,parents=True)
    (args.report/'evaluation.json').write_text(json.dumps(report,indent=2)+'\n')
    with (args.report/'probabilities.csv').open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(all_predictions[0])); writer.writeheader(); writer.writerows(all_predictions)
    print(json.dumps({family:{split:{key:value for key,value in metrics.items() if key!='reliability_balanced'} for split,metrics in values.items()} for family,values in report.items()},indent=2))
    print(args.output)

if __name__=='__main__':
    main()
