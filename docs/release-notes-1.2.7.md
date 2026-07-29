# LAN Remote 1.2.7

- Restored native Windows resizing for the main application and remote-control windows while keeping the custom border visually seamless.
- All four edges and four corners now show the correct Windows bidirectional resize cursor and enter the operating system's native sizing loop.
- Maximizing now fills only the current monitor's working area and preserves the taskbar. True monitor-covering fullscreen remains exclusive to the remote toolbar's fullscreen action.
- Fixed native keyboard and mouse capture when a WebView or owned native overlay is the active foreground surface.
- Added end-to-end gates for eight-direction resize cursors, native resizing, taskbar-safe maximize behavior, and remote click/wheel delivery after resizing.
