# LAN Remote 1.2.5

- Normal desktop sessions now remain on native H.264. MJPEG is enforced as a lock-screen and secure-desktop compatibility path only, and exits as soon as the normal desktop returns.
- The 30/60/120 FPS selections are upper limits instead of hard targets. When hardware, decoding, or transport cannot sustain the selected cap, LAN Remote reduces the real frame rate while preserving the selected image-quality budget.
- Added Clear, Balanced, and Smooth image-quality profiles to Settings and the native top toolbar.
- Clear mode prefers hardware H.264 at up to 2560x1440 and an 80 Mbps budget. Hardware encoding is preferred at every FPS cap; software encoding is now only a fallback when hardware is unavailable.
- Added encoder-capacity, decoder-pressure, and transport-congestion diagnostics. The controller shows a concise notice when the real frame rate is reduced and suggests lowering image quality or the FPS cap if needed.
- Improved H.264 startup stability by benchmarking the active hardware encoder before streaming and using a sustainable initial frame rate instead of repeatedly failing over between transports.
