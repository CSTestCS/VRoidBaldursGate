-- Small wrapper over the Script Extender networking APIs. Uses NetChannels on
-- current Script Extender builds and falls back to legacy NetMessages otherwise.

VRA.Net = VRA.Net or {}
local channels = {}
local useChannels = Ext.Net ~= nil and Ext.Net.CreateChannel ~= nil
local prefix = "VRoidAvatars_"

local function channel(name)
    if not useChannels then return nil end
    if channels[name] == nil then
        local ok, ch = pcall(Ext.Net.CreateChannel, VRA.ModUUID, name)
        if ok and ch then channels[name] = ch else useChannels = false end
    end
    return channels[name]
end

function VRA.Net.On(name, handler)
    local ch = channel(name)
    if ch then
        ch:SetHandler(function(data, user) handler(data, user) end)
    else
        Ext.RegisterNetListener(prefix .. name, function(_, payload, user)
            local ok, data = pcall(Ext.Json.Parse, payload)
            if ok then handler(data, user) end
        end)
    end
end

function VRA.Net.ToServer(name, data)
    local ch = channel(name)
    if ch then ch:SendToServer(data) else Ext.ClientNet.PostMessageToServer(prefix .. name, Ext.Json.Stringify(data)) end
end

function VRA.Net.Broadcast(name, data)
    local ch = channel(name)
    if ch then ch:Broadcast(data) else Ext.ServerNet.BroadcastMessage(prefix .. name, Ext.Json.Stringify(data)) end
end
