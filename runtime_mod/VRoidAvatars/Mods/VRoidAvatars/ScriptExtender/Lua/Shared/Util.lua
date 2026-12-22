-- Shared helpers for the VRoid Avatars runtime mod.
-- All files of this mod share one global table (Mods.VRoidAvatars), so the
-- tables declared here are visible from every other script.

VRA = VRA or {}
VRA.ModUUID = "e8cc6df1-1331-4003-8155-d4c91f1290cc"
VRA.Version = "1.7.0"
VRA.LogLines = VRA.LogLines or {}

local function fmt(...)
    local parts = {}
    for i = 1, select("#", ...) do
        local v = select(i, ...)
        parts[#parts + 1] = type(v) == "table" and Ext.Json.Stringify(v, { Beautify = false, MaxDepth = 4, AvoidRecursion = true }) or tostring(v)
    end
    return table.concat(parts, " ")
end

-- The log is also written to a file, so the avatar maker program can show what
-- happened in game: %LOCALAPPDATA%\Larian Studios\Baldur's Gate 3\Script Extender\
-- VRoidAvatars\ServerLog.txt and ClientLog.txt
local flushPending = false
local function logFile()
    local ok, server = pcall(Ext.IsServer)
    return (ok and server) and "VRoidAvatars/ServerLog.txt" or "VRoidAvatars/ClientLog.txt"
end

function VRA.FlushLog()
    flushPending = false
    pcall(Ext.IO.SaveFile, logFile(), table.concat(VRA.LogLines, "\n") .. "\n")
end

local function addLine(line)
    table.insert(VRA.LogLines, line)
    if #VRA.LogLines > 300 then table.remove(VRA.LogLines, 1) end
    if not flushPending then
        flushPending = true
        local ok = pcall(Ext.Timer.WaitFor, 500, VRA.FlushLog)
        if not ok then VRA.FlushLog() end
    end
end

function VRA.Log(...)
    local line = "[VRoidAvatars] " .. fmt(...)
    Ext.Utils.Print(line)
    addLine(line)
end

function VRA.Warn(...)
    local line = "[VRoidAvatars] WARNING: " .. fmt(...)
    Ext.Utils.PrintWarning(line)
    addLine(line)
end

function VRA.Try(label, fn, ...)
    local ok, a, b, c = pcall(fn, ...)
    if not ok then
        VRA.Warn(label .. " failed: " .. tostring(a))
        return false, tostring(a)
    end
    return true, a, b, c
end

function VRA.DeepCopy(v)
    if type(v) ~= "table" then return v end
    local r = {}
    for k, x in pairs(v) do r[k] = VRA.DeepCopy(x) end
    return r
end

function VRA.Clamp(x, lo, hi)
    if x < lo then return lo end
    if x > hi then return hi end
    return x
end

-- Strip the "Name_" prefix that Osiris sometimes puts in front of GUIDs.
function VRA.Guid(s)
    if type(s) ~= "string" then return s end
    local g = s:match("(%x%x%x%x%x%x%x%x%-%x%x%x%x%-%x%x%x%x%-%x%x%x%x%-%x%x%x%x%x%x%x%x%x%x%x%x)$")
    return g or s
end

function VRA.LoadJson(path, context)
    local ok, text = pcall(Ext.IO.LoadFile, path, context)
    if not ok or text == nil or text == "" then return nil end
    local ok2, data = pcall(Ext.Json.Parse, text)
    if not ok2 then
        VRA.Warn("Invalid JSON in " .. path .. ": " .. tostring(data))
        return nil
    end
    return data
end

function VRA.SaveJson(path, data)
    return pcall(Ext.IO.SaveFile, path, Ext.Json.Stringify(data, { Beautify = true }))
end

-- Equipment slots that can drive avatar parts (Osiris slot names).
VRA.Slots = {
    "Helmet", "Breast", "Cloak", "Gloves", "Boots", "Underwear", "Amulet",
    "Ring", "Ring2", "VanityBody", "VanityBoots",
    "MeleeMainHand", "MeleeOffHand", "RangedMainHand", "RangedOffHand",
}
VRA.SlotLabels = {
    Helmet = "Head (Helmet)", Breast = "Body Armour", Cloak = "Cloak", Gloves = "Hands (Gloves)",
    Boots = "Feet (Boots)", Underwear = "Underwear", Amulet = "Amulet", Ring = "Ring 1", Ring2 = "Ring 2",
    VanityBody = "Camp Clothes", VanityBoots = "Camp Shoes", MeleeMainHand = "Melee Main Hand",
    MeleeOffHand = "Melee Off Hand", RangedMainHand = "Ranged Main Hand", RangedOffHand = "Ranged Off Hand",
}
VRA.ShowWhenModes = { "Equipped", "Empty", "Always", "Never" }

-- Bit helpers usable on Lua 5.3+ integers without the bit library.
function VRA.BitSet(mask, index) return mask | (1 << index) end
function VRA.BitTest(mask, index) return (mask & (1 << index)) ~= 0 end

-- Decide whether one optional avatar part is visible.
-- rule = { Slot = "Breast", ShowWhen = "Equipped" }, equipped = { Breast = true, ... }
function VRA.PartVisible(rule, equipped)
    local mode = rule.ShowWhen or "Always"
    if mode == "Always" then return true end
    if mode == "Never" then return false end
    local has = rule.Slot ~= nil and rule.Slot ~= "" and equipped[rule.Slot] == true
    if mode == "Equipped" then return has end
    return not has -- "Empty"
end

-- Combine the part rules into the bitmask used to pick a pre-built visual combination.
function VRA.ComputeMask(avatar, rules, equipped)
    local mask = 0
    for i, part in ipairs(avatar.OptionalParts or {}) do
        local rule = rules[part.Id] or { Slot = part.DefaultSlot, ShowWhen = part.DefaultShowWhen }
        if VRA.PartVisible(rule, equipped) then
            mask = VRA.BitSet(mask, i - 1)
        end
    end
    return mask
end
