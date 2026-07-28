--!strict
-- AnimMCP Importer - Roblox Studio companion plugin for animation-mcp.
--
-- Install: save this file as a local plugin (Plugins folder or right-click in
-- Studio: Save as Local Plugin). Requires "Allow HTTP Requests" in Game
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

local HttpService = game:GetService("HttpService")
local ServerStorage = game:GetService("ServerStorage")
local KeyframeSequenceProvider = game:GetService("KeyframeSequenceProvider")
local Selection = game:GetService("Selection")

local toolbar = plugin:CreateToolbar("AnimMCP")
local toggleButton = toolbar:CreateButton("AnimMCP Importer",
	"Import animation-mcp exports as KeyframeSequences with markers", "rbxassetid://413367266")

local widgetInfo = DockWidgetPluginGuiInfo.new(Enum.InitialDockState.Float, false, false, 330, 250, 300, 220)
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

	local kfs = Instance.new("KeyframeSequence")
	kfs.Name = data.name
	kfs.Loop = data.loop == true
	kfs.Priority = (Enum.AnimationPriority :: any)[data.priority] or Enum.AnimationPriority.Action

	local hierarchy: { [string]: string? } = data.hierarchy
	local joints: { string } = data.joints

	-- collect every keyed time (plus marker times that need their own keyframe)
	local timesSet: { [number]: boolean } = {}
	for _, joint in ipairs(joints) do
		for _, k in ipairs(data.keys[joint] or {}) do
			timesSet[k.t] = true
		end
	end
	for _, m in ipairs(data.markers or {}) do
		timesSet[m.t] = true
	end
	local times: { number } = {}
	for t in pairs(timesSet) do
		table.insert(times, t)
	end
	table.sort(times)

	-- per-joint key lookup by time
	local keyAt: { [string]: { [number]: any } } = {}
	for _, joint in ipairs(joints) do
		keyAt[joint] = {}
		for _, k in ipairs(data.keys[joint] or {}) do
			keyAt[joint][k.t] = k
		end
	end

	local totalPoses = 0
	for _, t in ipairs(times) do
		local kf = Instance.new("Keyframe")
		kf.Time = t
		kf.Parent = kfs

		-- nested Pose tree; ancestors materialize with Weight 0 when not keyed
		local poseCache: { [string]: Pose } = {}
		local function getPose(partName: string): Pose
			local cached = poseCache[partName]
			if cached then
				return cached
			end
			local pose = Instance.new("Pose")
			pose.Name = partName
			pose.Weight = 0
			pose.EasingStyle = Enum.PoseEasingStyle.Linear
			local parentName = hierarchy[partName]
			if parentName then
				pose.Parent = getPose(parentName)
			else
				-- root joint's Pose nests under HumanoidRootPart
				local hrp = poseCache["HumanoidRootPart"]
				if not hrp then
					hrp = Instance.new("Pose")
					hrp.Name = "HumanoidRootPart"
					hrp.Weight = 0
					hrp.Parent = kf
					poseCache["HumanoidRootPart"] = hrp
				end
				pose.Parent = hrp
			end
			poseCache[partName] = pose
			return pose
		end

		for _, joint in ipairs(joints) do
			local k = keyAt[joint][t]
			if k then
				local pose = getPose(joint)
				local p = k.p or { 0, 0, 0 }
				pose.CFrame = CFrame.new(p[1], p[2], p[3], k.q[1], k.q[2], k.q[3], k.q[4])
				pose.Weight = 1
				totalPoses += 1
			end
		end
	end

	-- markers ride the keyframe at their time (created above if needed)
	local kfByTime: { [number]: Keyframe } = {}
	for _, kf in ipairs(kfs:GetChildren()) do
		if kf:IsA("Keyframe") then
			kfByTime[kf.Time] = kf
		end
	end
	local markerCount = 0
	for _, m in ipairs(data.markers or {}) do
		local kf = kfByTime[m.t]
		if kf then
			local marker = Instance.new("KeyframeMarker")
			marker.Name = m.name
			marker.Value = tostring(m.value or "")
			marker.Parent = kf
			markerCount += 1
		end
	end
	-- the default Animate script drives re-loop/return-to-idle from
	-- KeyframeReached("End"), so slot-replacement animations need their FINAL
	-- keyframe named 'End' (case-sensitive) - always name it
	local lastKf: Keyframe? = nil
	for _, kf in ipairs(kfs:GetChildren()) do
		if kf:IsA("Keyframe") and (not lastKf or kf.Time > lastKf.Time) then
			lastKf = kf
		end
	end
	if lastKf then
		lastKf.Name = "End"
	end

	local folder = storageFolder()
	local old = folder:FindFirstChild(kfs.Name)
	if old then
		old:Destroy()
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

-- ------------------------------------------------------------------ combat/action config
local function buildCombatConfig()
	-- combat moves export combat_config.json; non-combat moves (emotes,
	-- locomotion, interactions) export action_config.json - try both
	local url = urlBox.Text:gsub("anim%.json$", "combat_config.json")
	local ok, cfg = pcall(fetchJson, url)
	if not ok then
		url = urlBox.Text:gsub("anim%.json$", "action_config.json")
		cfg = fetchJson(url)
	end
	local suffix = if cfg.format == "animmcp-action-config/1" then "_ActionConfig" else "_CombatConfig"
	local module = Instance.new("ModuleScript")
	module.Name = (cfg.move or "Move") .. suffix
	module.Source = "-- Generated by AnimMCP from " .. url ..
		"\n-- Times are seconds from animation start. See markers for event sync.\nreturn game:GetService(\"HttpService\"):JSONDecode([===[\n"
		.. HttpService:JSONEncode(cfg) .. "\n]===])\n"
	module.Parent = storageFolder()
	Selection:Set({ module })
	say("CombatConfig module built: ServerStorage/AnimMCP/" .. module.Name ..
		". For a static-table version use the exported CombatConfig.luau file.")
end

-- ------------------------------------------------------------------ rig profile export
local function round3(x: number): number
	return math.floor(x * 1000 + 0.5) / 1000
end

local function exportRigProfile()
	local model = Selection:Get()[1]
	if not model or not model:IsA("Model") then
		error("select an R15 rig Model in the Explorer first")
	end
	local hrp = model:FindFirstChild("HumanoidRootPart") :: BasePart?
	if not hrp then
		error("selected model has no HumanoidRootPart")
	end
	local hrpCF = hrp.CFrame

	-- ground = bottom of the lowest foot
	local groundY = math.huge
	for _, name in ipairs({ "LeftFoot", "RightFoot" }) do
		local foot = model:FindFirstChild(name) :: BasePart?
		if foot then
			groundY = math.min(groundY, (hrpCF:PointToObjectSpace(foot.Position)).Y - foot.Size.Y / 2)
		end
	end
	if groundY == math.huge then
		groundY = 0
	end

	local joints: { [string]: any } = {}
	local parts: { [string]: any } = {}
	for _, desc in ipairs(model:GetDescendants()) do
		if desc:IsA("Motor6D") and desc.Part1 then
			local pivotWorld = (desc.Part0.CFrame * desc.C0).Position
			local localPivot = hrpCF:PointToObjectSpace(pivotWorld)
			local parentName: string? = desc.Part0.Name
			if parentName == "HumanoidRootPart" then
				parentName = nil
			end
			joints[desc.Part1.Name] = {
				parent = parentName,
				pivot = { round3(localPivot.X), round3(localPivot.Y - groundY), round3(localPivot.Z) },
				motor = desc.Name,
			}
			local center = hrpCF:PointToObjectSpace(desc.Part1.Position)
			parts[desc.Part1.Name] = {
				size = { round3(desc.Part1.Size.X), round3(desc.Part1.Size.Y), round3(desc.Part1.Size.Z) },
				center = { round3(center.X), round3(center.Y - groundY), round3(center.Z) },
			}
		end
	end

	local profile = {
		name = model.Name:lower():gsub("%W", "_") .. "_measured",
		description = "Measured by AnimMCP plugin from rig '" .. model.Name ..
			"'. Merge chains/anchors/limits from r15_blocky.json, then save under assets/rigs/.",
		units = "studs",
		ground_y = 0,
		facing = { 0, 0, -1 },
		root_joint = "LowerTorso",
		joints = joints,
		parts = parts,
	}
	local json = HttpService:JSONEncode(profile)
	local holder = Instance.new("StringValue")
	holder.Name = profile.name .. "_profile_json"
	holder.Value = json
	holder.Parent = storageFolder()
	Selection:Set({ holder })
	print("[AnimMCP] rig profile JSON (also stored in ServerStorage/AnimMCP/" .. holder.Name .. "):")
	print(json)
	say("Rig profile measured -> Output window + StringValue. Paste into assets/rigs/<name>.json " ..
		"and merge the chains/anchors/limits sections from r15_blocky.json.")
end

makeButton("Import Animation", 2, importAnimation)
makeButton("Register Temp Id (playtest)", 3, registerTempId)
makeButton("Build CombatConfig Module", 4, buildCombatConfig)
makeButton("Export Rig Profile (select rig)", 5, exportRigProfile)

toggleButton.Click:Connect(function()
	widget.Enabled = not widget.Enabled
end)
