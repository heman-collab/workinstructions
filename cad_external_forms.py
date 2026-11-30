"""Geometry-only exterior forms and boundary roles; no part-name heuristics."""
import math
import cadquery as cq
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.TopAbs import TopAbs_IN
from OCP.gp import gp_Pnt


def require(ok, reason):
    if not ok: raise ValueError(reason)


def recognize_external_forms(shape, records, edge_records, holes, surface_features, identity):
    fmap={r['id']:(r,f) for r,f in zip(records,shape.Faces())}
    solids=shape.Solids(); tol=1e-5; forms=[]; seen=set()
    ownership={fid:[s for s in solids if any(face.isSame(f) for f in s.Faces())] for fid,(_,face) in fmap.items()}

    def owned(fid):
        candidates=ownership[fid]
        require(len(candidates)==1 and candidates[0].isValid() and all(s.Closed() for s in candidates[0].Shells()),'No unique valid closed solid')
        return candidates[0]

    def emit(kind,ids,fn):
        key=(kind,tuple(sorted(ids)))
        if key in seen:return
        seen.add(key)
        r={'id':f'{identity}:external-form:{len(forms)+1}','kind':kind,'face_ids':sorted(ids),
           'status':'unresolved','manufacturing_process':None,'design_intent':'not inferred'}
        try:r.update(fn());r['status']='recognized'
        except Exception as exc:r['reason']=str(exc) or type(exc).__name__
        forms.append(r)

    # Preserve trimmed cylindrical patches as descriptions, not full shafts.
    for fid,(r,f) in fmap.items():
        if r.get('radial_orientation')!='outward':continue
        def cylinder():
            owned(fid)
            axis=cq.Vector(*r['axis_direction']);origin=cq.Vector(*r['axis_origin_mm'])
            z=[(v.Center()-origin).dot(axis) for v in f.Vertices()]
            require(z,'No measurable cylinder bounds')
            extent=max(z)-min(z)
            expected=2*math.pi*r['radius_mm']*extent
            full=abs(r['angular_span_rad']-2*math.pi)<1e-6 and abs(f.Area()-expected)<max(tol*100,expected*1e-6)
            return {'interpretation_level':'geometry_description' if not full else 'geometric_form',
                    'form':'complete_external_cylinder' if full else 'trimmed_external_cylindrical_surface',
                    'diameter_mm':r['diameter_mm'],'axial_extent_mm':extent,
                    'axis_direction':r['axis_direction'],'axis_origin_mm':r['axis_origin_mm'],
                    'reason':'Outward cylindrical boundary; shaft, shank, tube or component purpose not inferred'}
        emit('external_cylinder',{fid},cylinder)

    head_bases={}
    for fid,(row,face) in fmap.items():
        if row['surface']!='PLANE':continue
        perimeter=face.outerWire().Edges()
        if len(perimeter)!=6 or any(e.geomType()!='LINE' for e in perimeter):continue
        # Only a single-loop cap is a head top. The annular underside is handled
        # later as a shoulder and must not create a second head candidate.
        if len(face.Wires())!=1:continue
        def hex_head():
            solid=owned(fid);axis=cq.Vector(*row['normal'])
            sides=set(row['adjacent_faces'])
            require(len(sides)==6 and all(fmap[s][0]['surface']=='PLANE' for s in sides),'Hex cap does not have six planar side faces')
            lengths=[e.Length() for e in perimeter]
            require(max(lengths)-min(lengths)<tol,'Irregular polygon, not regular hex head')
            for sid in sides:
                sr,sf=fmap[sid]
                require(abs(cq.Vector(*sr['normal']).dot(axis))<1e-7,'Tapered head')
                side_neighbors=set(sr['adjacent_faces'])&sides
                require(len(side_neighbors)==2 and all(abs(cq.Vector(*sr['normal']).dot(cq.Vector(*fmap[n][0]['normal']))-.5)<1e-6 for n in side_neighbors),'Irregular hex side angles')
            common=set.intersection(*(set(fmap[s][0]['adjacent_faces']) for s in sides))-{fid}
            require(len(common)==1,'No common head underside')
            base=next(iter(common));br,bf=fmap[base]
            require(br['surface']=='PLANE' and cq.Vector(*br['normal']).dot(axis)<-1+1e-7,'Nonparallel head underside')
            height=(face.Center()-bf.Center()).dot(axis)
            require(height>tol*100,'Insufficient head height')
            require(all(abs(fmap[s][1].Area()-lengths[0]*height)<tol*100 for s in sides),'Interrupted head side')
            require(len(bf.Wires())==2,'Head underside is not one annulus')
            shanks=[fmap[n][0] for n in br['adjacent_faces'] if fmap[n][0].get('radial_orientation')=='outward']
            require(len(shanks)==1,'No unique cylindrical shank')
            shank=shanks[0];sa=cq.Vector(*shank['axis_direction']);so=cq.Vector(*shank['axis_origin_mm'])
            require(sa.cross(axis).Length<1e-7 and (face.Center()-so).cross(axis).Length<tol,'Off-axis shank')
            flats=math.sqrt(3)*lengths[0]
            require(shank['diameter_mm']<flats-tol,'Head does not exceed shank')
            require(all(any(fmap[s][1].isSame(f) for f in solid.Faces()) for s in sides),'Head crosses ownership')
            head_bases[base]={'across_flats_mm':flats,'head_top_face_id':fid,'shank_face_id':shank['id']}
            return {'height_mm':height,'across_flats_mm':flats,'across_corners_mm':2*lengths[0],
                    'axis_direction':list(axis.toTuple()),'side_face_ids':sorted(sides),'top_face_id':fid,
                    'base_face_id':base,'shank_face_id':shank['id'],
                    'primary_face_ids':sorted(sides|{fid}),'reason':'Regular six-flat head attached to a concentric smaller cylindrical shank'}
        emit('hex_head',{fid},hex_head)
        if forms[-1]['status']=='recognized' and forms[-1]['kind']=='hex_head':
            forms[-1]['face_ids']=forms[-1].pop('primary_face_ids')

    # Planar shoulders around an external shank, circular or verified hexagonal.
    for fid,(row,face) in fmap.items():
        if row['surface']!='PLANE' or len(face.Wires())!=2:continue
        external=[fmap[n][0] for n in row['adjacent_faces'] if fmap[n][0].get('radial_orientation')=='outward']
        if not external:continue
        def shoulder():
            owned(fid)
            inner=next(w for w in face.Wires() if not w.isSame(face.outerWire()))
            require(all(e.geomType()=='CIRCLE' for e in inner.Edges()),'Non-circular shoulder inner boundary')
            c=BRepAdaptor_Curve(inner.Edges()[0].wrapped).Circle();origin=cq.Vector(c.Location().X(),c.Location().Y(),c.Location().Z())
            axis=cq.Vector(*row['normal']);small=2*c.Radius()
            require(abs(inner.Length()-2*math.pi*c.Radius())<tol*10,'Incomplete shoulder circle')
            require(all(cq.Vector(*r['axis_direction']).cross(axis).Length<1e-7 and
                        (cq.Vector(*r['axis_origin_mm'])-origin).cross(axis).Length<tol for r in external),'Non-coaxial shoulder')
            if fid in head_bases:
                outer=head_bases[fid]['across_flats_mm'];form='hex_head_to_shank'
            else:
                require(len(external)==2 and all(e.geomType()=='CIRCLE' for e in face.outerWire().Edges()),'No two-cylinder step or verified head')
                oc=BRepAdaptor_Curve(face.outerWire().Edges()[0].wrapped).Circle()
                outer=2*oc.Radius();form='cylindrical_step'
                expected=math.pi*(outer**2-small**2)/4
                require(abs(face.Area()-expected)<tol*100,'Incomplete step annulus')
                require(abs(min(r['diameter_mm'] for r in external)-small)<tol and abs(max(r['diameter_mm'] for r in external)-outer)<tol,'Step diameters mismatch')
            require(outer>small+tol,'No radial shoulder')
            return {'form':form,'inner_diameter_mm':small,'outer_across_flats_mm' if form=='hex_head_to_shank' else 'outer_diameter_mm':outer,
                    'adjacent_external_face_ids':[r['id'] for r in external],
                    'reason':'Planar transition from a verified enlarged external form to a smaller coaxial cylindrical form'}
        # Ordinary washer ends have one external cylinder and an inward bore.
        if fid in head_bases or len(external)==2:emit('shoulder',{fid},shoulder)

    # L sections are recognized from matching end-cap occupancy, independent of
    # world axes and part names. Holes through the legs do not change the ends.
    for solid in solids:
        ids=[fid for fid,(_,f) in fmap.items() if any(f.isSame(sf) for sf in solid.Faces())]
        planes=[fid for fid in ids if fmap[fid][0]['surface']=='PLANE']
        axes=[]
        for fid in planes:
            n=cq.Vector(*fmap[fid][0]['normal'])
            if not any(abs(n.dot(a))>1-1e-7 for a in axes):axes.append(n)
        if len(axes)!=3 or any(abs(a.dot(b))>1e-7 for i,a in enumerate(axes) for b in axes[i+1:]):continue
        vertices=[v.Center() for v in solid.Vertices()]
        for axis in axes:
            lo=min(p.dot(axis) for p in vertices);hi=max(p.dot(axis) for p in vertices)
            caps=[]
            for level in (lo,hi):
                caps.append([fid for fid in planes if abs(cq.Vector(*fmap[fid][0]['normal']).dot(axis))>1-1e-7 and abs(fmap[fid][1].Center().dot(axis)-level)<tol])
            if not all(caps):continue
            u=next(a for a in axes if abs(a.dot(axis))<1e-7);v=axis.cross(u).normalized()
            pts=[p.Center() for fid in caps[0] for p in fmap[fid][1].outerWire().Vertices()]
            def unique(values):
                result=[]
                for x in sorted(values):
                    if not result or abs(x-result[-1])>tol:result.append(x)
                return result
            xs,ys=unique([p.dot(u) for p in pts]),unique([p.dot(v) for p in pts])
            if len(xs)!=3 or len(ys)!=3:continue
            occupied=[]
            for level,cap in zip((lo,hi),caps):
                cells=[]
                for i in range(2):
                    for j in range(2):
                        p=u.multiply((xs[i]+xs[i+1])/2)+v.multiply((ys[j]+ys[j+1])/2)+axis.multiply(level)
                        if any(BRepClass_FaceClassifier(fmap[fid][1].wrapped,gp_Pnt(*p.toTuple()),tol).State()==TopAbs_IN for fid in cap):cells.append((i,j))
                occupied.append(cells)
            if len(occupied[0])!=3 or occupied[0]!=occupied[1]:continue
            expected=sum((xs[i+1]-xs[i])*(ys[j+1]-ys[j]) for i,j in occupied[0])
            if not all(abs(sum(fmap[fid][1].Area() for fid in cap)-expected)<tol*100 for cap in caps):continue
            missing=next((i,j) for i in range(2) for j in range(2) if (i,j) not in occupied[0])
            # Ensure all planes are boundaries of the same prismatic L envelope;
            # no intermediate step plane normal to the extrusion direction.
            if any(abs(cq.Vector(*fmap[fid][0]['normal']).dot(axis))>1-1e-7 and fid not in caps[0]+caps[1] for fid in planes):continue
            def lprofile():
                owned(planes[0])
                return {'extrusion_length_mm':hi-lo,'section_leg_extents_mm':[xs[-1]-xs[0],ys[-1]-ys[0]],
                        'section_leg_thicknesses_mm':[xs[2-missing[0]]-xs[1-missing[0]],ys[2-missing[1]]-ys[1-missing[1]]],
                        'axis_direction':list(axis.toTuple()),'end_cap_face_ids':caps,
                        'reason':'Matching three-cell L cross-sections at both ends of an orthogonal prismatic solid; process and bend history unknown'}
            emit('L_profile',set(planes),lprofile)
            break

    # Boundary labels are deliberately not manufacturing features. A supporting
    # plane contains the whole solid on its material side; arbitrary internal
    # planes are left unspecified rather than forced to exterior.
    support={}
    for f in holes+surface_features+forms:
        for key in ('supporting_face_ids','mouth_face_ids','support_face_ids'):
            for fid in f.get(key,[]):support.setdefault(fid,[]).append(f['id'])
    primary={fid for f in forms if f['status']=='recognized' for fid in f['face_ids']}
    primary.update(fid for f in surface_features if f['status']=='recognized' for fid in f['face_ids'])
    primary.update(fid for f in holes if f['classification']!='unresolved' for fid in f['face_ids'])
    labels=[]
    for fid,(row,face) in fmap.items():
        roles=[]
        if fid in support:roles.append('feature_support_boundary')
        if row['surface']=='PLANE' and fid not in primary:
            try:
                solid=owned(fid);n=cq.Vector(*row['normal']);origin=cq.Vector(*row['origin_mm'])
                if all((v.Center()-origin).dot(n)<tol for v in solid.Vertices()):roles.append('exterior_supporting_plane')
            except ValueError:pass
        if roles:labels.append({'face_id':fid,'roles':roles,'supporting_feature_ids':support.get(fid,[]),
                                'meaning':'Geometric boundary/support evidence only; physical contact, load and manufacturing operation are not inferred'})
    return forms,labels
