# LAN Remote 1.2.4

- MJPEG now activates only after a confirmed Windows lock screen or secure desktop state. A normal desktop H.264 error, delay, or reconnect never falls back to MJPEG.
- Fixed the H.264 first-frame gate: a static desktop no longer waits for nonexistent extra frames and then falsely reports a timeout.
- A transient input-desktop query failure is treated as unknown instead of falsely treating the desktop as locked.
- DXGI desktop-duplication loss now recreates the capture path instead of terminating the H.264 encoder.
- Native H.264 connection cancellation now interrupts a pending connect, so a reconnect no longer leaves the control window unresponsive.
- Fixed delayed disposal of the native toolbar menu to avoid the intermittent `ContextMenuStrip` disposed-object exception.
