# Mobile App Development Rules
- Stack: Pair Visual Studio Code with local_sdk / Start-Router (:8080); favor React Native (Expo), Flutter, or PWAs.
- VRAM Safety: Never launch heavy Android emulators alongside local LLMs; test on physical devices via `qr <port>` or touch-emulated `visual_critique.py --device iphone-14`.
- Touch & Layout: Enforce >=44px tap targets, safe-area insets, responsive viewports (390x844 / 412x915), and explicit offline/loading states.
- Routing: Query live /v1/models from Start-Router (:8080) rather than hardcoding model IDs.
