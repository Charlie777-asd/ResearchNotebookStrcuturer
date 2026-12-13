# Physical acceptance checklist

Use a copy of a real project and a disposable Supabase Free project. Keep production Pulse off until these checks pass.

## PS-9

1. In a new project, import original notes with a stable header such as Experiment ID: model-a, then use Run 01: preliminary and Run 02: final. Include Epochs: 20 and 30, Optimizer: Adam and SGD, Learning rate: 0.001 and 0.0005, and accuracy of 91.8% and 93.4%. Compare runs and inspect the old and new values.
2. Include an unchanged parameter, omit a parameter from the second run, and add another there. Check all four evolution labels. Use exact units and compare a changed unit.
3. Leave hypothesis or settings absent. Check that the corresponding field remains Unspecified and its report prompt appears. Confirm the completeness count describes documentation.
4. Put two conflicting readings in one run. Open both excerpts in Evidence Inspector and the original source through Source Compare. Compare equal metrics from separate runs and confirm they stay distinct.
5. Add unrelated experiments with the same run labels. Confirm grouping stays separate. Import exact copies in two formats and verify one record with both source references.
6. Save a version, edit an indexed value, save again, and reopen the workspace. Confirm the current value is marked Manual with its prior source and revision history. Compare with the saved version and verify the same changes in the downloaded TXT report.
7. Run guided imports, native editing, Ask and Plan, and export PDF, DOCX, RTF, Markdown, LaTeX, HTML and TXT. Confirm the original documents and numeric values survive.

## Pulse on a disposable Supabase Free project

1. Open Pulse from the footer in a normal and a private window. Check shared counts after refresh, like and unlike, and retry a like from the same identity. Confirm uniqueness in SQL.
2. Submit appreciation with and without a display name and with optional ratings. Confirm valid rating averages and unique per-identity counts. Submit an invalid rating by direct RPC and check rejection.
3. Confirm pending public feedback is invisible until the moderator approves it. Approve it and check the public category filter. Update the developer response and issue status in the dashboard.
4. Submit a Bug Report and Research Accuracy report. Check that only their submitting session can see them under My submissions. Confirm public queries and votes on those UUIDs are denied.
5. Vote Helpful on an approved comment. Reload, compare across sessions, and check duplicate prevention.
6. Submit markup or script-like text in the disposable project. After approval, check it renders as plain text. Run the SQL acceptance transaction to check unauthorized reads/writes and server-side rate limits.
7. Check Turnstile with a fresh session and with a failed or expired challenge. Confirm no user is created before an interaction initiates anonymous authentication.
8. Restart STRUCTURA with the same project values. Confirm real counts persist. Disable the Pulse flag, disconnect the network and simulate a paused backend separately. Confirm visible failure handling, retry recovery, and normal research operation.
9. Inspect desktop and mobile widths, keyboard focus and small-screen forms. In an open manuscript with unsaved content, use Help → Report an Issue, send a private report, and close. Review the request body with and without diagnostics and confirm manuscript text, IDs and history stay out of both payloads.
10. Repeat PS-9 and the V7 editor/export smoke checks with Pulse enabled and while Supabase is unavailable.
