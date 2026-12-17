# Road and Waste photo relevance release

The uploaded `0000.parquet` contains 9660 images across seven infrastructure
categories. Source filenames identify 4688 original groups. Two groups had
conflicting labels and were excluded; one representative of each of the
remaining 4686 groups was encoded. Exact duplicate representatives were
removed before splitting. Source representatives, not augmented copies,
were divided into training, validation and test partitions with fixed seeds.
Generic Damaged Road and Mixed labels were excluded from the new supervised
tasks because they include ambiguous scenes and speed bumps.

The Road model uses PaveSurface training, RoadDamageBD training, new external
training, and raw overhead-wire training as another negative category.
The Waste model uses external and wire training. Both use the same pinned
CLIP ONNX encoder as deployment. Regularization and confirmation thresholds
were chosen using validation only, requiring no more than 1% false acceptance
within each validation source. The Road threshold is 0.95 and Waste 0.5.
These are decision scores, not guarantees of calibrated certainty.

The deployed rule combines supervised confirmation with minimum text-prompt
visual similarity. Two simultaneous supervised matches abstain. Other
categories retain the existing prompt matcher. The previous road-only
good-road gate is replaced by the new relevance model, which includes good
roads and other civic categories in training.

## Exact photo-checker results on held-out embeddings

| Dataset / requested category | Relevant images | Correct accepts before | Correct accepts after | Other images | Wrong accepts before | Wrong accepts after |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| External / Road | 248 | 38 | 178 | 662 | 36 | 0 |
| External / Waste | 269 | 3 | 260 | 641 | 1 | 6 |
| PaveSurface / Road | 900 | 715 | 731 | 450 | 3 | 0 |
| RoadDamageBD / Road | 65 | 24 | 62 | 25 | 0 | 0 |
| Overhead wire / Road | 0 | 0 | 0 | 102 | 0 | 0 |
| Overhead wire / Waste | 0 | 0 | 0 | 102 | 0 | 0 |

Accepting more real waste images also increases wrong Waste accepts from
1 to 6 in this test. Road test acceptance is 971 of 1213 relevant images
with zero wrong accepts among 1239 tested negatives. Correct Road images
not confirmed by the gate ask for a clearer photo. Zero observed errors
does not establish a zero deployment error rate. The external set has no
representative selfies, documents or general household-object negative set.

## Decoded upload samples and limitations

Three PaveSurface images were decoded, sanitized to the same stored JPEG
format, and passed through `check_evidence_category`: a good-road photo was
rejected, a crack accepted, and one pothole photo remained uncertain and was
rejected with a clearer-photo request. Thus even some real potholes are not
accepted. Stored-image recompression may move borderline scores; the larger
tables above evaluate cached original-image embeddings, not sanitized upload
bytes. Further testing with independent real phone uploads remains needed.

The mosquito location challenge has no Road/Waste ground truth. Road
predictions change from 33 to 58 of 959 images; Waste changes from 134 to 58.
These are not false-positive rates: manual inspection found actual cracked
pavement and broken footpaths in several photos labeled non-prone. Prior
reports counting all mosquito-area Road predictions as errors should not
be used as ground truth. The mosquito health classifier remains exploratory.

Model thresholds were selected on validation, but photo-rule development
used retrospective tests during this session. A fresh prospective test set
is required before claiming unbiased deployment accuracy. Older road and
wire partitions are photo splits and are not guaranteed to separate every
nearby capture event. No claim of 100% accuracy is made.

## Reproduction

Use `cache_external_evidence.py`, `train_relevance_gates.py`, and
`evaluate_relevance_release.py` as Python modules from the repository root.
Training requires the feature caches from the earlier four-dataset study.
`relevance-training-metrics.json`, `relevance-pipeline-metrics.json`, and
`relevance-decoded-samples.json` contain the machine-readable results.
