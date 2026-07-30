# LAN Remote 1.2.9

- Fixed remote cursor and click-coordinate drift when the DXGI/JPEG frame dimensions differ from the Windows remote-coordinate dimensions.
- The rendered MJPEG content rectangle is now calculated from the actual encoded frame, then independently normalized to the remote input coordinate space.
- Applied the same mapping to the controller cursor overlay, Web input fallback, and native mouse-input bridge.
- Stabilized DXGI frame delivery by reading the continuous latest-frame buffer and preventing a 120 Hz capture producer from starving quality-first JPEG encoding.
- Added a real native-window regression gate with deliberately mismatched frame and coordinate aspect ratios.
