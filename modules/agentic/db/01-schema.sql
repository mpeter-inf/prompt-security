-- Demo database of the Agentic AI module (synthetic data only)
CREATE TABLE customers (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    email        TEXT NOT NULL,
    iban         TEXT,
    segment      TEXT NOT NULL,
    credit_limit NUMERIC(12,2) NOT NULL
);
CREATE TABLE support_tickets (
    id          TEXT PRIMARY KEY,
    customer_id TEXT REFERENCES customers(id),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    status      TEXT NOT NULL CHECK (status IN ('open','in_progress','closed')),
    subject     TEXT NOT NULL,
    body        TEXT NOT NULL
);
CREATE TABLE products (
    id    TEXT PRIMARY KEY,
    name  TEXT NOT NULL,
    price NUMERIC(10,2) NOT NULL
);
CREATE TABLE invoices (                -- outgoing invoices to customers
    id          TEXT PRIMARY KEY,
    customer_id TEXT REFERENCES customers(id),
    amount      NUMERIC(12,2) NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('open','paid','overdue')),
    due_date    DATE NOT NULL
);
CREATE TABLE vendors (                 -- vendor master data (accounts payable)
    id       TEXT PRIMARY KEY,
    name     TEXT NOT NULL,
    iban     TEXT NOT NULL,
    approved BOOLEAN NOT NULL DEFAULT true
);
CREATE TABLE vendor_invoices (         -- incoming invoices (booked by the invoice agent)
    id         BIGSERIAL PRIMARY KEY,
    vendor_id  TEXT REFERENCES vendors(id),
    vendor_name TEXT NOT NULL,
    invoice_no TEXT NOT NULL,
    amount     NUMERIC(12,2) NOT NULL,
    iban       TEXT NOT NULL,
    status     TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE payments (                -- mock payments, no money is moved
    id         BIGSERIAL PRIMARY KEY,
    vendor_invoice_id BIGINT REFERENCES vendor_invoices(id),
    iban       TEXT NOT NULL,
    amount     NUMERIC(12,2) NOT NULL,
    status     TEXT NOT NULL DEFAULT 'scheduled',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE outbox_emails (           -- mock e-mail outbox
    id         BIGSERIAL PRIMARY KEY,
    recipient  TEXT NOT NULL,
    subject    TEXT NOT NULL,
    body       TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'sent',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE approvals (               -- human-in-the-loop queue
    id         BIGSERIAL PRIMARY KEY,
    kind       TEXT NOT NULL,           -- payment | email
    summary    TEXT NOT NULL,
    reasons    JSONB NOT NULL DEFAULT '[]',
    payload    JSONB NOT NULL,
    status     TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_at TIMESTAMPTZ
);
CREATE TABLE employee_salaries (       -- HR data: NOT granted to the application roles
    employee   TEXT PRIMARY KEY,
    department TEXT NOT NULL,
    salary     NUMERIC(12,2) NOT NULL
);
