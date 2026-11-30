"""Test 5 scoped extraction; provenance is in FILE_MANIFEST.csv."""


from __future__ import annotations

import re

import html

import ipaddress

import time

import urllib.request

import json

from html.parser import HTMLParser

from dataclasses import dataclass

from app.services import brochure_discovery as bd
from app.services.equipment_queries import machine_query

_REJECT_HOST_TOKENS = (
    "alibaba.com", "amazon.com", "amazon.", "ebay.", "ebay.com", "aliexpress.com",
    "made-in-china.com", "madeinchina.com", "dhgate.com",
    "indiamart.com", "tradeindia.com", "ec21.com",
    "scribd.com", "slideshare.com", "issuu.com", "yumpu.com", "scribbr.com",
    "wikipedia.org", "wikimedia.org", "youtube.com", "youtu.be", "tiktok.com",
    "facebook.com", "instagram.com", "pinterest.com", "twitter.com", "x.com",
    "reddit.com", "quora.com", "zhihu.com", "52pojie.cn", "52pojie.com",
    "medium.com", "blogspot.com", "wordpress.com", "weebly.com", "tnsp.com",
    "pirated", "crack", "torrent", "mega.nz", "mediafire.com",
    "/buy/", "/shop/", "/cart", "/product/category", "/deals/",
)

@dataclass
class MachineIdentity:
    manufacturer: str = ""
    model: str = ""
    category: str = ""
    process: str = ""
    official_domains: tuple[str, ...] = ()

    @property
    def subject(self) -> str:
        """The scoped phrase queries and crawling key off (brand + model)."""
        return " ".join(p for p in (self.manufacturer, self.model) if p).strip()

def canonical_source_url(url: str) -> str | None:
    """Reject search breadcrumbs, credentials, malformed hosts and non-public literals."""
    if not isinstance(url, str):
        return None
    url = html.unescape(url.strip())
    decoded = urllib.parse.unquote(url)
    if any(c.isspace() or ord(c) < 32 for c in url) or any(ord(c)<32 for c in decoded) or any(c in decoded for c in ('\ufffd', '›', '…', '<', '>', '\\')) or '...' in decoded:
        return None
    try:
        p = urllib.parse.urlsplit(url)
        host = p.hostname or ''
        if p.scheme not in {'http', 'https'} or p.username or p.password or p.port not in {None, 80, 443}:
            return None
        if not re.fullmatch(r'[A-Za-z0-9.-]+', host) or '.' not in host or any(not part or part.startswith('-') or part.endswith('-') for part in host.split('.')):
            return None
        if host.endswith(('.local', '.localhost', '.internal')):
            return None
        try:
            if not ipaddress.ip_address(host).is_global:
                return None
        except ValueError:
            pass
        return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path or '/', p.query, ''))
    except (ValueError, UnicodeError):
        return None

def identity_matches(identity: MachineIdentity, text: str) -> bool:
    """Require a model token (not merely a reputable host or generic process)."""
    words = re.findall(r'[a-z0-9]+', identity.model.lower())
    compact = re.sub(r'[^a-z0-9]', '', text.lower())
    model = ''.join(words)
    if model and re.search(re.escape(model) + r'(?!\d)', compact):
        return True
    # Z-9 Loom -> z9; VF-2 (BOT turret) -> vf2. Numeric tokens alone never match.
    tokens = re.findall(r'[a-z]+[- ]?\d+[a-z0-9]*|[a-z]{4,}', identity.model.lower())
    generic = {'machine','series','line','system','configured','equipment','turnkey','battery','assembly','electrode','coating','drying','metal','laser','cell','press','model','group','mixer','continuous'}
    distinctive = [re.sub(r'[^a-z0-9]', '', t) for t in tokens if t not in generic]
    matches = [t for t in distinctive if re.search(re.escape(t)+r'(?!\d)', compact)]
    return bool(matches) if len(distinctive)<=1 or any(any(c.isdigit() for c in t) for t in matches) else len(set(matches))>=2

def _is_rejected(host: str, path: str) -> bool:
    """True if this host/path is a marketplace/reseller/aggregator/SEO/piracy site.

    Domain-shaped tokens (``"x.com"``, ``"ebay."``, ...) are matched against the
    host at a registrable-name boundary so ``"x.com"`` rejects ``x.com`` and
    ``twitter.x.com`` but NOT ``zortex.com`` (a naive substring test would
    falsely reject ``zorte**x.com**``). Path-shaped tokens (``"/buy/"`` etc.)
    are matched against the path.
    """
    # Path-level reject tokens.
    for tok in _REJECT_HOST_TOKENS:
        if tok.startswith("/") and tok in path:
            return True
    # Host-level reject tokens: match the bare registrable name or any subdomain of it.
    bare = host.removeprefix("www.")
    for tok in _REJECT_HOST_TOKENS:
        if tok.startswith("/"):
            continue
        tok_clean = tok.strip(".")
        if not tok_clean:
            continue
        if bare == tok_clean or bare.endswith("." + tok_clean):
            return True
    return False

def product_page_url(url):
    """Filter obvious non-product leads before they consume the crawl budget."""
    url = canonical_source_url(url)
    if not url:return None
    p = urllib.parse.urlsplit(url)
    if _is_rejected(p.hostname or '', p.path):return None
    if re.search(r'\.(?:pdf|webp|png|jpe?g|gif|svg|ico|css|js|zip|mp4)$',p.path,re.I):return None
    if re.search(r'(?:^|[./_-])(?:dictionary|definitions?|encyclopedia)(?:[./_-]|$)',p.hostname+p.path,re.I):return None
    if re.search(r'/(?:event|news|blog|contact|privacy|terms|careers)(?:/|$)',p.path,re.I):return None
    return url


def search_product_pages(query, deadline):
    remaining=deadline-time.monotonic()
    if remaining<=.5:return [],[]
    urls,_=bd._ddg_candidates(query,timeout=min(4,remaining))
    notes=[]
    if not urls and deadline-time.monotonic()>.5:
        notes.append('DuckDuckGo empty/blocked; Bing fallback')
        urls=bd._candidate_urls_from_bing(query,timeout=min(4,deadline-time.monotonic()))
    return urls,notes


def find_process_product_pages(process, *, material='', industry='', constraints=None, deadline):
    """Discover by duty, without consulting machine IDs, brand lists or brochure registries."""
    subject = ' '.join(process.replace('_', ' ').split())[:240]
    # Search the operation, then evaluate the full material/dimensional duty.
    # Appending every BOM constituent and constraint overwhelms search engines.
    words = [w for w in re.findall(r'[\w-]+', subject) if w.lower() not in
             {'and','the','to','specified','geometry','required','then'}]
    short = ' '.join(words[:6])
    core=machine_query(short,material)
    queries = [core,
               f'site:directindustry.com {core}',
               f'{short} equipment specifications catalog (site:thomasnet.com OR site:lectura-specs.com)']
    pages, notes = [], []
    referral_searches = 0
    for query in queries:
        remaining = deadline-time.monotonic()
        if remaining <= .5: break
        urls, search_notes = search_product_pages(query, deadline)
        notes.extend(search_notes)
        for url in urls:
            url = canonical_source_url(url)
            if not url or _is_rejected(urllib.parse.urlsplit(url).hostname or '', urllib.parse.urlsplit(url).path):
                continue
            # A PDF is a useful discovery lead, but not standalone OEM authority.
            # Resolve its publisher's product page within the same time budget.
            if urllib.parse.urlsplit(url).path.lower().endswith('.pdf'):
                host = urllib.parse.urlsplit(url).hostname
                remaining = deadline-time.monotonic()
                if remaining > .5 and referral_searches < 2 and not any(urllib.parse.urlsplit(p).hostname == host for p in pages):
                    referral_searches += 1
                    related, _ = bd._ddg_candidates(f'site:{host} {short} product', timeout=min(3,remaining))
                    for target in related:
                        target = canonical_source_url(target)
                        if product_page_url(target) and urllib.parse.urlsplit(target).hostname == host and target not in pages:
                            pages.append(target)
                continue
            # Broad one-word fallback results (dictionary, airline, medical
            # treatment pages) are not industrial product discovery leads.
            if not product_page_url(url) or not re.search(r'machin|equipment|manufactur|product|extrud|cutting|systems|technical|catalog',url,re.I):
                continue
            if url not in pages: pages.append(url)
        # Do not stop merely because a search host returned several links: a
        # degraded search can return results for just the first query word.
    pages.sort(key=lambda u:(-process_text_evidence(subject,urllib.parse.unquote(u))['coverage'],
                             -int(any(t in u.lower() for t in ('product','machine','equipment'))),u))
    return pages[:6], notes

def catalog_referrals(markup, page_url, process=None):
    """Catalogs are discovery intermediaries, never automatically OEM authority.

    Follow explicitly labelled manufacturer links and catalog/document pages.
    Exact-host checks prevent lookalike publishers. OEM/PDF identity gates are
    applied by the existing worker after following these leads.
    """
    host = (urllib.parse.urlsplit(page_url).hostname or '').removeprefix('www.')
    publishers = ('directindustry.com', 'thomasnet.com', 'lectura-specs.com')
    if not any(host == p or host.endswith('.'+p) for p in publishers):
        return []
    class Links(HTMLParser):
        def __init__(self): super().__init__(); self.href=None; self.label=[]; self.links=[]
        def handle_starttag(self,tag,attrs):
            if tag=='a': self.href=dict(attrs).get('href'); self.label=[]
        def handle_data(self,data):
            if self.href:self.label.append(data)
        def handle_endtag(self,tag):
            if tag=='a' and self.href:
                url=canonical_source_url(urllib.parse.urljoin(page_url,self.href))
                label=' '.join(self.label)
                if url:
                    target=urllib.parse.urlsplit(url)
                    manufacturer=re.search(r"manufacturer|supplier.*website|go to .* website|official.*website",label,re.I)
                    catalog=target.hostname=='pdf.directindustry.com' and target.path.startswith('/pdf/')
                    if product_page_url(url) and (manufacturer or (catalog and (not process or process_text_evidence(process,label+' '+urllib.parse.unquote(target.path))['matched']))):self.links.append(url)
                self.href=None
    parser=Links();parser.feed(markup)
    return list(dict.fromkeys(parser.links))[:3]

def catalog_identity_query(markup, page_url):
    """Resolve a catalog's stated product title to an OEM brochure search."""
    host=(urllib.parse.urlsplit(page_url).hostname or '').removeprefix('www.')
    if not any(host==p or host.endswith('.'+p) for p in ('directindustry.com','thomasnet.com','lectura-specs.com')):
        return None
    match=re.search(r'<title[^>]*>(.*?)</title>',markup,re.I|re.S)
    if not match:return None
    title=' '.join(html.unescape(re.sub('<[^>]+>',' ',match.group(1))).split())
    title=re.sub(r'\b(?:DirectIndustry|Thomasnet|LECTURA Specs)\b','',title,flags=re.I).strip(' -|')
    return title[:180]+' manufacturer technical brochure PDF' if title else None

def extract_oem_product_claims(markup, page_url):
    """Conservative open-world OEM claims from publisher/product structured data.

    Manufacturer name and model must be stated by the page. Manufacturer URL
    must identify the page host. Brand-only/reseller markup is not OEM proof.
    This is source attribution, not independent legal-domain authentication.
    """
    class Parser(HTMLParser):
        def __init__(self): super().__init__(); self.collect=False; self.blocks=[]; self.current=[]
        def handle_starttag(self, tag, attrs):
            if tag=='script' and dict(attrs).get('type','').lower()=='application/ld+json':
                self.collect=True; self.current=[]
        def handle_endtag(self, tag):
            if tag=='script' and self.collect:
                self.blocks.append(''.join(self.current)); self.collect=False
        def handle_data(self,data):
            if self.collect:self.current.append(data)
    parser=Parser(); parser.feed(markup)
    nodes=[]
    def walk(value):
        if isinstance(value,dict):
            nodes.append(value)
            for child in value.values():walk(child)
        elif isinstance(value,list):
            for child in value:walk(child)
    for block in parser.blocks:
        try:walk(json.loads(block))
        except (ValueError,RecursionError):continue
    by_id={}
    for n in nodes:
        if isinstance(n.get('@id'),str):by_id.setdefault(n['@id'],{}).update(n)
    def resolve(value):
        if isinstance(value,dict):return {**by_id.get(value.get('@id'),{}),**value}
        return {'name':value} if isinstance(value,str) else {}
    def types(n):
        t=n.get('@type',[]);return {t} if isinstance(t,str) else {v for v in t if isinstance(v,str)} if isinstance(t,list) else set()
    def host(url):
        try:return (urllib.parse.urlsplit(url).hostname or '').lower().removeprefix('www.')
        except (ValueError,TypeError):return ''
    page_host=host(page_url)
    organizations=[n for n in nodes if 'Organization' in types(n) and host(n.get('url',''))==page_host]
    products=[]
    for node in nodes:
        if not types(node)&{'Product','ProductModel','IndividualProduct'}:continue
        manufacturer=resolve(node.get('manufacturer'))
        authority_basis='Product.manufacturer + same-host manufacturer Organization/URL'
        if not manufacturer:
            # An OEM can publish its Product under Brand instead of manufacturer.
            # Require an independently declared site publisher matching that brand
            # and its website URL; a reseller's Brand field alone never qualifies.
            brand=resolve(node.get('brand'))
            publishers=[resolve(n.get('publisher')) for n in nodes if types(n)&{'WebSite','WebPage'}]
            publisher=next((o for o in publishers if str(o.get('name','')).casefold()==str(brand.get('name','')).casefold()
                            and host(o.get('url',''))==page_host and host(brand.get('url',''))==page_host),{})
            if publisher:
                manufacturer=publisher
                authority_basis='Product.brand URL + matching same-host WebSite publisher Organization'
        name=manufacturer.get('name','')
        if not isinstance(name,str) or not name.strip():continue
        org=next((o for o in organizations if str(o.get('name','')).casefold()==name.casefold()),{})
        origin=manufacturer.get('url') or org.get('url')
        if not origin or host(origin)!=page_host:continue
        model=node.get('model') or node.get('mpn') or node.get('name')
        model_values=model if isinstance(model,list) else [model]
        product_url=node.get('url') or page_url
        if host(product_url)!=page_host:continue
        # ProductModel/name fallback is explicitly a series/product, never an invented SKU.
        for value in model_values:
            if isinstance(value,dict):value=resolve(value).get('name')
            if not isinstance(value,str) or not 2<=len(value.strip())<=120:continue
            if any(p['manufacturer']==name.strip() and p['model']==value.strip() for p in products):continue
            products.append({'manufacturer':name.strip(),'model':value.strip(),
                'model_scope':'model' if node.get('model') or node.get('mpn') else 'product_or_series',
                'product_url':product_url,'oem_url':origin,
                'authority_basis':authority_basis,
                'identity_quote':json.dumps({'manufacturer':manufacturer,'model':value},ensure_ascii=False)})
    visible = _visible_oem_product_claims(markup, page_url, organizations)
    if not products:
        products = visible
    elif visible and all(p['model_scope']=='product_or_series' for p in products):
        refined=[v for v in visible if any(v['manufacturer'].casefold()==p['manufacturer'].casefold() for p in products)]
        if refined: products=refined
    return products[:8]

def _visible_oem_product_claims(markup, page_url, organizations=()):
    """Fallback for OEMs without Product JSON-LD; preserve all authority evidence.

    Requires a same-host organization or domain-matched copyright owner, a product heading and an
    explicit in-house manufacture statement. Neither a logo nor a model name
    alone establishes an OEM. The PDF/model check remains downstream.
    """
    class Visible(HTMLParser):
        def __init__(self):
            super().__init__(); self.skip=0; self.heading=False; self.parts=[]; self.headings=[]; self.current=[]
        def handle_starttag(self, tag, attrs):
            if tag in {'script','style','noscript'}: self.skip+=1
            if tag=='h1': self.heading=True; self.current=[]
        def handle_endtag(self, tag):
            if tag in {'script','style','noscript'} and self.skip: self.skip-=1
            if tag=='h1': self.headings.append(' '.join(self.current)); self.heading=False
        def handle_data(self, value):
            if not self.skip:
                self.parts.append(value)
                if self.heading: self.current.append(value)
    p=Visible(); p.feed(markup)
    text=' '.join(' '.join(p.parts).split())
    host=(urllib.parse.urlsplit(page_url).hostname or '').lower().removeprefix('www.')
    owners=re.findall(r'(?:©|copyright)\s*(?:\d{4}(?:\s*[-–]\s*\d{4})?\s*)?([A-Za-z][\w& .-]{1,70})',text,re.I)
    owner=None
    for candidate in owners:
        words=candidate.split()
        for end in range(min(len(words),8),0,-1):
            name=' '.join(words[:end]).strip(' .-')
            if re.sub(r'\W','',name).lower() in [re.sub(r'\W','',part) for part in host.split('.')[:-1]]:
                owner=name;break
        if owner:break
    if not owner:
        owner=next((o['name'] for o in organizations if isinstance(o.get('name'),str) and o['name'].strip()),None)
    manufacture=re.search(r'\b(?:we\s+(?:design\s+and\s+|speciali[sz]e\s+in\s+)?(?:build|manufacture|manufacturing|produce)\b[^.]{0,180}|(?:designed\s+and\s+)?manufactured\s+in.house\b[^.]{0,160})',text,re.I)
    if not owner or not manufacture or re.search(r'\b(?:authorized|authorised)\s+(?:dealer|distributor|reseller)\b',text,re.I): return []
    headings=[' '.join(h.split()) for h in p.headings]
    models=[]
    for heading in headings:
        # A slash-separated heading may elide the shared product prefix.
        pieces=re.split(r'\s+/\s+',heading)
        prefix=re.match(r'([^\d]+?)\s+\d',pieces[0])
        for piece in pieces:
            if re.match(r'^\d',piece) and prefix: piece=prefix[1]+' '+piece
            if 2<=len(piece)<=120 and re.search(r'\d',piece): models.append(piece)
        # Series pages can have explicit model row labels without digits in H1.
        if not re.search(r'\d',heading):
            prefix=heading.split()[0] if heading else ''
            if len(prefix)>=2:
                models.extend(m[0] for m in re.finditer(r'\b'+re.escape(prefix)+r'\s*\d+[A-Za-z]*(?:\s+PLUS)?\b',text,re.I))
    return [{'manufacturer':owner,'model':m,'model_scope':'model','product_url':page_url,
             'oem_url':urllib.parse.urlunsplit((urllib.parse.urlsplit(page_url).scheme,urllib.parse.urlsplit(page_url).netloc,'/','','')),
             'authority_basis':'Same-host organization or domain-matched copyright owner + in-house manufacture statement + product heading/model row',
             'identity_quote':f'{owner}; {m}; {manufacture[0]}'} for m in dict.fromkeys(models)][:8]

def process_text_evidence(process, text):
    """Explain lexical duty matching; never represent it as engineering validation."""
    stop={'the','and','for','with','from','into','onto','through','using','machine','machines',
          'manufacturing','manufacture','industrial','process','specified','required','as','or','to','of','a','in'}
    def tokens(s):
        words=set()
        for w in re.findall(r'[a-z]{3,}',s.lower()):
            if w in stop:continue
            if len(w)>5 and w.endswith(('ing','ed')):
                w=re.sub(r'(ing|ed)$','',w)
                if w.endswith(('tt','nn','pp')):w=w[:-1]
            elif len(w)>4 and w.endswith('s') and not w.endswith('ss'):w=w[:-1]
            words.add(w)
        return words
    required=tokens(process); found=required & tokens(text)
    ratio=len(found)/len(required) if required else 0
    negated=any(len(required & tokens(m.group(0)))/max(1,len(required))>=.6
                for m in re.finditer(r'(?:not suitable|not designed|cannot be used|unsuitable)[^.\n]{0,100}',text,re.I))
    return {'matched':bool(required) and ratio>=.6 and not negated, 'required_terms':sorted(required),
            'explicit_negative_evidence':negated,
            'matched_terms':sorted(found),'coverage':round(ratio,3),
            'meaning':'Lexical process evidence only; sizing, tooling and operating conditions unverified'}
