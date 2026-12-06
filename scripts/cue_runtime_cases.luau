-- Runs unchanged in Lune and inside the owned Roblox Studio test lab.
return function(CuePlayer, native)
    local report = {passed = 0, failed = 0, cases = {}}
    local function test(name, callback)
        local ok, err = pcall(callback)
        table.insert(report.cases, {name = name, status = ok and "passed" or "failed", error = not ok and tostring(err) or nil})
        if ok then report.passed += 1 else report.failed += 1 end
    end
    local function eq(a, b) assert(a == b, tostring(a) .. " ~= " .. tostring(b)) end
    local function near(a, b) assert(math.abs(a - b) < 1e-8, tostring(a) .. " ~= " .. tostring(b)) end
    local function bad(callback) local ok = pcall(callback); assert(not ok, "Expected rejection") end
    local function timeline(rows, duration)
        local cues = {}
        for _, row in ipairs(rows) do
            table.insert(cues, {time = row[1], frame = math.round(row[1] * 1000), name = row[3] or "VFX", value = row[2]})
        end
        return {schema = "animmcp-cues/1", authority = "cosmetic", fps = 1000, duration = duration or 1,
            cues = cues, end_marker = {name = "_AnimMCP_CueEnd", value = "animmcp-cues/1"}}
    end
    local function signal()
        local handlers = {}
        return {
            Connect = function(_, callback)
                local connection = {Connected = true}
                function connection:Disconnect() self.Connected = false end
                table.insert(handlers, {connection, callback})
                return connection
            end,
            Fire = function(_, ...)
                for _, handler in ipairs(table.clone(handlers)) do
                    if handler[1].Connected then handler[2](...) end
                end
            end,
            Count = function()
                local count = 0
                for _, handler in ipairs(handlers) do if handler[1].Connected then count += 1 end end
                return count
            end,
        }
    end
    local function fakeTrack()
        local marker, heartbeat = signal(), signal()
        local track = {TimePosition = 0, Speed = 1, Length = 1, Looped = false, IsPlaying = false,
            Stopped = signal(), Destroying = signal(), GetMarkerReachedSignal = function() return marker end}
        return track, heartbeat, marker
    end

    test("ordered duplicates and endpoint pulses fire once", function()
        local log = {}
        local player = CuePlayer.new(timeline({{0, "a"}, {.5, "b"}, {.5, "b"}, {1, "end"}}), {VFX = {
            a = {action = "pulse", create = function(ctx) table.insert(log, ctx.cue.value) end},
            b = {action = "pulse", create = function(ctx) table.insert(log, ctx.cue.value) end},
            ["end"] = {action = "pulse", create = function(ctx) table.insert(log, ctx.cue.value) end},
        }})
        player:Update(.75); player:Update(.75, 0, 0)
        eq(table.concat(log, ","), "a,b,b")
        player:Update(1); player:Update(1)
        eq(table.concat(log, ","), "a,b,b,end"); eq(player:GetStatus().active_count, 0)
    end)
    test("seek instantiates only surviving states and passes age", function()
        local log, age = {}, 0
        local bindings = {}
        for _, value in ipairs({"old", "replaced", "new", "future"}) do
            bindings[value] = {action = "start", channel = "charge", duration = .3,
                create = function(ctx)
                    table.insert(log, ctx.cue.value)
                    ctx:Own(function() table.insert(log, "closed") end)
                    return function(currentAge) age = currentAge end
                end}
        end
        bindings.stop = {action = "stop", channel = "charge"}
        bindings.burst = {action = "pulse", create = function() error("Old pulse replayed") end}
        local player = CuePlayer.new(timeline({{0, "old"}, {.2, "replaced"}, {.3, "stop"},
            {.4, "burst"}, {.6, "new"}, {1, "future"}}), {VFX = bindings})
        player:Seek(.8); eq(table.concat(log, ","), "new"); near(age, .2)
        player:Seek(.95); eq(table.concat(log, ","), "new,closed")
        eq(player:GetStatus().active_count, 0); eq(player:GetStatus().error_count, 0)
    end)
    test("property leases survive out-of-order release across players", function()
        local object = {Value = false}
        local function make(value)
            return CuePlayer.new(timeline({{0, "start"}}), {VFX = {start = {action = "start", create = function(ctx)
                ctx:Set(object, "Value", value)
                return function(_, current) current:Set(object, "Value", value) end
            end}}})
        end
        local a, b = make("a"), make("b")
        a:Update(0); b:Update(0); a:Update(.1); eq(object.Value, "b")
        a:Cancel(); eq(object.Value, "b"); b:Cancel(); eq(object.Value, false)
        local c, d = make("c"), make(false)
        c:Update(0); d:Update(0); eq(object.Value, false)
        d:Cancel(); eq(object.Value, "c"); c:Cancel(); eq(object.Value, false)
    end)
    test("expiration precedes simultaneous cues and preserves independent starts", function()
        local alive, checked = 0, false
        local player = CuePlayer.new(timeline({{0, "start"}, {.1, "start"}, {.25, "check"}}), {VFX = {
            start = {action = "start", duration = .25, create = function(ctx)
                alive += 1; ctx:Own(function() alive -= 1 end)
            end},
            check = {action = "pulse", create = function() eq(alive, 1); checked = true end},
        }})
        player:Update(.25); eq(alive, 1); assert(checked)
        player:Update(.4); eq(alive, 0)
    end)
    test("simultaneous stop and replacement keep list order", function()
        local value = ""
        local player = CuePlayer.new(timeline({{0, "a"}, {0, "stop"}, {0, "b"}}), {VFX = {
            a = {action = "start", channel = "x", create = function(ctx) value = "a"; ctx:Own(function() value = "" end) end},
            stop = {action = "stop", channel = "x"},
            b = {action = "start", channel = "x", create = function(ctx) value = "b"; ctx:Own(function() value = "" end) end},
        }})
        player:Update(0); eq(value, "b"); eq(player:GetStatus().active_count, 1)
        player:Cancel(); eq(value, "")
    end)
    test("factory failure cleans partial resources in reverse order", function()
        local log, object = {}, {x = 10}
        local player = CuePlayer.new(timeline({{0, "bad"}}), {VFX = {bad = {action = "start", create = function(ctx)
            ctx:Set(object, "x", 20)
            ctx:Own(function() table.insert(log, "first") end)
            ctx:Own(function() table.insert(log, "second"); error("cleanup failed") end)
            error("factory failed")
        end}}})
        player:Update(0); eq(table.concat(log, ","), "second,first"); eq(object.x, 10)
        eq(player:GetStatus().active_count, 0); eq(player:GetStatus().error_count, 2)
    end)
    test("update failure closes the scope without stopping other effects", function()
        local alive = 0
        local player = CuePlayer.new(timeline({{0, "bad"}, {0, "good"}}), {VFX = {
            bad = {action = "start", create = function(ctx)
                alive += 1; ctx:Own(function() alive -= 1 end)
                return function() error("update failed") end
            end},
            good = {action = "pulse", create = function() alive += 10 end},
        }})
        player:Update(.1); eq(alive, 10); eq(player:GetStatus().error_count, 1)
    end)
    test("yielding callbacks are closed and cleaned", function()
        local alive, continued = 0, false
        local player = CuePlayer.new(timeline({{0, "bad"}}), {VFX = {bad = {action = "start", create = function(ctx)
            alive += 1; ctx:Own(function() alive -= 1 end)
            coroutine.yield(); continued = true
        end}}})
        player:Update(.1); eq(alive, 0); eq(continued, false)
        eq(player:GetStatus().error_count, 1)
    end)
    test("cancel during creation cannot resurrect or leak late ownership", function()
        local player, count, late, ctxSaved
        count, late = 0, 0
        player = CuePlayer.new(timeline({{0, "start"}, {0, "start"}}), {VFX = {start = {action = "start", create = function(ctx)
            ctxSaved = ctx
            ctx:Own(function() count -= 1 end); count += 1
            player:Cancel()
            local cleanup = function() late += 1 end
            ctx:Own(cleanup); ctx:Own(cleanup)
            return function() error("Cancelled updater ran") end
        end}}})
        player:Update(0); eq(count, 0); eq(late, 1); eq(ctxSaved:IsAlive(), false)
        bad(function() ctxSaved:Set({}, "x", 1) end)
        eq(player:Update(.5), false); eq(player:Seek(.8), false); eq(player:Cancel(), false)
        eq(player:GetStatus().processed_cues, 1); eq(player:GetStatus().error_count, 0)
    end)
    test("duplicate Own within a scope cleans once", function()
        local count = 0
        local cleanup = function() count += 1 end
        local player = CuePlayer.new(timeline({{0, "start"}}), {VFX = {start = {action = "start", create = function(ctx)
            ctx:Own(cleanup); ctx:Own(cleanup)
        end}}})
        player:Update(0); player:Cancel(); eq(count, 1)
    end)
    test("invalid clock inputs leave running effects unchanged", function()
        local object = {x = 0}
        local player = CuePlayer.new(timeline({{0, "start"}}), {VFX = {start = {action = "start", create = function(ctx)
            ctx:Set(object, "x", 1)
        end}}})
        player:Update(.2)
        for _, callback in ipairs({function() player:Update(0/0) end, function() player:Seek(math.huge) end,
            function() player:Update(.2, -1) end, function() player:Update(.2, .1) end,
            function() player:Update(.2, 0, math.huge) end}) do bad(callback) end
        eq(object.x, 1); eq(player:GetStatus().time, .2); eq(player:GetStatus().active_count, 1)
        player:Cancel(); eq(object.x, 0)
    end)
    test("malformed timelines and unused bindings reject before factories", function()
        local created = 0
        local bindings = {VFX = {a = {action = "start", create = function() created += 1 end}}}
        local malformed = {timeline({{.5, "a"}, {.4, "a"}}), timeline({{2, "a"}}), timeline({{0, "a"}})}
        malformed[3].cues[1].frame = 2
        for _, source in ipairs(malformed) do bad(function() CuePlayer.new(source, bindings) end) end
        local source = timeline({{0, "a"}}); source.cues[3] = source.cues[1]
        bad(function() CuePlayer.new(source, bindings) end)
        bindings.VFX.unused = {action = "stop"}
        bad(function() CuePlayer.new(timeline({{0, "a"}}), bindings) end)
        eq(created, 0)
    end)
    test("unbound cue names and colon-containing values do not collide", function()
        local log = {}
        local player = CuePlayer.new(timeline({{0, "b:c", "a"}, {0, "c", "a:b"}, {0, "unbound"}}), {
            a = {["b:c"] = {action = "pulse", create = function() table.insert(log, "first") end}},
            ["a:b"] = {c = {action = "pulse", create = function() table.insert(log, "second") end}},
        })
        player:Update(0); eq(table.concat(log, ","), "first,second"); eq(player:GetStatus().unbound_cues, 1)
    end)
    test("constructor snapshots timeline and binding descriptors", function()
        local count = 0
        local source = timeline({{.1, "pulse"}})
        local bindings = {VFX = {pulse = {action = "pulse", create = function() count += 1 end}}}
        local player = CuePlayer.new(source, bindings)
        source.cues[1].time = .8; bindings.VFX.pulse.create = function() error("Mutated binding used") end
        player:Update(.2); eq(count, 1); eq(player:GetStatus().error_count, 0)
    end)
    test("one loop preserves endpoint and next-start multiplicity", function()
        local log = {}
        local function record(ctx) table.insert(log, ctx.cue.value .. ctx.cycle) end
        local player = CuePlayer.new(timeline({{0, "a"}, {1, "z"}, {1, "z"}}), {VFX = {
            a = {action = "pulse", create = record}, z = {action = "pulse", create = record},
        }})
        player:Update(.2); player:Update(.2, 1)
        eq(table.concat(log, ","), "a0,z0,z0,a1")
    end)
    test("large cycle jumps reconstruct without replaying old bursts", function()
        local created, destroyed, pulses = 0, 0, 0
        local player = CuePlayer.new(timeline({{.1, "start"}, {.2, "pulse"}}), {VFX = {
            start = {action = "start", create = function(ctx)
                created += 1; ctx:Own(function() destroyed += 1 end)
            end},
            pulse = {action = "pulse", create = function() pulses += 1 end},
        }})
        player:Update(.1); player:Update(.5, 100)
        eq(created, 2); eq(destroyed, 1); eq(pulses, 0)
        eq(player:GetStatus().skipped_cycles, 99); player:Cancel(); eq(created, destroyed)
    end)
    test("reverse playback reconstructs states even on the first update", function()
        local pulses, value = 0, 0
        local player = CuePlayer.new(timeline({{0, "start"}, {.5, "pulse"}}), {VFX = {
            start = {action = "start", create = function() return function(age) value = age end end},
            pulse = {action = "pulse", create = function() pulses += 1 end},
        }})
        player:Update(.8, 0, -1); near(value, .8); eq(pulses, 0)
        player:Update(.3, 0, -1); near(value, .3); eq(pulses, 0); player:Cancel()
    end)
    test("reentrant updates fail inside their scope and do not corrupt the cursor", function()
        local player, count
        count = 0
        player = CuePlayer.new(timeline({{0, "bad"}, {.1, "good"}}), {VFX = {
            bad = {action = "pulse", create = function() player:Update(.2) end},
            good = {action = "pulse", create = function() count += 1 end},
        }})
        player:Update(.2); eq(count, 1); eq(player:GetStatus().error_count, 1)
        player:Update(.3); eq(count, 1)
    end)
    test("error history is bounded during long failing timelines", function()
        local rows = {}
        for index = 0, 99 do table.insert(rows, {index / 1000, "bad"}) end
        local player = CuePlayer.new(timeline(rows), {VFX = {bad = {action = "pulse", create = function() error("failure") end}}})
        player:Update(1); eq(player:GetStatus().error_count, 100); eq(#player:GetStatus().errors, 32)
        eq(player:GetStatus().active_count, 0)
    end)
    test("late normal updates pass elapsed age and expire pulse tails", function()
        local createAge, updateAge, alive = 0, 0, 0
        local player = CuePlayer.new(timeline({{.2, "pulse"}}), {VFX = {pulse = {action = "pulse", duration = .4,
            create = function(ctx)
                createAge = ctx.age; alive += 1; ctx:Own(function() alive -= 1 end)
                return function(age) updateAge = age end
            end}}})
        player:Update(.5); near(createAge, .3); near(updateAge, .3); eq(alive, 1)
        player:Update(.7); eq(alive, 0)
    end)
    test("native end marker survives a TimePosition reset before Heartbeat", function()
        local track, beat, marker = fakeTrack()
        local log = {}
        local function record(ctx) table.insert(log, ctx.cue.value) end
        local player = CuePlayer.new(timeline({{0, "start"}, {1, "end"}}), {VFX = {
            start = {action = "pulse", create = record}, ["end"] = {action = "pulse", create = record},
        }})
        player:BindTrack(track, beat); track.IsPlaying = true; track.TimePosition = .5; beat:Fire()
        track.TimePosition = 0; marker:Fire("animmcp-cues/1"); track.IsPlaying = false; track.Stopped:Fire()
        eq(table.concat(log, ","), "start,end"); eq(beat:Count(), 0); eq(marker:Count(), 0)
        eq(track.Destroying:Count(), 0); eq(player:GetStatus().error_count, 0)
    end)
    test("early Stop cancels without firing a future endpoint", function()
        local track, beat = fakeTrack()
        local count = 0
        local player = CuePlayer.new(timeline({{1, "end"}}), {VFX = {["end"] = {action = "pulse", create = function() count += 1 end}}})
        player:BindTrack(track, beat); track.IsPlaying = true; track.TimePosition = .5; beat:Fire()
        track.IsPlaying = false; track.Stopped:Fire(); eq(count, 0); eq(player:GetStatus().state, "cancelled")
    end)
    test("binding an already playing track skips prior pulses", function()
        local track, beat = fakeTrack(); track.IsPlaying = true; track.TimePosition = .5
        local count = 0
        local player = CuePlayer.new(timeline({{0, "pulse"}}), {VFX = {pulse = {action = "pulse", create = function() count += 1 end}}})
        player:BindTrack(track, beat); beat:Fire(); eq(count, 0); eq(player:GetStatus().rebuilds, 1); player:Cancel()
    end)
    test("bound seek skips bursts and stays synchronized through endpoint", function()
        local track, beat, marker = fakeTrack()
        local count = 0
        local player = CuePlayer.new(timeline({{.2, "pulse"}, {1, "pulse"}}), {VFX = {pulse = {action = "pulse", create = function() count += 1 end}}})
        player:BindTrack(track, beat); track.IsPlaying = true
        player:Seek(.5); eq(track.TimePosition, .5); beat:Fire(); eq(count, 0)
        player:Seek(1); marker:Fire("animmcp-cues/1"); eq(count, 0); eq(player:GetStatus().cycle, 0)
        track.Stopped:Fire(); eq(beat:Count(), 0)
    end)
    test("private marker supports loops even between missed heartbeat samples", function()
        local track, beat, marker = fakeTrack(); track.Looped = true
        local log = {}
        local function record(ctx) table.insert(log, ctx.cue.value .. ctx.cycle) end
        local player = CuePlayer.new(timeline({{0, "a"}, {1, "z"}}), {VFX = {
            a = {action = "pulse", create = record}, z = {action = "pulse", create = record},
        }})
        player:BindTrack(track, beat); track.IsPlaying = true
        marker:Fire("animmcp-cues/1"); marker:Fire("animmcp-cues/1")
        track.TimePosition = .1; beat:Fire()
        eq(table.concat(log, ","), "a0,z0,a1,z1,a2"); player:Cancel()
    end)
    test("binding validates length and cleans partially connected listeners", function()
        local track, beat, marker = fakeTrack(); track.Length = 0
        local player = CuePlayer.new(timeline({}), {})
        player:BindTrack(track, beat); track.Length = 2; track.IsPlaying = true; beat:Fire()
        eq(player:GetStatus().error_count, 1); eq(beat:Count(), 0); eq(marker:Count(), 0)
        local broken, beat2, marker2 = fakeTrack(); broken.Stopped = nil
        local second = CuePlayer.new(timeline({}), {})
        bad(function() second:BindTrack(broken, beat2) end)
        eq(marker2:Count(), 0); eq(second:GetStatus().state, "cancelled")
    end)
    test("already playing wrong-length track rejects before effects or connections", function()
        local track, beat, marker = fakeTrack(); track.Length = 2; track.IsPlaying = true
        local created = 0
        local player = CuePlayer.new(timeline({{0, "start"}}), {VFX = {start = {action = "start", create = function() created += 1 end}}})
        bad(function() player:BindTrack(track, beat) end)
        eq(created, 0); eq(marker:Count(), 0); eq(beat:Count(), 0); eq(player:GetStatus().state, "idle")
    end)
    test("track destruction is terminal and releases effects", function()
        local track, beat = fakeTrack()
        local object = {value = 1}
        local player = CuePlayer.new(timeline({{0, "start"}}), {VFX = {start = {action = "start", create = function(ctx)
            ctx:Set(object, "value", 2)
        end}}})
        player:BindTrack(track, beat); track.IsPlaying = true; beat:Fire(); eq(object.value, 2)
        track.Destroying:Fire(); eq(object.value, 1); eq(beat:Count(), 0)
    end)

    if native then
        test("real Instance and RBXScriptConnection ownership", function()
            local instance, connection, event = nil, nil, native.Instance.new("BindableEvent")
            local player = CuePlayer.new(timeline({{0, "start"}}), {VFX = {start = {action = "start", create = function(ctx)
                instance = ctx:Own(native.Instance.new("Attachment")); instance.Parent = native.parent
                connection = ctx:Own(event.Event:Connect(function() end))
            end}}})
            player:Update(0); assert(instance.Parent and connection.Connected)
            player:Cancel(); eq(instance.Parent, nil); eq(connection.Connected, false); event:Destroy()
        end)
        test("real particle and light scopes restore shared properties", function()
            local light = native.Instance.new("PointLight"); light.Brightness = 2; light.Parent = native.parent
            local emitter
            local a = CuePlayer.new(timeline({{0, "start"}}), {VFX = {start = {action = "start", create = function(ctx)
                ctx:Set(light, "Brightness", 3)
                emitter = ctx:Own(native.Instance.new("ParticleEmitter")); emitter.Parent = native.parent
            end}}})
            local b = CuePlayer.new(timeline({{0, "start"}}), {VFX = {start = {action = "start", create = function(ctx)
                ctx:Set(light, "Brightness", 5)
            end}}})
            a:Update(0); b:Update(0); a:Cancel(); eq(light.Brightness, 5); eq(emitter.Parent, nil)
            b:Cancel(); eq(light.Brightness, 2); light:Destroy()
        end)
        test("shared Instance ownership rejects without destroying its first owner", function()
            local shared = native.Instance.new("Attachment"); shared.Parent = native.parent
            local function make()
                return CuePlayer.new(timeline({{0, "start"}}), {VFX = {start = {action = "start", create = function(ctx) ctx:Own(shared) end}}})
            end
            local a, b = make(), make(); a:Update(0); b:Update(0)
            eq(b:GetStatus().error_count, 1); eq(shared.Parent, native.parent)
            b:Cancel(); eq(shared.Parent, native.parent); a:Cancel(); eq(shared.Parent, nil)
        end)
    end
    report.status = report.failed == 0 and "passed" or "failed"
    return report
end
