-- lp: outputs WirePlumber has not seen before start at full volume, not its
-- default 40%. lp feeds an amp or a TV over HDMI or optical, and the volume
-- belongs on that end: turned down here it is just lost resolution.
-- WirePlumber 0.4 (Lua config); install.sh puts it in
-- ~/.config/wireplumber/main.lua.d/. Volumes already saved in
-- ~/.local/state/wireplumber/default-routes are kept.
device_defaults.properties["default-volume"] = 1.0
