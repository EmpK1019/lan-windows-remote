# LAN Remote 1.2.6

- Remote desktop video now stays on one MJPEG transport for normal desktops, the lock screen, and the secure desktop. H.264/MJPEG source switching is no longer part of the production control path.
- The control window keeps the WebView toolbar and image surface that were approved in the MJPEG visual smoke test.
- Clear, Balanced, and Smooth now directly control MJPEG resolution and JPEG quality.
- Frame-rate selections remain ceilings. Capture and encoding are synchronous, so overloaded devices reduce the delivered frame rate instead of queueing stale frames or lowering the selected image-quality profile.
- Clear mode uses up to 1920x1200 with text-focused JPEG settings; Balanced uses up to 1600x1000; Smooth uses up to 1280x800.
- The same authenticated MJPEG stream remains connected across normal desktop, lock-screen, and secure-desktop transitions.
