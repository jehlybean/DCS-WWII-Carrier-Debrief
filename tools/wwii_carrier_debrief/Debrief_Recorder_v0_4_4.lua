-- Debrief Recorder v0.4.4 (WWII carrier debrief for DCSServerBot)
-- Records the flight for the trap sheet. It does not grade; grading comes from
-- GTFreeFlyer's WWII Carrier Recovery script when that is in the mission.
-- v0.4.4: KIN adds gear, flaps and hook positions (DCS animation values, 0 = up, 1 = down/full),
--         read from the same animation arguments GTFreeFlyer's script uses for the Corsair.
-- v0.4.3: renamed from WWII_Carrier_Recovery_v0_4_2.lua; corrected LOADED description in dcs.log (no change to what is recorded).
-- v0.4.2: records the whole circuit (initial, break, downwind, approach): 6 km start, 10 min limit.
-- v0.4.2: KIN adds wind at the aircraft (airspeed on the trap sheet) and pitch/bank;
--         records the F4U-1D Mk.IV (F4U-1D_CW) as well as the F4U-1D.
-- Mission-sandbox-safe: env.info transport; no io/lfs/os/net dependencies.
-- Backward compatible with the v2.1 worker: START/SAMPLE/EVENT/END unchanged.
-- KIN telemetry is understood by v2.3 worker; historical format preserved.
-- No wire identification or LSO grade is inferred.
local CFG = {
    sample_seconds = 0.5,
    start_radius_m = 6000,      -- v0.4.2: wide enough to catch the initial and the break
    max_seconds = 600,          -- v0.4.2: a full circuit, extended downwind or a wave-off and second pass
    landed_delay_s = 4,
    deck_fwd_min = -130,
    deck_fwd_max = 154,
    deck_right_min = -26,
    deck_right_max = 24,
    stable_alt_min = 17,
    stable_alt_max = 27,
    airborne_alt_min = 35,
    stable_speed_mps = 2,
    stable_delay_s = 6,
    -- Require a genuine departure and subsequent inbound leg to rearm.
    rearm_depart_m = 750,
    rearm_min_height_m = 45,
    rearm_inbound_gain_m = 150,
    inbound_speed_mps = 3,
    aircraft_types = { ['F4U-1D'] = true, ['F4U-1D_CW'] = true },
    -- v0.4.4: animation arguments for gear (left, right), flaps (two panels) and hook, per type.
    config_args = {
        ['F4U-1D']    = { gear = {5, 3}, flaps = {9, 10}, hook = 25 },
        ['F4U-1D_CW'] = { gear = {5, 3}, flaps = {9, 10}, hook = 25 },
    },
    carrier_terms = { 'essex', 'carrier', 'cv-', 'cve-' }
}

local active, blocked, candidates, serial = {}, {}, {}, 0
-- This is a BEST-EFFORT session token. The v2.1 worker remains the
-- authoritative collision defense if DCS repeats PRNG state after restart.
-- Do not reseed Lua's global PRNG; other mission scripts may share it.
local session = tostring(math.floor(timer.getAbsTime() * 10)) .. '_' ..
                string.format('%06d', math.random(0, 999999))

local function log(s) env.info('WWII_DEBRIEF|' .. s) end
local function safe(s) return tostring(s or ''):gsub('[|\r\n]', '_') end
local function num(n) return string.format('%.4f', n or 0) end
local function isvalid(o)
    if not o then return false end
    local ok, exists = pcall(function() return o:isExist() end)
    return ok and exists == true
end
local function unit_id(u)
    local ok, id = pcall(function() return u:getID() end)
    if ok then return id end
    return nil
end
-- A respawn can reuse the exact same unit name while replacing the unit object.
-- Never splice the new aircraft's samples or landing events into an old flight.
local function identity_changed(t, u)
    local current_id = unit_id(u)
    return t.unit_id ~= nil and current_id ~= nil and t.unit_id ~= current_id
end
local function is_airborne(u, p, cp)
    local ok, airborne = pcall(function() return u:inAir() end)
    if ok and airborne == true then return true end
    -- Fallback when the air-state API is unavailable or delayed.
    return p and cp and (p.y - cp.y) >= CFG.airborne_alt_min
end
local function horizontal_dist(a, b)
    local dx, dz = a.x - b.x, a.z - b.z
    return math.sqrt(dx*dx + dz*dz)
end
local function candidate_carrier(u)
    local name = (u:getName() or ''):lower()
    local typename = (u:getTypeName() or ''):lower()
    for _, term in ipairs(CFG.carrier_terms) do
        if name:find(term, 1, true) or typename:find(term, 1, true) then
            return true
        end
    end
    return false
end
local function closest_carrier(unit)
    local p = unit:getPoint()
    if not p then return nil, nil end
    local best, distance
    for _, side in ipairs({ coalition.side.BLUE, coalition.side.RED, coalition.side.NEUTRAL }) do
        for _, group in ipairs(coalition.getGroups(side, Group.Category.SHIP) or {}) do
            for _, ship in ipairs(group:getUnits() or {}) do
                if isvalid(ship) and candidate_carrier(ship) then
                    local cp = ship:getPoint()
                    if cp then
                        local d = horizontal_dist(p, cp)
                        if not distance or d < distance then best, distance = ship, d end
                    end
                end
            end
        end
    end
    return best, distance
end
local function start_track(u, ship)
    local name, shipname = u:getName(), ship:getName()
    if not name or not shipname or active[name] then return end
    serial = serial + 1
    local id = 'v04_' .. session .. '_' .. tostring(math.floor(timer.getAbsTime()*10)) .. '_' .. tostring(serial)
    local t = {
        id = id, unitname = name, unit_id = unit_id(u), shipname = shipname,
        started = timer.getTime(), landed_at = nil, touch_at = nil,
        was_airborne = false, near_deck = false,
        deck_still_since = nil, last_sample = nil, count = 0
    }
    active[name] = t
    candidates[name] = nil
    log('START|' .. safe(id) .. '|' .. safe(u:getPlayerName()) .. '|' ..
        safe(name) .. '|' .. safe(u:getTypeName()) .. '|' .. safe(shipname))
end
local function end_track(name, reason)
    local t = active[name]
    if not t then return end
    log('END|' .. t.id .. '|' .. safe(reason) .. '|' .. tostring(t.count))
    active[name] = nil
    candidates[name] = nil
    -- Suppress immediate rerecording of a Corsair still on the deck.
    blocked[name] = { unit_id = t.unit_id, shipname = t.shipname, phase = 'depart', farthest = 0 }
end

-- Called for a player Corsair not currently being recorded.
-- It will begin a track on the inbound leg, not while taxiing or departing.
local function consider_start(u, ship, dist)
    local name = u:getName()
    if not name or active[name] then return end
    local p, cp = u:getPoint(), ship:getPoint()
    if not p or not cp then return end
    local uid = unit_id(u)
    local airborne = is_airborne(u, p, cp)
    local now = timer.getTime()
    local guard = blocked[name]
    if guard and guard.unit_id and uid and guard.unit_id ~= uid then
        -- A new unit object reused the old mission unit name (respawn).
        blocked[name] = nil
        guard = nil
    end
    if guard then
        if not airborne then
            candidates[name] = nil
            return
        end
        if guard.phase == 'depart' then
            if dist >= CFG.rearm_depart_m and p.y-cp.y >= CFG.rearm_min_height_m then
                guard.phase = 'inbound'
                guard.farthest = dist
            end
            return
        end
        if dist > guard.farthest then guard.farthest = dist end
        if guard.farthest - dist < CFG.rearm_inbound_gain_m then return end
        -- Departure followed by a measurable inbound leg: tracking rearmed.
        blocked[name] = nil
    end
    if not airborne or dist > CFG.start_radius_m then
        candidates[name] = nil
        return
    end
    local old = candidates[name]
    candidates[name] = {time = now, dist = dist, shipname = ship:getName(), unit_id = uid}
    if not old or old.shipname ~= ship:getName() or (old.unit_id and uid and old.unit_id ~= uid) then
        return
    end
    local dt = now - old.time
    if dt > 0.01 and (old.dist - dist) / dt >= CFG.inbound_speed_mps then
        start_track(u, ship)
    end
end
local function scan()
    for _, side in ipairs({ coalition.side.BLUE, coalition.side.RED }) do
        for _, group in ipairs(coalition.getGroups(side, Group.Category.AIRPLANE) or {}) do
            for _, u in ipairs(group:getUnits() or {}) do
                if isvalid(u) and u:getPlayerName() and CFG.aircraft_types[u:getTypeName()] then
                    local ship, dist = closest_carrier(u)
                    if ship and dist then consider_start(u, ship, dist) end
                end
            end
        end
    end
end
local function observe_deck(t, u, p, cp, pose)
    local now = timer.getTime()
    local dx, dz = p.x - cp.x, p.z - cp.z
    local fore = dx * pose.x.x + dz * pose.x.z
    local right = dx * pose.z.x + dz * pose.z.z
    local height = p.y - cp.y
    local within = fore >= CFG.deck_fwd_min and fore <= CFG.deck_fwd_max and
        right >= CFG.deck_right_min and right <= CFG.deck_right_max
    if height >= CFG.airborne_alt_min or is_airborne(u, p, cp) then t.was_airborne = true end
    t.near_deck = within and height >= 14 and height <= 40
    local still = false
    if t.was_airborne and t.last_sample and within and
        height >= CFG.stable_alt_min and height <= CFG.stable_alt_max then
        local prev = t.last_sample
        local dt = now - prev.t
        if dt > 0.01 then
            local rel_dx = (p.x-prev.px) - (cp.x-prev.cx)
            local rel_dz = (p.z-prev.pz) - (cp.z-prev.cz)
            still = math.sqrt(rel_dx*rel_dx + rel_dz*rel_dz) / dt <= CFG.stable_speed_mps
        end
    end
    if still then
        if not t.deck_still_since then t.deck_still_since = now end
    else
        t.deck_still_since = nil
    end
    t.last_sample = {t=now,px=p.x,pz=p.z,cx=cp.x,cz=cp.z}
end
local function log_kinematics(t, u, ship, elapsed)
    -- World-frame velocity components are m/s; these are NOT indicated airspeed.
    local ok_u, v = pcall(function() return u:getVelocity() end)
    local ok_s, sv = pcall(function() return ship:getVelocity() end)
    if not ok_u or not v or not v.x or not v.y or not v.z then return end
    if not ok_s or not sv or not sv.x or not sv.y or not sv.z then return end
    local fields = {
        'KIN', t.id, num(elapsed),
        num(v.x), num(v.y), num(v.z),
        num(sv.x), num(sv.y), num(sv.z)
    }
    -- v0.4.2 extension: wind at the aircraft and attitude. If either is
    -- unavailable the legacy 9-field record is logged unchanged.
    local ok_p, pos = pcall(function() return u:getPosition() end)
    local ok_w, w = false, nil
    if ok_p and pos and pos.p then
        ok_w, w = pcall(function() return atmosphere.getWind(pos.p) end)
    end
    if ok_w and w and w.x and w.y and w.z and pos.x and pos.y and pos.z then
        local fy = math.max(-1, math.min(1, pos.x.y))
        local pitch = math.deg(math.asin(fy))
        local bank = math.deg(math.atan2(-pos.z.y, pos.y.y))
        fields[#fields + 1] = num(w.x)
        fields[#fields + 1] = num(w.y)
        fields[#fields + 1] = num(w.z)
        fields[#fields + 1] = num(pitch)
        fields[#fields + 1] = num(bank)
        -- v0.4.4 extension: gear (the less-extended leg), flaps (mean of both panels) and hook, 0..1.
        local args = CFG.config_args[u:getTypeName()]
        if args then
            local ok_c, gear, flaps, hook = pcall(function()
                local g = math.min(u:getDrawArgumentValue(args.gear[1]), u:getDrawArgumentValue(args.gear[2]))
                local f = (u:getDrawArgumentValue(args.flaps[1]) + u:getDrawArgumentValue(args.flaps[2])) / 2
                return g, f, u:getDrawArgumentValue(args.hook)
            end)
            if ok_c and gear and flaps and hook then
                fields[#fields + 1] = string.format('%.2f', gear)
                fields[#fields + 1] = string.format('%.2f', flaps)
                fields[#fields + 1] = string.format('%.2f', hook)
            end
        end
    end
    log(table.concat(fields, '|'))
end
local function update()
    scan()
    for name, t in pairs(active) do
        local u, ship = Unit.getByName(t.unitname), Unit.getByName(t.shipname)
        if not isvalid(u) then
            if t.touch_at and timer.getTime() - t.touch_at < 60 then end_track(name,'deck_touch_unverified')
            else end_track(name,'aircraft_missing') end
        elseif identity_changed(t, u) then
            end_track(name, 'unit_replaced')
        elseif not u:getPlayerName() then
            -- A player leaving an intact aircraft must not produce a pilot report.
            end_track(name, 'pilot_left')
        elseif not isvalid(ship) then
            end_track(name, 'carrier_missing')
        else
            local p, cp, pose = u:getPoint(), ship:getPoint(), ship:getPosition()
            if p and cp and pose and pose.x and pose.z then
                local elapsed = timer.getTime() - t.started
                log(table.concat({
                    'SAMPLE', t.id, num(elapsed),
                    num(p.x), num(p.z), num(p.y),
                    num(cp.x), num(cp.z),
                    num(pose.x.x), num(pose.x.z),
                    num(pose.z.x), num(pose.z.z)
                }, '|'))
                t.count = t.count + 1
                log_kinematics(t, u, ship, elapsed)
                observe_deck(t, u, p, cp, pose)
            end
            local now = timer.getTime()
            if t.landed_at and now-t.landed_at >= CFG.landed_delay_s then
                end_track(name, 'land_event_unverified')
            elseif t.was_airborne and t.deck_still_since and
                   now-t.deck_still_since >= CFG.stable_delay_s then
                log('EVENT|' .. t.id .. '|DECK_STABLE')
                end_track(name, 'deck_stopped_unverified')
            elseif now-t.started >= CFG.max_seconds then
                end_track(name, 'recording_limit')
            end
        end
    end
    return timer.getTime() + CFG.sample_seconds
end
local handler = {}
function handler:onEvent(e)
    if not e or not e.initiator or not e.initiator.getName then return end
    local ok, name = pcall(function() return e.initiator:getName() end)
    if not ok or not active[name] then return end
    local t = active[name]
    if identity_changed(t, e.initiator) then return end
    if world.event.S_EVENT_RUNWAY_TOUCH and e.id == world.event.S_EVENT_RUNWAY_TOUCH then
        -- Preserve the first touch of each pass (duplicates within 30 s are ignored);
        -- a later touch after a bolter starts a new pass and is logged again.
        if (not t.touch_at or timer.getTime() - t.touch_at > 30) and t.was_airborne and t.near_deck then
            t.touch_at = timer.getTime()
            log('EVENT|' .. t.id .. '|RUNWAY_TOUCH')
        end
    elseif e.id == world.event.S_EVENT_LAND then
        if not t.landed_at and t.near_deck then
            t.landed_at = timer.getTime()
            log('EVENT|' .. t.id .. '|LAND')
        end
    elseif e.id == world.event.S_EVENT_CRASH or
           e.id == world.event.S_EVENT_EJECTION or
           e.id == world.event.S_EVENT_PILOT_DEAD then
        end_track(name, 'loss')
    end
end
world.addEventHandler(handler)
local function tick()
    local ok, val = pcall(update)
    if not ok then log('ERROR|' .. safe(val)); return timer.getTime()+5 end
    return val
end
timer.scheduleFunction(tick, nil, timer.getTime()+2)
log('LOADED|0.4.4|whole circuit (6 km, 10 min) + KIN with wind, pitch, bank, gear, flaps and hook + F4U-1D and F4U-1D_CW; records only, grading comes from GTFreeFlyer script')
