# Complaint intake fixtures

These files contain only synthetic test data.

- complaint_cases.sqlite3 contains seven sample descriptions and expected API responses.
  Use a disposable app database when replaying the cases.
- unrelated.png and unrelated.mp4 are generated plain green media. They are valid
  file formats that the evidence checker should reject for a road complaint.

The fixture database has a single complaint_cases table with no account,
contact, session, or tracking-key records. It is separate from the app database.
