--!nocheck
-- Editable binding example; requiring this module does not start playback.
-- Supply your own existing Attachment and ParticleEmitter templates.
return function(assets)
    assert(assets.attachment:IsA("Attachment"), "Provide the effect attachment on the actual rig")
    assert(assets.charge:IsA("ParticleEmitter") and assets.burst:IsA("ParticleEmitter"), "Provide existing emitter templates")
    local function emitter(context, template)
        local clone = context:Own(template:Clone())
        clone.Enabled = false
        clone.Parent = assets.attachment
        return clone
    end
    return {
        VFX = {
            charge_start = {
                action = "start", channel = "hand_charge",
                create = function(context)
                    local charge = emitter(context, assets.charge)
                    charge.Enabled = true
                    return function(_age, current)
                        -- Roblox particles support TimeScale 0..1. Faster tracks
                        -- need a separately authored effect, not a value above 1.
                        charge.TimeScale = math.clamp(math.abs(current.speed), 0, 1)
                    end
                end,
            },
            charge_end = {action = "stop", channel = "hand_charge"},
            burst = {
                action = "pulse", duration = assets.burst.Lifetime.Max,
                create = function(context)
                    local burst = emitter(context, assets.burst)
                    burst:Emit(assets.burst_count or 12)
                    return function(_age, current)
                        burst.TimeScale = math.clamp(math.abs(current.speed), 0, 1)
                    end
                end,
            },
        },
    }
end
