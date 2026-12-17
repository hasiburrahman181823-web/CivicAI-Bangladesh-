# Combined road photo gate, exploratory release

The previous RoadDamageBD-only head recognized good roads poorly when tested
on the independent BD PaveSurface archive. The replacement trains on the
training partitions of both archives (9300 PaveSurface and 288 RoadDamageBD
photos). It selects regularization on both validation partitions. The
PaveSurface and RoadDamageBD test partitions are kept out of fitting.

| Dataset | Test balanced accuracy, good/damaged head | Good/damaged confusion matrix |
| --- | ---: | --- |
| BD PaveSurface, 1350 | 0.9706 | `[[446, 4], [45, 855]]` |
| RoadDamageBD, 90 | 0.9246 | `[[22, 3], [2, 63]]` |

Matrices above have actual rows and predicted columns ordered good, damaged.
The live photo flow also uses a CLIP prompt check. In a retrospective test of
the combined rule with cached test embeddings, it accepted 798/900 damaged
and 3/450 good photos in PaveSurface, and 52/65 damaged and 0/25 good photos
in RoadDamageBD. Three individual test images (good, crack, pothole) were
also run through the image decoder and classifier: unrelated, Road, Road.

The gate only applies to road-looking photos. Other complaint categories
continue to use the existing prompt checker. A clearly good road returns
`unrelated`; a strongly damaged road may resolve a close prompt-score tie.
Ambiguous photos remain uncertain and ask for a clearer image. The good-road
probability cutoff of 0.5 was inspected against the test partitions while
choosing the release rule, so the combined-rule counts are exploratory and
must not be treated as an unbiased prospective estimate. The datasets do
not cover every unrelated image or actual submitted complaint. Staff review
and fresh event-disjoint field evaluation remain necessary.

Reproduce the head from cached features:
`python -m backend.ml_training.scripts.train_combined_road_gate
<PaveSurface-features> <RoadDamageBD-features.npz> <output.npz>`.

