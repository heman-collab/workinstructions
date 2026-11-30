import argparse
import json
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'backend')]
import manufacturing_engineer as discovery
from app.services.description_model import Interpretation,PROMPT as DESCRIPTION_PROMPT,validate_interpretation
from model_metering import outcome_of

SETTINGS=[{'think':False,'num_predict':512},{'think':False,'num_predict':1536},
          {'think':True,'num_predict':1536},{'think':True,'num_predict':4096}]

CASES=[
    {'id':'koike_spec_table','kind':'discovery','family':'Laser cutting machine','operation':'Laser cut plate outline',
     'excerpt':'Laser Cutting Machines | KOIKE CUTTING & WELDING (INDIA) PRIVATE LIMITED. KOIKE gantry laser cutting machines for plate. '
               'Model Structure Type of Laser Rail Span Rail Length Max. Rapid Traverse Speed Torch Up/Down Speed '
               'LASERTEX-XX20Z 2000W Carbon Dioxide Laser 4500-6500mm 4800×Nmm (Max. 50000mm) 24000mm/min 20 m/min (auto) '
               'LASERTEX-XX40Z 4000W Carbon Dioxide Laser 4500-6500mm 4800×Nmm (Max. 50000mm) 24000mm/min 20 m/min',
     'expect_any':['LASERTEX-XX20Z','LASERTEX-XX40Z']},
    {'id':'lja_full_width_sign','kind':'discovery','family':'Metal deburring machine','operation':'Deburr laser-cut edges',
     'excerpt':'Wide-Type Dual-Belt Intelligent Deburring Machine More Details Small Belt Deburring ＆ Brushed Finish Machine (LJA RS450) '
               'More Details. Deburring, brushing, chamfering, edge rounding, oxide removal for laser-cut sheet metal parts.',
     'expect_any':['RS450']},
    {'id':'wysong_navigation','kind':'discovery','family':'Metal deburring machine','operation':'Deburr laser-cut edges',
     'excerpt':'Home Products Brands Wysong Apexfold Rotary Finishing Machines Press Brakes Shears Contact. '
               'Deburring machines remove burrs and round edges on laser cut parts.',
     'forbid':['Apexfold Rotary Finishing Machines']},
    {'id':'fixture_zx47','kind':'discovery','family':'Thread rolling machine','operation':'Roll thread',
     'excerpt':'Novel Works ZX-47 is a thread rolling machine. Cold forms external threads by rolling.','expect_any':['ZX-47']},
    {'id':'cooling_plate_description','kind':'description',
     'payload':{'text_fields':{'description':'Machined aluminum cooling plate body 0.16 inch thick','material':'Aluminum alloy',
                               'specification':'6061-T6, ','parent_description':' EV battery cooling plate'},
                'quantity':{'stated_mass_kg':'1.65'}},
     'expect_quote':'6061-T6'},
]


def score(case,answer):
    if case['kind']=='description':
        semantic=validate_interpretation(answer,case['payload']['text_fields'])
        return any(case['expect_quote'] in c['quote'] for c in semantic['result']['claims'])
    text=discovery.plain(case['excerpt'])
    valid=[c for c in answer['candidates'] if all(discovery.plain(c[q]) in text for q in ('manufacturer_quote','model_quote','capability_quote'))
           and discovery.name_in_quote(c['model'],discovery.plain(c['model_quote']))]
    if 'forbid' in case:return not any(c['model'] in case['forbid'] for c in answer['candidates'])
    return any(c['model'] in case['expect_any'] for c in valid)


def ask(model,case):
    if case['kind']=='description':
        return model.structured(case['payload'],Interpretation.model_json_schema(),DESCRIPTION_PROMPT)
    payload={'equipment_family':{'name':case['family']},'operation':case['operation'],'part_requirements':{},
             'source_url':'https://benchmark.invalid/'+case['id'],'source_excerpt':case['excerpt']}
    schema=discovery.Findings.model_json_schema();schema['properties']['candidates']['maxItems']=2
    return model.structured(payload,schema,discovery.PROMPT+' Return at most 2 distinct exact models stated on the page.')


def benchmark(model,settings=SETTINGS,cases=CASES):
    rows=[]
    for setting in settings:
        model.think=setting['think'];model.options['num_predict']=setting['num_predict']
        results=[]
        for case in cases:
            started=time.monotonic()
            try:correct=score(case,ask(model,case));outcome='ok'
            except Exception as exc:correct=False;outcome=outcome_of(exc)
            results.append({'case':case['id'],'correct':correct,'outcome':outcome,'latency_s':round(time.monotonic()-started,2)})
        latency=[r['latency_s'] for r in results]
        rows.append({'setting':setting,'accuracy':sum(r['correct'] for r in results)/len(results),
                     'mean_latency_s':round(sum(latency)/len(latency),2),'max_latency_s':max(latency),
                     'truncated':sum(r['outcome']=='truncated' for r in results),'invalid':sum(r['outcome']=='invalid_response' for r in results),
                     'timeouts':sum(r['outcome']=='timeout' for r in results),'cases':results})
    best=max(rows,key=lambda r:(r['accuracy'],-r['truncated'],-r['mean_latency_s']))
    return {'model':getattr(model,'identity',None),'cases':[c['id'] for c in cases],'settings':rows,'recommended':best['setting'],
            'basis':'Highest known-answer accuracy, then fewest truncations, then lowest mean latency. Answers scored by the '
                    'pipeline checks (exact quotes, identity in quote), never by the model.'}


def main():
    p=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--output',type=Path,default=ROOT/'outputs'/'benchmarks'/'model_benchmark.json')
    args=p.parse_args()
    from process_engineering_agent import configured_model
    model=configured_model()
    if model is None:sys.exit('No local model configured in ollama_config.json')
    report=benchmark(model)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
    for row in report['settings']:
        print(f"{row['setting']}: accuracy {row['accuracy']:.0%}, mean {row['mean_latency_s']} s, max {row['max_latency_s']} s, "
              f"truncated {row['truncated']}, invalid {row['invalid']}, timeouts {row['timeouts']}")
    print('recommended:',report['recommended'])


if __name__=='__main__':main()
