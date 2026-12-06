-- Executed only in Play in the user-selected, owned test lab. Diagnostic effects,
-- actual R6/R15 AnimationTracks and lifecycle telemetry; no visual quality score.
assert(game.PlaceId == 126793210818305, "Expected Animation MCP Testing Place")
assert(game:GetService("RunService"):IsRunning(), "Native cue playback needs Play")
local lab = workspace:FindFirstChild("AnimMCPQualityLab")
assert(lab and lab:GetAttribute("Owner") == "Animation MCP quality validation", "Expected owned test lab")
local Http = game:GetService("HttpService")
local record = Instance.new("StringValue")
record.Name = "AnimMCPCueTest_" .. DATA.job_id
record.Parent = game:GetService("ServerStorage")
local report = {status = "running", phase = "core", tracks = {}, job_id = DATA.job_id,
    evidence_kind = "native_lifecycle_telemetry", visual_acceptance = false}
local fixture = Instance.new("Folder")
fixture.Name = record.Name
fixture:SetAttribute("Owner", "Animation MCP cue validation")
fixture.Parent = lab
local function save() record.Value = Http:JSONEncode(report) end
save()
task.spawn(function()
    local ok, err = xpcall(function()
        report.core = Cases(CuePlayer, {Instance = Instance, parent = fixture})
        assert(report.core.failed == 0, "Native core lifecycle regressions failed")
        for _, row in ipairs(DATA.rows) do
            local variants = row.long and {"long_natural"} or {"natural", "early_stop", "pause_seek", "loop"}
            for _, variant in ipairs(variants) do
                report.phase = row.rig .. ":" .. variant; save()
                local clone, animation, sequence, track, player, rawConnection
                local result = {rig = row.rig, variant = variant, native_markers = {}, counts = {charge = 0, burst = 0, endpoint = 0,
                    created_scopes = 0, closed_scopes = 0}, timeline_duration = row.timeline.duration}
                local passed, failure = xpcall(function()
                    clone = lab[row.rig]:Clone()
                    clone.Name = row.rig .. "_" .. variant
                    for _, item in ipairs(clone:GetDescendants()) do
                        if item:IsA("BaseScript") then item:Destroy()
                        elseif item:IsA("BasePart") then
                            item.Anchored = false; item.CanCollide = false; item.CanTouch = false; item.CanQuery = false
                        end
                    end
                    clone.HumanoidRootPart.Anchored = true
                    clone:PivotTo(lab[row.rig]:GetPivot() * CFrame.new(14, 0, 0))
                    clone.Parent = fixture
                    local controller = clone:FindFirstChildOfClass("Humanoid") or clone:FindFirstChildOfClass("AnimationController")
                    local animator = controller:FindFirstChildOfClass("Animator")
                    if not animator then animator = Instance.new("Animator"); animator.Parent = controller end
                    sequence = IO.buildSequence(row.animation)
                    animation = Instance.new("Animation")
                    animation.AnimationId = game:GetService("KeyframeSequenceProvider"):RegisterKeyframeSequence(sequence)
                    track = animator:LoadAnimation(animation)
                    local deadline = os.clock() + 6
                    while track.Length == 0 and os.clock() < deadline do task.wait(.03) end
                    assert(track.Length > 0, "Native track failed to load")
                    result.native_length = track.Length
                    local hand = clone:FindFirstChild("RightHand") or clone:FindFirstChild("Right Arm")
                    assert(hand, "Missing actual right arm/hand")
                    local light = Instance.new("PointLight"); light.Brightness = 0; light.Parent = hand
                    local baselineChildren = #clone:GetDescendants()
                    local lastEmitter
                    local function effect(ctx, kind)
                        result.counts[kind] += 1
                        result.counts.created_scopes += 1
                        ctx:Own(function() result.counts.closed_scopes += 1 end)
                        local attachment = ctx:Own(Instance.new("Attachment"))
                        attachment.Position = Vector3.new(0, -hand.Size.Y / 2, 0); attachment.Parent = hand
                        local emitter = ctx:Own(Instance.new("ParticleEmitter"))
                        emitter.Texture = "rbxasset://textures/particles/sparkles_main.dds"
                        emitter.Enabled = kind == "charge"; emitter.Lifetime = NumberRange.new(.1); emitter.Rate = 4
                        emitter.Parent = attachment; lastEmitter = emitter
                        if kind ~= "charge" then emitter:Emit(2) end
                        return function(age, current)
                            emitter.TimeScale = math.clamp(math.abs(current.speed), 0, 1)
                            if kind == "charge" then current:Set(light, "Brightness", 1 + age) end
                        end
                    end
                    player = CuePlayer.new(row.timeline, {VFX = {
                        charge_start = {action = "start", channel = "charge", create = function(ctx) return effect(ctx, "charge") end},
                        charge_end = {action = "stop", channel = "charge"},
                        burst = {action = "pulse", duration = .12, create = function(ctx) return effect(ctx, "burst") end},
                        endpoint = {action = "pulse", duration = .12, create = function(ctx) return effect(ctx, "endpoint") end},
                    }})
                    rawConnection = track:GetMarkerReachedSignal(row.timeline.end_marker.name):Connect(function(value)
                        table.insert(result.native_markers, {value = value, time = track.TimePosition, playing = track.IsPlaying,
                            speed = track.Speed, clock = os.clock()})
                    end)
                    player:BindTrack(track)
                    track.Looped = variant == "loop"
                    track:Play(0, 1, row.long and 4 or 1)
                    local function waitFor(predicate, timeout)
                        local finish = os.clock() + timeout
                        while not predicate() and os.clock() < finish do task.wait(.015) end
                        assert(predicate(), "Playback condition timed out: " .. report.phase)
                    end
                    if variant == "natural" or variant == "long_natural" then
                        waitFor(function() return player:GetStatus().state == "cancelled" end, row.long and 7 or 3)
                        assert(result.counts.endpoint == 1, "Final-frame cosmetic cue was missed or duplicated")
                        assert(result.counts.burst == (row.long and 4 or 2), "Identical burst cues were lost or duplicated")
                        assert(result.counts.charge == (row.long and 2 or 1), "Charge state count changed")
                    elseif variant == "early_stop" then
                        waitFor(function() return track.TimePosition >= .12 end, 2)
                        track:Stop(0)
                        waitFor(function() return player:GetStatus().state == "cancelled" end, 1)
                        assert(result.counts.endpoint == 0 and result.counts.burst == 0, "Interruption played future cues")
                    elseif variant == "pause_seek" then
                        waitFor(function() return track.TimePosition >= .12 end, 2)
                        track:AdjustSpeed(0); task.wait(.04)
                        local start = player:GetStatus().time
                        task.wait(.12)
                        result.pause_delta = math.abs(player:GetStatus().time - start)
                        assert(result.pause_delta < .0001 and lastEmitter.TimeScale == 0, "Paused effect kept advancing")
                        player:Seek(.6); task.wait(.025)
                        assert(result.counts.burst == 0 and result.counts.charge == 2, "Seek replayed an old burst or failed to reconstruct")
                        assert(math.abs(light.Brightness - 1.6) < .002, "Seek did not restore age-based light state")
                        result.seek_brightness = light.Brightness
                        track:AdjustSpeed(1)
                        waitFor(function() return track.TimePosition >= .9 end, 2)
                        track:Stop(0)
                        waitFor(function() return player:GetStatus().state == "cancelled" end, 1)
                        assert(result.counts.endpoint == 0 and result.counts.burst == 0, "Seek/cancel emitted stale or future pulses")
                    elseif variant == "loop" then
                        waitFor(function() return player:GetStatus().cycle == 2 and track.TimePosition >= .12 end, 5)
                        track:Stop(0)
                        waitFor(function() return player:GetStatus().state == "cancelled" end, 1)
                        assert(result.counts.endpoint == 2 and result.counts.charge == 3 and result.counts.burst == 4,
                            "Loop boundary multiplicity changed")
                    end
                    result.player = player:GetStatus()
                    result.remaining_descendants = #clone:GetDescendants() - baselineChildren
                    result.restored_brightness = light.Brightness
                    assert(result.player.error_count == 0 and result.player.active_count == 0 and not result.player.bound,
                        "Player retained a scope, listener or error")
                    assert(result.remaining_descendants == 0 and light.Brightness == 0, "Native effect resources leaked or property was not restored")
                    assert(result.counts.created_scopes == result.counts.closed_scopes, "Lifecycle scopes did not balance")
                end, debug.traceback)
                if player then result.player = player:GetStatus(); player:Cancel("test_cleanup") end
                if rawConnection then rawConnection:Disconnect() end
                if track then track:Stop(0); track:Destroy() end
                if animation then animation:Destroy() end
                if sequence then sequence:Destroy() end
                if clone then clone:Destroy() end
                result.status = passed and "passed" or "failed"
                if not passed then result.error = tostring(failure) end
                table.insert(report.tracks, result); save()
            end
        end
        report.status = "passed"
        for _, result in ipairs(report.tracks) do if result.status ~= "passed" then report.status = "failed" end end
    end, debug.traceback)
    if not ok then report.status = "failed"; report.error = tostring(err) end
    fixture:Destroy()
    report.fixture_removed = fixture.Parent == nil
    report.phase = "finished"; save()
end)
return Http:JSONEncode({job_id = DATA.job_id, record = record.Name, status = "running"})
