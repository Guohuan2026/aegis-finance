-- Aegis Finance store schema (M1 slice). See docs/DATA_SCHEMA.md for the full design.
-- The database is a derived artefact: it can always be rebuilt from raw snapshots.

CREATE TABLE IF NOT EXISTS source_snapshot (
    snapshot_id    VARCHAR PRIMARY KEY,   -- sha256 of the raw bytes
    source         VARCHAR NOT NULL,      -- e.g. 'sec.companyfacts'
    url            VARCHAR,
    retrieved_at   VARCHAR,
    bytes          BIGINT,
    path           VARCHAR,
    license_class  VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS filing (
    accession   VARCHAR PRIMARY KEY,
    cik         INTEGER NOT NULL,
    form        VARCHAR NOT NULL,
    filed_date  DATE NOT NULL,
    fy          INTEGER,
    fp          VARCHAR
);

-- EDGAR acceptance times from the submissions feed (data.sec.gov/submissions). The feed's
-- acceptanceDateTime is UTC (checked against EDGAR index pages and the 17:30 ET filing-date rule).
CREATE TABLE IF NOT EXISTS filing_acceptance (
    accession    VARCHAR PRIMARY KEY,
    cik          INTEGER NOT NULL,
    form         VARCHAR NOT NULL,
    filing_date  DATE NOT NULL,
    accepted_at  TIMESTAMP NOT NULL,      -- UTC
    snapshot_id  VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS fact (
    fact_id       VARCHAR PRIMARY KEY,    -- hash of the natural key
    cik           INTEGER NOT NULL,
    taxonomy      VARCHAR NOT NULL,
    concept       VARCHAR NOT NULL,
    unit          VARCHAR NOT NULL,
    value         DECIMAL(38, 6) NOT NULL,
    period_start  DATE,                   -- NULL for instants
    period_end    DATE NOT NULL,
    accession     VARCHAR NOT NULL,
    form          VARCHAR NOT NULL,
    filed_date    DATE NOT NULL,
    fy            INTEGER,
    fp            VARCHAR,
    frame         VARCHAR,
    snapshot_id   VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS data_exception (
    exception_id  VARCHAR PRIMARY KEY,
    cik           INTEGER NOT NULL,
    concept       VARCHAR NOT NULL,
    period_end    DATE,
    accession     VARCHAR,
    kind          VARCHAR NOT NULL,       -- conflicting_duplicate | tie_out_break | missing_required | ...
    detail        VARCHAR,
    status        VARCHAR NOT NULL DEFAULT 'open'
);

-- Corrections and supplements. Never touches `fact`. kind = 'correction' replaces a reported value;
-- kind = 'supplement' adds a statement line the standard-taxonomy feed does not carry.
CREATE TABLE IF NOT EXISTS override (
    override_id   VARCHAR PRIMARY KEY,
    cik           INTEGER NOT NULL,
    kind          VARCHAR NOT NULL,
    line_item     VARCHAR NOT NULL,
    fiscal_year   INTEGER NOT NULL,
    accession     VARCHAR NOT NULL,       -- the filing whose statement the value belongs to
    value         DECIMAL(38, 6) NOT NULL,  -- in the standardized sign convention
    reason        VARCHAR NOT NULL,
    citation      VARCHAR NOT NULL,
    author        VARCHAR NOT NULL,
    approved_by   VARCHAR
);

-- Standardized annual statements. Each (basis, fiscal_year, statement) comes from one filing.
CREATE TABLE IF NOT EXISTS std_financials (
    cik           INTEGER NOT NULL,
    basis         VARCHAR NOT NULL,       -- as_first_reported | latest | as_of:YYYY-MM-DD
    fiscal_year   INTEGER NOT NULL,
    period_start  DATE,
    period_end    DATE NOT NULL,
    statement     VARCHAR NOT NULL,       -- IS | BS | CF
    line_item     VARCHAR NOT NULL,
    value         DECIMAL(38, 6) NOT NULL,
    source        VARCHAR NOT NULL,       -- fact | override | derived
    concept       VARCHAR,
    accession     VARCHAR,
    override_id   VARCHAR,
    fact_id       VARCHAR,                -- the reported fact used (for a correction: the fact it replaced)
    PRIMARY KEY (cik, basis, fiscal_year, line_item)
);

-- What each standardized value is computed from: a fact, an override or other standardized values.
-- explain() walks this graph back to filings and raw snapshots.
CREATE TABLE IF NOT EXISTS output_dependency (
    cik                 INTEGER NOT NULL,
    basis               VARCHAR NOT NULL,
    output_ref          VARCHAR NOT NULL,   -- std|<cik>|<basis>|<fiscal_year>|<line_item>
    operand_ref         VARCHAR NOT NULL,   -- fact|<fact_id>, override|<override_id> or std|...
    operand_kind        VARCHAR NOT NULL,   -- fact | override | std_financials
    sign                INTEGER NOT NULL,
    calc_id             VARCHAR NOT NULL,   -- the rule that combined them
    definition_version  VARCHAR NOT NULL,   -- hash of line_items.csv and concept_map.csv
    PRIMARY KEY (output_ref, operand_ref)
);

CREATE TABLE IF NOT EXISTS qa_result (
    cik          INTEGER NOT NULL,
    basis        VARCHAR NOT NULL,
    fiscal_year  INTEGER NOT NULL,
    check_name   VARCHAR NOT NULL,
    statement    VARCHAR NOT NULL,
    expected     DECIMAL(38, 6),
    computed     DECIMAL(38, 6),
    residual     DECIMAL(38, 6),          -- computed - expected
    tolerance    DECIMAL(38, 6),
    status       VARCHAR NOT NULL,        -- pass | fail | missing_input
    detail       VARCHAR,
    PRIMARY KEY (cik, basis, fiscal_year, check_name)
);

-- Curated debt instruments and facilities, each cited to a filing (data/curated/debt_instruments.csv).
-- Amounts in USD. `amount` is the outstanding amount at `as_of`; `limit_amount` is a facility's size.
CREATE TABLE IF NOT EXISTS debt_instrument (
    instrument_id  VARCHAR NOT NULL,
    cik            INTEGER NOT NULL,
    as_of          DATE NOT NULL,
    accession      VARCHAR NOT NULL,      -- the filing that reports or governs it
    kind           VARCHAR NOT NULL,      -- see aegis.debt.KINDS
    description    VARCHAR NOT NULL,
    coupon_pct     DECIMAL(9, 4),
    maturity_date  DATE,
    amount         DECIMAL(38, 6),
    limit_amount   DECIMAL(38, 6),
    terms          VARCHAR,
    citation       VARCHAR NOT NULL,
    author         VARCHAR NOT NULL,
    approved_by    VARCHAR,
    PRIMARY KEY (instrument_id, as_of)
);

-- Macro series as described by the source (Bank of Canada, Federal Reserve Board, US Treasury); the first
-- snapshot that describes a series is kept (D-029, D-236). Only allowlisted series are loaded (configs/ingest.toml).
CREATE TABLE IF NOT EXISTS macro_series (
    series_id         VARCHAR PRIMARY KEY,
    source            VARCHAR NOT NULL,      -- 'boc.valet' | 'frb.h15' | 'ust.hqm'
    title             VARCHAR NOT NULL,      -- the source's label
    description       VARCHAR,
    units             VARCHAR,
    frequency         VARCHAR,
    license_class     VARCHAR NOT NULL,      -- 'attribution_required' | 'public_domain' | 'us_government_work'
    attribution_text  VARCHAR NOT NULL,      -- 'Source: Bank of Canada'
    terms_url         VARCHAR,
    snapshot_id       VARCHAR NOT NULL
);

-- One row per snapshot and observation date, so a value revised between captures is kept beside the
-- old one (logged as data_exception kind 'macro_value_change', cik 0 = not issuer data).
-- available_at: close (UTC) of the first NYSE session after the day the value counts as posted, by the
-- source's rule in aegis.macro.SOURCES. retrieved_at: when the snapshot
-- was captured (UTC), the earliest time the value was known here. Both bound point-in-time use.
CREATE TABLE IF NOT EXISTS macro_obs (
    series_id     VARCHAR NOT NULL,
    obs_date      DATE NOT NULL,
    value         DECIMAL(38, 6) NOT NULL,
    available_at  TIMESTAMP NOT NULL,
    retrieved_at  TIMESTAMP NOT NULL,
    snapshot_id   VARCHAR NOT NULL,
    PRIMARY KEY (series_id, obs_date, snapshot_id)
);
