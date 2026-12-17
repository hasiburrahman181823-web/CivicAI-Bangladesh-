# Registered citizen complaint receipts

After a signed-in, email-verified citizen successfully submits a complaint,
the same database transaction records a durable CitizenReceiptNotice. Only
after that transaction commits does the request wake the notification worker
through its event loop's thread-safe callback. Receipts are attempted before
department notices; submission does not wait for the email provider.

The background worker is enabled whenever a mail provider is configured,
independently of department notification settings. Its existing 30-second
poll remains a fallback for restarts, missed wakeups, and scheduled retries.
Atomic receipt claims prevent two workers from sending the same queued
receipt simultaneously. Uncertain delivery outcomes are held for review
instead of automatically sending a duplicate.

The message goes to the complaint owner's registered email and contains the
complaint ID and /#track?ticket=<id> link. The recipient must sign in to their
own account to view the complaint; no guest tracking secret is emailed.
Guest submissions do not have a verified email recipient and get no email.

Provider acceptance is not proof of inbox delivery. Provider queues and mail
filtering may delay the email. Connection failures and rate limits retain
the existing bounded retry behavior. Tests mock email delivery and cover
the registered recipient, private link, duplicate prevention, retry state,
thread-safe wakeup, plain/photo submission and guest exclusion.
