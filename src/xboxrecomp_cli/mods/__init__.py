"""Mod packages (drop-in mods): a folder, or a zip of one, with a mod.toml
manifest and its C sources, built into the game by the player's own build.

- manifest: mod.toml schema 1 and the package's files (D2, D10);
- registry: the mods folder and registry.toml (D3);
- fetch: `mods add` from a folder, a zip or a git URL;
- config: the user-config writer behind `mods enable|disable` (D8);
- effective: the build set and its merge into the game's slots, names,
  seeds and sources (D4);
- generate: xbr_mods.c, xbr_mods.cmake and recomp_env_mods.h (D5, D7);
- record: the build record and the identity of a build's mods (D11);
- compile: `mods check --compile` (D4, D10);
- cli: the `<game> mods` commands (D8).

Built-ins live in the game's tracked mods/ folder; third-party packages in
a mods folder outside the game tree, so the clone stays clean.
"""
