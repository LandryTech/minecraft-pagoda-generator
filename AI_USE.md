# How This Project Was Built

This project was built with an AI coding assistant, Claude (Anthropic). This page explains who did what.

## Short version

Claude wrote nearly all of the code. I designed the project, wrote the specs, decided what to build, and checked the results.

## Phased workflow

I split the project into phases. Each phase started with a spec I wrote, and each one had to pass validation before the next one started.

1. **Original generator.** A five-tier Japanese pagoda exported as a `.litematic` file, with curved roofs and valid 1.20.1 block states.
2. **Material refinement.** The final palette: spruce, mangrove, dark oak, a little waxed copper and a stone brick foundation.
3. **Structural expansion.** Wider storeys to make room inside, without changing the roofs or the outside look.
4. **Interiors and navigation.** Furnished floors, a spiral staircase, a bubble elevator, and a walkability check to prove every spot can be reached.
5. **Tower style.** A Chinese storeyed tower, based on a reference image I found.

## Who did what

| | Me | Claude |
|---|---|---|
| Specs | Wrote the spec for each phase | Turned the specs into a design (`DESIGN.md`) |
| Design decisions | Styles, materials, size, features, window designs | Proposed details within those choices |
| Code | None written by hand | Wrote nearly all of it |
| Tests and validation | Required each phase to pass validation | Wrote the 89 unit tests and the validation suite |
| Review | Checked previews and screenshots, gave feedback | Fixed issues from my feedback |
| In-game testing | Loaded and tested the schematics in game | None |

## How results were checked

- **Automated:** the validation suite and unit tests ran at each phase. They check block states, overlaps, symmetry, structure, roofs and walkability.
- **Visual:** I reviewed the PNG previews and screenshots, then gave feedback. One example: the first tower windows looked like a modern office building. I flagged that, and it led to the four traditional window styles (glass, koshi, shoji, shitomido).
- **In game:** I loaded the schematics in Minecraft with Litematica. This testing is partial so far, not a full playthrough of every build and config.

## Commit messages

Commits use this format:

```
<type>: <short summary>

<optional body>

Co-authored-by: Claude <noreply@anthropic.com>
```

Types: `feat`, `fix`, `docs`, `test`, `refactor`, `chore`.

The `Co-authored-by` trailer goes on any commit where Claude wrote or changed code. Commits that are only my own work (like adding screenshots) leave it off.

To use the template in this repo:

```bash
git config commit.template .gitmessage
```
