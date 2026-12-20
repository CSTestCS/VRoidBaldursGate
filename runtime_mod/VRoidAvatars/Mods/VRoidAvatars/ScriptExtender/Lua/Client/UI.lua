-- In-game window (Script Extender IMGUI). Toggle with F10 (configurable).

VRA.UI = VRA.UI or {}
local UI = VRA.UI

UI.ServerState = { Characters = {}, Applied = {}, Settings = { PartRules = {} } }

local function avatarOptions()
    local names, ids = { "(original look)" }, { false }
    for _, id in ipairs(VRA.AvatarOrder) do
        local a = VRA.Avatars[id]
        names[#names + 1] = a.Name .. "  [" .. (a.BodyType or "?") .. "]"
        ids[#ids + 1] = id
    end
    return names, ids
end

local function indexOf(list, v)
    for i, x in ipairs(list) do if x == v then return i end end
    return nil
end

local function request(data) VRA.Net.ToServer("Request", data) end

function UI.BuildCharacters(tab)
    tab:RemoveAllChildren()
    tab:AddText("Choose an avatar for each character. Avatars must be built for the character's body type.")
    local names, ids = avatarOptions()
    if #ids == 1 then
        tab:AddText("No avatar packs found. Build one with the VRoid Avatar Builder add-on for Blender and enable it in your mod manager.")
    end
    for _, c in ipairs(UI.ServerState.Characters or {}) do
        local applied = UI.ServerState.Applied[c.Uuid]
        local status = ""
        if applied then
            status = applied.Verified == true and "  (shown)" or (applied.Verified == false and "  (NOT visible - see Diagnostics)" or "  (applying...)")
        end
        local label = tab:AddText(c.Name .. status)
        label.IDContext = "lbl" .. c.Uuid
        local combo = tab:AddCombo("##avatar" .. c.Uuid)
        combo.Options = names
        combo.SelectedIndex = (indexOf(ids, c.Avatar or false) or 1) - 1
        local allSaves = tab:AddCheckbox("Every save##g" .. c.Uuid, c.Global == true)
        allSaves.SameLine = true
        local function send()
            local id = ids[combo.SelectedIndex + 1]
            request({ Action = "Assign", Uuid = c.Uuid, Avatar = id or nil, AllSaves = allSaves.Checked })
        end
        combo.OnChange = send
        allSaves.OnChange = send
    end
    tab:AddSeparator()
    local m = tab:AddText("Visual swap method")
    local methods = { "Auto", "CacheTemplate", "VisualTemplate" }
    local mc = tab:AddCombo("##method")
    mc.Options = methods
    mc.SelectedIndex = (indexOf(methods, UI.ServerState.Settings.Method or "Auto") or 1) - 1
    mc.OnChange = function() request({ Action = "SetSetting", Key = "Method", Value = methods[mc.SelectedIndex + 1] }) end
    local hide = tab:AddCheckbox("Hide BG3 armour meshes on avatars", UI.ServerState.Settings.HideGameEquipment ~= false)
    hide.OnChange = function() request({ Action = "SetSetting", Key = "HideGameEquipment", Value = hide.Checked }) end
    m.IDContext = "methodlabel"
end

UI.SelectedAvatar = nil

function UI.BuildParts(tab)
    tab:RemoveAllChildren()
    tab:AddText("Link avatar outfit parts (their textures and meshes) to equipment slots.")
    local names, ids = avatarOptions()
    table.remove(names, 1); table.remove(ids, 1)
    if #ids == 0 then tab:AddText("No avatar packs installed."); return end
    UI.SelectedAvatar = UI.SelectedAvatar or ids[1]
    local pick = tab:AddCombo("Avatar")
    pick.Options = names
    pick.SelectedIndex = (indexOf(ids, UI.SelectedAvatar) or 1) - 1
    pick.OnChange = function()
        UI.SelectedAvatar = ids[pick.SelectedIndex + 1]
        UI.BuildParts(tab)
    end
    local avatar = VRA.Avatars[UI.SelectedAvatar]
    if avatar == nil then return end
    if #avatar.OptionalParts == 0 then
        tab:AddText("This avatar has no outfit parts marked as gear-dependent. Mark them in the builder.")
        return
    end
    local rules = (UI.ServerState.Settings.PartRules or {})[avatar.Id] or {}
    local slotNames, slotIds = { "(no slot)" }, { "" }
    for _, s in ipairs(VRA.Slots) do slotNames[#slotNames + 1] = VRA.SlotLabels[s]; slotIds[#slotIds + 1] = s end
    local whenNames = { "Show when slot is equipped", "Show when slot is empty", "Always show", "Never show" }
    local tbl = tab:AddTable("parts", 3)
    for _, part in ipairs(avatar.OptionalParts) do
        local rule = rules[part.Id] or { Slot = part.DefaultSlot, ShowWhen = part.DefaultShowWhen }
        local row = tbl:AddRow()
        row:AddCell():AddText(part.Label or part.Id)
        local slot = row:AddCell():AddCombo("##slot" .. part.Id)
        slot.Options = slotNames
        slot.SelectedIndex = (indexOf(slotIds, rule.Slot or "") or 1) - 1
        local when = row:AddCell():AddCombo("##when" .. part.Id)
        when.Options = whenNames
        when.SelectedIndex = (indexOf(VRA.ShowWhenModes, rule.ShowWhen or "Always") or 3) - 1
        local function send()
            request({ Action = "SetPartRule", Avatar = avatar.Id, Part = part.Id,
                      Slot = slotIds[slot.SelectedIndex + 1], ShowWhen = VRA.ShowWhenModes[when.SelectedIndex + 1] })
        end
        slot.OnChange = send
        when.OnChange = send
    end
end

function UI.BuildFace(tab)
    tab:RemoveAllChildren()
    local fs = VRA.Settings.Face
    local function check(label, key)
        local c = tab:AddCheckbox(label, fs[key] == true)
        c.OnChange = function() fs[key] = c.Checked; VRA.SaveSettings() end
    end
    local function slider(label, key, lo, hi)
        local s = tab:AddSlider(label, fs[key], lo, hi)
        s.OnChange = function() fs[key] = s.Value[1]; VRA.SaveSettings() end
    end
    check("Lip sync from subtitles", "LipSync")
    check("Expressions from dialogue words", "TextMood")
    check("Expressions from combat / health / statuses", "StateMood")
    check("Blinking", "Blink")
    slider("Speaking speed (letters per second)", "CharsPerSecond", 6, 25)
    slider("Mouth strength", "MouthStrength", 0.1, 1.0)
    slider("Expression strength", "MoodStrength", 0.1, 1.0)
    tab:AddText("When a line has no speaker name, move the mouth of:")
    local modes = { "Single", "All", "None" }
    local modeNames = { "The only avatar in the conversation", "Every avatar in the conversation", "Nobody" }
    local mc = tab:AddCombo("##uncertain")
    mc.Options = modeNames
    mc.SelectedIndex = (indexOf(modes, fs.UncertainSpeaker) or 1) - 1
    mc.OnChange = function() fs.UncertainSpeaker = modes[mc.SelectedIndex + 1]; VRA.SaveSettings() end
    tab:AddText("Tip: turn on speaker names for subtitles in the game's Audio settings so the right avatar speaks.")
end

function UI.BuildDiagnostics(tab)
    tab:RemoveAllChildren()
    local row = tab:AddButton("Re-apply all avatars")
    row.OnClick = function() request({ Action = "ReapplyAll" }) end
    local rescan = tab:AddButton("Rescan avatar packs")
    rescan.SameLine = true
    rescan.OnClick = function()
        VRA.ScanAvatars()
        request({ Action = "Refresh" })
    end
    local out = tab:AddText("")
    local meshes = tab:AddButton("List meshes on assigned characters")
    meshes.OnClick = function()
        local lines = {}
        for uuid, _ in pairs(UI.ServerState.Applied) do
            lines[#lines + 1] = uuid .. ":"
            for _, n in ipairs(VRA.Visuals.ListModels(uuid)) do lines[#lines + 1] = "   " .. n end
        end
        out.Label = table.concat(lines, "\n")
    end
    local subs = tab:AddButton("Show on-screen texts (find the subtitle widget)")
    subs.OnClick = function()
        local function run()
            local lines = {}
            for _, r in ipairs(VRA.Subtitles.Collect(false)) do
                if #lines < 60 then
                    lines[#lines + 1] = (r.Dialog and "[dialog] " or "") .. r.Names .. " => " .. r.Text:sub(1, 80)
                end
            end
            out.Label = table.concat(lines, "\n")
        end
        if Ext.UI.Defer then Ext.UI.Defer(run) else run() end
    end
    tab:AddText("Subtitle container name patterns (Lua patterns, comma separated):")
    local pat = tab:AddInputText("##patterns", table.concat(VRA.Subtitles.Patterns, ","))
    pat.OnChange = function()
        local list = {}
        for p in tostring(pat.Text):gmatch("[^,]+") do list[#list + 1] = p end
        if #list > 0 then VRA.Subtitles.Patterns = list; VRA.Subtitles.CachedPaths = nil end
    end
    tab:AddSeparator()
    tab:AddText("Log:")
    tab:AddText(table.concat(VRA.LogLines, "\n"))
end

function UI.Rebuild()
    if UI.Window == nil then return end
    VRA.Try("UI characters", UI.BuildCharacters, UI.Tabs.Characters)
    VRA.Try("UI parts", UI.BuildParts, UI.Tabs.Parts)
    VRA.Try("UI face", UI.BuildFace, UI.Tabs.Face)
    VRA.Try("UI diagnostics", UI.BuildDiagnostics, UI.Tabs.Diagnostics)
end

function UI.Create()
    if UI.Window or Ext.IMGUI == nil then return end
    local w = Ext.IMGUI.NewWindow("VRoid Avatars")
    w.Closeable = true
    w.Open = false
    local bar = w:AddTabBar("vroidtabs")
    UI.Tabs = {
        Characters = bar:AddTabItem("Characters"),
        Parts = bar:AddTabItem("Outfit Parts"),
        Face = bar:AddTabItem("Face"),
        Diagnostics = bar:AddTabItem("Diagnostics"),
    }
    UI.Window = w
    UI.Rebuild()
end

function UI.Toggle()
    UI.Create()
    if UI.Window then
        UI.Window.Open = not UI.Window.Open
        if UI.Window.Open then
            request({ Action = "Refresh" })
            UI.Rebuild()
        end
    end
end
