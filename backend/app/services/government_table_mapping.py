"""Test 5 scoped extraction; provenance is in FILE_MANIFEST.csv."""


import re

from html.parser import HTMLParser

def html_structure(markup):
    """Preserve simple HTML cells and local captions; spans remain review-only."""
    class Tables(HTMLParser):
        def __init__(self):
            super().__init__();self.tables=[];self.table=None;self.row=None
            self.cell=None;self.caption=False;self.heading=False;self.title='';self.skip=0
        def handle_starttag(self,tag,attrs):
            if tag in {'script','style','noscript'}:self.skip+=1
            if self.skip:return
            if tag in {'h1','h2','h3','h4'}:self.heading=True;self.title=''
            if tag=='table':
                if self.table is not None:self.table['ambiguous_layout']=True;return
                self.table={'rows':[],'caption':self.title,'footnotes':[]}
            if self.table is None:return
            if tag=='sup':self.table['ambiguous_layout']=True
            if tag=='caption':self.caption=True;self.table['caption']=''
            if tag=='tr':self.row=[]
            if tag in {'td','th'}:
                self.cell=''
                if any(k in {'rowspan','colspan'} and v!='1' for k,v in attrs):self.table['ambiguous_layout']=True
        def handle_data(self,data):
            if self.skip:return
            if self.heading:self.title+=data
            if self.caption and self.table is not None:self.table['caption']+=data
            if self.cell is not None:self.cell+=data
        def handle_endtag(self,tag):
            if tag in {'script','style','noscript'} and self.skip:self.skip-=1;return
            if self.skip:return
            if tag in {'h1','h2','h3','h4'}:self.heading=False
            if tag=='caption':self.caption=False
            if tag in {'td','th'} and self.cell is not None:
                if self.row is not None:self.row.append(self.cell.strip())
                self.cell=None
            if tag=='tr' and self.row is not None:
                if self.table is not None:self.table['rows'].append(self.row)
                self.row=None
            if tag=='table' and self.table is not None:
                self.tables.append(self.table);self.table=None
    parser=Tables();parser.feed(markup)
    # Preserve notes as evidence. They are not automatically interpreted as conditions.
    visible=re.sub(r'</(?:p|div|tr|h[1-6])\s*>','\n',markup,flags=re.I)
    visible=re.sub('<[^>]+>',' ',visible)
    return {'pages':[{'page':1,'text':visible,'tables':parser.tables[:100]}],
            'warnings':[], 'extractor_version':'government-html-tables-1'}
