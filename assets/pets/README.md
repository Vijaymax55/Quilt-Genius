# Companion artwork

Quilt's companions are the **3D study pets**: real-time Three.js models with a full set of animated behaviours.

| Where | What |
|---|---|
| `app/static/pet3d/engine.js` | The pet engine: six species (cat, puppy, bunny, robot, owl, panda), the study room, every behaviour, day/night lighting, drag and tap. Adapted from the "3D Study Pet" build. |
| `app/static/pet3d/pet.html` | The page the engine runs in. Quilt embeds it as a same-origin frame (`room`, `solo` or `still` mode). |
| `app/static/vendor/three.bundle.js` | Three.js (MIT) with OrbitControls, as bundled with the original build. |
| `app/static/js/companion.js` | The component pages use: `QuiltCompanion.create(container, options)`; talks to the frame with `postMessage`. |
| `app/static/pets/<id>/<expression>.webp` | Thumbnails (224 px) rendered from the engine, used in small places: sign-up cards, the help panel, assessments. |

Quilt uses six species: `cat`, `dog` (puppy), `rabbit` (bunny), `bot` (robot), `owl` and `panda`.

## Expressions

Twelve, each tied to what the learner is doing (see `app/static/js/learn.js` and `app/companion/vitals.py`):

| Expression | When |
|---|---|
| Wave | Arriving; tapping the companion |
| Study | Typing an answer |
| Think | A wrong answer; running code |
| Sad / Cry | Two / three misses in a row (with an offer of steps) |
| Happy | A correct answer |
| Celebrate | Three in a row; a module completed |
| Love | A topic mastered; the daily goal reached |
| Eat | A review answered correctly (reviews "feed" the companion) |
| Hungry | Reviews are due; not enough coins to skip |
| Sleep | Three quiet minutes; a break reminder after 50 minutes |
| Unwell | Back after a week away; Python failed to start |

At checkpoints and in assessments the companion is still and silent.

## Rebuilding the thumbnails

With the server running: `make pets` (renders every species × expression from the engine with headless Chrome via
`tools/pets/render_stills.mjs`, then crops them with `tools/pets/prepare_pets.py`).
