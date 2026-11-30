"""Conservative B-rep hole recognition. No manufacturing process inference.

Confirms complete straight circular bores with planar mouths and planar or
conical bottoms, coaxial steps, counterbores and countersinks. Intersecting,
non-circular and unsupported boundaries
remain unresolved. All tests operate on the owning solid, not the assembly.
"""
import math

import cadquery as cq
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT
from OCP.gp import gp_Pnt


def vector(p):
    return cq.Vector(p.X(), p.Y(), p.Z())


def coaxial(a, b, tolerance):
    da, db = cq.Vector(*a['axis_direction']), cq.Vector(*b['axis_direction'])
    delta = cq.Vector(*b['axis_origin_mm']) - cq.Vector(*a['axis_origin_mm'])
    return da.cross(db).Length < 1e-7 and delta.cross(da).Length <= tolerance


def recognize_holes(shape, records, edge_records, identity):
    faces, edges = shape.Faces(), shape.Edges()
    face_map = {r['id']: (r, f) for r, f in zip(records, faces)}
    edge_map = {r['id']: (r, e) for r, e in zip(edge_records, edges)}
    candidates = [r for r in records if r.get('radial_orientation') == 'inward']
    solids = shape.Solids()
    solid_faces = [s.Faces() for s in solids]
    owners = {r['id']: [i for i, fs in enumerate(solid_faces)
                       if any(face_map[r['id']][1].isSame(f) for f in fs)] for r in candidates}
    tolerance = 1e-5
    # Union only surface-connected candidates in the same solid. Never merge
    # spatially separated coaxial holes merely because their axes coincide.
    groups = [{r['id']} for r in candidates]
    for i, a in enumerate(candidates):
        for b in candidates[i+1:]:
            if owners[a['id']] != owners[b['id']] or not coaxial(a, b, tolerance):
                continue
            adjacent = b['id'] in a['adjacent_faces']
            common = set(a['adjacent_faces']) & set(b['adjacent_faces'])
            bridge = any(face_map[f][0]['surface'] in {'PLANE', 'CONE'} and
                         len(face_map[f][0]['adjacent_faces']) == 2 for f in common)
            if adjacent or bridge:
                ga = next(g for g in groups if a['id'] in g)
                gb = next(g for g in groups if b['id'] in g)
                if ga is not gb:
                    ga.update(gb)
                    groups.remove(gb)
    features = []
    for group in groups:
        result = {'id': f'{identity}:hole:{len(features)+1}', 'face_ids': sorted(group),
                  'classification': 'unresolved', 'reason': None,
                  'basis': 'owning-solid topology, circular boundary loops and point classification',
                  'manufacturing_process': None}
        try:
            try:
                _classify(group, result, face_map, edge_map, owners, solids, tolerance)
                result.update(profile_type='straight', segments=[], entrance_features=[])
            except ValueError as straight_error:
                # Re-evaluate the entire axial profile, never override a failure
                # without complete boundary and owning-solid validation.
                try:
                    profile_result = dict(result)
                    _classify_profile(group, profile_result, face_map, edge_map, owners, solids, tolerance)
                    result.update(profile_result)
                except ValueError as profile_error:
                    raise ValueError(f'{straight_error}; profile: {profile_error}') from profile_error
        except Exception as exc:
            result.update(classification='unresolved', profile_type='unresolved', reason=str(exc) or type(exc).__name__)
        features.append(result)
    return features


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def verify_exterior_mouth(fid, face_map, edge_map):
    """A planar annular shoulder also has an empty centre; do not call it a mouth.

    Its outer loop borders an inward cavity wall, whereas a supported planar
    exterior mouth has an exterior perimeter. More complex cases are unresolved.
    """
    row, face = face_map[fid]
    outer = face.outerWire().Edges()
    for eid in row['edge_ids']:
        er, edge = edge_map[eid]
        if any(edge.isSame(e) for e in outer):
            for other in er['face_ids']:
                if other != fid:
                    other_row, other_face = face_map[other]
                    require(other_row.get('radial_orientation') != 'inward',
                            'Internal shoulder is not an exterior mouth')
                    # Conical transitions on the outer perimeter are not an
                    # independently verified planar exterior either.
                    require(other_row['surface'] != 'CONE', 'Conical perimeter requires profile continuation')


def _classify(group, result, face_map, edge_map, owners, solids, tol):
    rows = [face_map[f][0] for f in sorted(group)]
    first = rows[0]
    origin, axis = cq.Vector(*first['axis_origin_mm']), cq.Vector(*first['axis_direction'])
    radius = first['radius_mm']
    result.update(axis_origin_mm=list(origin.toTuple()), axis_direction=list(axis.toTuple()),
                  diameters_mm=sorted(set(r['diameter_mm'] for r in rows)))
    require(len(owners[first['id']]) == 1, 'No unique owning solid')
    solid = solids[owners[first['id']][0]]
    require(solid.isValid() and all(s.Closed() for s in solid.Shells()), 'Invalid or open owning solid')
    require(all(abs(r['radius_mm']-radius) <= tol for r in rows), 'Stepped bore: diameter transitions need further recognition')
    require(radius > tol*100, 'Feature too small relative to recognition tolerance')
    rim_edges = []
    for eid in sorted(set(e for r in rows for e in r['edge_ids'])):
        er, edge = edge_map[eid]
        local = set(er['face_ids']) & group
        if len(local) == 2:
            continue
        require(len(local) == 1, 'Non-manifold cavity boundary')
        fid = next(iter(local))
        if BRep_Tool.IsClosed_s(edge.wrapped, face_map[fid][1].wrapped):
            continue  # Parametric seam, not a physical opening.
        require(er['curve'] == 'CIRCLE', 'Non-circular boundary: intersecting hole, slot or partial cylinder')
        curve = BRepAdaptor_Curve(edge.wrapped)
        circle = curve.Circle()
        center = vector(circle.Location())
        require((center-origin).cross(axis).Length <= tol and
                vector(circle.Axis().Direction()).cross(axis).Length < 1e-7 and
                abs(circle.Radius()-radius) <= tol, 'Boundary is not concentric with bore')
        other = [f for f in er['face_ids'] if f not in group]
        require(len(other) == 1, 'Missing or non-manifold adjacent end face')
        rim_edges.append({'z': (center-origin).dot(axis), 'length': edge.Length(), 'end_face': other[0]})
    levels = []
    for edge in sorted(rim_edges, key=lambda x: x['z']):
        if not levels or abs(edge['z']-levels[-1][0]['z']) > tol:
            levels.append([])
        levels[-1].append(edge)
    require(len(levels) == 2, 'Expected exactly two complete circular end boundaries')
    low, high = levels[0][0]['z'], levels[1][0]['z']
    length = high-low
    require(length > tol*100, 'Insufficient axial extent')
    require(all(abs(sum(e['length'] for e in level)-2*math.pi*radius) <= max(tol*10, 2*math.pi*radius*1e-6)
                for level in levels), 'Incomplete circular boundary')
    require(abs(sum(r['area_mm2'] for r in rows)-2*math.pi*radius*length) <= max(tol*100, 2*math.pi*radius*length*1e-6),
            'Cylinder wall is trimmed, interrupted or overlapping')
    classifier = BRepClass3d_SolidClassifier(solid.wrapped)

    def state(point):
        classifier.Perform(gp_Pnt(*point.toTuple()), tol)
        return classifier.State()

    epsilon = min(radius, length)*1e-3
    require(epsilon > tol*10, 'Insufficient clearance for reliable endpoint classification')
    for t in (.1, .3, .5, .7, .9):
        require(state(origin+axis.multiply(low+t*length)) == TopAbs_OUT, 'Bore axis is not continuously empty')
    ends = []
    for level, sign in zip(levels, (-1, 1)):
        z = level[0]['z']
        center = origin+axis.multiply(z)
        ids = set(e['end_face'] for e in level)
        require(len(ids) == 1, 'Split or complex end boundary requires further recognition')
        fid = next(iter(ids))
        row, face = face_map[fid]
        end = {'face_id': fid, 'axis_position_mm': z}
        require(state(center-axis.multiply(sign*epsilon)) == TopAbs_OUT, 'Cavity-side endpoint is not empty')
        if row['surface'] == 'PLANE':
            normal = cq.Vector(*row['normal'])
            require(normal.cross(axis).Length < 1e-7, 'Oblique opening or bottom requires further recognition')
            membership = BRepClass_FaceClassifier(face.wrapped, gp_Pnt(*center.toTuple()), tol).State()
            beyond = state(center+axis.multiply(sign*epsilon))
            if membership == TopAbs_IN and beyond == TopAbs_IN:
                end['type'] = 'flat_bottom'
            elif membership == TopAbs_OUT and beyond == TopAbs_OUT:
                verify_exterior_mouth(fid, face_map, edge_map)
                end['type'] = 'opening'
            else:
                raise ValueError('Endpoint does not prove an opening or material bottom')
        elif row['surface'] == 'CONE':
            adaptor = BRepAdaptor_Surface(face.wrapped)
            cone = adaptor.Cone()
            apex = vector(cone.Apex())
            require(vector(cone.Axis().Direction()).cross(axis).Length < 1e-7 and
                    (apex-origin).cross(axis).Length < tol, 'Non-coaxial conical termination')
            tip = (apex-origin).dot(axis)
            require((tip-z)*sign > tol*100, 'Conical transition is not a blind-hole tip')
            rings = []
            for e in face.Edges():
                if BRep_Tool.Degenerated_s(e.wrapped) or BRep_Tool.IsClosed_s(e.wrapped, face.wrapped):
                    continue
                require(e.geomType() == 'CIRCLE', 'Interrupted conical bottom')
                rings.append(e)
            require(len(rings) == 1 and abs(rings[0].Length()-2*math.pi*radius) < tol*10,
                    'Conical bottom is truncated or split')
            require(state(apex+axis.multiply(sign*epsilon)) == TopAbs_IN and
                    state(origin+axis.multiply((z+tip)/2)) == TopAbs_OUT,
                    'Conical bottom not verified by owning solid')
            end.update(type='conical_bottom', tip_axis_position_mm=tip)
        else:
            raise ValueError('Unsupported end surface; classification remains unresolved')
        ends.append(end)
    result['ends'] = ends
    result['cylindrical_length_mm'] = length
    openings = sum(e['type'] == 'opening' for e in ends)
    require(openings in (1, 2), 'Enclosed cavity: no verified opening')
    result['classification'] = 'through' if openings == 2 else 'blind'
    result['reason'] = 'Two verified openings' if openings == 2 else 'One verified opening and one material bottom'
    result['depth_mm'] = abs(ends[1].get('tip_axis_position_mm', high)-ends[0].get('tip_axis_position_mm', low))
    result['supporting_face_ids'] = sorted(set(group) | {e['face_id'] for e in ends})


def _classify_profile(group, result, face_map, edge_map, owners, solids, tol):
    """Validate a connected, complete circular axial profile before naming it."""
    first = face_map[sorted(group)[0]][0]
    origin, axis = cq.Vector(*first['axis_origin_mm']), cq.Vector(*first['axis_direction'])
    require(len(owners[first['id']]) == 1, 'No unique owning solid')
    solid = solids[owners[first['id']][0]]
    require(solid.isValid() and all(s.Closed() for s in solid.Shells()), 'Invalid or open owning solid')
    owned = solid.Faces()
    classifier = BRepClass3d_SolidClassifier(solid.wrapped)

    def state(z):
        classifier.Perform(gp_Pnt(*(origin+axis.multiply(z)).toTuple()), tol)
        return classifier.State()

    def physical_edges(fid):
        row, face = face_map[fid]
        return [(edge_map[e][0], edge_map[e][1]) for e in row['edge_ids']
                if not BRep_Tool.IsClosed_s(edge_map[e][1].wrapped, face.wrapped)
                and not BRep_Tool.Degenerated_s(edge_map[e][1].wrapped)]

    def rings(fid):
        levels = []
        for er, edge in physical_edges(fid):
            require(er['curve'] == 'CIRCLE', 'Interrupted or non-circular profile boundary')
            circle = BRepAdaptor_Curve(edge.wrapped).Circle()
            center = vector(circle.Location())
            require((center-origin).cross(axis).Length <= tol and
                    vector(circle.Axis().Direction()).cross(axis).Length < 1e-7,
                    'Non-coaxial profile boundary')
            z, radius = (center-origin).dot(axis), circle.Radius()
            match = next((r for r in levels if abs(r['z']-z)<tol and abs(r['radius']-radius)<tol), None)
            if match is None:
                match = {'z': z, 'radius': radius, 'length': 0, 'neighbors': set()}
                levels.append(match)
            match['length'] += edge.Length()
            others = set(er['face_ids'])-{fid}
            require(len(others)==1, 'Non-manifold or open profile boundary')
            match['neighbors'].update(others)
        for r in levels:
            require(abs(r['length']-2*math.pi*r['radius']) <= max(tol*10, r['length']*1e-6),
                    'Incomplete circular profile boundary')
        return sorted(levels, key=lambda r:r['z'])

    # Include adjacent complete conical transitions; a one-ring cone stays an
    # endpoint candidate for conical blind-bottom validation.
    walls = set(group)
    for fid in sorted(group):
        for other in face_map[fid][0]['adjacent_faces']:
            if face_map[other][0]['surface'] == 'CONE' and len(rings(other)) == 2:
                walls.add(other)
    segments = []
    for fid in sorted(walls):
        row, face = face_map[fid]
        require(any(face.isSame(f) for f in owned), 'Profile crosses solid ownership')
        ends = rings(fid)
        require(len(ends)==2, 'Profile wall does not have two circular rims')
        lo, hi = ends
        length = hi['z']-lo['z']
        require(min(lo['radius'],hi['radius'],length)>tol*100, 'Profile below reliable recognition scale')
        if row['surface']=='CYLINDER':
            require(abs(lo['radius']-hi['radius'])<tol, 'Inconsistent cylinder radii')
            expected = 2*math.pi*lo['radius']*length
            kind = 'cylinder'
        else:
            adaptor = BRepAdaptor_Surface(face.wrapped)
            cone = adaptor.Cone()
            require(vector(cone.Axis().Direction()).cross(axis).Length<1e-7, 'Non-coaxial cone')
            u=(adaptor.FirstUParameter()+adaptor.LastUParameter())/2
            v=(adaptor.FirstVParameter()+adaptor.LastVParameter())/2
            point=vector(adaptor.Value(u,v)); delta=point-origin
            radial=delta-axis.multiply(delta.dot(axis))
            require(face.normalAt(point).dot(radial)<-tol, 'Cone is not an inward cavity wall')
            expected=math.pi*(lo['radius']+hi['radius'])*math.hypot(length,hi['radius']-lo['radius'])
            kind='cone'
        require(abs(row['area_mm2']-expected)<=max(tol*100,expected*1e-6), 'Interrupted, split or overlapping profile wall')
        segments.append({'face_ids':[fid], 'kind':kind, 'z_min_mm':lo['z'], 'z_max_mm':hi['z'],
                         'diameter_start_mm':2*lo['radius'], 'diameter_end_mm':2*hi['radius'],
                         '_ends':ends})
    segments.sort(key=lambda s:s['z_min_mm'])
    require(segments, 'No axial profile')
    shoulders=[]
    for a,b in zip(segments,segments[1:]):
        require(abs(a['z_max_mm']-b['z_min_mm'])<tol, 'Disconnected or overlapping axial segments')
        ar,br=a['_ends'][1],b['_ends'][0]
        if abs(ar['radius']-br['radius'])<tol:
            require(b['face_ids'][0] in ar['neighbors'] and a['face_ids'][0] in br['neighbors'],
                    'Segments do not share topology')
        else:
            common=ar['neighbors'] & br['neighbors']
            require(len(common)==1, 'Missing or ambiguous shoulder')
            shoulder=next(iter(common)); row,face=face_map[shoulder]
            require(row['surface']=='PLANE' and cq.Vector(*row['normal']).cross(axis).Length<1e-7,
                    'Unsupported diameter transition')
            sr=rings(shoulder)
            require(len(sr)==2 and all(abs(r['z']-ar['z'])<tol for r in sr), 'Shoulder is not a complete annulus')
            expected=math.pi*abs(ar['radius']**2-br['radius']**2)
            require(abs(face.Area()-expected)<max(tol*100,expected*1e-6), 'Interrupted shoulder')
            require(set(row['adjacent_faces'])=={a['face_ids'][0],b['face_ids'][0]}, 'Shoulder has additional connections')
            shoulders.append(shoulder)
    low,high=segments[0]['z_min_mm'],segments[-1]['z_max_mm']
    min_radius=min(r['radius'] for s in segments for r in s['_ends'])
    epsilon=min(min_radius,min(s['z_max_mm']-s['z_min_mm'] for s in segments))*1e-3
    require(epsilon>tol*10, 'Insufficient classification clearance')
    for s in segments:
        for t in (.1,.5,.9):
            require(state(s['z_min_mm']+t*(s['z_max_mm']-s['z_min_mm']))==TopAbs_OUT,
                    'Profile axis contains material')
    ends=[]
    for rim,sign in ((segments[0]['_ends'][0],-1),(segments[-1]['_ends'][1],1)):
        require(len(rim['neighbors'])==1, 'Ambiguous terminal face')
        fid=next(iter(rim['neighbors'])); row,face=face_map[fid]
        z= rim['z']; center=origin+axis.multiply(z)
        end={'face_id':fid,'axis_position_mm':z}
        require(state(z-sign*epsilon)==TopAbs_OUT, 'Terminal cavity side is not empty')
        if row['surface']=='PLANE':
            require(cq.Vector(*row['normal']).cross(axis).Length<1e-7, 'Oblique mouth or bottom')
            membership=BRepClass_FaceClassifier(face.wrapped,gp_Pnt(*center.toTuple()),tol).State()
            if membership==TopAbs_OUT and state(z+sign*epsilon)==TopAbs_OUT:
                verify_exterior_mouth(fid, face_map, edge_map)
                end['type']='opening'
            elif membership==TopAbs_IN and state(z+sign*epsilon)==TopAbs_IN:
                end['type']='flat_bottom'
            else:
                raise ValueError('Unverified terminal boundary')
        elif row['surface']=='CONE':
            cone=BRepAdaptor_Surface(face.wrapped).Cone(); apex=vector(cone.Apex())
            tip=(apex-origin).dot(axis)
            require((apex-origin).cross(axis).Length<tol and vector(cone.Axis().Direction()).cross(axis).Length<1e-7,
                    'Non-coaxial bottom')
            require(len(rings(fid))==1 and (tip-z)*sign>tol*100, 'Cone is not a closed blind tip')
            require(state(tip+sign*epsilon)==TopAbs_IN and state((z+tip)/2)==TopAbs_OUT, 'Unverified conical bottom')
            end.update(type='conical_bottom',tip_axis_position_mm=tip)
        else:
            raise ValueError('Unsupported terminal surface')
        ends.append(end)
    openings=sum(e['type']=='opening' for e in ends)
    require(openings in (1,2), 'Enclosed profile has no opening')
    entrances=[]
    for idx,end in ((0,ends[0]),(-1,ends[-1])):
        if end['type']!='opening': continue
        segment=segments[idx]
        mouth=segment['diameter_start_mm'] if idx==0 else segment['diameter_end_mm']
        inner=segment['diameter_end_mm'] if idx==0 else segment['diameter_start_mm']
        depth=segment['z_max_mm']-segment['z_min_mm']
        if segment['kind']=='cone' and mouth>inner+tol:
            entrances.append({'type':'countersink','mouth_diameter_mm':mouth,'inner_diameter_mm':inner,
                              'axial_depth_mm':depth,'included_angle_degrees':math.degrees(2*math.atan((mouth-inner)/(2*depth))),
                              'face_ids':segment['face_ids'],'opening_axis_position_mm':end['axis_position_mm']})
        elif segment['kind']=='cylinder' and len(segments)>1:
            adjacent=segments[1] if idx==0 else segments[-2]
            next_diameter=adjacent['diameter_start_mm'] if idx==0 else adjacent['diameter_end_mm']
            if adjacent['kind']=='cylinder' and mouth>next_diameter+tol:
                entrances.append({'type':'counterbore','diameter_mm':mouth,'inner_diameter_mm':next_diameter,
                                  'axial_depth_mm':depth,'face_ids':segment['face_ids'],
                                  'opening_axis_position_mm':end['axis_position_mm']})
    types={e['type'] for e in entrances}
    profile_type=('compound' if len(types)>1 else next(iter(types)) if types else 'stepped')
    # Three or more distinct cylindrical diameters retain the stepped identity.
    cylinder_diameters={s['diameter_start_mm'] for s in segments if s['kind']=='cylinder'}
    if len(cylinder_diameters)>2: profile_type='stepped'
    for s in segments: s.pop('_ends')
    result.update(classification='through' if openings==2 else 'blind', profile_type=profile_type,
                  reason='Complete coaxial profile with verified openings/bottom',
                  axis_origin_mm=list(origin.toTuple()),axis_direction=list(axis.toTuple()),
                  diameters_mm=sorted({d for s in segments for d in (s['diameter_start_mm'],s['diameter_end_mm'])}),
                  segments=segments,entrance_features=entrances,shoulder_face_ids=shoulders,ends=ends,
                  depth_mm=abs(ends[1].get('tip_axis_position_mm',high)-ends[0].get('tip_axis_position_mm',low)),
                  supporting_face_ids=sorted(walls | set(shoulders) | {e['face_id'] for e in ends}))
    result.pop('cylindrical_length_mm',None)
