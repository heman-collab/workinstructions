"""Search vocabulary only; material categories do not establish machine fit."""
import re

def material_category(material):
    text=str(material or '').lower()
    patterns={
        'metal':r'\b(?:alumini?um|steel|stainless|copper|brass|bronze|titanium|iron|metal)\b',
        'plastic':r'\b(?:plastic|polymer|abs|pvc|polyethylene|polypropylene|polycarbonate|acrylic|nylon|ptfe)\b',
        'wood':r'\b(?:wood|plywood|timber|mdf)\b',
        'nonmetal':r'\b(?:nonmetal|non-metal|ceramic|glass|rubber|stone)\b'}
    hits=[name for name,pattern in patterns.items() if re.search(pattern,text)]
    return hits[0] if len(hits)==1 else ''

def machine_query(process,material=''):
    name=' '.join(str(process).replace('_',' ').split())
    name=re.sub(r'\b(?:equipment|machines?|machinery|systems?)\b','',name,flags=re.I)
    name=' '.join(name.split())
    name={'laser cut':'laser cutting','deburr':'deburring','inspect':'inspection'}.get(name.lower(),name)
    category=material_category(material)
    if category and not re.match(rf'^{category}\b',name,re.I):name=category+' '+name
    return name.strip()+' machine'
