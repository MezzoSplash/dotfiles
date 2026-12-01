-- ~/.config/hypr/hyprland.lua
-- Docs: https://wiki.hypr.land/Configuring/Start/

---- MY PROGRAMS ----

mainMod    = "SUPER"
terminal   = "kitty"
menu       = "rofi -show drun"
fileManager = "dolphin"
browser    = "firefox"

---- AUTOSTART ----

hl.on("hyprland.start", function()
    -- hl.exec_cmd("dunst") replaced with quickshell 
    hl.exec_cmd("nm-applet")
    hl.exec_cmd("wl-paste --type text --watch cliphist store")
    hl.exec_cmd("wl-paste --type image --watch cliphist store")
    hl.exec_cmd("/usr/lib/hyprpolkitagent/hyprpolkitagent")

    hl.exec_cmd("awww-daemon")
    hl.exec_cmd("~/.config/hypr/scripts/wallpaper-restore.sh")
    hl.exec_cmd("sleep 2 && QSG_RENDER_LOOP=basic qs")
    hl.exec_cmd("hypridle")
    -- XWayland ranks monitors by Hyprland ID, so X apps (games via XWayland) saw the 1080p
    -- HDMI-A-1 as primary. Make the 1440p DP-1 primary for them; wait for XWayland to be up.
    hl.exec_cmd("sleep 2 && xrandr --output DP-1 --primary")
end)

---- ENVIRONMENT VARIABLES ----

hl.env("XCURSOR_THEME", "Sweet-cursors")
hl.env("HYPRCURSOR_THEME", "Sweet-cursors")
hl.env("XCURSOR_SIZE", "14")
hl.env("QT_QPA_PLATFORM", "wayland")
-- Outside Plasma, Qt otherwise keeps the default dark text while Dolphin
-- paints the dark view background from kdeglobals.
hl.env("QT_QPA_PLATFORMTHEME", "kde")
hl.env("MOZ_ENABLE_WAYLAND", "1")

---- INPUT ----

hl.config({
    input = {
        kb_layout = "us,latam",
        follow_mouse = 1,
        -- KDE kcminputrc, Logitech G305: speed 0.2, profile flat (no acceleration).
        sensitivity = 0.2,
        accel_profile = "flat",
        touchpad = {
            natural_scroll = false,
            tap_to_click = true,
        },
    },
})

-- LAYOUT
hl.config({
    dwindle = { preserve_split = true },
})
hl.config({
    master = { new_status = "master" },
})

-- MISC
hl.config({
    misc = {
        disable_hyprland_logo = true,
        disable_splash_rendering = true,
    },
})

local f = os.getenv("HOME") .. "/.config/quickshell/state/devices.lua"
if io.open(f, "r") then dofile(f) end

hl.device({
    name = "logitech-g305-1",
    sensitivity = 0.2,
    accel_profile = "flat",
})

---- SPLIT-OUT FILES ----

require("monitors")
require("keybinds")
require("look")
do
    local f = os.getenv("HOME") .. "/.config/quickshell/state/look.lua"
    local fh = io.open(f, "r")
    if fh then
        fh:close()
        local ok, err = pcall(dofile, f)
        if not ok then print("state/look.lua failed: " .. tostring(err)) end
    end
end
require("rules")

-- HyprMod managed settings
require("hyprland-gui")
