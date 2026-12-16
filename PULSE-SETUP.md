# Private STRUCTURA Pulse

Feedback is optional. The browser sends only the name, star rating and comment to Flask. Research processing stays local to the existing application. The homepage shows a configuration message until Pulse is enabled.

## Setup

1. Run [the private Pulse migration](supabase/migrations/202612130001_private_pulse.sql) in the Supabase SQL editor as the database owner. It works on a new project and on the previous Pulse schema. It preserves earlier entries, revokes the legacy public RPC grants and enables RLS. Do not rerun the historical 202612120001 migration.
2. Set the following variables in the Flask service environment. Keep the server key out of static builds, version control and client settings. Restart the Flask process after configuring it.

\`\`\`dotenv
STRUCTURA_PULSE_ENABLED=1
STRUCTURA_PULSE_URL=https://YOUR-PROJECT-REF.supabase.co
STRUCTURA_PULSE_SERVICE_ROLE_KEY=
\`\`\`

Use the project's server secret key or legacy service-role JWT for the blank value. Leave the feature disabled with \`STRUCTURA_PULSE_ENABLED=0\` until ready. For split hosting, include the frontend origin in the existing \`CORS_ORIGINS\` setting.

## Staging checks

Run [the rollback-only SQL checks](supabase/tests/pulse_acceptance.sql). Confirm that the private function is available to the service role and that client roles cannot read or submit entries directly.

Check \`GET /api/pulse/config\` for \`enabled\`. This checks configuration syntax only. Submit a unique test comment from the homepage. Verify a 201 response and match its UUID to the row in the Supabase SQL editor. Repeat the comment within five minutes to check for a 409. Confirm that a disabled or unreachable database leaves the form populated.

\`\`\`sql
select id, name, rating, comment, created_at
from public.structura_pulse_feedback
order by created_at desc
limit 50;
\`\`\`

Legacy messages retain their original body and display_name columns. Only database administrators should review feedback. Each Flask worker accepts up to five configured, valid attempts per client address per minute. For multiple workers or shared proxies, configure rate limiting at the trusted ingress as well. Identical submissions are checked in PostgreSQL across workers.

## Local tests

With a local Flask instance running on port 5050 and Pulse disabled, run \`node tests/test_pulse_browser.cjs\`. It uses isolated Chromium contexts. The Flask unit tests mock the database connection. Both live insertion and deployed access controls require verification in the configured Supabase project.
