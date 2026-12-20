# Spotifyd production inputs

Y2Linux pins Spotifyd and verifies its archive in `tools/production/spotify.py`.
The production build applies these patches in order before compiling for ARM.

- `0001` adds the PlayContextTrack D-Bus method. Reborn supplies the track URI
  and its context so that the queue stays on the chosen playlist or album.
- `0002` updates the locked OpenSSL bindings for the Buildroot SDK.
- `rs.spotifyd.conf` grants the root processes access to the system bus names.

The patches come from Y2Reborn's Spotify integration, adapted from
[daavid-codes/Y2Reborn](https://github.com/daavid-codes/Y2Reborn/commit/3b44c147)
and PiPod-OS. Spotifyd and its source modifications are GPL-3.0.
The metadata helper remains in Y2Reborn under `tools/spotify-metadata`.
