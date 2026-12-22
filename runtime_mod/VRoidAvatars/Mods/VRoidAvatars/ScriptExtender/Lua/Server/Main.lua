-- Server entry point: assignments, equipment tracking, state for the face system.

VRA.Server = VRA.Server or {}
local S = VRA.Server

-- Per-save assignments live in a mod variable so they are stored in the save file.
Ext.Vars.RegisterModVariable(VRA.ModUUID, "Assignments", { Server = true, Client = false, SyncToClient = false })

local function saveAssignments()
    local vars = Ext.Vars.GetModVariables(VRA.ModUUID)
    return vars.Assignments or {}
end

local function setSaveAssignment(uuid, avatarId)
    local vars = Ext.Vars.GetModVariables(VRA.ModUUID)
    local a = vars.Assignments or {}
    a[uuid] = avatarId
    vars.Assignments = a -- reassign the whole table so the change is persisted
end

-- "@Tav" in the assignments means the player's own character(s): the main
-- characters (DB_Avatars) that are not origin characters.
S.PlayerKey = "@Tav"

local function dbHas(db, uuid)
    local found = false
    pcall(function()
        for _, row in ipairs(db:Get(nil)) do
            if VRA.Guid(row[1]) == uuid then found = true end
        end
    end)
    return found
end

-- Origins whose character is the player's own creation (custom Tav, The Dark Urge).
local OWN_ORIGINS = { Generic = true, DarkUrge = true, Custom = true }

-- Returns isOwn, explanation. Uses the character's Origin component ("Generic" for a
-- custom Tav, "ShadowHeart" for Shadowheart, ...) and the Avatar tag that main
-- characters carry; Osiris databases are only a fallback.
function S.IsPlayersOwnCharacter(uuid)
    local e = Ext.Entity.Get(uuid)
    local origin, isAvatar
    if e then
        pcall(function() if e.Origin then origin = tostring(e.Origin.Origin) end end)
        pcall(function() isAvatar = e.Avatar ~= nil end)
    end
    if isAvatar == nil or isAvatar == false then
        if dbHas(Osi.DB_Avatars, uuid) then isAvatar = true end
    end
    if origin ~= nil and origin ~= "" then
        if not OWN_ORIGINS[origin] then return false, "origin " .. origin end
        if isAvatar then return true, "main character, origin " .. origin end
        -- origin "Generic" but not a main character: a hireling, unless nothing marks main characters
        return false, "origin " .. origin .. ", not a main character"
    end
    if isAvatar and not dbHas(Osi.DB_Origins, uuid) then return true, "main character" end
    return false, "not a main character"
end

-- Effective assignment: per-save choice first, then the "every save" default.
function S.GetAssignment(uuid)
    local a = saveAssignments()[uuid]
    if a == "" then return nil end -- explicitly cleared in this save
    if a ~= nil then return a end
    local g = VRA.Settings.GlobalAssignments[uuid]
    if g ~= nil then return g end
    if VRA.Settings.GlobalAssignments[S.PlayerKey] and (S.IsPlayersOwnCharacter(uuid)) then
        return VRA.Settings.GlobalAssignments[S.PlayerKey]
    end
    return nil
end

local function displayName(uuid)
    local ok, name = pcall(function()
        local handle = Osi.GetDisplayName(uuid)
        return handle and Ext.Loca.GetTranslatedString(handle) or nil
    end)
    if ok and name and name ~= "" then return name end
    return uuid:sub(1, 8)
end

-- Characters offered in the UI: the party (players, summons excluded) plus anyone
-- who already has an avatar.
function S.ListCharacters()
    local seen, list = {}, {}
    local function add(uuid, kind)
        uuid = VRA.Guid(uuid)
        if uuid == nil or seen[uuid] then return end
        seen[uuid] = true
        list[#list + 1] = { Uuid = uuid, Name = displayName(uuid), Kind = kind, Avatar = S.GetAssignment(uuid),
                            Global = VRA.Settings.GlobalAssignments[uuid] ~= nil }
    end
    pcall(function()
        for _, row in ipairs(Osi.DB_Players:Get(nil)) do add(row[1], "Party") end
    end)
    pcall(function()
        for _, row in ipairs(Osi.DB_Origins:Get(nil)) do add(row[1], "Origin") end
    end)
    for uuid, _ in pairs(VRA.Settings.GlobalAssignments) do
        if uuid:sub(1, 1) ~= "@" then add(uuid, "Assigned") end
    end
    for uuid, _ in pairs(saveAssignments()) do add(uuid, "Assigned") end
    table.sort(list, function(a, b) return a.Name < b.Name end)
    return list
end

function S.ApplyAll(report)
    local chars = S.ListCharacters()
    local wantOwn = VRA.Settings.GlobalAssignments[S.PlayerKey]
    local foundOwn, problems = false, {}
    if report then
        local n = 0
        for k, v in pairs(VRA.Settings.GlobalAssignments) do n = n + 1; VRA.Log("Assignment (every save): " .. k .. " -> " .. tostring(v)) end
        if n == 0 then VRA.Log("No avatar is assigned to anyone yet (choose one in the avatar maker or with F10)") end
        VRA.Log(#VRA.AvatarOrder .. " avatar pack(s) installed: " .. table.concat(VRA.AvatarOrder, ", "))
    end
    for _, c in ipairs(chars) do
        if report then
            local own, why = S.IsPlayersOwnCharacter(c.Uuid)
            VRA.Log("Character " .. c.Name .. " (" .. c.Uuid .. "): " .. why .. (own and " = your own character" or "")
                    .. "; avatar: " .. tostring(c.Avatar or "none"))
            if own then foundOwn = true end
        end
        if c.Avatar then
            if Ext.Entity.Get(c.Uuid) then
                local ok, msg = VRA.Apply.Character(c.Uuid, c.Avatar)
                if not ok then problems[#problems + 1] = c.Name .. ": " .. tostring(msg) end
            end
        elseif VRA.Applied[c.Uuid] then
            VRA.Apply.Revert(c.Uuid)
        end
    end
    if report and wantOwn and not foundOwn then
        problems[#problems + 1] = "your own character could not be identified"
        VRA.Warn("An avatar is assigned to your own character, but none of the party was recognised as it")
    end
    S.BroadcastState()
    return problems
end

-- Tell the player on screen when an avatar could not be applied.
function S.Notify(text)
    VRA.Warn(text)
    pcall(function()
        for _, row in ipairs(Osi.DB_Players:Get(nil)) do
            Osi.OpenMessageBox(row[1], text)
            break
        end
    end)
end

function S.BroadcastState()
    local applied = {}
    for uuid, st in pairs(VRA.Applied) do
        applied[uuid] = { Avatar = st.Avatar, Mask = st.Mask, Method = st.Method, Verified = st.Verified }
    end
    VRA.Net.Broadcast("State", {
        Characters = S.ListCharacters(),
        Applied = applied,
        Settings = { Method = VRA.Settings.Method, HideGameEquipment = VRA.Settings.HideGameEquipment,
                     PartRules = VRA.Settings.PartRules },
    })
end

-- Ask clients whether the avatar meshes are visible, then fall back if not.
function S.RequestVerify(uuid, state)
    local token = state.Token
    state.Verified = nil
    Ext.Timer.WaitFor(2500, function()
        local st = VRA.Applied[uuid]
        if st and st.Token == token then
            local av = VRA.GetAvatar(st.Avatar) or {}
            local combo = av.Combos and av.Combos[tostring(st.Mask or 0)] or {}
            VRA.Net.Broadcast("Verify", { Uuid = uuid, Token = token, Prefix = av.ModelPrefix,
                CharacterVisual = combo.CharacterVisual, Folder = "VRoidAvatar_" .. tostring(st.Avatar) })
        end
    end)
end

VRA.Net.On("VerifyResult", function(data)
    local st = VRA.Applied[data.Uuid]
    if st == nil or st.Token ~= data.Token or st.Verified ~= nil then return end
    st.Verified = data.Ok == true
    if data.Detail then VRA.Log("Avatar resources on " .. data.Uuid .. ": " .. tostring(data.Detail)) end
    if st.Verified then
        VRA.Log("Avatar verified on " .. data.Uuid .. " (" .. st.Method .. ")")
        VRA.Apply.RememberMethod(data.Uuid, st.Method)
    elseif VRA.Settings.Method == "Auto" then
        VRA.Warn("Avatar not visible on " .. data.Uuid .. " after " .. st.Method .. "; trying the next method")
        VRA.Apply.TryNextMethod(data.Uuid)
    end
    S.BroadcastState()
end)

VRA.Net.On("Request", function(data)
    local action = data.Action
    if action == "Refresh" then
        VRA.ScanAvatars()
    elseif action == "Assign" then
        local uuid = VRA.Guid(data.Uuid)
        setSaveAssignment(uuid, data.Avatar or "")
        if data.AllSaves then
            VRA.Settings.GlobalAssignments[uuid] = data.Avatar
        elseif data.Avatar == nil then
            VRA.Settings.GlobalAssignments[uuid] = nil
        end
        VRA.SaveSettings()
        if data.Avatar then VRA.Apply.Character(uuid, data.Avatar) else VRA.Apply.Revert(uuid) end
    elseif action == "SetPartRule" then
        local rules = VRA.GetPartRules(data.Avatar)
        rules[data.Part] = { Slot = data.Slot, ShowWhen = data.ShowWhen }
        VRA.SaveSettings()
        for uuid, st in pairs(VRA.Applied) do
            if st.Avatar == data.Avatar then VRA.Apply.Character(uuid, st.Avatar) end
        end
    elseif action == "SetSetting" then
        if data.Key == "Method" or data.Key == "HideGameEquipment" then
            VRA.Settings[data.Key] = data.Value
            VRA.SaveSettings()
            S.ApplyAll()
        end
    elseif action == "ReapplyAll" then
        S.ApplyAll()
    end
    S.BroadcastState()
end)

-- Equipment changes switch outfit parts on and off.
local pending = {}
local function equipmentChanged(character)
    local uuid = VRA.Guid(character)
    local st = VRA.Applied[uuid]
    if st == nil or pending[uuid] then return end
    pending[uuid] = true
    -- Debounce: swapping a whole armour set fires several events in a row.
    Ext.Timer.WaitFor(300, function()
        pending[uuid] = nil
        local cur = VRA.Applied[uuid]
        if cur == nil then return end
        local avatar = VRA.GetAvatar(cur.Avatar)
        if avatar == nil then return end
        local mask = VRA.ComputeMask(avatar, VRA.GetPartRules(cur.Avatar), VRA.Apply.GetEquipped(uuid))
        local _, used = VRA.FindCombo(avatar, mask)
        if used ~= cur.Mask then
            VRA.Apply.Character(uuid, cur.Avatar)
            S.BroadcastState()
        end
    end)
end

Ext.Osiris.RegisterListener("Equipped", 2, "after", function(_item, character) equipmentChanged(character) end)
Ext.Osiris.RegisterListener("Unequipped", 2, "after", function(_item, character) equipmentChanged(character) end)

-- Dialogue participation, used by the client to decide whose mouth moves.
S.InDialog = {}
local function dialogChanged()
    VRA.Net.Broadcast("Dialog", { InDialog = S.InDialog })
end
pcall(function()
    Ext.Osiris.RegisterListener("DialogActorJoined", 4, "after", function(_dialog, instance, actor, _speakerIndex)
        S.InDialog[VRA.Guid(actor)] = instance
        dialogChanged()
    end)
    Ext.Osiris.RegisterListener("DialogActorLeft", 4, "after", function(_dialog, _instance, actor, _ended)
        S.InDialog[VRA.Guid(actor)] = nil
        dialogChanged()
    end)
    Ext.Osiris.RegisterListener("DialogEnded", 2, "after", function(_dialog, instance)
        for k, v in pairs(S.InDialog) do if v == instance then S.InDialog[k] = nil end end
        dialogChanged()
    end)
end)

-- Character state for mood expressions, sent once per second.
local MOOD_STATUSES = {
    FRIGHTENED = "Fear", SG_Frightened = "Fear", RAGE = "Angry", SG_Rage = "Angry",
    CHARMED = "Happy", SG_Charmed = "Happy", SLEEPING = "Sleep", SG_Sleeping = "Sleep",
    DOWNED = "Down", SG_Unconscious = "Down", POISONED = "Pain", SG_Poisoned = "Pain",
    BURNING = "Pain", BLINDED = "Sleep", SG_Blinded = "Sleep", HASTE = "Happy", BLESS = "Happy",
}

local function characterMood(uuid)
    local m = {}
    local ok = pcall(function()
        m.Combat = Osi.IsInCombat(uuid) == 1
        m.Hp = (Osi.GetHitpointsPercentage(uuid) or 100) / 100
        m.Dead = Osi.IsDead(uuid) == 1
        for status, mood in pairs(MOOD_STATUSES) do
            if Osi.HasActiveStatus(uuid, status) == 1 then m[mood] = true end
        end
    end)
    return ok and m or nil
end

local moodTimer = 0
Ext.Events.Tick:Subscribe(function(e)
    moodTimer = moodTimer + (e.Time and e.Time.DeltaTime or 0.033)
    if moodTimer < 1.0 then return end
    moodTimer = 0
    if next(VRA.Applied) == nil then return end
    local moods = {}
    for uuid, _ in pairs(VRA.Applied) do moods[uuid] = characterMood(uuid) end
    VRA.Net.Broadcast("Mood", { Moods = moods })
end)

-- (Re)apply everything once the level is running, and on every load. Before that,
-- anyone showing an avatar they were not given gets their own look back.
local function onLevelStart()
    VRA.Log("Level started; loading settings")
    VRA.LoadSettings()
    VRA.ScanAvatars()
    VRA.Applied = {}
    Ext.Timer.WaitFor(1500, function()
        VRA.Log("VRoid Avatars " .. VRA.Version .. " running; applying avatars")
        pcall(VRA.Apply.UndoAllLegacy)
        VRA.Apply.Repair(function(uuid) return S.GetAssignment(uuid) ~= nil end)
        local problems = S.ApplyAll(true)
        if #problems > 0 then
            S.Notify("VRoid Avatars: " .. table.concat(problems, "; ")
                     .. ". Press F10 > Characters to choose the avatar's character, or see the avatar maker's game log.")
        end
    end)
end
Ext.Osiris.RegisterListener("LevelGameplayStarted", 2, "after", function() onLevelStart() end)
Ext.Events.ResetCompleted:Subscribe(function() onLevelStart() end)

-- Console helpers:  !vroid list | !vroid apply <uuid> <avatarId> | !vroid clear <uuid>
Ext.RegisterConsoleCommand("vroid", function(_cmd, sub, a, b)
    if sub == "list" then
        for _, id in ipairs(VRA.AvatarOrder) do VRA.Log("avatar", id, VRA.Avatars[id].Name) end
        for _, c in ipairs(S.ListCharacters()) do VRA.Log("character", c.Uuid, c.Name, c.Avatar or "-") end
    elseif sub == "apply" and a and b then
        setSaveAssignment(VRA.Guid(a), b)
        VRA.Log(VRA.Apply.Character(a, b))
    elseif sub == "clear" and a then
        setSaveAssignment(VRA.Guid(a), "")
        VRA.Apply.Revert(a)
    end
    S.BroadcastState()
end)
