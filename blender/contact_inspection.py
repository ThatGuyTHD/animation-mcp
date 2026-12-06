"""Read evaluated meshes and report sampled contacts without editing source geometry."""
from __future__ import annotations
import math
from collections import defaultdict
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree


def _mesh(obj, depsgraph, weld_tolerance, origin, selected_vertices=None):
    evaluated=obj.evaluated_get(depsgraph)
    mesh=evaluated.to_mesh()
    try:
        if selected_vertices is not None and (len(mesh.vertices) != len(obj.data.vertices)
                or len(mesh.polygons) != len(obj.data.polygons)
                or any(tuple(a.vertices) != tuple(b.vertices) for a,b in zip(mesh.polygons,obj.data.polygons))):
            raise ValueError(f'{obj.name}: weighted regions require unchanged evaluated vertex indices and polygon topology')
        mesh.calc_loop_triangles()
        local=[v.co.copy() for v in mesh.vertices]
        matrix=evaluated.matrix_world.copy()
        # Keep local surface detail when the asset sits far from the origin.
        # One common translation preserves BVH overlap coordinates for all pairs.
        matrix.translation-=origin
        vertices=[matrix@v for v in local]
        triangles=[tuple(t.vertices) for t in mesh.loop_triangles
                   if selected_vertices is None or all(i in selected_vertices for i in t.vertices)]
        if not vertices or not triangles:raise ValueError(f'{obj.name}: evaluated mesh has no surface')
        # UV/normal seams can duplicate vertices. Weld only analysis identifiers;
        # the evaluated/source mesh and BVH triangle coordinates stay untouched.
        ids={};remap=[]
        for v in local:
            key=tuple(round(x/weld_tolerance) for x in v)
            remap.append(ids.setdefault(key,len(ids)))
        edges=defaultdict(list);degenerate=0;parents=list(range(len(ids)));used=set()
        def find(index):
            while parents[index]!=index:
                parents[index]=parents[parents[index]];index=parents[index]
            return index
        for triangle in triangles:
            a,b,c=(remap[i] for i in triangle)
            used.update((a,b,c))
            parents[find(b)]=find(a);parents[find(c)]=find(a)
            va,vb,vc=(vertices[i] for i in triangle)
            if len({a,b,c})<3 or (vb-va).cross(vc-va).length_squared==0:
                degenerate+=1;continue
            for first,last in ((a,b),(b,c),(c,a)):
                edges[tuple(sorted((first,last)))].append(1 if first<last else -1)
        boundaries=sum(len(v)==1 for v in edges.values())
        nonmanifold=sum(len(v)>2 for v in edges.values())
        inconsistent=sum(len(v)==2 and sum(v)!=0 for v in edges.values())
        surface_indices=sorted({i for t in triangles for i in t})
        surface_vertices=[vertices[i] for i in surface_indices]
        anchor=surface_vertices[0]
        volume=sum((vertices[a]-anchor).dot((vertices[b]-anchor).cross(vertices[c]-anchor))/6 for a,b,c in triangles)
        shells=len({find(i) for i in used})
        closed=bool(edges) and not (boundaries or nonmanifold or inconsistent or degenerate) and abs(volume)>1e-15
        supported=closed and shells==1
        lower=Vector(tuple(min(v[i] for v in surface_vertices) for i in range(3)))
        upper=Vector(tuple(max(v[i] for v in surface_vertices) for i in range(3)))
        return dict(vertices=surface_vertices,tree=BVHTree.FromPolygons(vertices,triangles,all_triangles=True),
            source_vertex_indices=set(surface_indices),
            lower=lower,upper=upper,diagonal=(upper-lower).length,closed=supported,orientation=1 if volume>0 else -1,
            topology=dict(vertices=len(vertices),triangles=len(triangles),analysis_welded_vertices=len(ids),
                boundary_edges=boundaries,nonmanifold_edges=nonmanifold,inconsistent_edges=inconsistent,
                degenerate_triangles=degenerate,connected_shells=shells,surface_vertices=len(surface_vertices),
                winding_sign=1 if volume>0 else -1,closed_oriented=closed,containment_supported=supported))
    finally:evaluated.to_mesh_clear()


_RAYS=[Vector(v).normalized() for v in ((1,.347,.193),(-.219,1,.417),(.371,-.263,1))]


def _inside(surface, point):
    """Confirm containment using agreeing oriented first crossings.

    Stepping repeatedly past a BVH hit can double-count a float32 surface when
    the step is smaller than the world-coordinate ULP. A closed oriented mesh's
    first crossing is an exit for interior points and an entry for exterior
    points; no surface stepping or nearest-edge normal inference is necessary.
    """
    if any(point[i]<=surface['lower'][i] or point[i]>=surface['upper'][i] for i in range(3)):return False
    votes=[]
    for direction in _RAYS:
        location,normal,index,distance=surface['tree'].ray_cast(point,direction,surface['diagonal']*2)
        if location is None:votes.append(False)
        else:
            crossing=normal.dot(direction)*surface['orientation']
            if abs(crossing)<1e-5:continue
            votes.append(crossing>0)
        if len(votes)==2 and votes[0]==votes[1]:return votes[0]
    return sum(votes)>=2 if len(votes)==3 else None


def measure_mesh_contacts(pairs, frames=None, tolerance=.001, weld_tolerance=.000001, regions=None):
    """Triangle intersections plus sampled vertex depth for closed mesh pairs.

    Coordinates and distances are Blender scene units. Arbitrary evaluated
    modifiers/armatures/shape keys are included. No source or scene pose edit is
    retained. Optional named regions select original weighted vertices and only
    triangles entirely inside each region. Disjoint regions can share one object.
    """
    from animation_mcp.mesh_regions import normalize_regions
    regions=normalize_regions(regions,pairs)
    if not pairs or len(pairs)>64:raise ValueError('Provide 1..64 explicit object pairs')
    if not math.isfinite(tolerance) or tolerance<0:raise ValueError('tolerance must be finite and nonnegative')
    if not math.isfinite(weld_tolerance) or weld_tolerance<=0:raise ValueError('weld_tolerance must be finite and positive')
    selected=[]
    for pair in pairs:
        if not isinstance(pair,(list,tuple)) or len(pair)!=2 or not all(isinstance(x,str) and x for x in pair) or pair[0]==pair[1]:
            raise ValueError('Each pair must name two different mesh objects')
        pair=tuple(sorted(pair))
        if pair not in selected:selected.append(pair)
    objects={name:bpy.data.objects.get(regions[name]['object'] if regions else name) for pair in selected for name in pair}
    if any(obj is None or obj.type!='MESH' for obj in objects.values()):raise ValueError('Every selected object must be an existing mesh')
    memberships={name:None for name in objects}
    if regions:
        for name,obj in objects.items():
            spec=regions[name]
            if 'vertex_groups' not in spec:continue
            missing=set(spec['vertex_groups'])-set(obj.vertex_groups.keys())
            if missing:raise ValueError(f'{name}: unknown vertex groups: {sorted(missing)}')
            indices={obj.vertex_groups[group].index for group in spec['vertex_groups']}
            memberships[name]={v.index for v in obj.data.vertices
                if sum(g.weight for g in v.groups if g.group in indices)>=spec['min_weight']}
            if not memberships[name]:raise ValueError(f'{name}: no original vertices meet the weight threshold')
    scene=bpy.context.scene
    frames=list(range(scene.frame_start,scene.frame_end+1)) if frames is None else frames
    if not frames or len(frames)>2400 or any(not isinstance(f,(int,float)) or not math.isfinite(f) for f in frames):
        raise ValueError('Provide 1..2400 finite frame/subframe timestamps')
    if any(f<scene.frame_start or f>scene.frame_end for f in frames):raise ValueError('Frame is outside the saved scene range')
    frames=sorted(set(frames));original=(scene.frame_current,scene.frame_subframe)
    if regions and len(frames)*sum(len(obj.data.vertices) for obj in objects.values())>40000000:
        raise ValueError('Region inspection exceeds 40000000 evaluated vertex timestamps; shorten the window')
    reports={pair:dict(objects=list(pair),intersection_frames=[],penetration_frames=[],max_vertex_depth=0.,
                      minimum_sampled_surface_distance=None,worst_frame=None,uncertain_containment_tests=0,samples=[]) for pair in selected}
    topology={name:[] for name in objects}
    try:
        for frame in frames:
            whole=math.floor(frame);scene.frame_set(whole,subframe=frame-whole)
            depsgraph=bpy.context.evaluated_depsgraph_get()
            origin=next(iter(objects.values())).evaluated_get(depsgraph).matrix_world.translation.copy()
            geometry={name:_mesh(obj,depsgraph,weld_tolerance,origin,memberships[name]) for name,obj in objects.items()}
            for name,surface in geometry.items():
                item=surface['topology']
                if not topology[name] or topology[name][-1]['geometry']!=item:topology[name].append(dict(frame=frame,geometry=item))
            for pair,row in reports.items():
                a,b=pair;left,right=geometry[a],geometry[b]
                if objects[a] == objects[b] and left['source_vertex_indices'] & right['source_vertex_indices']:
                    raise ValueError(f'{a}/{b}: regions on one mesh must have disjoint surface vertices; select non-adjacent regions')
                intersections=left['tree'].overlap(right['tree'])
                depth=0.;distance_min=float('inf');inside=0;uncertain=0
                for first,second in ((left,right),(right,left)):
                    for point in first['vertices']:
                        closest,normal,index,distance=second['tree'].find_nearest(point)
                        if closest is None:continue
                        distance_min=min(distance_min,distance)
                        if second['closed'] and distance>tolerance:
                            contained=_inside(second,point)
                            if contained is None:uncertain+=1
                            elif contained:inside+=1;depth=max(depth,distance)
                if intersections:row['intersection_frames'].append(frame)
                if depth>tolerance:row['penetration_frames'].append(frame)
                if depth>row['max_vertex_depth']:row['max_vertex_depth']=depth;row['worst_frame']=frame
                distance_min=None if not math.isfinite(distance_min) else distance_min
                if distance_min is not None:
                    previous=row['minimum_sampled_surface_distance']
                    row['minimum_sampled_surface_distance']=distance_min if previous is None else min(previous,distance_min)
                row['uncertain_containment_tests']+=uncertain
                row['samples'].append(dict(frame=frame,intersecting_triangle_pairs=len(intersections),inside_vertices=inside,
                    max_vertex_depth=depth,sampled_surface_distance=distance_min,
                    containment_available={a:left['closed'],b:right['closed']}))
    finally:scene.frame_set(original[0],subframe=original[1])
    report=dict(schema='animmcp-mesh-contacts/1',blender_version=bpy.app.version_string,frames=frames,
        tolerance=tolerance,weld_tolerance=weld_tolerance,topology=topology,pairs=list(reports.values()),
        evidence_kind='sampled_evaluated_mesh_contacts',
        limitations=['Triangle intersections include touching/coplanar surfaces; inspect intended contact separately.',
            'Vertex depth samples penetration; it is not an exact intersection depth or volume.',
            'Positive vertex-to-surface distance does not establish whole-triangle clearance.',
            'Containment is tested only for a single closed consistently oriented shell after analysis-only seam welding.',
            'Multiple shells, internal cavities and intersecting shells need separate objects or another volume analysis.',
            'A common translation reduces BVH roundoff; precision already lost in source transforms cannot be recovered.',
            'No self-intersection test within one object, continuous collision detection, force/balance or artistic acceptance.'])
    if regions:
        report['regions']={name:dict(regions[name],original_vertices=len(obj.data.vertices),
            selected_original_vertices=len(memberships[name]) if memberships[name] is not None else len(obj.data.vertices))
            for name,obj in objects.items()}
        report['limitations'][-1]='Only explicitly paired disjoint surface regions are compared; no automatic whole-character self-collision search, continuous collision detection, force/balance or artistic acceptance.'
        report['limitations'].extend([
            'Weighted regions include triangles only when all three original vertices meet the summed group-weight threshold; excluded boundary faces are not tested.',
            'Region cuts may produce open surfaces, for which vertex containment and penetration depth are unavailable.',
            'Weighted selections require the same evaluated vertex count, indices and polygon topology; topology-changing modifiers are rejected.'])
    return report
