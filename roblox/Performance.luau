--!nocheck
-- Animation MCP. Sample in animation frames. All connections belong to one playback.
local Performance = {}
Performance.__index = Performance
local function decode(a)
    return CFrame.new(table.unpack(a))
end

local function interpolate(track, f)
    local i = math.floor(f)
    local a = track[i+1]
    local b = track[i+2]
    if not b or f == i then return a end
    return a:Lerp(b, f-i)
end

function Performance.new(score, origin)
    assert(score.schema == "animmcp-performance/1" and score.fps > 0 and score.last > 0, "Bad performance score")
    local self = setmetatable({
        score=score, fps=score.fps, last=score.last, origin=origin or CFrame.identity, frame=-1, cycle=0,
        bones={}, byName={}, hooks={}, edges={}, listeners={}, active={}, connections={}, errors={}, closed=false,
    }, Performance)
    for _,bone in ipairs(score.bones) do
        assert(#bone.frames==score.last+1, "Incomplete track "..bone.name)
        local track = {}
        for i,row in ipairs(bone.frames) do track[i]=decode(row) end
        local node={name=bone.name, parent=bone.parent, bind=decode(bone.bind), track=track}
        self.byName[bone.name]=node
        table.insert(self.bones,node)
    end
    for name,hook in pairs(score.hooks) do
        self.hooks[name]={joint=hook.joint, offset=decode(hook.cf)}
    end
    for index,e in ipairs(score.events) do
        table.insert(self.edges,{at=e.frame, order=index, event=e, phase=e.finish and "enter" or "pulse"})
        if e.finish then
            table.insert(self.edges,{at=e.finish, order=index, event=e, phase="exit"})
        end
    end
    table.sort(self.edges,function(a,b)
        if a.at ~= b.at then return a.at < b.at end
        if (a.phase=="exit") ~= (b.phase=="exit") then return a.phase=="exit" end
        return a.order < b.order
    end)
    return self
end

function Performance.readScore(folder)
    local score=folder:WaitForChild("Score")
    local count=score:GetAttribute("Parts")
    local raw=score.Value
    if count then
        local parts=table.create(count)
        for i=1,count do
            parts[i]=score:WaitForChild("Part"..i).Value
        end
        raw=table.concat(parts)
        assert(#raw==score:GetAttribute("Bytes"),"Incomplete performance score")
    end
    return game:GetService("HttpService"):JSONDecode(raw)
end

function Performance.load(folder, origin)
    return Performance.new(Performance.readScore(folder), origin)
end

function Performance:Base(f)
    if typeof(self.origin)=="function" then return self.origin(f, self.cycle) end
    return self.origin
end

-- The root is the gameplay root, including travel for game-driven clips.
function Performance:Pose(f)
    f=math.clamp(f,0,self.last)
    local root=self:Base(f)
    local joints,parts={},{}
    for _,b in ipairs(self.bones) do
        local joint=(joints[b.parent] or root)*interpolate(b.track,f)
        joints[b.name]=joint
        parts[b.name]=joint*b.bind
    end
    return parts,joints
end

function Performance:At(name, f)
    f=math.clamp(f or self.frame,0,self.last)
    local hook=self.hooks[name]
    local bone=assert(self.byName[hook and hook.joint or name], "Unknown hook "..tostring(name))
    local at=hook and hook.offset or CFrame.identity
    while bone do
        at=interpolate(bone.track,f)*at
        bone=self.byName[bone.parent]
    end
    return self:Base(f)*at
end

function Performance:On(name, fn)
    assert(not self.closed and type(fn)=="function", "Subscribe with a function on a live player")
    local item={name=name,fn=fn}
    table.insert(self.listeners,item)
    return function() item.fn=nil end
end

function Performance:_emit(e, phase, f, sampled, reason)
    local ctx={event=e, phase=phase, player=self, frame=f, observed=sampled, cycle=self.cycle, reason=reason,
        time=f/self.fps, position=self:At(e.hook,f), start=self:At(e.hook,e.frame),
        progress=e.finish and math.clamp((f-e.frame)/(e.finish-e.frame),0,1) or 0,
        age=(f-e.frame)/self.fps, data=e.data}
    for _,slot in ipairs(self.listeners) do
        if slot.fn and (slot.name=="*" or slot.name==e.name) then
            local thread=coroutine.create(slot.fn)
            local ok,err=coroutine.resume(thread,ctx)
            if ok and coroutine.status(thread)~="dead" then
                coroutine.close(thread)
                ok,err=false,"Playback callbacks must be synchronous"
            end
            if not ok then
                local msg=e.id.." / "..phase.." / "..tostring(err)
                if #self.errors<32 then table.insert(self.errors,msg) warn(msg) end
            end
        end
    end
end

function Performance:_clear(reason)
    for _,e in ipairs(self.score.events) do
        if self.active[e.id] then
            self.active[e.id]=nil
            self:_emit(e,"exit",math.max(0,self.frame),self.frame,reason)
        end
    end
end

function Performance:_sample(f,reason)
    self.frame=f
    for _,e in ipairs(self.score.events) do
        if self.active[e.id] then self:_emit(e,"sample",f,f,reason) end
    end
end

function Performance:_advance(f)
    local prev=self.frame
    self.frame=f
    for _,edge in ipairs(self.edges) do
        if edge.at>prev and edge.at<=f then
            local e=edge.event
            if edge.phase=="enter" then self.active[e.id]=true end
            if edge.phase=="exit" then self.active[e.id]=nil end
            self:_emit(e,edge.phase,edge.at,f,"play")
        end
    end
    self:_sample(f,"play")
end

function Performance:_seek(f,cycle)
    assert(not self.closed,"Closed player")
    f=math.clamp(f,0,self.last)
    self:_clear("seek")
    self.cycle=cycle or self.cycle
    self.frame=f
    for _,e in ipairs(self.score.events) do
        if e.finish and e.frame<=f and f<e.finish then
            self.active[e.id]=true
            self:_emit(e,"enter",f,f,"seek")
        end
    end
    self:_sample(f,"seek")
end

function Performance:Seek(f,cycle)
    assert(not self.closed,"Closed player")
    assert(not cycle or (cycle>=0 and cycle%1==0),"Use a nonnegative integer cycle")
    f=math.clamp(f,0,self.last)
    if self.track then
        self.track.TimePosition=f/self.fps
        self._boundLast=self.track.TimePosition
        self._loops=cycle or self.cycle
    end
    self:_seek(f,cycle)
end

function Performance:Advance(f,cycle)
    assert(not self.closed,"Closed player")
    f=math.clamp(f,0,self.last)
    cycle=cycle or self.cycle
    assert(cycle>=0 and cycle%1==0,"Use a nonnegative integer cycle")
    if cycle<self.cycle or (cycle==self.cycle and f<self.frame) then return self:_seek(f,cycle) end
    while self.cycle<cycle do
        self:_advance(self.last)
        self:_clear("loop")
        self.cycle+=1
        self.frame=-1
    end
    self:_advance(f)
end

function Performance:BindTrack(track, signal)
    assert(not self.closed and #self.connections==0,"Bind one track per playback")
    self._boundLast=track.TimePosition
    self._loops=self.cycle
    local function connect(sig, fn) table.insert(self.connections,sig:Connect(fn)) end
    if track.IsPlaying and self._boundLast>0 then self:_seek(self._boundLast*self.fps) end
    connect(track.DidLoop,function()
        if track.Looped and track.Speed>=0 then self._loops+=1 end
    end)
    connect(signal or game:GetService("RunService").Heartbeat,function()
        if self.closed or not track.IsPlaying then return end
        local now=track.TimePosition
        local frame=now*self.fps
        local delta=now-self._boundLast
        if track.Speed<0 then
            if delta~=0 then self:_seek(frame) end
            self._loops=self.cycle
        elseif track.Looped and (self._loops>self.cycle or delta < -.5*self.last/self.fps) then
            -- A late DidLoop acknowledges the wrap that the clock already saw.
            self:Advance(frame,math.max(self.cycle+1,self._loops))
        elseif delta<0 then
            self:_seek(frame)
        else
            self:Advance(frame)
        end
        self._boundLast=now
    end)
    local endMarker=self.score.endMarker
    if endMarker then
        connect(track:GetMarkerReachedSignal(endMarker),function()
            if not self.closed and track.Speed>=0 and not track.Looped then self:Advance(self.last) end
        end)
    end
    connect(track.Stopped,function() self:Destroy() end)
    self.track=track
    return self
end

function Performance:Destroy()
    if self.closed then return end
    self.closed=true
    for _,c in ipairs(self.connections) do c:Disconnect() end
    self:_clear("cancel")
    self.track=nil
    table.clear(self.connections)
    table.clear(self.listeners)
end
return Performance
