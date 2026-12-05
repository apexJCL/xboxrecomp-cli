# Texture packs

`enhance textures build` makes a pack of higher-resolution textures for a game
you own, from your own game files and from dumps of your own runs. The toolkit's
runtime swaps them in at their upload, by the hash of the texture the game made.
Stock behaviour does not change: no pack, no swap.

## What a pack is, legally

**A pack is owner-generated.** It is derived from your game files, on your
machine, for you.

- Nothing in this CLI or in a game's repository is a pack, a dump or a decoded
  texture. Never publish one or share it, and keep your dumps out of any
  repository: `layout.py`'s checks and `public export` refuse `*.xtd`, `*.pack`,
  `textures-pack.toml` and `enhance-textures.local.toml` at any depth.
- The CLI ships no model and downloads none. No model or paid service is
  bundled or a default. The default upscalers are the integer ones built in.
- A command preset is a template over a tool you installed yourself. `backend`
  shows each one's licence and homepage. A model's licence is yours to read: the
  ones known to restrict use are flagged, and using one is your decision. It may
  bear on what you can do with the pack, which is one more reason not to share it.
- `plugins/torch/` is a separate optional package, never a dependency of the
  CLI, and it has no network server.

## The pipeline

1. `mygame enhance textures inventory --dump DIR ...`: every texture of the
   sources and dumps, with the hash the runtime looks up. A dump comes from a
   run with `RECOMP_DEBUG=tex_dump=DIR`. A mipped file is keyed by its level 0
   (see [Level-0 keys](#level-0-keys)), so most games need few dumps or none;
   a texture the game resizes or builds at run time has no known hash until
   a dump holds it.
2. `mygame enhance textures estimate --preset P`: bytes per class, VRAM per
   dumped scene and minutes, before any of it is spent.
3. `mygame enhance textures compare`: optional. The same crops through every
   upscaler you have, in a grid to judge by eye. Then `enhance textures pick
   CLASS UPSCALER` writes the choice into the config.
4. `mygame enhance textures build --preset P`: into
   `dist/enhance/textures/textures.pack`, with `textures-pack.toml`, its record.
   The texels come from the game's files where they hold them (DXT, the
   uncompressed formats, and P8 textures: see [Palettized
   textures](#palettized-textures)), else from a dump. An entry neither holds
   is left out and counted.
   Encode notes are counted per kind; `--notes` names each texture.
5. `mygame package steamos --texture-pack`: the pack in your private bundle,
   enabled in its `config.default.toml`. Or copy the pack beside your build and
   point `[textures] pack` in `config.toml` at it.

Each texture goes: alpha split, edge padding by its address mode, the upscaler,
crop, recombine, mip chain, encode. The steps are integer arithmetic, so the
built-in upscalers give the same pack bytes on any machine, whatever the job count.

## Presets

| Preset | What it takes |
|---|---|
| `hud` | the HUD set of `[enhance.hud]`, with the same payloads as `enhance hud` |
| `ui` | the classes `ui`, `font` and `text` |
| `world` | those and `world` |
| `all` | every entry, whatever its class |
| `traced` | every entry, at the scale a magnification trace proposed (`inventory --propose`) |
| `custom` | as `all`: say what you want with your config's classes and rules |

A game's `[enhance.textures] presets` adds its own.

| Class | Scale | Upscaler | Alpha | Edges | Mips | Encode |
|---|---|---|---|---|---|---|
| `font` | 4 | the font fit with a face, else `xbr` | split | clamp | none | raw |
| `text` | 2 | `xbr` | split | clamp | none | bc3 |
| `ui` | your `render_scale`, 2 to 4 | `xbr` | split | clamp | none | raw |
| `world` | 2; a CNN model's up to 3, by `render_scale` | `lanczos` | split | auto | full | auto |

`mips` is `none` (the base alone), `keep` (as many levels as the guest),
`full` (down to 1x1) or `guest`: down to the guest's size and then the guest's
own levels, so 3 levels at 4x and 3x and 2 at 2x for a guest of one. `guest`
is for text, the font and HUD art the game draws minified (a 4x font at about
0.8, HUD art at 0.5): each level is the entry at half the scale of the one
above, so a 4x font's texel edges stay on the guest's, and the build marks the
entry mip blend (pack version 6), which the runtime samples blended between
levels, half a level sharp, rather than at the nearest one. A pack without
such an entry keeps its older version. The runtime takes an entry's scale only
when it is an exact multiple of the guest, up to 15; any other entry (a
`max_side` cap off a whole scale, say) gets one level and no mark. `enhance
hud --import` and `--from-dumps` take their own `--mips auto|full|none` and
never build a `guest` chain.

Alpha 0 and 255 come back exact after the upscale. A model given the alpha
as a grey image leaves 1 to 8 over a clear area and 247 to 254 inside an
opaque one, and a Lanczos shrink rings a few levels past an edge; a blend
draws that as a faint film, and an alpha test with a low reference passes
it (Auto Modellista's hub cap drew dark over the wheel's logo). So after the
upscaler, the shrink, `dering` and the crop, and before `binary`, the mips
and the encode, a pixel whose bilinear sample of the source would read only
texels of alpha 0 gets 0, and only texels of 255 gets 255. Past the edge the
sample follows the address mode (`wrap` wraps; `clamp`, `mirror` and a
cell's border clamp). Every other pixel, a cutout's edge or a glow's falloff,
keeps the upscaler's alpha, and the colour is never touched. The mips of a
clear or opaque area then stay exact, and BC3 keeps 0 and 255 (they are a
block's endpoints). It is on for every class and upscaler; `alpha_exact =
false` in a class or rule keeps the upscaler's alpha as it came, `--list`
shows it and the record says `alpha_exact = false` for each such entry. Its
time is the `exact alpha` row of `build-logs/timings.json`.

`encode = "auto"` looks at the texels, not at the format: BC1 when every one is
opaque, BC3 otherwise. A texture whose sides are not whole blocks stays raw, and
the build says so.

## The config

`config/enhance-textures.toml` is tracked and holds names, numbers and hashes:

```toml
schema = 1
preset = "world"
render_scale = 2

[class.world]
scale = 2
upscaler = "lanczos"

[rule."dds/radar*"]              # fnmatch over names; later rules win
upscaler = "nearest"

[rule."hash:0B060D91FB09F186"]   # an unnamed dump entry, by hash
skip = true

[rule."dds/floor_*"]
edges = "wrap"
scale = 4
upscaler = "esrgan"

[upscaler.esrgan]                # a command preset, by name
preset = "realesrgan-ncnn-vulkan"
```

The tracked file holds names, numbers and hashes, because a cloned repo's config
must not be able to run a program. `config/enhance-textures.local.toml` is this
machine's and never tracked: per upscaler its `template`, `binary`, `path`,
`model`, `model_dir`, `overrides`, `gpu` or `device`. A tracked file holding one
of those keys is refused before anything runs, with the line that says where it
goes. A preset's template ships in the CLI, so a preset stays selectable by name
from the tracked file. The pack's record keeps a tool's sha256, version and
licence and its model files' sha256 (`model_files`), never a path.

```toml
[upscaler.esrgan]
path = "/opt/realesrgan/realesrgan-ncnn-vulkan"
model = "realesrgan-x4plus"
gpu = 0
```

A pack is rebuilt when what goes in it changes: an entry's class or treatment,
a fact the build reads of it, its dump file, the HUD table, the font's bytes, a
tool's or a model's bytes. Otherwise the build says the pack is current and keeps
it: moving a tool or a model is not a change, nor is a new scene that only raises
how often an entry was used.

The model files are what `model` names: that file or folder, at a path as written
or a bare name beside the tool; and `<model>.*` or `<model>-x<scale>.*` in
`model_dir`, or with no `model_dir` in the `models` folder that holds the model: in the working directory, beside the tool, or beside the tool's folder (an app's `bin/` and `models/`, as Upscayl's). The `realesrgan-ncnn-vulkan` and `upscayl-bin` presets always pass that folder with `-m`: their macOS builds open a relative one from the working directory only and crash without it. A tool that fails or crashes is named with its model and the folder it was sent. The build sees no further than that. A wrapper
script, or a plugin that finds its own files, has bytes of its own only: change
what it runs and the build still says current, so delete the pack yourself.

A world texture no dump recorded an address mode for is padded as `wrap`, since
world textures mostly tile. A wrapped pad on a texture the game clamps only
touches its rim, where a clamped pad on a tile puts a seam in every repeat. The
trace's UV spans (`inventory --tiles`) cannot settle it either: a span over 1.25
proves a repeat, but one reading "once" does not prove a texture is clamp-safe,
because the geometry can tile it with one quad per repeat. The build counts the
textures padded this way (any axis with no recorded mode) among its encode
notes, `--notes` names them, and the record keeps the count as
`wrap_defaulted`. A recorded mode always wins. Every other class pads as
`clamp` when none is recorded. When scenes recorded different modes for a
texture, per axis the one that repeats wins: `wrap` over `mirror` over the
clamps, whatever the order of the dumps.

A picture too big for one texture is cut into tiles the game draws edge to
edge: a loading screen of 128x128 tiles, say. Each tile is upscaled alone, so
its pad is all the upscaler knows of the picture past an edge. A wrap pad there
puts the tile's far edge beside the joint, and the upscale bakes a line into the
texels that the sampler cannot hide. So the build pads such an edge with the
first texels of the tile drawn against it (an apron), and the joint upscales
as the whole picture would. The tiles are found from the texels and the names
alone: the textures whose names differ only in the last part (`pic_y01`,
`pic_y03`) are a family, and an edge pairs with the family member whose facing
edge continues it far better than any other does, including the tile's own far
edge (a texture that repeats), unless that member's edge picks another or is
plain (laid over, not beside: a highlight on a frame). A plain
or transparent edge pairs with nothing and keeps its pad (the colour under clear
texels does not count), and so does an edge two others both pick (the frames of
an animation share a border, and none is drawn beside another). An apron runs
on into the pad's corners as the tile's own edge does there, and the corner
between two aprons takes the tile across both joints, so no stub of the old
line is left at a joint's ends. A texture with an apron keeps the game's own
mip levels (`mips = "full"` acts as `"keep"`): the game samples every level
with its wrap, and a level below the top would blend its own far edge in at
the joint. Only an entry padded as `auto` or `clamp`, whole (not `cells`),
without a guest-sized chain (`mips = "guest"`, text), and drawn 2D in every
scene a dump saw it in takes an apron: a world texture's sibling can continue
its edge by chance, and a texture that repeats would lose its wrap there.
`seams = true` in a rule takes the entries no dump saw too (a build without
dumps); `seams = false` turns it off. The build says how many edges took one
and how many chains it kept at the game's levels, and names a family of more
than 48 textures, which gets none (a directory, not a picture). `--list` marks
the entries that may take one `seams?`: the texels decide at build time, and
the estimate counts their whole chain. An apron is read from the neighbour's
texels in the same build, so `--only` that leaves a tile's neighbours out
builds the tile with its plain pad.

`dering = true` in a class or a rule clamps each upscaled pixel, per channel, to
the lowest and highest value of the 3x3 texels around its source texel, after
the upscaler and after the shrink to the class's scale. A model sharpens and a
Lanczos shrink overshoots, so a hard edge against a saturated flat colour gets
a fringe of a colour the source never had there (magenta beside pure green);
the clamp takes that away and keeps the detail inside the range. The window is
the image the upscaler was given, padded and split as sent; in `native` alpha
mode the clamp comes before the colour under clear texels is put back. It is off
by default. `xbr` and `nearest` pick source colours, so at their own scale it
changes nothing; one shrunk to a smaller scale goes through Lanczos, which can
overshoot, and the clamp takes that too.

```toml
[rule."*mess_mix/face_*"]
upscaler = "portrait"
dering = true
```

`sharpen = { radius = 1, amount = 0.75 }` in a class or a rule runs an unsharp
mask on the colour after the shrink to the class's scale and before `dering`.
A model that keeps a plain wall plain is often soft; the mask gives back edge
contrast without the outlines a sharper model draws in, and `dering` after it
takes the overshoot the mask puts beside a hard edge. `radius` is 1 (the
binomial 1 4 6 4 1, sigma 1; the default) or 2 (17 taps, sigma 2); `amount`
is 0 to 2, the share of the difference from the blur added back; a difference
of at most `threshold` (0 to 255, default 0) is left alone. The blur weighs
each texel by its alpha, so a cut-out's clear texels put no ring on its edge;
a clear texel itself is left as it is, and alpha is never touched. The added
difference rounds half away from zero, alike both ways. A recolour entry's
probes are never sharpened: the overshoot would read back as index pairs the
texture does not have. It works on the padded image the upscaler was given, so past a
texture's edge it reads the address mode's texels (wrap, mirror or clamp, as
`edges`). It is integer throughout (the amount in 256ths), so a pack built
with it is the same bytes on any machine; the entries' treatment goes into
the pack's input key, and the record gives each entry's `sharpen`. It costs
about 0.25 s per 512x512 at radius 1 and three times that at radius 2, in
`build-logs/timings.json`'s `sharpen` row. Off by default.

```toml
[class.world]
upscaler = "hifi"
sharpen = { radius = 1, amount = 0.75 }
dering = true
```

`tone = "flatten"` on a class or rule takes a tiling texture's blotches out
before the upscale: a moss patch, a stain or a lighter band is what shows the
repeat once a wall or a beach draws the tile a few times over. Each colour
channel is divided by its own wrap-periodic blur (sigma an eighth of the tile,
the gain held to 0.5 to 2, then scaled so each channel's mean is the
source's), so the texels keep their detail and mean colour. Means and blurs
are weighted by alpha, so the colour under clear texels never shifts the
drawn ones.
`tone_strength` (over 0, at most 1, default 0.7) is the share of the tone taken
out: at 1 rock loses its relief with the blotches and reads flat and grey up
close. It applies only to a texture recorded or padded as `wrap` on both axes,
since a clamped one is drawn once, and it is off unless a row asks. `--list`
shows `tone=flatten:<strength>` on the entries a rule flattens, and nothing
for the others:

```toml
[rule."hash:709BFE2A90779575"]   # cliff rock
tone = "flatten"
tone_strength = 0.6
```

Leave out the strips that join two ground textures (they wrap one way and fade
to their neighbour) and anything a mask or a decal draws over.

`detile = "hex"` on a class or rule marks a world tile for hex-tile sampling
at run time: with the runtime's `textures.detile` on, the stage blends three
copies of the tile, each moved by an offset fixed per cell of a triangle grid
(the offsets-only form of Mikkelsen 2022), so the repeat stops showing. The
texels are the same with or without the mark; a pack with a marked entry is
written as version 4 (`XRTP_FLAG_DETILE_HEX`, flag bit 6), one without stays
version 3. A runtime older than the mark refuses a version 4 pack, so the
toolkit with `textures.detile` ships before or with the CLI that writes it.

It suits organic ground: rock, sand, grass, dirt. The build takes the mark only
on an entry that:

- is a world entry that wraps both ways;
- the trace sees repeat on both axes (`uv_span` over 1.25 in nine draws of
  ten; `inventory --tiles` after a `tex_mag` trace). An untraced entry is
  refused;
- is opaque (every texel's alpha at 250 or over). The copies blend alpha too,
  so a cutout's alpha-test edge, a colour key's hole or a blended layer's
  coverage would move at every cell; an alpha-only format has no colour for
  the blend to weigh;
- has no line across or down it: no row or column whose step to the next
  stands over 3 times the tile's median (mortar courses, plank joints), since
  a line is cut and shifted at every cell seam.

Each refusal is a build note. The line check is a safety net, not a
classifier. It misses a regular pattern without one strong line (a tread
plate, a riveted panel), lines on the diagonal or in herringbone, soft or
blurred mortar, dense courses whose every row steps alike, low-contrast
joints, and staggered joints that never cross the whole tile. Ask for the
mark only on tiles you have looked at; `detile = "none"` on a narrower rule
takes it back from one entry of a class. `--list` shows `detile=hex?` on the
entries a rule asks it for, the build deciding; the manifest says
`detile = "hex"` on the entries marked:

```toml
[rule."hash:04021505C5771610"]   # a ground tile
detile = "hex"
```

## Customising a pack

`unpack` opens a pack up as PNG files and `repack` puts it back, so you can
change a few textures of the pack `build` made and keep the rest.

```sh
mygame enhance textures unpack dist/enhance/textures/textures.pack
# edit dist/enhance/unpack/<hash>.png: any size of the same aspect
mygame enhance textures repack dist/enhance/unpack
```

- `unpack`: level 0 of each entry at the pack's size, decoded from BC1 or
  BC3 where it is block-encoded, and `index.json` with each entry's size,
  levels, encoding, kind, marks and digests.
- `repack`: every entry again. The unedited ones are the pack's own bytes,
  each checked against its digest, so an untouched folder gives the same
  file. An edited one is encoded as its entry was (see
  [commands.md](commands.md#mygame-enhance-textures)).
- Carried as they are: recolour entries, whose texels are palette indices
  with no picture to edit, and entries `--only` left out.
- Editing a BC entry and saving it re-encodes it, so expect the encoder's
  loss once per save, not per repack: untouched entries are never decoded
  into the new pack.
- An editor that zeroes the colour under alpha 0 on save changes the
  texels, so that entry counts as edited and is re-encoded even if you
  changed nothing you can see.
- With no edit the new pack is the old one's size; edits at a larger size
  grow it. It needs about twice the old pack plus the edits free while it is
  written.

### An edit pack instead of a full repack

`repack --edits` writes only the edited entries, as an edit pack
(`textures.edits.pack`), and leaves the pack as it is. The runtime layers it
over the pack named by `textures.pack` when `textures.edits` names it
(toolkit `docs/formats/texture-pack.md`, "Edit pack"): an edit pack entry
wins over the pack's of the same hash, every other texture comes from the
pack. A round of edits then costs a few MB instead of writing the whole pack
again, and the edits survive a rebuilt pack.

```toml
[textures]
pack = "textures.pack"
edits = "textures.edits.pack"
```

- Unset, nothing changes. A bad edit pack is refused alone, and the pack
  loads as without it; with no pack it is not used at all.
- `textures-edits.toml` beside it records the edited hashes and the pack it
  was made over (`base`, and the sha256 of that pack's header and index).
- A pack `enhance hud --import` made serves as an edit pack too: its new
  hashes are added over the pack.
- `package` ships the pack, not an edit pack: keep yours in your own
  `textures` folder.

## Level-0 keys

A game's load often rebuilds the small levels of a file's mip chain: it
re-encodes the levels under 4x4, generates the levels a short file lacks, and
each draw's LOD clamp decides how many levels the runtime hashes. So the full
hash of the upload is in no file. Level 0 stays the file's bytes, and the
runtime (toolkit texture-pack.md, "Level-0 key") looks a missed upload up
once more by the hash of level 0 alone. The build therefore writes a mipped
file's entry under its level-0 key (the inventory's `top`), and one entry
serves every chain the game builds on it. An entry only a dump holds keeps
the dumped hash.

The inventory joins a dump to its file by the full hash first, then by the
sidecar's `top_hash`, and, for a dump older than it, by level 0's decoded
texels, exactly (origins marked `by: top`; a near match is no join, since
the entry would trade the dump's exact hash for a key its upload lacks).
Name rules then reach those textures, and a `hash:` rule may name the dumped
hash or the level-0 key.

Two files may hold the same level 0 under other names (a shared sky, one
file in two archives). They make one pack entry: the one whose rule comes
first in the config, then the one with more levels, then one a dump saw,
then the first name. The build prints how many keys were shared, and the
record lists each under `[[shared_top]]` with the names and the one kept,
since their rules may differ.

A key that a texture the rules skip also holds (a skip rule, a skip fact, a
class switched off, a language not picked) is not written at all: the
runtime's fallback would serve the skipped texture's uploads from it. The
build prints how many keys it left out, and the record lists each under
`[[dropped_top]]` with the names built and skipped.

A pack keyed this way on a runtime without the fallback matches only the
uploads of one level. Files the game resizes on load (sides not powers of
two) have no level-0 key; they still need a dump.

## The stock transcode cache

`mygame enhance textures stock` makes a different kind of pack: the game's
own DXT textures, at their own size and levels, re-encoded as ASTC (pack
version 7). It is for a GPU that has no BC textures, a Mali or Adreno phone,
where the runtime would otherwise decode every DXT texture to RGBA8 on the
CPU at its upload and keep it at four to eight times the bytes. The runtime
loads it from `textures.stock` (toolkit `docs/runtime/config.md`), apart from
`textures.pack`, and only its GLES backend uploads ASTC; an HD pack's entry
still wins, and the pack's switches do not touch it.

- Sources: game.toml's `[enhance.textures]` file sources (no dump). Every
  DXT texture is keyed as above (Level-0 keys), one-level files by their
  hash; a file the load resizes (sides not powers of two) is left out.
- Footprints: `--astc` for mipped textures, the scene's, `--astc-flat` for
  one-level ones, mostly 2D art, text and the HUD; both default to 4x4. On
  BLiNX 1, 4x4 everywhere gives a mean error of 0.17 a channel against the
  RGBA decode, 6x6 on the mipped ones 0.99 for 19% fewer bytes, and the
  phone's GPU time did not change with either (the bytes it saves are upload
  time and memory, not sampling).
- The encoder: Arm's astcenc, pinned in `android/pins.json` by URL and
  sha256 and fetched into `third_party/astcenc-<version>/` on first use, or
  `--astcenc PATH`. `--quality` passes its preset (default `medium`);
  `--check` decodes level 0 back and records its mae and bad% per texture.
- Output: `dist/enhance/textures/textures.stock.xrtp` and its record,
  `textures-stock.toml` (names, hashes, sizes, footprints, errors; no
  texels). Both come from your game files: never share them. The cache is
  a pack file, but not named `*.pack`: the menu's Pack page offers every
  `*.pack` in the textures folder as an HD pack, which this is not. Copy it
  to the device's `textures` folder beside `config/` and set
  `textures.stock = "textures.stock.xrtp"`.

## Palettized textures

A P8 texture's hash folds in the palette the game binds, so one picture has a
hash per palette, and a game that builds palettes at run time (a character
editor's tints, a car's paint) has hashes no file and no dump can list. The
build gives such a texture two kinds of entry:

- **Exact**: one picture under one palette, built like any other entry. It
  comes from a P8 TGA whose colour map a dump confirmed, a dump's own texels,
  or a `paired` file's texture under each of its palettes.
- **Recolour**: the upscaled index plane, under the plane hash (the hash of
  the index bytes alone). Each texel holds two palette indices and a weight,
  and the runtime blends the two colours of whatever palette the game binds.
  One entry serves every palette of the plane. The pack is then written as
  version 5 (`XRTP_FLAG_RECOLOUR`, flag bit 7), which an older runtime
  refuses; one without stays version 3 or 4.

An exact entry wins at the runtime's lookup, so a palette a dump confirmed
keeps its better upscale. The recolour entry covers the rest.

An upscaler makes colours, not indices, so the build upscales two probes of
the plane: the plane through a known palette (the file's map, or a palette a
dump saw), and each index as its own grey. The second separates indices the
palette gives one colour. Each output texel then takes the index pair and
weight, from the indices around its source texel, whose blend is nearest both
results. Expect less than an exact entry gives. On BLiNX 2's character parts,
against upscaling the live palette's picture itself, it measured about 31 dB
PSNR (26 to 34). A lookup in palette space reached 10 to 17 dB. Such an entry
is always raw, 4 bytes a texel, never block-encoded. Every mip level is
decomposed from the level-0 indices and the probes mipped to that level, so
a coarse level can blend indices a file's own mip would not. The step is pure
Python, about a microsecond a texel: 2 to 3 seconds for a 512x256 plane at 4x,
small beside the upscaler's time.

A recolour entry needs the plane's indices from one of:

- a colour-mapped TGA in the game's files;
- a `paired` file's texture;
- a dump's `<plane>.xti`, which the runtime writes once per plane, with a
  P8 sidecar naming the plane (`plane_hash`) for the palette of the first
  probe.

A plane a dump names but no file or `.xti` holds gets its exact entries only.
A dump older than `plane_hash` is joined to a file's plane by its colours:
one colour per index of the one plane of its size that fits. A one-colour
dump fits every plane, so it names none.

An exact entry only a dump saw has no name of its own; it takes its plane's
file origins (same size only) as `plane_origins`, for its class, language,
font atlas and the rules only (its texels still come from the dump). Unnamed, it fell to `world` while its plane was
`ui` or `text`, and a HUD picture went through the world model. A build,
`--list` or `estimate` fills them in on an older inventory.

The hash is of the bytes, not the format, so a flat plane can share its hash
with a one-colour texture of another format. The exact entry keeps the key,
the inventory marks it `plane_clash` with the plane's names, and its summary
counts them. Such a plane has nothing to upscale.

`sources = [..., "paired"]` with `paired = ["globs"]` in `[enhance.textures]`
reads each named file, whatever it is called, for the Direct3D 8 resource
headers of P8 textures and the palettes after each one. Burnout 3's car files
hold a texture and up to eight paint palettes, for example. Each (texture,
palette) is an exact entry named `FILE/p8@OFFSET/palK`, and the plane is a
recolour entry named `FILE/p8@OFFSET`.

`paired` reads one layout, Burnout 3's: the headers are in the file as the
game loads it, each Data offset counts from its texture header's place in the
file, a palette's size is its Common word's D3DPALETTESIZE (256, 128, 64 or
32 entries), and each palette header follows its texture's header with its
data past the texture's indices. A header that breaks any of these is
dropped, and a file with none left is listed under "no hash" rather than
guessed at. A container of another layout needs its own reader.

## Packed archives

Some games keep their textures inside archives the CLI reads itself, with no
hook: `sources = ["afs", ...]` reads CRI AFS archives (`afs` in
`[enhance.textures]` names them by glob). Each entry is named
`<archive path>/<name>` from the archive's name table, or `#<index>` without
one. Then, as the game's table says:

- `codec = "lz16w"` decodes an entry that is not already split: an LZ over
  16-bit words (a u16 flag word per 16 items, literal words and tokens of a
  5-bit length and an 11-bit distance in words, a long form, distance 0 at
  the end).
- `split = "offsets"` reads an entry that starts with a table of u32 offsets
  (its first offset is the table's length, `0xFFFFFFFF` an unused slot) as
  its subfiles, `<entry>/<slot>`.

An entry the codec or the split refuses is read as stored, and the readers
take it by its own magic or list it under "no hash". Every entry is decoded
in Python on each inventory and build; a disc's worth takes under a minute.

### TIM2 pictures

A TIM2 file (Sony's PS2 container, which some Xbox ports keep) is read for
its indexed pictures: 8-bit and 4-bit indices with a 16-, 24- or 32-bit
CLUT, the 256-colour CLUTs in CSM1 order. A port that uploads the indices as
P8 hashes them swizzled, so each picture gets the entries of [Palettized
textures](#palettized-textures):

- a recolour entry under its plane, named for the picture (`<file>`, or
  `<file>/#<n>` in a file of several);
- an exact entry under the file's own colours, `<picture>/clut`, when the
  CLUT has 256 colours and the game's table says the port binds them as the
  file holds them.

Two facts are the port's, so the table sets them: `tim2_alpha` (`"ps2"`
doubles alpha, `"as-is"` keeps 0..255) and `tim2_clut16` (`"5551"`, or
`"none"` to leave a 16-bit CLUT picture to its recolour entry). A dump
confirms both: a picture whose exact hash it never holds while its plane is
dumped is a sign the colours are read wrong. A picture with a mip chain is
hashed at level 0 only, and a side that is not a power of two is listed with
why.

## Upscalers

Built in: `nearest`, `box`, `xbr` (edge-directed, for HUD art and text), `epx`,
`lanczos` (for the world). Pure Python, integer, reproducible; slow on big
textures, and the estimate says how slow.

Over your own tools: `enhance textures backend` lists the presets and whether
each is on your `PATH`; with `--config` it also says, for each tool the config
names, whether the `path` in its local file is there, which model files it sees
and the tool's native scale. It runs no tool. `backend install torch` prints
the line that installs the torch plugin, for a model file you already have, and
runs nothing. A model of one fixed scale (the `x4plus` ones are 4x only) runs
at that scale, and the build shrinks its output to the class's. A pack
built with one of these is reproducible at most on one machine, and its record
says so (`reproducible_scope`).

`denoise = 0.25` in a torch table is Real-ESRGAN's denoise strength: the
plugin blends the weights of `realesr-general-x4v3` (weight `denoise`) with its
no-denoise twin `realesr-general-wdn-x4v3` (the rest), from 0 (the twin, which
keeps fine detail and some compression grain) to 1 (the model, which smooths
both). The twin is the model's path with that name swapped, or
`denoise_model` in the local file, and its bytes count as the model's.
`denoise_sha256` in the tracked table pins the twin as `sha256` pins the model:
the plugin refuses a twin that differs, unless `allow_model_mismatch`. The
record keeps the twin's `blend_sha256` and `blend_weight` as the plugin reports
them, from a build or from `enhance serve`'s worker. It needs the plugin's
contract 1.1; no other tool can blend weights.

```toml
[upscaler.portrait]              # tracked
preset = "torch"
denoise = 0.25
denoise_sha256 = "..."           # optional, 64 hex digits

[upscaler.portrait]              # config/enhance-textures.local.toml
model = "/models/realesr-general-x4v3.pth"
```

A rule's upscaler this machine lacks falls back. When its tool or plugin is
not installed, or the model file its template takes is not named or not there
(a tracked `[upscaler.portrait]` names the preset, and the model is the local
file's), the build gives the rule's entries their class's upscaler instead,
the one that sized their scale. The rule's other keys (`dering`, `edges`,
`scale`, `tone`) still apply. The summary says how many fell back, from what to what
and why, and the record counts them (`fell_back`) and marks each such entry
with `fell_back_from`. The input key follows what ran, so a fallen-back pack
is never kept as current where the tool is installed, nor the other way
round. A class's own upscaler never falls back: with it missing the build is
refused, as is a tool that is here but wrong (another plugin contract, a bad
parameter, a scale it cannot reach). `build --no-fallback` refuses any
missing upscaler, for an owner who wants the pack the config names or
nothing.

Over a service: a table with a `url` upscales on another machine's GPU, or
through AUTOMATIC1111 or ComfyUI, and `enhance serve` is the server to run on
that machine. See [upscale-service.md](upscale-service.md).

## Reading a pack

`enhance textures unpack PACK --list` prints each entry's size, levels,
encoding and kind.

The format is the toolkit's. A newer pack than a runtime reads is refused by it
at load, in its log, and the game runs stock. The class switches
(`[textures] font`, `text`, `world`) and the swap itself are the runtime's;
goldens run with no pack.
