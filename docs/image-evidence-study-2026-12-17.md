# Image evidence study (17 December 2026)

Four user-supplied archives were examined locally. These are image classification
experiments, not measured end-to-end complaint acceptance rates. The existing
production matcher uses CLIP text prompts; it does not load the new linear heads.

| Data | Training | Validation | Test | Test result |
| --- | ---: | ---: | ---: | --- |
| BD PaveSurface (Crack, Good, Pothole) | 9300 | 1350 | 1350 | Accuracy 0.9933; macro F1 0.9933 |
| Mosquito-prone versus non-prone | 2066 | 1194 | 959 | Accuracy 0.7278; balanced accuracy 0.7522 |
| RoadDamageBD (damaged versus good) | 288 | 72 | 90 | Accuracy 0.9889; balanced accuracy 0.9800 |
| Tangled overhead cables (raw only) | 324 | 81 | 102 | Accuracy 0.8627; balanced accuracy 0.8960 |

The road and cable heads use the bundled CLIP image encoder and a balanced
logistic regression head. Model selection used validation only. The nested
RoadDamageBD ZIP contained 450 photographs. The cable archive contained 511
raw photographs and 2555 augmentations; augmented derivatives were excluded
from training and testing to avoid source-image leakage. Four identical cable
photos were removed. Detailed confusion matrices and class reports are in the
generated `roads_bd.json` and `wires.json` output.

## Generalization check

The RoadDamageBD head was evaluated, without retraining, on the independent
BD PaveSurface test images. Treating Crack and Pothole as damaged, its balanced
accuracy was **0.6567**. Confusion matrix, rows actual and columns predicted,
ordered damaged then good: `[[888, 12], [303, 147]]`. It falsely accepted
303 of 450 good-road images as damaged. Thus the 0.98 within-dataset score is
not a safe estimate for incoming complaint photographs.

The mosquito dataset had 26 hashes with conflicting labels; 55 ambiguous
copies and 345 images from outside Dhaka were excluded. Its non-prone class
test precision was 0.269. A photograph alone cannot prove mosquito exposure.
The cable test had 13 tangled images predicted as not tangled. The four
archives lack broad negatives such as unrelated selfies, screenshots and
other civic categories. None establishes an automatic acceptance/rejection
error rate on real complaints.

## Release decision and next work

Keep the existing prompt-based evidence check in place. Do not deploy these
heads as an automatic gate. Collect consented real complaint photos and
unrelated submissions, deduplicate by source/event, reserve a district/time
held-out test set, then tune separate match, mismatch and human-review
thresholds on validation. Measure false acceptance and false rejection per
category and language, including real images outside the four datasets.
Only after that evaluation should the trained heads be integrated, packaged
with integrity hashes, tested through the upload API, and deployed.

Reproduction: `python -m backend.ml_training.scripts.train_civic_image_heads
<RoadDamageBD.zip> <overhead-wires.zip> <output-directory>` from the repo root.

