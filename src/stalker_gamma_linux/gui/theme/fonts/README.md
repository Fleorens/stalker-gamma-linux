# Bundled fonts

The GUI's three typefaces, so the launcher looks the same on every
distribution whether or not they are installed. All under the SIL Open Font
License 1.1 (the `OFL-*.txt` files next to them).

| File | Family | Source |
|---|---|---|
| `Oswald-Variable.ttf` | Oswald (variable weight) | google/fonts `ofl/oswald/Oswald[wght].ttf` |
| `IBMPlexSans-Variable.ttf` | IBM Plex Sans (variable width and weight) | google/fonts `ofl/ibmplexsans/IBMPlexSans[wdth,wght].ttf` |
| `IBMPlexMono-Regular.ttf`, `IBMPlexMono-Medium.ttf` | IBM Plex Mono | google/fonts `ofl/ibmplexmono/` |

Taken from google/fonts at commit `97b86ff6f36da243cc5de16185f9e82eebec2970`. The files are renamed
only (no brackets in package-data globs); the fonts themselves are unmodified.
They are registered for this process only, through fontconfig, by
`theme.register_fonts()`: nothing is installed on the system.
