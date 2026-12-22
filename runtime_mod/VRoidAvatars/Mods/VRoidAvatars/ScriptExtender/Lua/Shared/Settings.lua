-- Persistent settings, stored in
--   %LOCALAPPDATA%\Larian Studios\Baldur's Gate 3\Script Extender\VRoidAvatars\Settings.json
-- Server-side values (assignments, part rules, apply method) are authoritative and
-- are pushed to clients; face settings are used by the client that renders the face.

VRA.SettingsPath = "VRoidAvatars/Settings.json"   -- written by the server (host)
VRA.FaceSettingsPath = "VRoidAvatars/Face.json"   -- written by the client

VRA.DefaultSettings = {
    Method = "Auto",              -- Auto | Appearance (the only method since 1.8)
    HideGameEquipment = true,     -- hide BG3 armour meshes on avatars (their outfit comes from the avatar)
    GlobalAssignments = {},       -- [character uuid] = avatar id; applied in every save
    PartRules = {},               -- [avatar id][part id] = { Slot = "Breast", ShowWhen = "Equipped" }
    ToggleKey = "F10",
    Face = {
        LipSync = true,
        CharsPerSecond = 14.0,    -- speaking speed used to time visemes from subtitles
        MouthStrength = 0.85,
        TextMood = true,          -- pick expressions from the words of each line
        StateMood = true,         -- expressions from combat, health, statuses
        MoodStrength = 0.7,
        Blink = true,
        UncertainSpeaker = "Single", -- when the speaker cannot be identified: Single | All | None
    },
}

local function merge(dst, src)
    for k, v in pairs(src) do
        if type(v) == "table" and type(dst[k]) == "table" and #v == 0 and next(v) ~= nil then
            merge(dst[k], v)
        elseif dst[k] == nil then
            dst[k] = VRA.DeepCopy(v)
        end
    end
    return dst
end

function VRA.LoadSettings()
    local data = VRA.LoadJson(VRA.SettingsPath) or {}
    data.Face = VRA.LoadJson(VRA.FaceSettingsPath) or {}
    VRA.Settings = merge(data, VRA.DefaultSettings)
    merge(VRA.Settings.Face, VRA.DefaultSettings.Face)
    return VRA.Settings
end

-- Each context only writes the part it owns, so server and client never
-- overwrite each other's changes when they run in the same game.
function VRA.SaveSettings()
    if VRA.Settings == nil then return end
    if Ext.IsServer() then
        local copy = {}
        for k, v in pairs(VRA.Settings) do if k ~= "Face" then copy[k] = v end end
        VRA.SaveJson(VRA.SettingsPath, copy)
    else
        VRA.SaveJson(VRA.FaceSettingsPath, VRA.Settings.Face)
    end
end

function VRA.GetPartRules(avatarId)
    local s = VRA.Settings or VRA.LoadSettings()
    s.PartRules[avatarId] = s.PartRules[avatarId] or {}
    return s.PartRules[avatarId]
end

VRA.LoadSettings()
