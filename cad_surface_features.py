"""Conservative prismatic cavities and constant-radius/bevel edge geometry.

These are geometric features, not recovered design history or process intent.
Unsupported candidate topology is returned unresolved with a reason.
"""
import math
import cadquery as cq
from OCP.BRepAdaptor import BRepAdaptor_Surface, BRepAdaptor_Curve
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.TopAbs import TopAbs_OUT
from OCP.gp import gp_Pnt


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _footprint(wire, normal, tol):
    edges=wire.Edges()
    lines=[e for e in edges if e.geomType()=='LINE']
    arcs=[e for e in edges if e.geomType()=='CIRCLE']
    if len(lines)==4 and len(edges)==4:
        directions=[(e.endPoint()-e.startPoint()).normalized() for e in lines]
        u=directions[0]; v=normal.cross(u).normalized()
        require(all(abs(d.dot(u))>1-1e-7 or abs(d.dot(v))>1-1e-7 for d in directions), 'Non-rectangular polygon')
        vertices=[p.Center() for p in wire.Vertices()]
        x=[p.dot(u) for p in vertices]; y=[p.dot(v) for p in vertices]
        width,length=max(x)-min(x),max(y)-min(y)
        require(abs(sum(e.Length() for e in lines)-2*(width+length))<tol*10, 'Incomplete rectangular footprint')
        return {'profile':'rectangle','width_mm':min(width,length),'length_mm':max(width,length),
                'area_mm2':width*length,'center':u.multiply((min(x)+max(x))/2)+v.multiply((min(y)+max(y))/2)+normal.multiply(vertices[0].dot(normal))}
    require(len(lines)==2 and len(arcs)==2 and len(edges)==4, 'Only rectangular and capsule footprints are confirmed')
    circles=[BRepAdaptor_Curve(e.wrapped).Circle() for e in arcs]
    radius=circles[0].Radius()
    centers=[cq.Vector(c.Location().X(),c.Location().Y(),c.Location().Z()) for c in circles]
    distance=(centers[1]-centers[0]).Length
    require(distance>tol*100 and abs(circles[1].Radius()-radius)<tol, 'Unequal or degenerate slot ends')
    require(all(abs(e.Length()-math.pi*radius)<tol*10 for e in arcs), 'Slot ends are not semicircular')
    require(all(abs(e.Length()-distance)<tol*10 for e in lines), 'Unequal slot sides')
    u=(centers[1]-centers[0]).normalized()
    require(all(abs((e.endPoint()-e.startPoint()).normalized().dot(u))>1-1e-7 for e in lines), 'Slot sides not parallel')
    return {'profile':'capsule','width_mm':2*radius,'length_mm':distance+2*radius,
            'area_mm2':2*radius*distance+math.pi*radius**2,'center':(centers[0]+centers[1]).multiply(.5)}


def recognize_surface_features(shape, records, edge_records, identity):
    faces=shape.Faces(); edges=shape.Edges(); solids=shape.Solids()
    fmap={r['id']:(r,f) for r,f in zip(records,faces)}
    emap={r['id']:(r,e) for r,e in zip(edge_records,edges)}
    tol=1e-5; features=[]; seen=set()

    def owner(fid):
        matches=[s for s in solids if any(fmap[fid][1].isSame(f) for f in s.Faces())]
        require(len(matches)==1 and matches[0].isValid() and all(s.Closed() for s in matches[0].Shells()), 'No unique valid closed owning solid')
        return matches[0]

    def neighbors_for_wire(fid,wire):
        ids=set()
        for e in wire.Edges():
            er=next((r for r,k in emap.values() if e.isSame(k)),None)
            require(er is not None and len(er['face_ids'])==2,'Non-manifold wire boundary')
            ids.update(set(er['face_ids'])-{fid})
        return ids

    def inward(walls,center):
        votes=0
        for w in walls:
            r,f=fmap[w]
            if r['surface']=='PLANE':
                if cq.Vector(*r['normal']).dot(center-f.Center())>tol: votes+=1
            elif r.get('radial_orientation')=='inward': votes+=1
        return votes

    def emit(kind,ids,work):
        key=(kind,tuple(sorted(ids)))
        if key in seen:return
        seen.add(key)
        result={'id':f'{identity}:surface-feature:{len(features)+1}','kind':kind,
                'face_ids':sorted(ids),'status':'unresolved','manufacturing_process':None,
                'design_intent':'not inferred from geometry'}
        try:
            result.update(work()); result['status']='recognized'
        except Exception as exc:
            result['reason']=str(exc) or type(exc).__name__
        features.append(result)

    def cavity(fid,wire,walls,footprint,normal,through):
        solid=owner(fid); row,face=fmap[fid]
        require(len(walls) in (4,), 'Unsupported wall count')
        require(inward(walls,footprint['center'])==len(walls), 'Walls do not enclose a concave cavity')
        base=footprint['center'].dot(normal)
        # For a through opening, the cavity extends opposite the exterior normal.
        direction=normal.multiply(-1 if through else 1)
        levels=[]
        for w in walls:
            wr,wf=fmap[w]
            require(any(wf.isSame(f) for f in solid.Faces()), 'Walls cross solid ownership')
            if wr['surface']=='PLANE':
                require(abs(cq.Vector(*wr['normal']).dot(direction))<1e-7,'Drafted or oblique wall')
            else:
                require(wr['surface']=='CYLINDER' and cq.Vector(*wr['axis_direction']).cross(direction).Length<1e-7,
                        'Unsupported curved wall')
            projections=[(v.Center()-footprint['center']).dot(direction) for v in wf.Vertices()]
            require(projections and abs(min(projections))<tol,'Wall extends below or behind footprint')
            levels.append(max(projections))
        depth=levels[0]
        require(depth>tol*100 and all(abs(d-depth)<tol for d in levels),'Unequal wall depths or open-ended cavity')
        common=set.intersection(*(set(fmap[w][0]['adjacent_faces']) for w in walls))-{fid}-walls
        require(len(common)==1,'No single opposite mouth plane')
        mouth=next(iter(common)); mr,mf=fmap[mouth]
        require(mr['surface']=='PLANE' and cq.Vector(*mr['normal']).cross(direction).Length<1e-7,'Nonplanar mouth')
        target=footprint['center']+direction.multiply(depth)
        require(abs((mf.Center()-target).dot(direction))<tol,'Mouth depth mismatch')
        require(BRepClass_FaceClassifier(mf.wrapped,gp_Pnt(*target.toTuple()),tol).State()==TopAbs_OUT,
                'Opposite boundary is closed or not a mouth')
        channel=through and footprint['profile']=='rectangle'
        side_openings=[]
        for w in walls:
            wr,wf=fmap[w]
            if not channel:
                require(set(wr['adjacent_faces']) <= walls|{fid,mouth},'Intersecting or branched cavity')
            else:
                require(wr['surface']=='PLANE','Channel walls must be planar')
                require(neighbors_for_wire(w,wf.outerWire()) <= walls|{fid,mouth},
                        'Interrupted channel outer boundary')
                for aperture in wf.Wires():
                    if aperture.isSame(wf.outerWire()):continue
                    side_openings.append({'wall_face_id':w,'area_mm2':cq.Face.makeFromWires(aperture).Area(),
                                          'adjacent_face_ids':sorted(neighbors_for_wire(w,aperture))})
        wall_area=sum(fmap[w][0]['area_mm2'] for w in walls)
        envelope_area=wall_area+sum(a['area_mm2'] for a in side_openings)
        require(abs(envelope_area-wire.Length()*depth)<max(tol*100,envelope_area*1e-6),'Interrupted walls')
        if channel:
            opposite=[]
            for candidate in mf.Wires():
                if candidate.isSame(mf.outerWire()):continue
                if neighbors_for_wire(mouth,candidate)==walls:
                    opposite.append(_footprint(candidate,normal,tol))
            require(len(opposite)==1 and opposite[0]['profile']=='rectangle', 'No matching rectangular opposite opening')
            require(abs(opposite[0]['width_mm']-footprint['width_mm'])<tol and
                    abs(opposite[0]['length_mm']-footprint['length_mm'])<tol and
                    (opposite[0]['center']-target).Length<tol,'Channel openings do not align')
        if not through:
            require(len(face.Wires())==1 and abs(face.Area()-footprint['area_mm2'])<max(tol*100,face.Area()*1e-6),
                    'Floor contains islands, holes or unsupported trimming')
            require(solid.isInside(footprint['center']-normal.multiply(depth*.001)), 'No material below floor')
        for t in (.001,.25,.5,.75,.999):
            require(not solid.isInside(footprint['center']+direction.multiply(depth*t)), 'Cavity interior obstructed')
        result={'classification':'through' if through else 'blind','profile':footprint['profile'],
                'depth_mm':depth,'width_mm':footprint['width_mm'],'length_mm':footprint['length_mm'],
                'axis_direction':list(direction.toTuple()),'mouth_face_ids':[fid,mouth] if through else [mouth],
                'floor_face_id':None if through else fid,'wall_face_ids':sorted(walls),
                'reason':'Complete prismatic boundary with inward walls and verified open mouth'}
        if channel:
            result.update(cross_section_width_mm=footprint['width_mm'],cross_section_height_mm=footprint['length_mm'],
                          axial_length_mm=depth,end_opening_count=2,side_openings=side_openings,
                          reason='Aligned rectangular end openings and four prismatic internal walls; side apertures accounted separately')
        return result

    # Blind pockets/slots start at a planar floor. Through slots start at an
    # inner capsule loop on an exterior plane; use wall IDs for deduplication.
    for row,face in fmap.values():
        if row['surface']!='PLANE':continue
        normal=cq.Vector(*row['normal'])
        for wire in face.Wires():
            through=not wire.isSame(face.outerWire())
            try:
                walls=neighbors_for_wire(row['id'],wire)
                center=wire.Center()
                if inward(walls,center)<max(2,len(walls)-1):continue
                try: footprint=_footprint(wire,normal,tol)
                except ValueError as exc:
                    if through:continue  # Round holes are handled separately.
                    reason=str(exc)
                    emit('pocket',walls|{row['id']},lambda:(_ for _ in ()).throw(ValueError(reason)))
                    continue
                kind='rectangular_channel' if through and footprint['profile']=='rectangle' else 'slot' if footprint['profile']=='capsule' else 'pocket'
                ids=walls if through else walls|{row['id']}
                emit(kind,ids,lambda:cavity(row['id'],wire,walls,footprint,normal,through))
            except ValueError:
                continue

    # Partial cylinders tangent to two nonparallel planes are constant-radius
    # edge blends. Semicircular slot ends (parallel supports) are excluded.
    for row,face in fmap.values():
        if row['surface']=='REVOLUTION':
            def revolution():
                adaptor=BRepAdaptor_Surface(face.wrapped)
                surface=adaptor.Surface().Surface()
                curve=surface.BasisCurve()
                while hasattr(curve,'BasisCurve'):curve=curve.BasisCurve()
                axis=surface.Axis()
                origin=cq.Vector(axis.Location().X(),axis.Location().Y(),axis.Location().Z())
                direction=cq.Vector(axis.Direction().X(),axis.Direction().Y(),axis.Direction().Z())
                result={'interpretation_level':'geometry_description','geometric_role':'surface_of_revolution',
                        'axis_origin_mm':list(origin.toTuple()),'axis_direction':list(direction.toTuple()),
                        'basis_curve_type':curve.DynamicType().Name(),
                        'reason':'Revolved geometry described; component purpose and manufacturing feature role remain unclassified'}
                if curve.DynamicType().Name()=='Geom_Circle':
                    center=cq.Vector(curve.Location().X(),curve.Location().Y(),curve.Location().Z())
                    circle_axis=curve.Axis().Direction()
                    normal=cq.Vector(circle_axis.X(),circle_axis.Y(),circle_axis.Z())
                    offset=(center-origin).cross(direction).Length
                    result.update(generating_radius_mm=curve.Radius(),circle_center_to_axis_mm=offset)
                    if offset<tol and abs(normal.dot(direction))<1e-7:
                        result.update(geometric_role='spherical_patch',sphere_radius_mm=curve.Radius(),sphere_center_mm=list(center.toTuple()))
                return result
            emit('revolved_surface',{row['id']},revolution)
        if row['surface']=='CYLINDER' and row['angular_span_rad']<2*math.pi-1e-6:
            tangent=[]
            for eid in row['edge_ids']:
                er,e=emap[eid]
                if er['curve']!='LINE':continue
                for other in set(er['face_ids'])-{row['id']}:
                    rr,ff=fmap[other]
                    if rr['surface']=='PLANE':
                        try:
                            if face.normalAt(e.Center()).dot(cq.Vector(*rr['normal']))>1-1e-6:
                                tangent.append((other,e))
                        except Exception:pass
            if len(tangent)==2 and abs(cq.Vector(*fmap[tangent[0][0]][0]['normal']).dot(cq.Vector(*fmap[tangent[1][0]][0]['normal'])))<1-1e-6:
                def fillet():
                    owner(row['id'])
                    require(len(row['adjacent_faces'])==4 and len(face.Edges())==4,'Intersected or trimmed edge blend')
                    lengths=[e.Length() for _,e in tangent]
                    require(abs(lengths[0]-lengths[1])<tol,'Unequal blend boundaries')
                    expected=row['radius_mm']*row['angular_span_rad']*lengths[0]
                    require(abs(face.Area()-expected)<max(tol*100,expected*1e-6),'Incomplete blend surface')
                    return {'radius_mm':row['radius_mm'],'length_mm':lengths[0],
                            'blend_type':'concave' if row['radial_orientation']=='inward' else 'convex',
                            'support_face_ids':[f for f,_ in tangent],'reason':'Cylindrical blend tangent to two nonparallel planar supports'}
                emit('fillet',{row['id']},fillet)
        elif row['surface'] in {'TORUS','BSPLINE','BEZIER'}:
            # General curved faces are not automatically manufacturing fillets.
            if row['surface']=='TORUS':
                emit('fillet',{row['id']},lambda:(_ for _ in ()).throw(ValueError('Toroidal blend requires curved-support tangency recognition')))

        if row['surface']=='PLANE' and len(face.Edges())==4:
            oblique=[]
            for eid in row['edge_ids']:
                er,e=emap[eid]
                if er['curve']!='LINE':continue
                for other in set(er['face_ids'])-{row['id']}:
                    rr,_=fmap[other]
                    if rr['surface']=='PLANE':
                        dot=cq.Vector(*row['normal']).dot(cq.Vector(*rr['normal']))
                        if 1e-6<dot<1-1e-6:oblique.append((other,e,dot))
            if len(oblique)==2:
                # Do not invert the feature and call a large support plane the
                # bevel between two smaller bevel faces. Equal/large strips
                # cannot be distinguished safely by this recognizer.
                if face.Area()>=min(fmap[o[0]][1].Area() for o in oblique)-tol:
                    continue
                def chamfer():
                    owner(row['id'])
                    a,b=oblique
                    na,nb=cq.Vector(*fmap[a[0]][0]['normal']),cq.Vector(*fmap[b[0]][0]['normal'])
                    require(abs(na.dot(nb))<1e-7,'Nonorthogonal supports require further recognition')
                    ea,eb=a[1],b[1]
                    direction=(ea.endPoint()-ea.startPoint()).normalized()
                    require(abs(direction.dot((eb.endPoint()-eb.startPoint()).normalized()))>1-1e-7,'Nonparallel chamfer boundaries')
                    require(abs(ea.Length()-eb.Length())<tol,'Unequal bevel boundaries')
                    delta=eb.Center()-ea.Center(); width=delta.cross(direction).Length
                    require(width>tol*100,'Degenerate bevel')
                    require(abs(face.Area()-width*ea.Length())<max(tol*100,face.Area()*1e-6),'Incomplete bevel')
                    return {'length_mm':ea.Length(),'face_width_mm':width,
                            'offsets_mm':[abs(delta.dot(na)),abs(delta.dot(nb))],
                            'angles_to_support_normals_degrees':[math.degrees(math.acos(a[2])),math.degrees(math.acos(b[2]))],
                            'support_face_ids':[a[0],b[0]],'reason':'Planar bevel between two orthogonal support planes; design intent unknown'}
                emit('chamfer',{row['id']},chamfer)
    # A verified closed cavity explains alternate views from its mouth/walls.
    # Remove only unresolved candidates wholly contained in that proven feature.
    cavities=[set(f['face_ids'])|set(f.get('mouth_face_ids',[])) for f in features
              if f['status']=='recognized' and f['kind'] in {'pocket','slot','rectangular_channel'}]
    features=[f for f in features if not (f['status']=='unresolved' and f['kind'] in {'pocket','slot','rectangular_channel'}
              and any(set(f['face_ids'])<=ids for ids in cavities))]
    return features
