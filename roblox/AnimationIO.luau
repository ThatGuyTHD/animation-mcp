-- Reusable native Roblox adapter. Kept separate from the optional plugin UI.
local IO = {}
local Http = game:GetService('HttpService')

local function cfdata(cf)
    return {cf:GetComponents()}
end
local function vec(v) return {v.X,v.Y,v.Z} end
local function quaternion(cf)
    local axis, angle = cf:ToAxisAngle()
    local s = math.sin(angle/2)
    return {axis.X*s,axis.Y*s,axis.Z*s,math.cos(angle/2)}
end

function IO.resolve(path)
    local cursor = game
    local pieces = type(path) == 'table' and path or string.split(path,'.')
    for _,name in ipairs(pieces) do
        if name ~= 'game' and name ~= '' then
            cursor = cursor:FindFirstChild(name)
            assert(cursor,'Missing path segment: '..name)
        end
    end
    return cursor
end

function IO.inspectRig(model, name)
    assert(model:IsA('Model'),'Target must be a Model')
    local joints, parts, edges, driven, unsupported = {}, {}, {}, {}, {}
    local rootPart = model:FindFirstChild('HumanoidRootPart') or model.PrimaryPart
    for _,inst in ipairs(model:GetDescendants()) do
        local p0,p1,c0,c1
        if inst:IsA('Motor6D') then
            p0,p1,c0,c1 = inst.Part0,inst.Part1,inst.C0,inst.C1
        elseif inst:IsA('AnimationConstraint') then
            local a0,a1 = inst.Attachment0,inst.Attachment1
            if a0 and a1 and a0.Parent:IsA('BasePart') and a1.Parent:IsA('BasePart') then
                p0,p1,c0,c1 = a0.Parent,a1.Parent,a0.CFrame,a1.CFrame
            else
                table.insert(unsupported,inst:GetFullName()..': missing or unsupported attachments')
            end
        end
        if p0 and p1 and p0:IsDescendantOf(model) and p1:IsDescendantOf(model) then
            if driven[p1] then table.insert(unsupported,'Multiple joints drive '..p1:GetFullName()) end
            local edge = {instance=inst,p0=p0,p1=p1,c0=c0,c1=c1}
            table.insert(edges,edge)
            driven[p1] = edge
        elseif inst:IsA('Motor6D') then
            table.insert(unsupported,inst:GetFullName()..': missing or external parts')
        end
    end
    local rootCandidates = {}
    for _,edge in ipairs(edges) do
        if not driven[edge.p0] then rootCandidates[edge.p0] = true end
    end
    if not rootPart then
        for p in pairs(rootCandidates) do rootPart=p; break end
    end
    if not rootPart then rootPart=model:FindFirstChildWhichIsA('BasePart',true) end
    assert(rootPart,'Rig has no root BasePart')
    local origin = model:GetPivot()
    local restParts, visiting = {}, {}
    local function rest(part)
        if restParts[part] then return restParts[part] end
        assert(not visiting[part],'Joint cycle at '..part.Name)
        visiting[part]=true
        local edge=driven[part]
        local cf = edge and rest(edge.p0)*edge.c0*edge.c1:Inverse() or origin:ToObjectSpace(part.CFrame)
        visiting[part]=nil; restParts[part]=cf
        return cf
    end
    local function put(j,info)
        if joints[j] then table.insert(unsupported,'Duplicate Pose name '..j) else joints[j]=info end
    end
    for _,edge in ipairs(edges) do
        local basis=rest(edge.p0)*edge.c0
        put(edge.p1.Name,{parent=driven[edge.p0] and edge.p0.Name or nil,
            pivot=vec(basis.Position),basis_quaternion=quaternion(basis),
            motor=edge.instance.Name,joint_type=edge.instance.ClassName,
            parent_attachment=cfdata(edge.c0),child_attachment=cfdata(edge.c1),
            source_path=edge.instance:GetFullName(),part0=edge.p0.Name,part1=edge.p1.Name})
        parts[edge.p1.Name]={size=vec(edge.p1.Size),center=vec(rest(edge.p1).Position),
            rest_cframe=cfdata(rest(edge.p1)),can_collide=edge.p1.CanCollide,
            color={edge.p1.Color.R,edge.p1.Color.G,edge.p1.Color.B}}
    end
    local function boneRest(bone)
        local parent=bone.Parent
        if parent:IsA('Bone') then return boneRest(parent)*bone.CFrame end
        assert(parent:IsA('BasePart'),'Unsupported bone parent')
        return rest(parent)*bone.CFrame
    end
    for _,bone in ipairs(model:GetDescendants()) do
        if bone:IsA('Bone') then
            local basis=boneRest(bone)
            local par=bone.Parent
            put(bone.Name,{parent=(par:IsA('Bone') or joints[par.Name]) and par.Name or nil,
                pivot=vec(basis.Position),basis_quaternion=quaternion(basis),
                joint_type='Bone',parent_attachment=cfdata(bone.CFrame),child_attachment=cfdata(CFrame.new()),
                source_path=bone:GetFullName()})
        end
    end
    local roots={}
    for j,info in pairs(joints) do if not info.parent then table.insert(roots,j) end end
    table.sort(roots)
    assert(#roots>0,'No supported animation joints were found')
    local rootJoint=roots[1]
    if #roots>1 then
        rootJoint=rootPart.Name
        if joints[rootJoint] then table.insert(unsupported,'Ambiguous common root '..rootJoint)
        else
            put(rootJoint,{pivot=vec(rest(rootPart).Position),basis_quaternion=quaternion(rest(rootPart)),joint_type='Root',virtual=true})
            for _,j in ipairs(roots) do joints[j].parent=rootJoint end
        end
    end
    local chains,effectorMap={},{ }
    -- Endpoints are measured in canonical rest axes, including rotated parts.
    for j,info in pairs(joints) do
        local part=parts[j]
        if part then
            local endpoint=nil
            if j=='Head' then endpoint=Vector3.new(0,part.size[2]/2,0)
            elseif string.find(j,'Hand') or string.find(j,'Arm') or string.find(j,'Leg') then
                endpoint=Vector3.new(0,-part.size[2]/2,0)
            elseif string.find(j,'Foot') then endpoint=Vector3.new(0,-part.size[2]/2,-part.size[3]/2) end
            if endpoint then
                local position=CFrame.new(table.unpack(part.rest_cframe)):PointToWorldSpace(endpoint)
                info.leaf_tail=vec(position-Vector3.new(table.unpack(info.pivot)))
            end
        end
    end
    for _,spec in ipairs({{'arm_l','LeftUpperArm','LeftLowerArm','LeftHand','left_hand'},
        {'arm_r','RightUpperArm','RightLowerArm','RightHand','right_hand'},
        {'leg_l','LeftUpperLeg','LeftLowerLeg','LeftFoot','left_foot'},
        {'leg_r','RightUpperLeg','RightLowerLeg','RightFoot','right_foot'}}) do
        if joints[spec[2]] and joints[spec[3]] and joints[spec[4]] then
            chains[spec[1]]={joints={spec[2],spec[3]},effector=spec[4],pole={0,0,-1}}
            effectorMap[spec[5]]=spec[1]
        end
    end
    local humanoid=model:FindFirstChildWhichIsA('Humanoid')
    local rigType=humanoid and humanoid.RigType.Name or 'custom'
    if rigType=='R6' then
        for _,spec in ipairs({{'arm_l','Left Arm','left_hand'},{'arm_r','Right Arm','right_hand'},
            {'leg_l','Left Leg','left_foot'},{'leg_r','Right Leg','right_foot'}}) do
            local j=spec[2]
            if joints[j] and joints[j].leaf_tail then
                chains[spec[1]]={joints={j},effector=j,effector_offset=joints[j].leaf_tail,pole={0,0,-1},solver='rigid'}
                effectorMap[spec[3]]=spec[1]
            end
        end
    end
    -- What the avatar wears, for renders that show the real character (set_appearance).
    local colours={}
    for partName,info in pairs(parts) do colours[partName]=info.color end
    local shirt=model:FindFirstChildWhichIsA('Shirt')
    local pants=model:FindFirstChildWhichIsA('Pants')
    local headPart=model:FindFirstChild('Head')
    local face=headPart and headPart:FindFirstChildWhichIsA('Decal')
    local appearance={body_colors=colours,shirt_asset=shirt and shirt.ShirtTemplate or nil,
        pants_asset=pants and pants.PantsTemplate or nil,face_asset=face and face.Texture or nil}
    return {name=name, schema='animmcp-rig/2',units='studs',root_joint=rootJoint,appearance=appearance,
        rig_type=rigType,
        pose_container=rootJoint==rootPart.Name and false or rootPart.Name,
        joints=joints,parts=parts,chains=chains,effector_chain=effectorMap,anchors={},unsupported=unsupported,
        source={model_path=model:GetFullName(),place_id=game.PlaceId,origin=cfdata(origin)},
        measurement='Rest reconstructed from both attachment bases; current animation Transform excluded'}
end

function IO.jsonModuleSource(data)
    local encoded = game:GetService('HttpService'):JSONEncode(data)
    local equals = '='
    while string.find(encoded, ']'..equals..']', 1, true) do equals ..= '=' end
    return '-- Generated data module.\nreturn game:GetService("HttpService"):JSONDecode(['
        ..equals..'['..encoded..']'..equals..'])\n'
end

-- A pose that is exactly a half turn has a symmetric matrix. A saved model rounds its numbers (to 1/65536)
-- and Roblox then plays it as no turn at all, so a spin snaps back for a frame. No pose is written closer
-- to a half turn than this (the quaternion's w): 0.46 degrees, inside the export's own 0.7 tolerance.
local HALF_TURN_W = 0.004

-- The pose between two keys {q={x,y,z,w}, p?={x,y,z}}: the shortest way round, as CFrame:Lerp goes, but
-- worked from the quaternions so that Lune and Studio give the same numbers.
local function poseBetween(lo, hi, alpha)
    local a, b = lo.q, hi.q
    local dot = a[1]*b[1] + a[2]*b[2] + a[3]*b[3] + a[4]*b[4]
    local side = dot < 0 and -1 or 1
    dot = math.min(math.abs(dot), 1)
    local wa, wb = 1 - alpha, alpha
    if dot < 0.9995 then
        local theta = math.acos(dot)
        wa, wb = math.sin((1 - alpha)*theta)/math.sin(theta), math.sin(alpha*theta)/math.sin(theta)
    end
    wb *= side
    local x, y, z, w = wa*a[1] + wb*b[1], wa*a[2] + wb*b[2], wa*a[3] + wb*b[3], wa*a[4] + wb*b[4]
    local n = math.sqrt(x*x + y*y + z*z + w*w)
    x, y, z, w = x/n, y/n, z/n, w/n
    if math.abs(w) < HALF_TURN_W then
        local keep = math.sqrt((1 - HALF_TURN_W^2)/(x*x + y*y + z*z))
        x, y, z = x*keep, y*keep, z*keep
        w = w < 0 and -HALF_TURN_W or HALF_TURN_W
    end
    local p, r = lo.p or {0,0,0}, hi.p or {0,0,0}
    return CFrame.new(p[1] + (r[1] - p[1])*alpha, p[2] + (r[2] - p[2])*alpha, p[3] + (r[3] - p[3])*alpha, x, y, z, w)
end

function IO.buildSequence(data)
    assert(data.format=='animmcp-keyframes/1','Unsupported animation format')
    local sequence=Instance.new('KeyframeSequence')
    sequence.Name=data.name
    sequence.Loop=data.loop==true
    sequence.Priority=Enum.AnimationPriority[data.priority]
    local times,cursors={},{}
    for _,j in ipairs(data.joints) do
        assert(data.keys[j] and #data.keys[j]>0,'Missing joint keys: '..j)
        cursors[j]=1
        local previous=-math.huge
        for _,key in ipairs(data.keys[j]) do
            assert(type(key.t)=='number' and key.t==key.t and key.t>=0 and key.t<math.huge and key.t>previous,'Joint key times must be finite and strictly increasing')
            previous=key.t;times[key.t]=true
        end
        -- Native AnimationTrack interpolation can depart from the exported
        -- spherical curve across a wide rotation. Refine only moving spans;
        -- static holds retain their sparse keys. Intermediate CFrames below
        -- still come from the same exported curve, without changing its times.
        local keys=data.keys[j]
        for i=1,#keys-1 do
            local a,b=keys[i],keys[i+1]
            local qa,qb=a.q,b.q
            local ca=CFrame.new(0,0,0,qa[1],qa[2],qa[3],qa[4])
            local cb=CFrame.new(0,0,0,qb[1],qb[2],qb[3],qb[4])
            local _,angle=(ca:Inverse()*cb):ToAxisAngle()
            local steps=math.ceil(math.abs(angle)/math.rad(8))
            for step=1,steps-1 do times[a.t+(b.t-a.t)*step/steps]=true end
        end
    end
    for _,marker in ipairs(data.markers or {}) do times[marker.t]=true end
    local ordered={}
    for t in pairs(times) do table.insert(ordered,t) end
    table.sort(ordered)
    local frames={}
    for _,t in ipairs(ordered) do
        local frame=Instance.new('Keyframe');frame.Time=t;frame.Parent=sequence;frames[t]=frame
        local poses,building={},{}
        local function poseFor(j)
            if poses[j] then return poses[j] end
            assert(not building[j],'Pose hierarchy cycle')
            building[j]=true
            local pose=Instance.new('Pose');pose.Name=j;pose.Weight=0
            pose.EasingStyle=Enum.PoseEasingStyle.Linear
            local par=data.hierarchy[j]
            if par then pose.Parent=poseFor(par)
            elseif data.pose_container and data.pose_container~=j then
                local container=poses[data.pose_container]
                if not container then
                    container=Instance.new('Pose');container.Name=data.pose_container;container.Weight=0;container.Parent=frame
                    poses[data.pose_container]=container
                end
                pose.Parent=container
            else pose.Parent=frame end
            poses[j]=pose;building[j]=nil
            return pose
        end
        -- Materialize every joint at every union time. This preserves interpolation
        -- when reduced channels or marker-only frames introduce intermediate keys.
        for _,j in ipairs(data.joints) do
            local keys=data.keys[j]
            local lo,hi=keys[1],keys[#keys]
            if t<=lo.t then hi=lo elseif t>=hi.t then lo=hi
            else
                local i=cursors[j]
                while i<#keys and keys[i+1].t<t do i+=1 end
                cursors[j]=i;lo=keys[i];hi=keys[i+1]
            end
            local alpha=hi.t==lo.t and 0 or (t-lo.t)/(hi.t-lo.t)
            local pose=poseFor(j);pose.CFrame=poseBetween(lo,hi,alpha);pose.Weight=1
        end
    end
    for _,m in ipairs(data.markers or {}) do
        local marker=Instance.new('KeyframeMarker');marker.Name=m.name;marker.Value=tostring(m.value or '')
        marker.Parent=frames[m.t]
    end
    if data.provenance then
        sequence:SetAttribute('AnimMCPSourceHash',data.provenance.source_hash)
        sequence:SetAttribute('AnimMCPSession',data.provenance.session_id)
        sequence:SetAttribute('AnimMCPRevision',data.provenance.revision)
    end
    return sequence
end

function IO.importSequence(data, registerTemporary)
    local storage=game:GetService('ServerStorage')
    local folder=storage:FindFirstChild('AnimMCP')
    if not folder then folder=Instance.new('Folder');folder.Name='AnimMCP';folder.Parent=storage end
    local provenance=assert(data.provenance,'Import requires source provenance')
    local owned=folder:FindFirstChild(provenance.session_id)
    if not owned then owned=Instance.new('Folder');owned.Name=provenance.session_id;owned.Parent=folder end
    local identity=data.name..'_r'..provenance.revision..'_'..string.sub(provenance.source_hash,1,12)
    local sequence=owned:FindFirstChild(identity)
    if sequence then assert(sequence:GetAttribute('AnimMCPSourceHash')==provenance.source_hash,'Owned source mismatch')
    else sequence=IO.buildSequence(data);sequence.Name=identity;sequence.Parent=owned end
    local id=nil
    if registerTemporary then id=game:GetService('KeyframeSequenceProvider'):RegisterKeyframeSequence(sequence) end
    return {status='imported',sequence_path=sequence:GetFullName(),temporary_id=id,
        source_hash=provenance.source_hash,revision=provenance.revision,
        runtime_review='not_reviewed',temporary_id_scope='this Studio session only'}
end

-- Import at a stable path the game already references (e.g. ReplicatedStorage.Moonshot.Clips):
-- options {path, name, replace, expected_place, imported_at, register_temporary}. An existing
-- KeyframeSequence is rebuilt in place (the same instance keeps every reference to it); anything
-- else at that name, a missing parent or a different place is refused before any change.
function IO.importSequenceAt(data, options)
    local provenance=assert(data.provenance,'Import requires source provenance')
    if options.expected_place~=nil and game.Name~=options.expected_place then
        error('Refused: this place is "'..game.Name..'", not "'..tostring(options.expected_place)..'"; nothing was changed')
    end
    local parent=IO.resolve(options.path)
    local name=options.name or data.name
    local existing=parent:FindFirstChild(name)
    if existing then
        assert(existing:IsA('KeyframeSequence'),'Refused: '..existing:GetFullName()..' is a '..existing.ClassName..', not a KeyframeSequence; nothing was changed')
        assert(options.replace==true,existing:GetFullName()..' exists; pass replace=true to rebuild it in place')
    end
    local built=IO.buildSequence(data)
    local sequence=built
    if existing then
        for _,child in ipairs(existing:GetChildren()) do
            if child:IsA('Keyframe') then child:Destroy() end
        end
        for _,child in ipairs(built:GetChildren()) do child.Parent=existing end
        existing.Loop=built.Loop
        existing.Priority=built.Priority
        built:Destroy()
        sequence=existing
    else
        built.Name=name
        built.Parent=parent
    end
    sequence:SetAttribute('AnimMCPSession',provenance.session_id)
    sequence:SetAttribute('AnimMCPRevision',provenance.revision)
    sequence:SetAttribute('AnimMCPSourceHash',provenance.source_hash)
    sequence:SetAttribute('AnimMCPImportedAt',options.imported_at)
    local id=nil
    if options.register_temporary then id=game:GetService('KeyframeSequenceProvider'):RegisterKeyframeSequence(sequence) end
    local keyframes=0
    for _,child in ipairs(sequence:GetChildren()) do
        if child:IsA('Keyframe') then keyframes+=1 end
    end
    return {status=existing and 'replaced' or 'created',sequence_path=sequence:GetFullName(),temporary_id=id,
        keyframes=keyframes,place=game.Name,source_hash=provenance.source_hash,revision=provenance.revision,
        session_id=provenance.session_id,imported_at=options.imported_at,runtime_review='not_reviewed'}
end

-- Native runtime preview on an owned clone. Telemetry is separate from rendered
-- playback; this method makes no video/audio or actual gameplay-trigger claim.
local function reportSummary(report)
    local summary={}
    for k,v in pairs(report) do
        if k~='samples' and k~='markers' and k~='frame_dt' then summary[k]=v end
    end
    summary.sample_count=report.sample_count or #(report.samples or {})
    summary.marker_count=report.marker_count or #(report.markers or {})
    return summary
end

local function persistReport(record,report)
    local encoded=Http:JSONEncode(report)
    if #encoded<12000 then
        record.Value=encoded
        return
    end
    -- StringValue rejects >=200000 bytes. Small UTF-8-safe chunks also keep
    -- each Studio MCP reply comfortably below its separate output limit.
    local index,first=0,1
    while first<=#encoded do
        local last=math.min(first+11999,#encoded)
        while last<#encoded do
            local nextByte=string.byte(encoded,last+1)
            if nextByte<128 or nextByte>=192 then break end
            last-=1
        end
        index+=1
        local name=string.format('ReportChunk_%05d',index)
        local chunk=record:FindFirstChild(name)
        if not chunk then chunk=Instance.new('StringValue');chunk.Name=name;chunk.Parent=record end
        chunk.Value=string.sub(encoded,first,last)
        first=last+1
    end
    local summary=reportSummary(report)
    summary.report_chunks=index;summary.report_bytes=#encoded
    record.Value=Http:JSONEncode(summary) -- Commit the header after every chunk.
end

function IO.preview(data, model, jobId, assetId)
    local RunService=game:GetService('RunService')
    assert(RunService:IsRunning(),'Native playback preview requires Play mode / Server datamodel')
    assert(model:IsA('Model') and model.Archivable,'Target model must be cloneable')
    local observed=IO.inspectRig(model,'preview_probe')
    for name,expected in pairs(data.profile.joints) do
        local actual=observed.joints[name]
        assert(actual and actual.parent==expected.parent,'Rig hierarchy changed: '..name)
        for i,v in ipairs(expected.parent_attachment or {}) do
            assert(math.abs(v-actual.parent_attachment[i])<.001,'Attachment basis changed: '..name)
        end
        for i,v in ipairs(expected.child_attachment or {}) do
            assert(math.abs(v-actual.child_attachment[i])<.001,'Attachment basis changed: '..name)
        end
    end
    local storage=game:GetService('ServerStorage')
    local folder=storage:FindFirstChild('AnimMCPPreviews')
    if not folder then folder=Instance.new('Folder');folder.Name='AnimMCPPreviews';folder.Parent=storage end
    assert(not folder:FindFirstChild(jobId),'Preview id already exists')
    local record=Instance.new('StringValue');record.Name=jobId;record.Parent=folder
    local clone,track,animation,sequence,connection
    local finished=false
    local report={job_id=jobId,status='preparing',source_hash=data.animation.provenance.source_hash,
        revision=data.animation.provenance.revision,evidence_kind='runtime_telemetry',
        asset_id=assetId,source_binding=(assetId and assetId~='') and 'published_asset_association_unverified' or 'built_from_current_revision',
        visual_review='not_reviewed',video=false,audio=false,markers={},samples={},frame_dt={},
        timing_source='RunService.Heartbeat on Server',
        position_space='clone initial model pivot (the measured character coordinate system)',
        positions_kind='part centers; use joint_positions for solver comparison',
        max_animation_time=0,native_ended=false}
    local function save() persistReport(record,report) end
    local function cleanup(status,reason)
        if finished then return end;finished=true
        if connection then connection:Disconnect() end
        if track then pcall(function() track:Stop(0);track:Destroy() end) end
        if clone then clone:Destroy() end
        if animation then animation:Destroy() end
        if sequence then sequence:Destroy() end
        report.status=status;report.reason=reason;report.finished_at=os.clock()
        local sum=0
        for _,dt in ipairs(report.frame_dt) do sum+=dt end
        report.measured_frames=#report.frame_dt
        report.mean_frame_dt=#report.frame_dt>0 and sum/#report.frame_dt or 0
        table.sort(report.frame_dt)
        report.p95_frame_dt=report.frame_dt[math.max(1,math.ceil(#report.frame_dt*.95))]
        report.frame_dt=nil
        local observedMarkers={}
        for _,m in ipairs(report.markers) do
            local key=m.name..'\0'..tostring(m.value);observedMarkers[key]=(observedMarkers[key] or 0)+1
        end
        report.missing_markers={}
        for _,m in ipairs(data.animation.markers or {}) do
            local key=m.name..'\0'..tostring(m.value or '')
            if (observedMarkers[key] or 0)>0 then observedMarkers[key]-=1
            else table.insert(report.missing_markers,{name=m.name,value=m.value,time=m.t}) end
        end
        local saved,saveError=pcall(save)
        if not saved then
            record.Value=Http:JSONEncode({job_id=jobId,status='failed',source_hash=report.source_hash,
                revision=report.revision,reason='Telemetry persistence failed: '..tostring(saveError),
                finished_at=os.clock(),evidence_kind='runtime_telemetry',video=false,audio=false})
        end
    end
    local ok,err=xpcall(function()
        clone=model:Clone();clone.Name='AnimMCPPreview_'..jobId
        for _,inst in ipairs(clone:GetDescendants()) do
            if inst:IsA('BaseScript') then inst:Destroy()
            elseif inst:IsA('BasePart') then inst.Anchored=false;inst.CanCollide=false;inst.CanTouch=false;inst.CanQuery=false end
        end
        local root=clone:FindFirstChild('HumanoidRootPart') or clone.PrimaryPart
        assert(root,'Clone needs a root part');root.Anchored=true
        clone:PivotTo(model:GetPivot()*CFrame.new(7,0,0));clone.Parent=workspace
        local origin=clone:GetPivot()
        local drivers={}
        for _,inst in ipairs(clone:GetDescendants()) do
            if inst:IsA('Motor6D') and inst.Part1 then drivers[inst.Part1.Name]=inst
            elseif inst:IsA('AnimationConstraint') and inst.Attachment1 then drivers[inst.Attachment1.Parent.Name]=inst end
        end
        local controller=clone:FindFirstChildOfClass('Humanoid') or clone:FindFirstChildOfClass('AnimationController')
        assert(controller,'Model needs a Humanoid or AnimationController')
        local animator=controller:FindFirstChildOfClass('Animator')
        if not animator then animator=Instance.new('Animator');animator.Parent=controller end
        animation=Instance.new('Animation')
        if assetId and assetId~='' then animation.AnimationId=assetId
        else
            sequence=IO.buildSequence(data.animation)
            animation.AnimationId=game:GetService('KeyframeSequenceProvider'):RegisterKeyframeSequence(sequence)
        end
        track=animator:LoadAnimation(animation);track.Looped=false
        local seen={}
        for _,marker in ipairs(data.animation.markers or {}) do
            if not seen[marker.name] then
                seen[marker.name]=true
                track:GetMarkerReachedSignal(marker.name):Connect(function(value)
                    table.insert(report.markers,{name=marker.name,value=value,clock=os.clock(),animation_time=track.TimePosition})
                end)
            end
        end
        local loadDeadline=os.clock()+8
        while track.Length==0 and os.clock()<loadDeadline do
            if record:GetAttribute('Cancel') then cleanup('cancelled');return end
            task.wait(.05)
        end
        assert(track.Length>0,'Animation did not load within eight seconds')
        report.loaded_length=track.Length
        track.Ended:Connect(function()
            if not finished then
                report.native_ended=true
                report.native_ended_elapsed=os.clock()-(report.started_at or os.clock())
            end
        end)
        report.started_at=os.clock();report.status='playing';report.clone_path=clone:GetFullName();save()
        track:Play(0,1,1)
        local elapsed,lastSample,lastSave=0,-1,0
        connection=RunService.Heartbeat:Connect(function(dt)
            local success,failure=xpcall(function()
                elapsed+=dt;table.insert(report.frame_dt,dt)
                report.max_animation_time=math.max(report.max_animation_time,track.TimePosition)
                if record:GetAttribute('Cancel') then cleanup('cancelled');return end
                if elapsed-lastSample>=math.max(.05,data.animation.length/180) then
                    lastSample=elapsed
                    local positions,jointPositions,landmarkPositions={},{},{}
                    for _,name in ipairs(data.observed_joints or {}) do
                        local inst=clone:FindFirstChild(name,true)
                        if inst and inst:IsA('BasePart') then
                            positions[name]=vec(origin:PointToObjectSpace(inst.Position))
                            local driver=drivers[name]
                            if driver and driver:IsA('Motor6D') then jointPositions[name]=vec(origin:PointToObjectSpace((inst.CFrame*driver.C1).Position))
                            elseif driver and driver:IsA('AnimationConstraint') then jointPositions[name]=vec(origin:PointToObjectSpace(driver.Attachment1.WorldPosition))
                            else jointPositions[name]=positions[name] end
                        elseif inst and inst:IsA('Bone') then
                            positions[name]=vec(origin:PointToObjectSpace(inst.TransformedWorldCFrame.Position));jointPositions[name]=positions[name]
                        end
                    end
                    for name,point in pairs(data.observed_landmarks or {}) do
                        local inst=clone:FindFirstChild(point.joint,true)
                        assert(inst and (inst:IsA('BasePart') or inst:IsA('Bone')),'Missing observed landmark joint '..point.joint)
                        local transform=inst:IsA('Bone') and inst.TransformedWorldCFrame or inst.CFrame
                        local offset=Vector3.new(table.unpack(point.local_offset))
                        landmarkPositions[name]=vec(origin:PointToObjectSpace(transform:PointToWorldSpace(offset)))
                    end
                    table.insert(report.samples,{clock=os.clock(),animation_time=track.TimePosition,positions=positions,
                        joint_positions=jointPositions,landmark_positions=landmarkPositions})
                end
                if elapsed>data.animation.length+.5 then
                    local tolerance=math.max(.1,dt*3)
                    local expected=data.animation.length
                    local reached=report.max_animation_time>=math.max(0,expected-tolerance)
                    local endedOnTime=report.native_ended and report.native_ended_elapsed>=math.max(0,expected-tolerance)
                    if math.abs(report.loaded_length-expected)>tolerance then
                        cleanup('failed','Loaded clip duration differs from the exported revision')
                    elseif not reached and not endedOnTime then
                        cleanup('failed','Native playback did not reach the end of the clip')
                    else cleanup('complete') end
                elseif elapsed-lastSave>=.5 then
                    lastSave=elapsed;save()
                end
            end,debug.traceback)
            if not success then cleanup('failed',failure) end
        end)
        task.delay(math.min(data.animation.length+10,3700),function()
            if not finished then cleanup('failed','Preview watchdog expired') end
        end)
    end,debug.traceback)
    if not ok then cleanup('failed',err) end
    return report
end

function IO.previewStatus(jobId,cancel)
    local folder=game:GetService('ServerStorage'):FindFirstChild('AnimMCPPreviews')
    local record=folder and folder:FindFirstChild(jobId)
    assert(record and record:IsA('StringValue'),'Preview not found in this running datamodel')
    if cancel then record:SetAttribute('Cancel',true) end
    local stored=Http:JSONDecode(record.Value)
    if not stored.report_chunks and #record.Value>=12000 then
        persistReport(record,stored) -- Read older completed reports without oversized replies.
        stored=Http:JSONDecode(record.Value)
    end
    local report=reportSummary(stored)
    report.report_chunks=report.report_chunks or 1
    report.report_bytes=report.report_bytes or #record.Value
    if cancel and report.status=='playing' then report.status='cancelling' end
    return report
end

function IO.previewReportChunks(jobId,indices)
    local folder=game:GetService('ServerStorage'):FindFirstChild('AnimMCPPreviews')
    local record=folder and folder:FindFirstChild(jobId)
    assert(record and record:IsA('StringValue'),'Preview not found')
    local header=Http:JSONDecode(record.Value)
    assert(header.status=='complete' or header.status=='failed' or header.status=='cancelled',
        'Full telemetry can only be read after completion; poll the compact status first')
    assert(#indices>=1 and #indices<=2,'Read one or two report chunks at a time')
    local chunks={}
    for _,index in ipairs(indices) do
        assert(type(index)=='number' and index%1==0 and index>=1 and index<=(header.report_chunks or 1),'Invalid chunk index')
        local payload
        if header.report_chunks then
            local chunk=record:FindFirstChild(string.format('ReportChunk_%05d',index))
            assert(chunk and chunk:IsA('StringValue'),'Report chunk missing')
            payload=chunk.Value
        else payload=record.Value end
        table.insert(chunks,{index=index,payload=payload})
    end
    return {job_id=jobId,source_hash=header.source_hash,revision=header.revision,
        finished_at=header.finished_at,chunks=chunks}
end

return IO
