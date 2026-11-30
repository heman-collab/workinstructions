"""Test 5 scoped extraction; provenance is in FILE_MANIFEST.csv."""


from __future__ import annotations

import io

import re

def _extract_text_from_pdf(raw: bytes, *, max_pages: int | None = None) -> str | None:
    try:
        import pdfplumber  # type: ignore
    except ImportError:
        return None
    try:
        with pdfplumber.open(io.BytesIO(raw)) as pdf:
            pages = []
            for page in pdf.pages[:max_pages] if max_pages else pdf.pages:
                pages.append(page.extract_text() or "")
            return "\n".join(pages).strip()
    except Exception:
        return None

def _unit_aligned_tables(words):
    """Recover borderless numeric tables only from explicit unit/header geometry.

    Each value must align with its unit's right edge. Stop at any changed layout
    or heading; never infer columns by flattened token order or fill merged cells.
    """
    lines=[]
    for word in sorted(words,key=lambda w:(w['top'],w['x0'])):
        if not lines or abs(lines[-1][0]['top']-word['top'])>2: lines.append([])
        lines[-1].append(word)
    output=[]
    for index,line in enumerate(lines):
        if not index or len(line)<2 or not all(re.fullmatch(r'\[[^\]]{1,12}\]',w['text']) for w in line): continue
        units=sorted(line,key=lambda w:w['x0'])
        before=sorted(lines[index-1],key=lambda w:w['x0'])
        if line[0]['top']-before[0]['top']>16: continue
        blocks=[]
        for word in before:
            if not blocks or word['x0']-blocks[-1][-1]['x1']>9: blocks.append([])
            blocks[-1].append(word)
        if len(blocks)!=len(units) or any(abs(b[-1]['x1']-u['x1'])>3 for b,u in zip(blocks,units)): continue
        boundaries=[blocks[0][0]['x0']-3]+[(blocks[i-1][-1]['x1']+blocks[i][0]['x0'])/2 for i in range(1,len(blocks))]+[units[-1]['x1']+3]
        rows=[['Model']+[' '.join(w['text'] for w in b)+' '+u['text'] for b,u in zip(blocks,units)]]
        last_y=line[0]['top']; last_bottom=line[0]['bottom']
        for current in lines[index+1:]:
            if current[0]['top']-last_y>28: break
            cells=[[] for _ in range(len(units)+1)]
            for word in current:
                x=(word['x0']+word['x1'])/2
                col=next((j for j,edge in enumerate(boundaries) if x<edge),None)
                if col is None: break
                cells[col].append(word)
            values=[' '.join(w['text'] for w in sorted(c,key=lambda w:w['x0'])) for c in cells]
            if not re.search(r'[A-Za-z]',values[0]) or not re.search(r'\d',values[0]): break
            if any(not re.fullmatch(r'[\d,./–—+\-]+',v) for v in values[1:]): break
            if any(not c or abs(max(w['x1'] for w in c)-u['x1'])>3 for c,u in zip(cells[1:],units)): break
            rows.append(values);last_y=current[0]['top'];last_bottom=max(w['bottom'] for w in current)
        if len(rows)>=3:
            output.append({'rows':rows,'bbox':[min(w['x0'] for w in words),before[0]['top'],units[-1]['x1']+3,last_bottom],
                           'layout_method':'explicit_units_right_aligned_numeric_columns'})
    return output

def extract_brochure_structure(raw: bytes, *, max_pages: int = 80, model_hints: list[str] | None = None) -> dict:
    """One PDF pass preserving ruled/unit-aligned tables and outside narrative.

    Table extraction is bounded and optional: failed/omitted table pages are not
    interpreted as narrative specifications, where flattened columns could leak.
    No OCR or reconstruction of merged/missing headers is attempted.
    """
    import time
    import hashlib
    from app.services.specification_attribution import model_is_mentioned
    result = {'text':'','pages':[], 'warnings':[], 'document_sha256':hashlib.sha256(raw).hexdigest(),
              'extractor_version':'brochure-layout-2'}
    try:
        import pdfplumber
        with pdfplumber.open(io.BytesIO(raw)) as pdf:
            chunks=[]; characters=0; table_count=0; table_pages=0
            deadline=time.monotonic()+20
            for page_index,page in enumerate(pdf.pages[:max_pages],1):
                text=page.extract_text() or ''
                available=250000-characters
                text=text[:available];characters+=len(text);chunks.append(text)
                if model_hints and not any(model_is_mentioned(text,model) for model in model_hints):
                    if characters>=250000:
                        result['warnings'].append('Text character limit reached');break
                    continue
                tables=[]; narrative=text
                # Rule/edge-based tables: never guess alignment from token order.
                if re.search(r'\bkW\b|\bpower\b|throughput|production|\bkg/h\b',text,re.I):
                    if table_count>=40 or table_pages>=20 or time.monotonic()>deadline:
                        narrative=''
                        result['warnings'].append(f'Page {page_index}: layout budget exhausted; attribution skipped')
                    else:
                        try:
                            table_pages+=1
                            found=page.find_tables()
                            if len(found)+table_count>40:
                                narrative=''
                                result['warnings'].append(f'Page {page_index}: table count limit; attribution skipped')
                            else:
                                for item in found:
                                    rows=item.extract()
                                    if len(rows)>200 or any(len(row)>40 for row in rows):
                                        result['warnings'].append(f'Page {page_index}: oversized table omitted')
                                        continue
                                    tables.append({'bbox':list(item.bbox),'rows':rows})
                                if not found:
                                    tables.extend(_unit_aligned_tables(page.extract_words()))
                                table_count+=len(tables)
                                boxes=[t['bbox'] for t in tables]
                                def outside_tables(obj):
                                    if obj.get('object_type')!='char': return True
                                    x=(obj['x0']+obj['x1'])/2;y=(obj['top']+obj['bottom'])/2
                                    return not any(x0<=x<=x1 and y0<=y<=y1 for x0,y0,x1,y1 in boxes)
                                narrative=(page.filter(outside_tables).extract_text() or '')[:available]
                        except Exception as exc:
                            narrative=''
                            result['warnings'].append(f'Page {page_index}: layout extraction failed ({type(exc).__name__})')
                if len(result['pages'])<80:
                    result['pages'].append({'page':page_index,'text':narrative,'tables':tables})
                else:
                    result['warnings'].append('Structured page limit reached');break
                if characters>=250000:
                    result['warnings'].append('Text character limit reached');break
            result['text']='\n'.join(chunks)[:250000]
            result['pages_scanned']=page_index if chunks else 0
            result['page_count']=len(pdf.pages)
            if len(pdf.pages)>max_pages: result['warnings'].append('PDF page scan limit reached')
    except Exception as exc:
        result['warnings'].append(f'PDF extraction failed ({type(exc).__name__})')
    return result
