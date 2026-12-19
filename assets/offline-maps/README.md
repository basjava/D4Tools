# Optional offline map pack

A build maintainer may place a distributable, game-compatible snapshot here:
`maps.json` in the normal D4Tools cache format, and all terrain images named
exactly as the basenames of the manifest's `path` fields, in this same folder.
Image dimensions must match the manifest. The existing Windows builds include
the entire `assets` folder, so no separate installer step is needed.

No map images are checked into this directory. Do not add third-party assets
without confirming they can be redistributed in the repository and EXE.
Users may instead use their own local cache or place a private map pack at
`%LOCALAPPDATA%\D4HelltideOverlay\offline-maps`.
