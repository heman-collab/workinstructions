"""Test 5 scoped extraction; provenance is in FILE_MANIFEST.csv."""


from __future__ import annotations

import random

import re

import socket

import time

import urllib.request

import base64

import html as html_tools

_SEARCH_TIMEOUT = 4.0             # the search-host HTML query must return fast

_BROWSER_UAS = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.5 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
)

def _browser_headers() -> dict[str, str]:
    return {
        "User-Agent": random.choice(_BROWSER_UAS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "identity",  # urllib doesn't gunzip
    }

_HREF_RE = re.compile(r'href="([^"]+)"', re.IGNORECASE)

_UDDG_RE = re.compile(r'[?&]uddg=([^&"\']+)', re.IGNORECASE)

_RESULT_URL_RE = re.compile(r'class="result__url"[^>]*>\s*([^<]+?)\s*<', re.IGNORECASE)

_DDG_INTERNAL_HOSTS = (
    "duckduckgo.com", "duckduckgo.org", "r.search.yahoo.com",
    "bing.com", "go.microsoft.com",
)

def _is_ddg_internal(url: str) -> bool:
    try:
        host = urllib.parse.urlparse(url).netloc.lower()
    except ValueError:
        return True
    return any(h in host for h in _DDG_INTERNAL_HOSTS)

def _parse_ddg_candidates(html: str) -> list[str]:
    """Pure parser: external http(s) candidate URLs from a DDG results HTML.

    Source A: every external href (unwrapping the ``uddg=`` redirect); Source B:
    the ``result__url`` visible text (best-effort, ">"-chevron reconstructed).
    Filters search-internal nav and obvious ad links. Called both by the DDG
    wrapper (for the public list) and internally (to inspect the raw html for a
    captcha/anomaly page before falling back to Bing).
    """
    candidates: list[str] = []

    # Source A: every href that resolves to an external http(s) URL.
    for href in _HREF_RE.findall(html):
        decoded = urllib.parse.unquote(href)
        m = _UDDG_RE.search(decoded)
        if m:  # unwrap the DDG redirect target if the link is wrapped
            decoded = urllib.parse.unquote(m.group(1))
        if not decoded.lower().startswith(("http://", "https://")):
            continue
        if _is_ddg_internal(decoded) or _is_obvious_adslead(decoded):
            continue
        candidates.append(decoded)

    # Source B: result__url visible text (best-effort; often truncated/no-scheme).
    for um in _RESULT_URL_RE.finditer(html):
        url_text = um.group(1).strip()
        if not url_text:
            continue
        url_text = re.sub(r"\s*>\s*", "/", url_text)
        url_text = re.sub(r"\s+", "", url_text)
        if not url_text.lower().startswith(("http://", "https://")):
            url_text = "https://" + url_text
        if not _is_ddg_internal(url_text) and not _is_obvious_adslead(url_text):
            candidates.append(url_text)

    # Deduplicate preserving order; strip "#fragment" suffixes.
    seen: set[str] = set()
    unique: list[str] = []
    for url in candidates:
        url = url.split("#", 1)[0]
        from app.services.machine_source_finder import canonical_source_url
        url = canonical_source_url(url)
        if url and url not in seen:
            seen.add(url)
            unique.append(url)
    return unique

def _ddg_candidates(query: str, *, timeout: float = _SEARCH_TIMEOUT) -> tuple[list[str], str]:
    """Fetch DuckDuckGo's HTML results for ``query`` and return (urls, html).

    Returns ``([], "")`` on any network error. The raw html is kept so the caller
    can detect a captcha/anomaly page (``_looks_like_captcha``) and fall back to a
    second search host instead of silently yielding zero candidates.
    """
    safe_query = "+".join(urllib.parse.quote(part) for part in query.split())
    search_url = f"https://html.duckduckgo.com/html/?q={safe_query}&kl=us-en"
    try:
        req = urllib.request.Request(search_url, headers=_browser_headers())
        with urllib.request.urlopen(req, timeout=timeout) as response:  # noqa: S310 - public search
            html = response.read().decode("utf-8", errors="ignore")
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError):
        return [], ""
    return _parse_ddg_candidates(html), html

_BING_CITE_RE = re.compile(r'<cite[^>]*>(.*?)</cite>', re.IGNORECASE | re.DOTALL)

def _candidate_urls_from_bing(query: str, *, timeout: float = _SEARCH_TIMEOUT) -> list[str]:
    """Second search host (Bing HTML) used when DuckDuckGo is bot-gated.

    Returns external http(s) candidate URLs (PDF/spec pages preferred via ranking
    upstream), filtering search-internal and obvious ad links. On any error
    returns ``[]`` so the caller tries the next strategy. Mirrors
    ``_candidate_urls_from_search``'s contract but against a different host so a
    captcha/anomaly page from one host doesn't strand discovery entirely.
    """
    safe_query = "+".join(urllib.parse.quote(part) for part in query.split())
    search_url = f"https://www.bing.com/search?q={safe_query}"
    try:
        req = urllib.request.Request(search_url, headers=_browser_headers())
        with urllib.request.urlopen(req, timeout=timeout) as response:  # noqa: S310 - public search
            html = response.read().decode("utf-8", errors="ignore")
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError):
        return []

    candidates: list[str] = []
    # Source A: external http(s) hrefs.
    for href in _HREF_RE.findall(html):
        decoded = html_tools.unescape(href)
        # Bing uses a base64url destination in u=a1...; displayed cite text is not a URL.
        parsed_link = urllib.parse.urlsplit(decoded)
        if parsed_link.hostname and (parsed_link.hostname == 'bing.com' or parsed_link.hostname.endswith('.bing.com')):
            target = urllib.parse.parse_qs(parsed_link.query).get('u', [''])[0]
            if target.startswith('a1'):
                try:
                    encoded = target[2:]
                    decoded = base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)).decode('utf-8')
                except (ValueError, UnicodeError):
                    continue
        if not decoded.lower().startswith(("http://", "https://")):
            continue
        # Bing wraps result links through bing.com/.../...; keep only the host
        # a browser would land on by skipping obvious bing-internal hosts.
        if _is_ddg_internal(decoded) or _is_obvious_adslead(decoded):
            continue
        if "bing.com" in urllib.parse.urlparse(decoded).netloc.lower():
            continue
        candidates.append(decoded)
    # Source B: <cite> visible URL text under each result (best-effort).
    for cm in _BING_CITE_RE.finditer(html):
        raw = re.sub(r"<[^>]+>", "", cm.group(1)).strip()
        if not raw:
            continue
        if any(c.isspace() for c in raw) or any(c in raw for c in ('›', '…', '>', '\ufffd')) or '...' in raw:
            continue
        if not raw.lower().startswith(("http://", "https://")):
            raw = "https://" + raw
        if not _is_ddg_internal(raw) and not _is_obvious_adslead(raw) and "bing.com" not in urllib.parse.urlparse(raw).netloc.lower():
            candidates.append(raw)

    seen: set[str] = set()
    unique: list[str] = []
    for url in candidates:
        from app.services.machine_source_finder import canonical_source_url
        url = canonical_source_url(url)
        if url and url not in seen:
            seen.add(url)
            unique.append(url)
    return unique

_MARKETING_BLOCKLIST = (
    "/buy/", "/shop/", "/cart", "/product/category", "alibaba.com", "amazon.com",
)

def _is_obvious_adslead(url: str) -> bool:
    lowered = url.lower()
    return any(token in lowered for token in _MARKETING_BLOCKLIST)

import hashlib

def _discover_process_machines(request):
    from app.services.specification_attribution import attribute_specifications
    from pathlib import Path
    from datetime import datetime, timezone
    import unicodedata
    from app.services.machine_source_finder import (find_process_product_pages, extract_oem_product_claims,
        process_text_evidence, MachineIdentity, identity_matches, canonical_source_url, catalog_referrals, catalog_identity_query,
        product_page_url, search_product_pages)
    from app.services.brochure_pipeline import fetch_brochure_text
    from app.services.machine_intelligence import extract_machine_specs
    directory=Path(__file__).resolve().parents[3]/'artifacts'/'brochure_documents'
    deadline=time.monotonic()+40
    duty=request.get('discovery_duty') or request['process']
    if not isinstance(duty,str) or not duty.strip() or duty.casefold() not in request['process'].casefold():
        raise ValueError('Discovery duty must be an explicit phrase from the reconstructed operation')
    # Search providers/reviewers may supply product-page leads. These are data,
    # not an OEM allowlist: every authority, PDF and duty gate still applies.
    seeds=request.get('product_page_urls', [])
    if not isinstance(seeds,list) or len(seeds)>6 or any(not isinstance(u,str) or not canonical_source_url(u) for u in seeds):
        raise ValueError('At most six valid public product-page leads')
    if seeds:
        pages=list(dict.fromkeys(canonical_source_url(u) for u in seeds)); notes=['Caller-supplied discovery leads; normal OEM/PDF validation applied']
    else:
        pages,notes=find_process_product_pages(duty,material=request.get('material',''),
            industry=request.get('industry',''),constraints=request.get('constraints',{}),deadline=deadline)
    machines=[]; attempts=[]; seen=set(); model_texts={}
    def normalize(value):
        return re.sub(r'[^a-z0-9]','',unicodedata.normalize('NFKD',value).encode('ascii','ignore').decode().lower())
    queue=list(pages); visited=set(); depths={}; referral_origins={}; catalog_searches=0
    blocked_hosts={}; recovered_hosts=set()
    while queue and len(visited)<8:
        page_url=queue.pop(0)
        if page_url in visited:continue
        if not product_page_url(page_url):
            attempts.append({'product_url':page_url,'documents':[],'rejection':'Filtered non-product URL before fetch'})
            continue
        host=urllib.parse.urlsplit(page_url).hostname
        if blocked_hosts.get(host,0)>=2:
            attempts.append({'product_url':page_url,'documents':[],'rejection':'Host repeatedly denied access; other hosts prioritized'})
            continue
        visited.add(page_url)
        if time.monotonic()>=deadline:break
        page=fetch_brochure_text(page_url,timeout=min(6,max(.1,deadline-time.monotonic())),evidence_dir=directory)
        attempt={'product_url':page_url,'page_evidence':page.get('evidence'),'error':page.get('error'),'documents':[]}
        attempts.append(attempt)
        if page.get('format')!='html' or not page.get('evidence'):
            attempt['rejection']='Page access failed' if page.get('error') else 'Response is not a usable HTML product page'
            if any(code in str(page.get('error','')) for code in ('403','429')):
                blocked_hosts[host]=blocked_hosts.get(host,0)+1
                if host not in recovered_hosts and len(recovered_hosts)<2 and deadline-time.monotonic()>.5:
                    recovered_hosts.add(host)
                    query=f'{duty} machine manufacturer product brochure -site:{host}'
                    recovered,search_notes=search_product_pages(query,deadline)
                    notes.extend(search_notes)
                    fresh=list(dict.fromkeys(u for raw_url in recovered if (u:=product_page_url(raw_url))
                          and urllib.parse.urlsplit(u).hostname!=host and u not in visited and u not in queue))[:4]
                    queue=fresh+queue
                    attempt.update(recovery_query=query,recovery_pages=fresh)
            continue
        raw=(directory/page['evidence']['raw_file']).read_text(encoding='utf-8',errors='replace')
        claims=extract_oem_product_claims(raw,page.get('final_url',page_url))
        relevance=process_text_evidence(duty,page['text'])
        referrals=catalog_referrals(raw,page.get('final_url',page_url),duty)
        catalog_query=catalog_identity_query(raw,page.get('final_url',page_url))
        if catalog_query and relevance['matched'] and catalog_searches<2 and deadline-time.monotonic()>.5:
            catalog_searches+=1
            resolved,search_notes=search_product_pages(catalog_query,deadline)
            notes.extend(search_notes)
            referrals += [u for u in resolved if product_page_url(u) and
                          urllib.parse.urlsplit(u).hostname!=urllib.parse.urlsplit(page_url).hostname][:2]
            attempt['catalog_identity_query']=catalog_query
        if referrals and relevance['matched']:
            new=[u for u in referrals if u not in visited and u not in queue]
            for u in new:referral_origins[u]=page_url
            queue=new+queue
            attempt['catalog_referrals']=new
        if not claims or not relevance['matched']:
            attempt['rejection']='Process duty not evidenced on page' if not relevance['matched'] else 'OEM manufacturer/model identity not established'
            attempt['process_evidence']=relevance
            # Search commonly returns a category. Follow at most two relevant
            # same-site product pages, up to two levels, within the same budget.
            if relevance['matched'] and depths.get(page_url,0)<2:
                parent=urllib.parse.urlsplit(page.get('final_url',page_url)).path.rstrip('/')+'/'
                current_host=urllib.parse.urlsplit(page.get('final_url',page_url)).hostname
                children=list(dict.fromkeys(u for u in page.get('linked_page_urls',[]) if product_page_url(u) and u not in visited
                          and urllib.parse.urlsplit(u).hostname==current_host
                          and (urllib.parse.urlsplit(u).path.startswith(parent)
                               or process_text_evidence(duty,urllib.parse.unquote(u))['matched']
                               or re.search(r'/(?:products?|machines?|equipment)/',urllib.parse.urlsplit(u).path,re.I))
                          and urllib.parse.urlsplit(u).path != parent.rstrip('/')))
                children.sort(key=lambda u:-process_text_evidence(request['process'],urllib.parse.unquote(u))['coverage'])
                children=children[:2]
                for u in children:depths[u]=depths.get(page_url,0)+1
                queue=children+[u for u in queue if u not in children]
                attempt['followed_product_pages']=children
            continue
        links=page.get('linked_pdf_urls',[])
        if not links:attempt['rejection']='OEM page has no directly linked public PDF'
        for pdf_url in links[:4]:
            if time.monotonic()>=deadline:break
            if not canonical_source_url(pdf_url):continue
            pdf=fetch_brochure_text(pdf_url,timeout=min(12,max(.1,deadline-time.monotonic())),
                max_bytes=32*1024*1024,max_pages=160,evidence_dir=directory,include_structure=True,
                structure_models=[c['model'] for c in claims])
            document={'url':pdf_url,'format':pdf.get('format'),'error':pdf.get('error'),'evidence':pdf.get('evidence'),'accepted_models':[]}
            attempt['documents'].append(document)
            if pdf.get('format')!='pdf' or not pdf.get('text'):continue
            pdf_process=process_text_evidence(duty,pdf['text'])
            if not pdf_process['matched']:
                document['rejection']='Process duty not evidenced in brochure';continue
            for claim in claims:
                identity=MachineIdentity(manufacturer=claim['manufacturer'],model=claim['model'])
                # Direct OEM referral permits an OEM's document CDN; brand and model
                # must also be present in the retrieved PDF, not just its filename.
                brand_words=[w for w in re.findall(r'[\w]+',claim['manufacturer']) if w.lower() not in {'inc','gmbh','ag','ltd','limited','corp','corporation'}]
                brand=normalize(''.join(brand_words))
                same_oem_host = (urllib.parse.urlsplit(pdf.get('final_url',pdf_url)).hostname or '').lower().removeprefix('www.') == (urllib.parse.urlsplit(claim['oem_url']).hostname or '').lower().removeprefix('www.')
                # A technical sheet may use a vector logo with no extractable
                # brand text. Verified OEM page -> same-host PDF + exact model
                # still establishes the chain. External CDNs also need the brand.
                if not brand or (brand not in normalize(pdf['text']) and not same_oem_host) or not identity_matches(identity,pdf['text']):continue
                key=normalize(claim['manufacturer']+' '+claim['model'])
                if key in seen:continue
                seen.add(key);document['accepted_models'].append(claim['model'])
                ident='OEM-'+hashlib.sha256(key.encode()).hexdigest()[:16]
                model_texts[ident]=pdf['text']
                machines.append({'id':ident,'manufacturer':claim['manufacturer'],'model':claim['model'],
                    'name':claim['manufacturer']+' '+claim['model'],'process':request['process'],
                    'covered_duty':duty,'operation_coverage':'partial' if duty!=request['process'] else 'full_duty_candidate',
                    'selection_status':'public_oem_brochure_candidate','supplier_confirmation_required':False,
                    'source_url':pdf.get('final_url',pdf_url),'oem_product_url':page.get('final_url',page_url),
                    'authority':claim,'catalog_referral_url':referral_origins.get(page_url),
                    'process_evidence':{'product_page':relevance,'brochure':pdf_process},
                    'brochure':{'format':'pdf','document_sha256':pdf['sha256'],'evidence':pdf.get('evidence'),
                                'extraction_limits':pdf.get('extraction_limits')},
                    'candidate_specs':extract_machine_specs(pdf['text'],ident,pdf_url)['extracted_fields'],
                    'candidate_specs_scope':'document-wide unverified extractions; may describe other models; not approved for sizing or energy',
                    'model_specifications':attribute_specifications(selected_model=claim['model'],
                        text=pdf['text'],pages=pdf.get('structure',{}).get('pages'),
                        source={'url':pdf.get('final_url',pdf_url),'document_sha256':pdf['sha256'],
                                'layout_file':(pdf.get('evidence') or {}).get('layout_file'),
                                'layout_warnings':pdf.get('structure',{}).get('warnings',[]),
                                'pages_scanned':pdf.get('structure',{}).get('pages_scanned')}),
                    'constraints_for_review':request.get('constraints',{}),
                    'fit_status':'process_text_matched; material, geometry, tooling and capacity not validated',
                    'adoption':{'status':'unknown','sales_rank_verified':False},
                    'availability':{'status':'public_OEM_page_and_PDF_retrieved','checked_at':datetime.now(timezone.utc).isoformat(),
                                    'stock_or_local_delivery_verified':False},'energy_kwh':None})
            if not document['accepted_models']:document['rejection']='Manufacturer/model identity not confirmed in PDF'
            if all(normalize(c['manufacturer']+' '+c['model']) in seen for c in claims):
                break  # Avoid fetching translations once this page's models have evidence.
        if len(machines)>=6:break
    from app.services.machine_suitability import assess_machine
    rejected=[]
    for machine in machines:
        # Reuse the already fetched text, with no extra network/parse work.
        machine['suitability']=assess_machine(request,machine,model_texts[machine['id']])
        machine['fit_status']=machine['suitability']['status']
        machine['availability']['brochure_existence_proxy']=True
        machine['availability']['current_manufacture_verified']=False
        machine['adoption']['brochure_presence_is_sales_evidence']=False
        machine['ranking_basis']='Supported duty requirements first; public OEM brochure required; popularity unknown'
        if machine['suitability']['contradicted_count']:
            machine['selection_status']='rejected_requirement_conflict'
            rejected.append(machine)
    machines=[m for m in machines if m not in rejected]
    machines.sort(key=lambda m:(-m['suitability']['coverage_fraction'],m['id']))
    return {'status':'oem_brochure_candidates' if machines else 'no_verified_oem_brochure',
            'machines':machines[:3],'rejected_machines':rejected,'attempts':attempts,'notes':notes,
            'policy':'OEM attribution and matching public PDF required; no catalog allowlist or sales-rank invention'}
