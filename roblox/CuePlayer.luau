--!nocheck
-- Animation MCP cosmetic cue runtime, v1. No damage or gameplay authority.
-- Callbacks are synchronous. Register every temporary resource with context:Own.
-- See cue_runtime.md for seeking, property ownership and AnimationTrack binding.
local CuePlayer = {}
CuePlayer.__index = CuePlayer

-- Shared across players requiring this same ModuleScript (including crossfades).
local propertyOwners = setmetatable({}, {__mode = "k"})
local resourceOwners = setmetatable({}, {__mode = "k"})
local Context = {}
Context.__index = Context

local function finite(value)
    return type(value) == "number" and value == value and math.abs(value) < math.huge
end

local function array(value, label)
    assert(type(value) == "table", label .. " must be an array")
    local count = 0
    for key in pairs(value) do
        assert(type(key) == "number" and key >= 1 and key % 1 == 0, label .. " must be dense")
        count += 1
    end
    for i = 1, count do assert(value[i] ~= nil, label .. " must be dense") end
    return count
end

local function syncCall(callback, ...)
    local thread = coroutine.create(callback)
    local ok, result = coroutine.resume(thread, ...)
    if coroutine.status(thread) ~= "dead" then
        coroutine.close(thread)
        return false, "Cue callbacks must not yield; use Update(age, context) for ongoing work"
    end
    return ok, result
end

local function cleanupResource(resource, reason)
    local kind = typeof(resource)
    if kind == "function" then resource(reason)
    elseif kind == "Instance" then resource:Destroy()
    elseif kind == "RBXScriptConnection" then resource:Disconnect()
    else error("Own accepts an Instance, RBXScriptConnection or cleanup function") end
end

function CuePlayer:_error(phase, message, scope)
    self._stats.error_count += 1
    if #self._errors < 32 then
        table.insert(self._errors, {
            phase = phase, message = tostring(message), time = self._time,
            cycle = self._cycle, cue_index = scope and scope.entry.index or nil,
        })
    end
end

function Context:IsAlive()
    return not self._scope.closed
end

function Context:Own(resource)
    local scope = self._scope
    local kind = typeof(resource)
    assert(kind == "Instance" or kind == "RBXScriptConnection" or kind == "function",
        "Own accepts an Instance, RBXScriptConnection or cleanup function")
    if scope.owned[resource] then return resource end
    local owner = resourceOwners[resource]
    assert(kind == "function" or owner == nil or owner == scope,
        "A resource is already owned by another active cue; clone it instead")
    scope.owned[resource] = true
    if scope.closed then
        local ok, err = syncCall(cleanupResource, resource, "late_owner")
        if not ok then scope.player:_error("cleanup", err, scope) end
        return resource
    end
    if kind ~= "function" then resourceOwners[resource] = scope end
    table.insert(scope.cleanup, function(reason)
        if kind ~= "function" then resourceOwners[resource] = nil end
        cleanupResource(resource, reason)
    end)
    return resource
end

function Context:Set(object, property, value)
    local scope = self._scope
    assert(not scope.closed, "Cannot change properties through an ended cue")
    assert(typeof(object) == "Instance" or type(object) == "table", "Set needs an Instance or table")
    assert(type(property) == "string" and property ~= "", "Set needs a property name")
    local properties = propertyOwners[object]
    if not properties then properties = {}; propertyOwners[object] = properties end
    local leases = properties[property]
    if not leases then
        leases = {baseline = object[property], stack = {}}
        properties[property] = leases
    end
    local lease
    for _, candidate in ipairs(leases.stack) do
        if candidate.scope == scope then lease = candidate; break end
    end
    if not lease then
        lease = {scope = scope, value = value}
        table.insert(leases.stack, lease)
        table.insert(scope.cleanup, function()
            local index = table.find(leases.stack, lease)
            if not index then return end
            local wasTop = index == #leases.stack
            table.remove(leases.stack, index)
            local top = leases.stack[#leases.stack]
            if not top then
                properties[property] = nil
                if next(properties) == nil then propertyOwners[object] = nil end
            end
            if wasTop then
                if top then object[property] = top.value else object[property] = leases.baseline end
            end
        end)
    end
    lease.value = value
    if leases.stack[#leases.stack] == lease then object[property] = value end
    return value
end

local function validate(timeline, bindings)
    assert(type(timeline) == "table" and timeline.schema == "animmcp-cues/1", "Unsupported cue timeline")
    assert(finite(timeline.duration) and timeline.duration > 0, "Cue duration must be positive and finite")
    assert(finite(timeline.fps) and timeline.fps > 0, "Cue FPS must be positive and finite")
    assert(timeline.authority == "cosmetic", "CuePlayer accepts cosmetic timelines only")
    assert(type(bindings) == "table", "Bindings must map cue names and values to actions")
    local mapped = {}
    for name, values in pairs(bindings) do
        assert(type(name) == "string" and type(values) == "table", "Bindings use name then value keys")
        mapped[name] = {}
        for value, spec in pairs(values) do
            assert(type(value) == "string" and type(spec) == "table", "Binding values must be string keys")
            assert(spec.action == "start" or spec.action == "stop" or spec.action == "pulse", "Unknown cue action")
            assert(spec.channel == nil or type(spec.channel) == "string" and spec.channel ~= "", "Channel must be nonempty")
            assert(spec.duration == nil or finite(spec.duration) and spec.duration > 0, "Binding duration must be positive and finite")
            if spec.action == "stop" then
                assert(spec.channel and spec.create == nil and spec.duration == nil, "Stop needs only a channel")
            else
                assert(type(spec.create) == "function", "Start and pulse need a create(context) callback")
                assert(spec.action ~= "pulse" or spec.channel == nil, "Pulses are independent; use start for channels")
            end
            mapped[name][value] = table.freeze({action = spec.action, channel = spec.channel,
                duration = spec.duration, create = spec.create})
        end
    end
    local entries, previous, unbound = {}, -1, 0
    local count = array(timeline.cues, "Cues")
    for index = 1, count do
        local cue = timeline.cues[index]
        assert(type(cue) == "table" and type(cue.name) == "string" and type(cue.value) == "string", "Cues need string name and value")
        assert(finite(cue.time) and cue.time >= 0 and cue.time <= timeline.duration and cue.time >= previous,
            "Cue times must be ordered and inside the timeline")
        assert(finite(cue.frame) and cue.frame >= 0 and cue.frame % 1 == 0
            and math.abs(cue.frame / timeline.fps - cue.time) <= 1e-6, "Cue frame and time disagree")
        previous = cue.time
        local binding = mapped[cue.name] and mapped[cue.name][cue.value]
        if not binding then unbound += 1 end
        table.insert(entries, {index = index, cue = table.freeze({name = cue.name, value = cue.value,
            time = cue.time, frame = cue.frame}), binding = binding,
            key = binding and binding.channel or index})
    end
    local endMarker = timeline.end_marker
    if endMarker then
        assert(type(endMarker) == "table" and type(endMarker.name) == "string" and endMarker.name ~= ""
            and type(endMarker.value) == "string", "Invalid native end marker")
        for _, entry in ipairs(entries) do
            assert(entry.cue.name ~= endMarker.name, "Native end marker must not share an authored cue name")
        end
        endMarker = table.freeze({name = endMarker.name, value = endMarker.value})
    end
    return entries, unbound, endMarker
end

function CuePlayer.new(timeline, bindings, userContext)
    local entries, unbound, endMarker = validate(timeline, bindings)
    return setmetatable({
        _entries = entries, _duration = timeline.duration, _endMarker = endMarker,
        _data = userContext, _active = {}, _channels = {}, _cursor = 1,
        _time = 0, _cycle = 0, _speed = 1, _state = "idle", _initialized = false,
        _closed = false, _busy = false, _errors = {},
        _stats = {processed_cues = 0, pulses = 0, skipped_pulses = 0, rebuilds = 0,
            skipped_cycles = 0, error_count = 0, unbound_cues = unbound},
    }, CuePlayer)
end

function CuePlayer:_dispose(scope, reason)
    if scope.closed then return end
    scope.closed = true
    local index = table.find(self._active, scope)
    if index then table.remove(self._active, index) end
    if self._channels[scope.entry.key] == scope then self._channels[scope.entry.key] = nil end
    for i = #scope.cleanup, 1, -1 do
        local ok, err = syncCall(scope.cleanup[i], reason)
        if not ok then self:_error("cleanup", err, scope) end
    end
    table.clear(scope.cleanup)
    scope.update = nil
end

function CuePlayer:_reset(reason)
    local active = table.clone(self._active)
    for i = #active, 1, -1 do self:_dispose(active[i], reason) end
end

function CuePlayer:_context(scope, time, reason)
    local ctx = scope.context
    ctx.time, ctx.age = time, math.max(0, time - scope.entry.cue.time)
    ctx.cycle, ctx.reason = self._cycle, reason
    ctx.speed, ctx.paused = self._speed, self._speed == 0
    return ctx
end

function CuePlayer:_spawn(entry, time, reason)
    if self._closed then return end
    local previous = self._channels[entry.key]
    if previous then self:_dispose(previous, "replaced") end
    if self._closed then return end
    local scope = {player = self, entry = entry, cleanup = {}, owned = {}, closed = false}
    scope.context = setmetatable({cue = entry.cue, index = entry.index, data = self._data, _scope = scope}, Context)
    scope.expires = entry.binding.duration and entry.cue.time + entry.binding.duration
        or (entry.binding.action == "pulse" and entry.cue.time or math.huge)
    table.insert(self._active, scope)
    self._channels[entry.key] = scope
    local ok, update = syncCall(entry.binding.create, self:_context(scope, time, reason))
    if not ok or update ~= nil and type(update) ~= "function" then
        self:_error("create", ok and "create must return nil or an Update(age, context) function" or update, scope)
        self:_dispose(scope, "error")
    elseif not scope.closed then scope.update = update end
end

function CuePlayer:_expire(time)
    for _, scope in ipairs(table.clone(self._active)) do
        if scope.expires <= time then self:_dispose(scope, "expired") end
    end
end

function CuePlayer:_updates(time, reason)
    for _, scope in ipairs(table.clone(self._active)) do
        if not scope.closed and scope.update then
            local ctx = self:_context(scope, time, reason)
            local ok, err = syncCall(scope.update, ctx.age, ctx)
            if not ok then self:_error("update", err, scope); self:_dispose(scope, "error") end
        end
    end
end

function CuePlayer:_advance(time)
    while not self._closed and self._cursor <= #self._entries do
        local entry = self._entries[self._cursor]
        if entry.cue.time > time then break end
        self._cursor += 1 -- Commit before callbacks; cancellation cannot replay it.
        self:_expire(entry.cue.time)
        if self._closed then break end
        self._stats.processed_cues += 1
        local binding = entry.binding
        if binding then
            if binding.action == "stop" then
                local scope = self._channels[entry.key]
                if scope then self:_dispose(scope, "stopped") end
            else
                if binding.action == "pulse" then self._stats.pulses += 1 end
                self:_spawn(entry, time, "play")
            end
        end
    end
    self:_expire(time)
    self:_updates(time, "play")
    if time == self._duration then self:_reset("ended") end
end

function CuePlayer:_seek(time, cycle, reason)
    self:_reset(reason)
    if self._closed then return end
    self._time, self._cycle, self._cursor, self._initialized = time, cycle, 1, true
    self._stats.rebuilds += 1
    local active = {}
    while self._cursor <= #self._entries and self._entries[self._cursor].cue.time <= time do
        local entry = self._entries[self._cursor]
        self._cursor += 1
        local binding = entry.binding
        if binding then
            if binding.action == "pulse" then self._stats.skipped_pulses += 1
            elseif binding.action == "stop" then active[entry.key] = nil
            else active[entry.key] = entry end
        end
    end
    -- Only destination states are instantiated. Expired/replaced factories never run.
    if time < self._duration then
        for _, entry in ipairs(self._entries) do
            if active[entry.key] == entry and (not entry.binding.duration
                or entry.cue.time + entry.binding.duration > time) then self:_spawn(entry, time, reason) end
        end
        self:_updates(time, reason)
    end
end

function CuePlayer:_position(time, cycle, speed)
    assert(finite(time), "Cue time must be finite")
    cycle = cycle == nil and self._cycle or cycle
    speed = speed == nil and self._speed or speed
    assert(finite(cycle) and cycle >= 0 and cycle % 1 == 0 and cycle <= 2^52, "Cycle must be a nonnegative safe integer")
    assert(finite(speed), "Playback speed must be finite")
    return math.clamp(time, 0, self._duration), cycle, speed
end

function CuePlayer:_stateAtTime()
    if not self._closed then
        self._state = self._time == self._duration and "ended" or self._speed == 0 and "paused" or "playing"
    end
end

function CuePlayer:Update(time, cycle, speed)
    time, cycle, speed = self:_position(time, cycle, speed)
    if self._closed then return false end
    assert(not self._busy, "Reentrant cue updates are not allowed; Cancel is safe inside callbacks")
    self._busy = true
    self._speed = speed
    if speed < 0 or self._initialized and (cycle < self._cycle or cycle == self._cycle and time < self._time) then
        self:_seek(time, cycle, "seek")
    elseif cycle > self._cycle + 1 then
        self._stats.skipped_cycles += cycle - self._cycle - 1
        self:_seek(time, cycle, "discontinuity")
    else
        if cycle == self._cycle + 1 then
            self._time = self._duration
            self:_advance(self._duration)
            self:_reset("loop")
            self._cursor = 1
        end
        self._time, self._cycle, self._initialized = time, cycle, true
        if not self._closed then self:_advance(time) end
    end
    self:_stateAtTime()
    self._busy = false
    return not self._closed
end

function CuePlayer:Seek(time, cycle)
    time, cycle = self:_position(time, cycle)
    if self._closed then return false end
    assert(not self._busy, "Reentrant seeking is not allowed; Cancel is safe inside callbacks")
    if self._trackBinding then
        local binding = self._trackBinding
        assert(binding.track.IsPlaying, "Play the bound track before seeking")
        binding.track.TimePosition = time
        time = math.clamp(binding.track.TimePosition, 0, self._duration)
        binding.cycle, binding.pendingEnd, binding.seekEnd = cycle, time == self._duration, time == self._duration
    end
    self._busy = true
    self:_seek(time, cycle, "seek")
    self:_stateAtTime()
    self._busy = false
    return not self._closed
end

function CuePlayer:Cancel(reason)
    if self._closed then return false end
    self._closed, self._state = true, "cancelled"
    if self._trackBinding then
        for _, connection in ipairs(self._trackBinding.connections) do connection:Disconnect() end
        self._trackBinding = nil
    end
    self:_reset(reason or "cancelled")
    return true
end
CuePlayer.Destroy = CuePlayer.Cancel

function CuePlayer:GetStatus()
    local status = table.clone(self._stats)
    status.state, status.time, status.cycle = self._state, self._time, self._cycle
    status.active_count, status.bound = #self._active, self._trackBinding ~= nil
    status.errors = {}
    for _, item in ipairs(self._errors) do table.insert(status.errors, table.clone(item)) end
    return status
end

-- Bind before track:Play() to deliver frame-zero pulses. Binding an already playing
-- track reconstructs its current state and skips prior pulses. Explicit jumps use
-- player:Seek(), which changes both the track position and cosmetic state.
function CuePlayer:BindTrack(track, heartbeat)
    assert(not self._closed and not self._busy and not self._trackBinding, "Player cannot bind this track now")
    assert(self._endMarker, "Re-export the timeline and animation to include native end-marker transport")
    assert(not self._initialized, "Bind a new player; do not reuse a manually advanced player")
    if track.Length > 0 then
        assert(math.abs(track.Length - self._duration) <= .002, "AnimationTrack length does not match its cue timeline")
    end
    heartbeat = heartbeat or game:GetService("RunService").Heartbeat
    local binding = {track = track, cycle = 0, pendingEnd = false, connections = {}}
    self._trackBinding = binding
    local function guarded(callback)
        return function(...)
            if self._closed then return end
            local ok, err = pcall(callback, ...)
            if not ok then self:_error("track", err); self:Cancel("track_error") end
        end
    end
    local function connect(signal, callback)
        table.insert(binding.connections, signal:Connect(guarded(callback)))
    end
    local ok, err = pcall(function()
        -- A private final-frame marker disambiguates natural completion from Stop().
        -- TimePosition can reset before a Heartbeat observes the last frame.
        connect(track:GetMarkerReachedSignal(self._endMarker.name), function(value)
            if value ~= self._endMarker.value or track.Speed < 0 then return end
            if binding.seekEnd then binding.seekEnd = false; return end
            if binding.pendingEnd then
                if not track.Looped then return end
                binding.cycle += 1
            end
            self:Update(self._duration, binding.cycle, track.Speed)
            binding.pendingEnd = true
        end)
        connect(track.Stopped, function() self:Cancel("track_stopped") end)
        connect(track.Destroying, function() self:Cancel("track_destroyed") end)
        connect(heartbeat, function()
            if not track.IsPlaying then return end
            if track.Length > 0 and math.abs(track.Length - self._duration) > .002 then
                error("AnimationTrack length does not match its cue timeline")
            end
            local position = math.clamp(track.TimePosition, 0, self._duration)
            if binding.pendingEnd then
                if track.Looped and position < self._duration - math.min(.00001, self._duration / 1000) then
                    binding.cycle += 1; binding.pendingEnd = false; binding.seekEnd = false
                elseif not track.Looped then return end
            end
            self:Update(position, binding.cycle, track.Speed)
        end)
        if track.IsPlaying then
            self._speed = track.Speed
            self._busy = true
            self:_seek(math.clamp(track.TimePosition, 0, self._duration), 0, "attach")
            self:_stateAtTime()
            self._busy = false
        end
    end)
    if not ok then self:Cancel("bind_error"); error(err, 2) end
    return self
end

return CuePlayer
