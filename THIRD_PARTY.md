# Third-party components

The C# game bridge in `mod/` is derived from Gennadiyev/STS2MCP, release 0.4.0, commit `e23393d64706427e23039d04ad8e3379d63835ba`. Copyright 2026 Yikun Ji (Kunologist). The original permission notice accompanies both the source and the packaged DLL in `mod/LICENSE`. This distribution adapts the bridge to the v0.111.1 Steam assemblies and restricts the HTTP routes exposed by the mod. It retains the upstream mod ID for compatibility. [Upstream source](https://github.com/Gennadiyev/STS2MCP/tree/e23393d64706427e23039d04ad8e3379d63835ba) · [License](mod/LICENSE)

The optional headless experiments fetch wuhao21/sts2-cli at the commit pinned in `prepare.py`. That checkout belongs to the user's local build cache. The spectator release contains only the game bridge and controller. [Headless host](https://github.com/wuhao21/sts2-cli)

Slay the Spire 2 is a game by Mega Crit. Players supply their own installation. This is an unofficial community project.
