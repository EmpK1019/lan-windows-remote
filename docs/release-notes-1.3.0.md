# LAN Remote 1.3.0

- Restored the native low-latency desktop pipeline: DXGI/D3D11 capture, Media Foundation H.264 encoding, authenticated `TCP_NODELAY` transport, hardware-assisted decoding and D3D11 presentation.
- Native capture, sender and renderer queues are bounded and latest-frame-first. Old non-keyframes and superseded decoded frames are dropped instead of accumulating visible control delay.
- MJPEG is now restricted to a confirmed Windows lock screen or secure desktop. It is closed immediately after unlock and cannot silently remain active on the ordinary desktop.
- Fixed the secure-desktop service heartbeat so it re-queries the lock state inside an unchanged Windows session. A missed `SessionUnlock` event can no longer leave the endpoint permanently marked as locked.
- Lock-state monitoring now runs for control and view-only sessions and proactively changes transport on confirmed lock/unlock transitions.
- Restored 30/60/120 FPS native end-to-end, packaged-host and secure-transition release gates.
