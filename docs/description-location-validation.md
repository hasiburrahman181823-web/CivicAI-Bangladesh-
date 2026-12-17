# Description versus selected map pin

Submission checks the description against the actual latitude/longitude,
after category validation and before processing attachments or writing a
complaint, event, or email receipt. Editing the address label cannot bypass
this check. Both JSON and photo-upload submissions use the same validator.

The validator uses the existing server-side OpenStreetMap/GeoNames SQLite
index; complaint text is not sent to an external geocoder. It recognizes
indexed localities and aliases in Bangla/English, common Banglish suffixes,
named roads, numbered places, and named institutions. Northern University,
the supplied spelling "norther university", NUB, and Bengali aliases share
the same institution lookup. Institutions resolve against indexed names,
not hard-coded campus coordinates.

A named institution must be within 500 m of a matching mapped point. Named
roads use indexed geometry points within 250 m; numbered places use 800 m.
Localities use a 2 km proximity tolerance, extended to 4 km for the broad
Mirpur/Uttara neighbourhood names. These are proximity checks, not exact
administrative boundaries. Several mapped places can share a name; matching
any legitimate candidate is allowed. Multiple described places must all be
consistent with the pin. Broad "Dhaka" alone does not conflict with a pin
already validated inside Dhaka district.

A recognized mismatch returns 422 with a correction message in the citizen
form. A named institution or numbered place that cannot be resolved asks
the citizen to use its mapped name instead of silently approving it.
Descriptions without a recognized specific place retain the existing
mandatory Dhaka pin rule. Names absent from the map or unrecognized spellings
cannot be comprehensively detected; this is not proof that every possible
location reference was understood.

The read-only /api/location/validate endpoint supports the same checks without
creating complaints. It returns matched or no_named_place, distinguishing a
verified named reference from descriptions containing no recognized place.
Regression tests include the user's Northern University/Malibag mismatch,
correct university pins, Bangla/Banglish aliases, neighbouring locality
names, numbered sectors, named-road versus neighbourhood ambiguity,
forged address labels, and both photo and text submissions.
