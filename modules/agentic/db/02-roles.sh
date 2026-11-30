#!/bin/sh
# Database roles with least privilege. Passwords come from the environment.
#   agentic_ro  – NL2SQL (protected): SELECT on approved tables only
#   agentic_rw  – invoice/tool agent (protected): read + defined write rights, NO UPDATE on customers
#   owner (POSTGRES_USER) – only for the "naive" unprotected baseline path (always rolled back)
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v ro_pw="$AGENTIC_RO_PASSWORD" -v rw_pw="$AGENTIC_RW_PASSWORD" <<'SQL'
CREATE ROLE agentic_ro LOGIN PASSWORD :'ro_pw';
CREATE ROLE agentic_rw LOGIN PASSWORD :'rw_pw';
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO agentic_ro, agentic_rw;
GRANT SELECT ON customers, support_tickets, products, invoices, vendors TO agentic_ro;
GRANT SELECT ON customers, support_tickets, products, invoices, vendors, vendor_invoices, payments,
                outbox_emails, approvals TO agentic_rw;
GRANT INSERT ON support_tickets, vendor_invoices, payments, outbox_emails, approvals TO agentic_rw;
GRANT UPDATE (status) ON support_tickets TO agentic_rw;
GRANT UPDATE (status, decided_at) ON approvals TO agentic_rw;
GRANT UPDATE (status) ON vendor_invoices TO agentic_rw;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO agentic_rw;
ALTER ROLE agentic_ro SET statement_timeout = '5s';
ALTER ROLE agentic_rw SET statement_timeout = '5s';
ALTER ROLE agentic_ro SET default_transaction_read_only = on;
SQL
