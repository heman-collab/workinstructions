"""Observe CAD component boundaries without changing the provenance-bound owner.

The observer is local to the worker thread and restored even on pause/stop errors.
It does not modify source geometry, owner globals, reports or fingerprints.
"""
import sys
import universal_cad_interpreter as owner


def interpret_with_progress(path, *, progress):
    completed=0;total=1
    previous=sys.getprofile()
    def count(node):return 1+sum(count(child) for child in node.children)
    def observe(frame,event,arg):
        nonlocal completed,total
        if callable(previous):previous(frame,event,arg)
        if frame.f_globals.get('__name__')!=owner.__name__:return
        name=frame.f_code.co_name
        if name=='visit':
            node=frame.f_locals['node']
            if event=='call':
                if frame.f_locals.get('index_path')=='1':total=count(node)
                progress('Recognizing '+str(node.name),completed,total)
            elif event=='return':
                completed+=1
                progress('Recognized '+str(node.name),completed,total)
        elif name=='interpret_geometry' and event=='call':
            progress('Measuring component geometry',completed,total)
    progress('Loading STEP assembly',0,1)
    sys.setprofile(observe)
    try:return owner.interpret_cad(path)
    finally:sys.setprofile(previous)
