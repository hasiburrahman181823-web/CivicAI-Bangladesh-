# Bangladesh validation and ticket workflow

The workspace supports assigning an open ticket to a ward, a department, and an existing staff account. The deadline in the assignment form is Bangladesh time. The assigned officer records acknowledgement. Staff can find unanswered tickets in the Overdue response filter and record a manual escalation. Assignments are protected by the existing administrator role.

### Automatic assignment and overdue notices

Set `TICKET_NOTIFICATIONS_ENABLED=true` to start the database-backed notification worker. It checks for jobs about every 30 seconds while the service is running. An assignment queues a notice for the officer and schedules an overdue notice for the configured supervisor. An acknowledged, resolved, or superseded assignment cancels an overdue notice at dispatch. Reopening starts a new notice cycle. The admin ticket panel shows queued, accepted or failed states. Provider acceptance does not establish delivery to the recipient's device or inbox.

1. Set `TICKET_SUPERVISOR_EMAIL` to an existing, authorized CivicAI administrator account.
2. For email, set `RECOVERY_EMAIL_PROVIDER`, the corresponding `BREVO_API_KEY` or `RESEND_API_KEY`, and a verified `RECOVERY_FROM_EMAIL`. Assignment emails go to the staff account email addresses.
3. For SMS, configure `BREVO_API_KEY`, the provider-approved `TICKET_SMS_SENDER`, and `TICKET_STAFF_SMS_NUMBERS`, a JSON map of opted-in staff emails to approved Bangladeshi numbers in +880 format. Include the supervisor's number for overdue texts. Configure the provider's SMS service and credits. Keep this phone map and API credentials in environment secrets.
4. Verify delivery in staging with a staff-owned test inbox and phone. The worker sends the ticket ID and action only. It does not send descriptions, evidence, or citizen contact information. The current rollout queues notices on new assignments and reopens. Existing assignments can be reissued if notices are needed.

The worker retries explicit rate-limit and connection failures within a bounded policy. It marks uncertain sends for inspection instead of automatically resending. A suspended server resumes processing when it starts again. A worker must remain online for prompt deadline alerts.

An assigned ticket requires a resolution note and an image of the completed work. The case owner can view the proof and reopen the case with a reason. Reopening sets the ticket to Under review and starts a new 48-hour acknowledgement window. Only signed-in owners can reopen. Legacy unassigned tickets retain their existing review flow.

## Independent complaint test

Collect locally written complaint texts with permission from a partner or consenting participants in Bangladesh. Keep Bangla, Banglish and English cohorts independently authored. Use the original incident ID and a distinct anonymous report ID. The same real incident, including reports in different languages, must have one incident ID. Exclude incidents already used for any model training. Strip personal information before export and have a second reviewer check the text.

Two reviewers independently assign a service category and priority. Use an adjudicated reference when labels differ and record the reviewer codes and adjudication reference. Priority must come from impact, safety and urgency rather than sentiment. High or Critical constitutes an urgent case for reporting. Store reference labels away from participants and staff being timed.

Run the following from the project root using an access-restricted working directory for all local complaint files.

```powershell
python -m backend.ml_training.scripts.local_study prepare private-reviewed.csv private-split
python -m backend.ml_training.scripts.evaluate_natural_holdout --csv private-split/test.csv --output local-text-metrics.json
python -m backend.ml_training.scripts.evaluate_priority --csv private-split/test.csv --output local-priority-metrics.json
python -m backend.ml_training.scripts.evaluate_duplicates --pairs private-pairs.csv --model backend/ml_training/artifacts/minilm --output local-duplicate-metrics.json
```

Use the local study and reviewed-pairs CSV templates in `backend/ml_training/data`. The split is deterministic by incident ID and emits language-specific and combined files. Inspect class support before publishing results. Use only the validation fold to select thresholds. For duplicate pairs, use both confirmed same-incident reports and separate incidents in the same area and time window. Both sides of a pair must belong to the same partition. Report candidate recall, false links and performance by language combination.

## Manual-versus-assisted pilot

Use a frozen test set. Randomize and counterbalance assignments so each case goes through both conditions with different reviewers, and a reviewer never sees the same case twice. In the manual condition hide all AI suggestions. In the assisted condition show the released suggestions and uncertainty flags. Measure time from opening the case to committing the routing and urgency decision. Use the timed pilot template and compute observed medians, correct routing counts and missed urgent cases.

```powershell
python -m backend.ml_training.scripts.local_study pilot private-timed-rows.csv local-pilot-metrics.json
```

The source repository contains templates and evaluators. A real local pilot requires actual reviewer observations and independently adjudicated examples. Report sample sizes, class supports and differences between manual and assisted decisions. Keep the observed timing result separate from any forecast of complaint closure.

### Ready-to-run urgency pilot

The admin Complaints filter **Urgent review** lists pending tickets when the existing suggestion is High/Critical or the model's raw severity label is High. This is a separate view for staff review. The rule does not update a ticket's recorded priority.

On the same 544 published cases, the existing High/Critical priority threshold selected 0 of the 148 publisher-labeled High-severity cases. The additional screening view selected 85 of 148 and missed 63. It also selected 31 of 396 publisher-labeled non-High cases, for a total of 116 referrals. Publisher severity is a proxy rather than an adjudicated urgency decision. Continue reviewing the ordinary queue because the extra filter is incomplete.

The local pilot uses 24 real March BanglaPSG complaints drawn before inspecting case-level errors from the screened 544-row manifest. Sampling is balanced across publisher High and non-High labels, so this pilot's workload does not estimate urgent prevalence in normal intake. Two people, A and B, each review all 24 cases. Each sees 12 manually and 12 with AI assistance, in counterbalanced opposite conditions. Manual pages contain only the complaint and decision form. The browser workflow saves elapsed seconds and decisions in a separate SQLite file. Each case has an explicit start and finish.

```powershell
python -m backend.ml_training.scripts.urgency_pilot serve '../civicai-datasets/urgency-pilot'
```

Open http://127.0.0.1:8765/ on the local computer. The coordinator should supervise reviewer-code selection. Start a case only when ready and finish before taking a break. A reload resumes an unfinished timer. Use the same private study directory for both people. Inspect locally for any residual personal information before showing reports to reviewers. Do not publish the packet.

Before scoring, have two separate reference reviewers independently label category and urgency using the same field instructions, resolve disagreements, and complete `references.csv`. Use `High` for prompt staff intervention and `Critical` for immediate danger or severe ongoing impact. Use `Medium` for standard intervention and `Low` for a routine issue. Provide distinct anonymous reference reviewer codes and an adjudication reference. The publisher severity labels were used for sampling and the retrospective screen only.

```powershell
python -m backend.ml_training.scripts.urgency_pilot score '../civicai-datasets/urgency-pilot' '../civicai-datasets/urgency-pilot/human-results.json'
```

The scorer requires both timed decisions on every case and an adjudicated reference. It reports the paired median of manual minus assisted seconds, urgent misses, false urgent referrals and correct category decisions.

## Public data and reproducibility

- BanglaPSG [v1](https://doi.org/10.17632/w6c4zx5t2s.1), Rahman et al., CC BY 4.0. Contains 6,105 manually labeled Bangla complaints for category and severity. The [paper's companion benchmarks](https://github.com/Nusrat-Nawal/BanglaPSG) provide candidate SVM, BanglaBERT, mBERT and XLM-R comparisons. Compare on the same incident-safe split.
- The [March BanglaPSG release](https://doi.org/10.17632/kcr8zfmtvb.1), Rahman, CC BY 4.0, provides a separate published workbook of actual complaints. Its verified workbook contains 5,308 labeled rows and 5,202 unique normalized descriptions. After screening all July records for exact and near-text overlap, removing conflicting labels, and screening duplicate texts in March, 544 majority-Bangla-script descriptions remained. This is a related-source transfer check without verified incident IDs. It provides no native English or Banglish evaluation and no staff timing observations.
- Khan et al., [Bangladesh health Grievance Redress System study](https://doi.org/10.1371/journal.pdig.0000967), analyzed 11,599 anonymous messages. The data availability statement asks researchers to seek permission from DGHS MIS. The source was identified for a future authorized health-service validation. Its messages were not imported into this project.
- Esperança et al., [Applied Sciences 15(12), 6673](https://doi.org/10.3390/app15126673). Relevant precedent for measuring routing time and semantic complaint grouping in an operational setting.
- [NYC 311 Open Data](https://data.cityofnewyork.us/d/erm2-nwe9). The new reproducible sample contains 103,349 distinct public service-request IDs, issue types, and creation and closure timestamps. It includes no contact or location fields. The expanded benchmark used 78,301 early closed cases for training and 20,534 later requests for evaluation. The type/time median baseline scored 31.89 hours MAE and the type-only median baseline scored 32.20 hours on that same external cohort. The dataset consists of structured US records with known closure outcomes. It provides neither Bangladesh severity labels nor evidence of review time saved.

```powershell
python -m backend.ml_training.scripts.download_nyc311 nyc311_2025_days_05_09.csv
python -m backend.ml_training.scripts.evaluate_expanded_nyc311 nyc311_2025_days_05_09.csv nyc311_expanded_metrics.json
```

Run the March transfer benchmark against the checksum-verified March and July workbooks and the original July split manifest:

```powershell
python -m backend.ml_training.scripts.evaluate_external_banglapsg march.xlsx july.xlsx splits.csv march-transfer.json --manifest march-review-rows.csv
python -m backend.ml_training.scripts.evaluate_external_banglapsg march.xlsx july.xlsx splits.csv march-release-transfer.json --release-model
```

The first command fits character n-gram Naive Bayes on the 3,662 original July training complaints. The optional manifest contains workbook row references and labels without complaint text. The second command uses CivicAI's frozen logistic regression artifact; use the pinned inference dependencies when running it.

| Model on the same 544 records | Category macro-F1 | Severity macro-F1 | High-severity recall |
| --- | ---: | ---: | ---: |
| Frozen CivicAI logistic regression | 0.962 | 0.714 | 85/148 (57.4%) |
| Character n-gram Naive Bayes | 0.965 | 0.733 | 95/148 (64.2%) |

The release model categorized 524 of 544 complaints correctly. The leave-source-out comparison remains exploratory because both releases share provenance and lack verified incident IDs. The High-severity labels come from the publisher and do not substitute for independently reviewed workflow priorities. Neither result measures reviewer time.
