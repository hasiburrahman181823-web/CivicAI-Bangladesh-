# Six citizen-intake corrections

Category matching removes explicit statements that a problem is absent or a
service is healthy, before counting category cues. Missing essential services
remain complaints: no water, no electricity and no garbage collection are kept.
Another active issue in the report can still determine the category. If only
denials remain, the scope model cannot restore the denied category. This is a
bounded language rule, not a guarantee of understanding every possible sentence.

Banglish/Bangla road-light phrases such as `rastar batita` and `রাস্তার বাতি`
are normalized to streetlight before matching, so the road modifier does not
override Electricity. Broken-road complaints retain their existing category.

Suggestion, complaint submission and the browser form now share a five-character
minimum description, allowing clear short reports such as `pani nai`. Other
validation (supported category, mapped Dhaka pin, mobile and photo checks) stays
in place. The map control is visible outside the Optional section and marked
Required. Only incident time and language remain in that section. Editing the
description clears the previous category and suggestion.

Regression coverage includes negation versus missing service in English, Bangla
and Banglish; the supplied streetlight and broken-road examples; JSON/photo
submission rejection before persistence; short-report submission; and browser
checks at 390/1280 px in both interface languages with mocked APIs. Live checks
use only analysis and validation routes, without creating public complaints or
sending emails. No other audit findings are changed in this release.
