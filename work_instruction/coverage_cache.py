"""Exact in-process key for an already replay-validated CAD coverage package."""
from dataclasses import fields,is_dataclass
from hashlib import sha256
from collections.abc import Mapping
import importlib
import json


def runtime_key(packages):
    modules=set();seen={}
    def visit(value):
        if isinstance(value,bytes):return ['bytes',sha256(value).hexdigest()]
        if hasattr(value,'as_reference'):return value.as_reference().model_dump(mode='json')
        if is_dataclass(value):
            identity=id(value)
            if identity in seen:return ['shared',seen[identity]]
            seen[identity]=len(seen)
            kind=type(value);modules.add(kind.__module__)
            return [kind.__module__,kind.__qualname__,{f.name:visit(getattr(value,f.name)) for f in fields(value)}]
        if isinstance(value,Mapping):return {k:visit(v) for k,v in sorted(value.items())}
        if isinstance(value,(tuple,list)):return [visit(v) for v in value]
        if value is None or isinstance(value,(str,int,float,bool)):return value
        raise TypeError('Unsupported coverage cache input')
    contents=visit(packages)
    stamps={}
    for name in sorted(modules):
        module=importlib.import_module(name)
        stamps[name]={}
        for method in ('engine_stamp','owner_stamp'):
            function=getattr(module,method,None)
            if function:
                stamp=function()
                stamps[name][method]=stamp.model_dump(mode='json') if hasattr(stamp,'model_dump') else stamp
    return sha256(json.dumps([contents,stamps],sort_keys=True,separators=(',',':')).encode()).hexdigest()
