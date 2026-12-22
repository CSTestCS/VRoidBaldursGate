-- Client entry point: receives server state, verifies avatars, runs the face loop.

local UI, F = VRA.UI, VRA.Face

local function displayNames(characters)
    for _, c in ipairs(characters or {}) do F.Names[c.Uuid] = c.Name end
end

VRA.Net.On("State", function(data)
    local previous = UI.ServerState.Applied or {}
    UI.ServerState = data
    UI.ServerState.Applied = data.Applied or {}
    UI.ServerState.Settings = data.Settings or { PartRules = {} }
    displayNames(data.Characters)
    -- reset faces of characters whose avatar changed or was removed
    for uuid, info in pairs(previous) do
        local now = UI.ServerState.Applied[uuid]
        if now == nil or now.Avatar ~= info.Avatar or now.Mask ~= info.Mask then
            F.Reset(uuid, VRA.GetAvatar(info.Avatar))
        end
    end
    if next(VRA.Avatars) == nil then VRA.ScanAvatars() end
    if UI.Window and UI.Window.Open then UI.Rebuild() end
end)

VRA.Net.On("Mood", function(data) F.Moods = data.Moods or {} end)
VRA.Net.On("Dialog", function(data) F.InDialog = data.InDialog or {} end)

-- Server asks: did the avatar's meshes appear on this character?
VRA.Net.On("Verify", function(data)
    local attempts = 0
    local function check()
        attempts = attempts + 1
        VRA.Visuals.ForgetCache(data.Uuid)
        local found = #VRA.Visuals.FindRenderables(data.Uuid, data.Prefix) > 0
        if found or attempts >= 4 then
            VRA.Net.ToServer("VerifyResult", { Uuid = data.Uuid, Token = data.Token, Ok = found,
                Detail = (not found) and VRA.Visuals.ResourceReport(data.CharacterVisual, data.Folder, data.Uuid) or nil })
        else
            Ext.Timer.WaitFor(1000, check) -- visuals load asynchronously
        end
    end
    check()
end)

VRA.Subtitles.OnLine(function(line, nearby)
    F.OnLine(line, nearby, UI.ServerState.Applied or {})
end)

local subtitleTimer = 0
local hideTimer = 0
Ext.Events.Tick:Subscribe(function(e)
    local dt = (e.Time and e.Time.DeltaTime) or 0.033
    if dt <= 0 or dt > 0.5 then dt = 0.033 end
    local applied = UI.ServerState.Applied or {}
    if next(applied) == nil then
        for uuid in pairs(VRA.Visuals.Hidden) do VRA.Visuals.ShowOriginal(uuid) end
        return
    end

    subtitleTimer = subtitleTimer + dt
    if VRA.Settings.Face.LipSync or VRA.Settings.Face.TextMood then
        -- poll quickly during conversations, slowly otherwise (catches banter/cutscenes)
        local busy = next(F.InDialog) ~= nil or VRA.Subtitles.LastText ~= ""
        if subtitleTimer >= (busy and 0.12 or 0.6) then
            subtitleTimer = 0
            local now = Ext.Utils.MonotonicTime()
            if Ext.UI.Defer then
                Ext.UI.Defer(function() pcall(VRA.Subtitles.Poll, now) end)
            else
                pcall(VRA.Subtitles.Poll, now)
            end
        end
    end

    hideTimer = hideTimer + dt
    if hideTimer >= 0.25 then  -- gear changes create new visuals; keep them hidden
        hideTimer = 0
        for uuid in pairs(VRA.Visuals.Hidden) do
            if applied[uuid] == nil then VRA.Visuals.ShowOriginal(uuid) end
        end
        for uuid, info in pairs(applied) do
            local avatar = VRA.GetAvatar(info.AvatarId or info.Avatar)
            if avatar and avatar.Visuals then
                local ours = {}
                for _, id in ipairs(avatar.Visuals) do ours[id] = true end
                local ok, err = pcall(VRA.Visuals.HideOriginal, uuid, ours)
                if not ok and not info.HideWarned then
                    info.HideWarned = true
                    VRA.Warn("Could not hide the original meshes: " .. tostring(err))
                end
            end
        end
    end

    for uuid, info in pairs(applied) do
        local avatar = VRA.GetAvatar(info.Avatar)
        if avatar and avatar.Expressions and next(avatar.Expressions) ~= nil then
            local ok, err = pcall(F.Update, uuid, avatar, dt)
            if not ok then
                VRA.Warn("Face update failed: " .. tostring(err))
                info.AvatarId = info.AvatarId or info.Avatar
                info.Avatar = nil -- stop retrying every frame
            end
        end
    end
end)

Ext.Events.KeyInput:Subscribe(function(e)
    if e.Pressed and not e.Repeat and tostring(e.Key) == (VRA.Settings.ToggleKey or "F10") then
        UI.Toggle()
    end
end)

Ext.Events.SessionLoaded:Subscribe(function()
    VRA.LoadSettings()
    VRA.ScanAvatars()
end)
