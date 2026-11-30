"""Test 5 scoped extraction; provenance is in FILE_MANIFEST.csv."""


from __future__ import annotations

import re

from pathlib import Path

def fetch_brochure_text(url: str, *, timeout: float = 30.0, max_bytes: int = 8*1024*1024, max_pages: int = 20, evidence_dir=None, include_structure: bool = False, structure_models: list[str] | None = None, cache_max_age_seconds: float = 3600) -> dict:
    """Download a brochure/datasheet URL and extract its text.

    Uses stdlib urllib (no extra dep). PDFs are decoded via the same pdfplumber
    path as BOM/POM uploads; plain text is decoded as utf-8. Returns a record
    with the extracted text and the bytes fetched so callers can store/audit.
    This is the bridge from "a public URL" to "machine-readable brochure text"
    that extract_brochure then turns into a derivation.
    """
    import urllib.request
    import hashlib
    import time
    from html.parser import HTMLParser
    from app.services.machine_source_finder import canonical_source_url
    from app.services.document_intelligence import _extract_text_from_pdf
    from app.services.brochure_discovery import _browser_headers
    url = canonical_source_url(url)
    if not url:
        return {'url':url,'text':'','bytes':0,'error':'Invalid public document URL'}
    class CheckedRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not canonical_source_url(newurl):
                raise ValueError('Invalid document redirect URL')
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    raw = None
    cached_evidence = None
    if evidence_dir is not None and cache_max_age_seconds > 0:
        from pathlib import Path
        from datetime import datetime, timezone
        import json
        receipts = sorted(Path(evidence_dir).glob('*.'+hashlib.sha256(url.encode()).hexdigest()[:16]+'.json'), key=lambda p:p.stat().st_mtime, reverse=True)
        for receipt in receipts[:4]:
            try:
                record=json.loads(receipt.read_text(encoding='utf-8'))
                evidence=record['evidence']
                age=(datetime.now(timezone.utc)-datetime.fromisoformat(evidence['fetched_at_utc'])).total_seconds()
                filename=evidence['raw_file']
                if record['url'] != url or not 0 <= age <= cache_max_age_seconds or Path(filename).name != filename: continue
                cached_path=Path(evidence_dir)/filename
                if cached_path.stat().st_size>max_bytes:continue
                candidate=cached_path.read_bytes()
                if len(candidate)>max_bytes or hashlib.sha256(candidate).hexdigest()!=record['sha256']: continue
                if not canonical_source_url(record['final_url']): continue
                raw=candidate; final_url=record['final_url']; cached_evidence=evidence; break
            except (OSError, ValueError, KeyError, TypeError): continue
    try:
        deadline = time.monotonic()+timeout
        request=urllib.request.Request(url,headers=_browser_headers())
        if raw is None:
          with urllib.request.build_opener(CheckedRedirect()).open(request, timeout=timeout) as response:
            chunks=[]; size=0; final_url=response.geturl()
            while True:
                if time.monotonic()>deadline:
                    raise TimeoutError('Document transfer time budget exceeded')
                chunk=response.read(min(65536,max_bytes-size+1))
                if not chunk: break
                chunks.append(chunk); size+=len(chunk)
                if size>max_bytes: raise ValueError('Document exceeds byte budget')
            raw=b''.join(chunks)
    except Exception as exc:  # broad: network errors are non-fatal here
        return {"url": url, "text": "", "bytes": 0, "error": str(exc)}

    guessed = "pdf" if raw[:4] == b"%PDF" else "text"
    pdf_links = []
    page_links = []
    text: str | None
    structure = None
    identity_claims = []
    navigation_text = []
    if guessed == "pdf":
        if include_structure:
            from app.services.document_intelligence import extract_brochure_structure
            structure = extract_brochure_structure(raw, max_pages=max_pages,model_hints=structure_models)
            text = structure['text']
        else:
            text = _extract_text_from_pdf(raw, max_pages=max_pages)
    else:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        if text and ('<html' in text.lower() or '<!doctype' in text.lower()):
            from app.services.machine_source_finder import extract_oem_product_claims
            identity_claims=extract_oem_product_claims(text,final_url)
            if include_structure:
                from app.services.government_table_mapping import html_structure
                structure=html_structure(text)
            class VisibleText(HTMLParser):
                # Flattening joins adjacent menu links into phrases that read like a
                # manufacturer/model. Text inside navigation landmarks is recorded
                # separately so identity checks can tell menus from product text.
                def __init__(self): super().__init__(); self.skip=0; self.parts=[]; self.nav=[]; self.nav_parts=[]; self.content=0
                def handle_starttag(self, tag, attrs):
                    if tag in {'script','style','noscript','svg'}: self.skip+=1
                    if tag in {'article','section','main','aside'}: self.content+=1
                    role=(dict(attrs).get('role') or '').lower()
                    site_part=tag in {'header','footer'} and not self.content
                    if tag=='nav' or site_part or role in {'navigation','menu','menubar'}: self.nav.append(tag)
                    elif tag in self.nav: self.nav.append(tag)  # same-name nesting inside a landmark
                    if tag == 'a' or ('download' in tag and dict(attrs).get('link')):
                        from urllib.parse import urljoin, urlsplit
                        href = (dict(attrs).get('href') or dict(attrs).get('link') or '').strip()
                        candidate = canonical_source_url(urljoin(final_url, href.replace(' ', '%20')))
                        # OEM download controllers often put the PDF filename in
                        # a query parameter. Fetch still validates the actual bytes.
                        from urllib.parse import parse_qsl
                        pdf_hint = candidate and (urlsplit(candidate).path.lower().endswith('.pdf') or
                            ('download' in urlsplit(candidate).path.lower() and re.search(r'/\d{2,}/',urlsplit(candidate).path)) or
                            any(v.lower().endswith('.pdf') for _, v in parse_qsl(urlsplit(candidate).query)))
                        if pdf_hint and candidate not in pdf_links:
                            pdf_links.append(candidate)
                        elif candidate and urlsplit(candidate).hostname == urlsplit(final_url).hostname and candidate not in page_links:
                            page_links.append(candidate)
                def handle_endtag(self, tag):
                    if tag in {'script','style','noscript','svg'} and self.skip: self.skip-=1
                    if tag in {'article','section','main','aside'} and self.content: self.content-=1
                    if tag in self.nav: del self.nav[len(self.nav)-1-self.nav[::-1].index(tag)]
                def handle_data(self, value):
                    if not self.skip:
                        self.parts.append(value)
                        if self.nav and value.strip(): self.nav_parts.append(' '.join(value.split()))
            parser=VisibleText(); parser.feed(text); text=' '.join(parser.parts); guessed='html'
            navigation_text=parser.nav_parts[:2000]
    # Long minified numbers are not machine specifications and cause quadratic regex work.
    text=re.sub(r'\d{100,}', ' ', text or '')[:250000]
    result = {"url": url, "final_url":final_url,"text": text, "bytes": len(raw), "format": guessed, 'linked_pdf_urls':pdf_links[:40], 'linked_page_urls':page_links[:100],
            'sha256':hashlib.sha256(raw).hexdigest(),
            'extraction_limits':{'max_bytes':max_bytes,'max_pages':max_pages,'max_text_characters':250000}}
    if structure is not None:
        result['structure'] = {k:v for k,v in structure.items() if k != 'text'}
    result['identity_claims']=identity_claims
    result['navigation_text']=navigation_text
    if evidence_dir is not None:
        from pathlib import Path
        from datetime import datetime, timezone
        import json
        directory = Path(evidence_dir)
        directory.mkdir(parents=True, exist_ok=True)
        digest = result['sha256']
        raw_name = digest + '.' + ('txt' if guessed == 'text' else guessed)
        text_digest = hashlib.sha256(text.encode('utf-8')).hexdigest()
        text_name = digest + '.' + text_digest + '.extracted.txt'
        (directory / raw_name).write_bytes(raw)
        (directory / text_name).write_bytes(text.encode('utf-8'))
        result['evidence'] = {'document_id':digest, 'raw_file':raw_name,
            'text_file':text_name, 'text_sha256':hashlib.sha256(text.encode('utf-8')).hexdigest(),
            'fetched_at_utc':cached_evidence['fetched_at_utc'] if cached_evidence else datetime.now(timezone.utc).isoformat(),
            'extractor_version':'brochure-text-3', 'locator_basis':'1-based extracted-text lines; PDF page not inferred'}
        result['cache']={'hit':cached_evidence is not None,'max_age_seconds':cache_max_age_seconds}
        if structure is not None:
            layout_json = json.dumps(result['structure'],ensure_ascii=False,sort_keys=True)
            layout_digest = hashlib.sha256(layout_json.encode('utf-8')).hexdigest()
            layout_name = digest + '.' + layout_digest + '.layout.json'
            (directory / layout_name).write_text(layout_json,encoding='utf-8')
            result['evidence'].update(layout_file=layout_name,layout_sha256=layout_digest,
                                      layout_extractor_version=structure['extractor_version'])
        # Per-source receipt preserves provenance when multiple URLs serve identical bytes.
        receipt = digest + '.' + text_digest + '.' + hashlib.sha256(url.encode()).hexdigest()[:16] + '.json'
        (directory / receipt).write_text(json.dumps({k:v for k,v in result.items() if k != 'text'}, indent=2), encoding='utf-8')
    return result
