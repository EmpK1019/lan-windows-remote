# LAN Remote 1.2.8

- Restored DXGI Desktop Duplication as the primary MJPEG capture path, with GDI retained only as a compatibility fallback.
- Removed the retired native H.264 video child window and encoder runtime from production packages.
- Added libjpeg-turbo-backed JPEG encoding to reduce per-frame CPU time and capture latency.
- Clear mode now preserves 2880 × 1800 desktops and uses 4:4:4 chroma sampling for sharper text without a per-frame CPU resize.
- Added regression coverage for DXGI selection, GDI fallback, the clear-quality profile, and H.264-free production builds.
