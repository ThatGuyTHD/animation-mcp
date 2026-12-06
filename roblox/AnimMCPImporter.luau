--!strict
-- AnimMCP Importer - Roblox Studio companion plugin for animation-mcp.
--
-- Install: run python scripts/build_studio_plugin.py and install its .rbxmx
-- local plugin package (includes native IO and cosmetic cue runtime). Requires HTTP in Game
-- Settings > Security while the animation-mcp export server is running
-- (export_for_roblox starts it on http://127.0.0.1:8973).
--
-- What it does:
--   Import Animation   : fetch <url>/anim.json -> build a KeyframeSequence with
--                        quaternion Poses AND KeyframeMarkers (the part FBX
--                        import cannot do), parented to ServerStorage/AnimMCP.
--   Register Temp Id   : KeyframeSequenceProvider hash id + ready Animation
--                        instance for instant playtesting this session.
--   Build CombatConfig : fetch combat_config.json -> ModuleScript next to the
--                        sequence.
--   Export Rig Profile : dump the selected rig's Motor6D pivots/part sizes as
--                        animmcp rig-profile JSON (paste into assets/rigs/) so
--                        exports match scaled/custom avatars exactly.

local IO = require(script:WaitForChild("AnimationIO"))
local HttpService = game:GetService("HttpService")
local ServerStorage = game:GetService("ServerStorage")
local KeyframeSequenceProvider = game:GetService("KeyframeSequenceProvider")
local Selection = game:GetService("Selection")

local toolbar = plugin:CreateToolbar("AnimMCP")
local toggleButton = toolbar:CreateButton("AnimMCP Importer",
	"Import animation-mcp exports as KeyframeSequences with markers", "rbxassetid://413367266")

local widgetInfo = DockWidgetPluginGuiInfo.new(Enum.InitialDockState.Float, false, false, 360, 340, 300, 300)
local widget = plugin:CreateDockWidgetPluginGui("AnimMCPImporter", widgetInfo)
widget.Title = "AnimMCP Importer"

-- ------------------------------------------------------------------ UI
local root = Instance.new("Frame")
root.Size = UDim2.fromScale(1, 1)
root.BackgroundColor3 = Color3.fromRGB(36, 36, 42)
root.Parent = widget

local layout = Instance.new("UIListLayout")
layout.Padding = UDim.new(0, 6)
layout.SortOrder = Enum.SortOrder.LayoutOrder
layout.Parent = root
local pad = Instance.new("UIPadding")
pad.PaddingTop = UDim.new(0, 8); pad.PaddingLeft = UDim.new(0, 8); pad.PaddingRight = UDim.new(0, 8)
pad.Parent = root

local urlBox = Instance.new("TextBox")
urlBox.Size = UDim2.new(1, 0, 0, 26)
urlBox.Text = plugin:GetSetting("animmcp_url") or "http://127.0.0.1:8973/latest/anim.json"
urlBox.ClearTextOnFocus = false
urlBox.TextScaled = false; urlBox.TextSize = 13
urlBox.TextColor3 = Color3.fromRGB(230, 230, 235)
urlBox.BackgroundColor3 = Color3.fromRGB(25, 25, 30)
urlBox.LayoutOrder = 1
urlBox.Parent = root

local status = Instance.new("TextLabel")
status.Size = UDim2.new(1, 0, 0, 54)
status.Text = "Point at an anim.json (latest/ or a move folder) and Import."
status.TextWrapped = true
status.TextXAlignment = Enum.TextXAlignment.Left
status.TextYAlignment = Enum.TextYAlignment.Top
status.TextSize = 12
status.TextColor3 = Color3.fromRGB(180, 180, 190)
status.BackgroundTransparency = 1
status.LayoutOrder = 99
status.Parent = root

local function say(msg: string)
	status.Text = msg
	print("[AnimMCP] " .. msg)
end

local function makeButton(text: string, order: number, fn: () -> ())
	local b = Instance.new("TextButton")
	b.Size = UDim2.new(1, 0, 0, 26)
	b.Text = text
	b.TextSize = 13
	b.TextColor3 = Color3.fromRGB(235, 235, 240)
	b.BackgroundColor3 = Color3.fromRGB(58, 58, 70)
	b.LayoutOrder = order
	b.Parent = root
	b.MouseButton1Click:Connect(function()
		local ok, err = pcall(fn)
		if not ok then
			say("ERROR: " .. tostring(err))
		end
	end)
	return b
end

-- ------------------------------------------------------------------ helpers
local function fetchJson(url: string): any
	local ok, body = pcall(function()
		return HttpService:GetAsync(url, false)
	end)
	if not ok then
		error("HTTP failed (" .. tostring(body) .. "). Is export_for_roblox serving, and are " ..
			"HTTP requests allowed in Game Settings > Security?")
	end
	return HttpService:JSONDecode(body)
end

local function storageFolder(): Folder
	local f = ServerStorage:FindFirstChild("AnimMCP")
	if not f then
		f = Instance.new("Folder")
		f.Name = "AnimMCP"
		f.Parent = ServerStorage
	end
	return f :: Folder
end

local lastSequence: KeyframeSequence? = nil

-- ------------------------------------------------------------------ import
local function importAnimation()
	local url = urlBox.Text
	plugin:SetSetting("animmcp_url", url)
	local data = fetchJson(url)
	if data.format ~= "animmcp-keyframes/1" then
		error("unexpected format: " .. tostring(data.format))
	end

	local kfs = IO.buildSequence(data)
	local times = kfs:GetKeyframes()
	local totalPoses, markerCount = 0, 0
	for _, instance in ipairs(kfs:GetDescendants()) do
		if instance:IsA("Pose") then totalPoses += 1 end
		if instance:IsA("KeyframeMarker") then markerCount += 1 end
	end

	local folder = storageFolder()
	if folder:FindFirstChild(kfs.Name) then
		kfs.Name ..= "_" .. HttpService:GenerateGUID(false):sub(1,8)
	end
	kfs.Parent = folder
	lastSequence = kfs
	Selection:Set({ kfs })
	say(("Imported '%s': %d keyframes, %d poses, %d markers, %.2fs @ %dfps (engine: %s). " ..
		"Right-click the sequence > Save to Roblox to publish, or use Register Temp Id to playtest.")
		:format(kfs.Name, #times, totalPoses, markerCount, data.length, data.fps, tostring(data.engine)))
end

-- ------------------------------------------------------------------ temp id
local function registerTempId()
	local kfs = lastSequence
	if not kfs or not kfs.Parent then
		local sel = Selection:Get()[1]
		if sel and sel:IsA("KeyframeSequence") then
			kfs = sel
		else
			error("import (or select) a KeyframeSequence first")
		end
	end
	assert(kfs, "no sequence")
	local hashId = KeyframeSequenceProvider:RegisterKeyframeSequence(kfs)
	local anim = kfs.Parent:FindFirstChild(kfs.Name .. "_Animation") :: Animation?
	if not anim then
		anim = Instance.new("Animation")
		anim.Name = kfs.Name .. "_Animation"
		anim.Parent = kfs.Parent
	end
	assert(anim, "no animation")
	anim.AnimationId = hashId
	Selection:Set({ anim })
	say("Temp id registered (THIS Studio session only): " .. hashId ..
		" - Animation instance ready next to the sequence. Publish for production ids.")
end

-- ------------------------------------------------------------------ combat config
local function buildCombatConfig()
	local url = urlBox.Text:gsub("anim%.json$", "combat_config.json")
	local cfg = fetchJson(url)
	local module = Instance.new("ModuleScript")
	module.Name = (cfg.move or "Move") .. "_CombatConfig"
	module.Source = IO.jsonModuleSource(cfg)
	module.Parent = storageFolder()
	Selection:Set({ module })
	say("CombatConfig module built: ServerStorage/AnimMCP/" .. module.Name ..
		". For a static-table version use the exported CombatConfig.luau file.")
end

local function buildCueRuntime()
	local timeline = fetchJson(urlBox.Text:gsub("anim%.json$", "cues.json"))
	assert(timeline.schema == "animmcp-cues/1", "Unsupported cue timeline")
	local folder = Instance.new("Folder")
	folder.Name = (lastSequence and lastSequence.Name or "Animation") .. "_CueRuntime"
	local ok, err = pcall(function()
		for _, name in ipairs({"CuePlayer", "CueBindingsExample"}) do
			local source = script:FindFirstChild(name)
			assert(source and source:IsA("ModuleScript"), "Reinstall the packaged plugin with cue modules")
			source:Clone().Parent = folder
		end
		local module = Instance.new("ModuleScript")
		module.Name = "CueTimeline"
		module.Source = IO.jsonModuleSource(timeline)
		module.Parent = folder
		if storageFolder():FindFirstChild(folder.Name) then folder.Name ..= "_" .. HttpService:GenerateGUID(false):sub(1,8) end
		folder.Parent = storageFolder()
	end)
	if not ok then folder:Destroy(); error(err) end
	Selection:Set({folder})
	say("Cue modules created in ServerStorage/AnimMCP/" .. folder.Name ..
		". Supply effect assets and bindings; use one shared CuePlayer for the experience. No playback has started.")
end

-- ------------------------------------------------------------------ rig profile export
local function exportRigProfile()
	local model = Selection:Get()[1]
	if not model or not model:IsA("Model") then
		error("select an R6, R15 or custom rig Model in the Explorer first")
	end
	local profile = IO.inspectRig(model, model.Name:lower():gsub("%W", "_") .. "_measured")
	local json = HttpService:JSONEncode(profile)
	local holder = Instance.new("StringValue")
	holder.Name = profile.name .. "_profile_json"
	holder.Value = json
	holder.Parent = storageFolder()
	Selection:Set({ holder })
	print("[AnimMCP] rig profile JSON (also stored in ServerStorage/AnimMCP/" .. holder.Name .. "):")
	print(json)
	say("Rig profile measured -> Output window + StringValue. Paste into assets/rigs/<name>.json " ..
		"or pass it as rig_profile to create_rig_session. Measured chains and joint bases are included.")
end

makeButton("Import Animation", 2, importAnimation)
makeButton("Register Temp Id (playtest)", 3, registerTempId)
makeButton("Build CombatConfig Module", 4, buildCombatConfig)
makeButton("Build Cosmetic Cue Modules", 5, buildCueRuntime)
makeButton("Export Rig Profile (select rig)", 6, exportRigProfile)

toggleButton.Click:Connect(function()
	widget.Enabled = not widget.Enabled
end)
